"""Check the saved values behind the offline demonstration."""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_demo_prices_and_saved_outcomes():
    page = (ROOT / "docs/demo/index.html").read_text(encoding="utf8")
    data = json.loads(page.split("const data=", 1)[1].split(";", 1)[0])
    source = json.loads(
        (ROOT / "results/summary/e7-targets.json").read_text(encoding="utf8")
    )
    assert set(data) == {"musique", "hotpotqa"}
    assert "connect-src 'none'" in page
    assert "синтетические числа" in page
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
