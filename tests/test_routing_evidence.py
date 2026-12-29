import pytest
from scripts import routing_evidence as report


@pytest.mark.parametrize(
    "field,interval,expected",
    [
        ("C-A.f1", [0.01, 0.02], "да"),
        ("C_Ridge.G", [0.009, 0.02], "неопределённо"),
        ("C_Ridge.G", [-0.10, 0.009], "нет"),
        ("C_Ridge.f1_margin", [0, 0.1], "да"),
        ("C_Ridge.llm_margin", [-5, 0], "да"),
        ("C_Ridge.llm_margin", [-5, 1], "неопределённо"),
        ("C_Ridge.llm_margin", [1, 5], "нет"),
    ],
)
def test_boundaries(field, interval, expected):
    assert report.decision({"ci95": interval, "invalid": 0}, field) == expected
    assert report.decision({"ci95": interval, "invalid": 1}, field) == "нет оценки"


def test_published_controls():
    data = report.reports()
    for ds in ("musique", "hotpotqa"):
        rows = report.policies(data, ds)
        point = data["e7-targets"]["datasets"][ds]["point"]
        assert rows["random_share_C"].graph_share == rows["C_Ridge"].graph_share
        assert rows["random_cost_C"].query.llm.value == pytest.approx(
            rows["C_Ridge"].query.llm.value
        )
        assert rows["random_cost_C"].f1 == pytest.approx(
            point["C_Ridge.random_cost_f1"]
        )
        assert rows["random_share_C"].f1 == pytest.approx(
            point["C_Ridge.random_share_f1"]
        )
    assert "-0,0031" in report.render(data)
    assert "-0,0000" not in report.render(data)
    data["e6-oracle"]["datasets"]["musique"]["n"] -= 1
    with pytest.raises(ValueError, match="denominators"):
        report.policies(data, "musique")


def test_modified_study_rejected(tmp_path):
    (tmp_path / "e7-transfer-paired.json").write_text("{}")
    with pytest.raises(ValueError, match="SHA mismatch"):
        report.reports(tmp_path)


def test_report_includes_paired_control_intervals():
    data = report.reports()
    text = report.render(data)
    assert "retro52-oof-v1" in text
    assert "До согласования" not in text
    assert "превысил лимит на 14,73" in text
    assert "53,77 | -104,70 … 208,74 | -133,57 … 241,08 | 0 / 0" in text
    assert "0,22 | -1,68 … 2,09 | -1,81 … 2,12 | 0 / 0" in text
    data["e7-targets"]["datasets"]["macro"]["id"]["C-A.G"]["invalid"] = 1
    assert "0,22 | — | -1,81 … 2,12 | 1 / 0" in report.render(data)
