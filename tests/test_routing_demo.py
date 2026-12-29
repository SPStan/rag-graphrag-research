"""Check the saved values behind the offline demonstration."""

import hashlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def check_transfers(data):
    # Destination keys in the demo. Public PR #65, frozen at 8571234.
    pin = "d186e977b732ffcaa0c97e7fe02632dcc061b41f0e74a3626d74bb988fb8bd92"
    expected = {
        "hotpotqa": ("musique-to-hotpotqa", 0.16768479474840717, 142, [-2.17, 1.07]),
        "musique": ("hotpotqa-to-musique", 0.28323404749977427, 81, [-3.25, 0.63]),
    }
    raw = (ROOT / "results/summary/e7-transfer-paired.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == pin
    sections = json.loads(raw)["sections"]
    for target, (direction, threshold, count, ci) in expected.items():
        assert direction.endswith("-to-" + target)
        section = sections[direction]
        arm = section["point"]["C_Ridge"]
        actual = data[target]["transfer"]
        assert (
            actual["threshold"]
            == section["settings"]["C_Ridge"]["threshold"]
            == threshold
        )
        assert arm["n"] == 300
        assert actual["share"] == arm["share"] == count / 300
        interval = section["intervals"]["questions"]["C_Ridge"]["G"]
        assert interval["invalid"] == 0
        assert actual["ci"] == [round(100 * v, 2) for v in interval["ci95"]] == ci
        assert actual["f"] == pytest.approx(arm["policy"]["f1"], abs=1e-12)
        assert actual["c"] == pytest.approx(arm["policy"]["llm"], abs=1e-12)
        assert actual["random"] == pytest.approx(arm["random_at_cost"], abs=1e-12)
        assert actual["g"] == pytest.approx(arm["G"], abs=1e-12)


def test_demo_prices_and_saved_outcomes():
    page = (ROOT / "docs/demo/index.html").read_text(encoding="utf8")
    data = json.loads(page.split("const data=", 1)[1].split(";", 1)[0])
    source = json.loads(
        (ROOT / "results/summary/e7-targets.json").read_text(encoding="utf8")
    )
    assert set(data) == {"musique", "hotpotqa"}
    assert "connect-src 'none'" in page
    assert "синтетические числа" in page
    check_transfers(data)
    assert "const from=ds==='musique'?'HotpotQA':'MuSiQue';" in page
    assert "'Перенос '+from+' → '+names[ds]" in page
    for name, row in data.items():
        result = source["datasets"][name]
        point = result["point"]
        for key, field in (
            ("d", "dense.f1"),
            ("h", "hippo.f1"),
            ("dc", "dense.llm"),
            ("hc", "hippo.llm"),
        ):
            assert row[key] == pytest.approx(point[field], abs=1e-12)
        for key, field in (("f", "f1"), ("c", "llm"), ("g", "G"), ("share", "share")):
            assert row["nested"][key] == pytest.approx(
                point["C_Ridge." + field], abs=1e-12
            )
        assert row["nested"]["ci"] == [
            round(100 * v, 2) for v in result["id"]["C_Ridge.G"]["ci95"]
        ]
        for key in ("nested", "transfer"):
            item = row[key]
            p = (item["c"] - row["dc"]) / (row["hc"] - row["dc"])
            assert 0 <= p <= 1
            assert item["random"] == pytest.approx(
                (1 - p) * row["d"] + p * row["h"], abs=1e-12
            )
            assert item["g"] == pytest.approx(item["f"] - item["random"], abs=1e-12)
