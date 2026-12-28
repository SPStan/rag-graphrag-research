"""Check the saved values behind the offline demonstration."""

import hashlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def transfer_controls():
    # Destination keys in the demo. Public PR #65, frozen at 8571234.
    pin = "d186e977b732ffcaa0c97e7fe02632dcc061b41f0e74a3626d74bb988fb8bd92"
    expected = {
        "hotpotqa": ("musique-to-hotpotqa", 0.16768479474840717, 142, [-2.17, 1.07]),
        "musique": ("hotpotqa-to-musique", 0.28323404749977427, 81, [-3.25, 0.63]),
    }
    for root in (ROOT, ROOT.parent / "pr65"):
        path = root / "results/summary/e7-transfer-paired.json"
        if not path.exists():
            continue
        raw = path.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == pin
        sections = json.loads(raw)["sections"]
        for target, (direction, threshold, count, ci) in expected.items():
            assert direction.endswith("-to-" + target)
            section = sections[direction]
            arm = section["point"]["C_Ridge"]
            assert section["settings"]["C_Ridge"]["threshold"] == threshold
            assert arm["n"] == 300 and arm["share"] == count / 300
            interval = section["intervals"]["questions"]["C_Ridge"]["G"]
            assert interval["invalid"] == 0
            assert [round(100 * bound, 2) for bound in interval["ci95"]] == ci
    return expected


def test_demo_prices_and_saved_outcomes():
    page = (ROOT / "docs/demo/index.html").read_text(encoding="utf8")
    data = json.loads(page.split("const data=", 1)[1].split(";", 1)[0])
    source = json.loads(
        (ROOT / "results/summary/e7-targets.json").read_text(encoding="utf8")
    )
    assert set(data) == {"musique", "hotpotqa"}
    assert "connect-src 'none'" in page
    assert "синтетические числа" in page
    controls = transfer_controls()
    assert "const from=ds==='musique'?'HotpotQA':'MuSiQue';" in page
    assert "'Перенос '+from+' → '+names[ds]" in page
    for name, row in data.items():
        _, threshold, count, ci = controls[name]
        assert row["transfer"]["threshold"] == threshold
        assert row["transfer"]["share"] == count / 300
        assert row["transfer"]["ci"] == ci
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
