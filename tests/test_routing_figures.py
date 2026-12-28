import pytest

from scripts import routing_figures as figures


def test_frontier_retains_only_strict_improvements():
    points = [(3, 2), (1, 1), (2, 2), (2, 3), (4, 3), (5, 4), (5, 4)]
    assert list(figures.frontier(points)) == [(1, 1), (2, 3), (5, 4)]


@pytest.mark.parametrize("study, count", [(False, 110), (True, 130)])
def test_study_rows_require_opt_in(study, count):
    panels = figures.archived_panels(include_study=study)
    e4 = figures.cost.read_json(figures.SUMMARY / "e4-cost.json", figures.cost.E4_PIN)
    assert sum(len(list(figures.costs(ds, p, e4))) for ds, p in panels.items()) == count
    for policies in panels.values():
        for name in ("C_Ridge_EM", "EA_logit_EM"):
            assert (name in policies) == study


def test_rule_and_comparator_prices_in_contrast_order():
    def record(n):
        return {"policy": {"llm": n}}

    cap, pairs = figures.spend_columns(
        {"hippo.llm": 4544.663333333333, "C_Ridge.llm": 2649.28, "A_Ridge.llm": 2500},
        {"C_Ridge_EM": record(2618.24), "EA_logit_EM": record(3375.0633333333335)},
        {"C_Ridge": record(2888.1)},
    )
    assert pairs[0] == (2649.28, 2500)
    assert pairs[1][0] == pairs[1][1] == pairs[2][1]
    assert pairs[2][0] == pairs[3][1]
    assert round(pairs[3][0] - pairs[3][1], 2) == 756.82
    assert round(pairs[3][0] - cap, 2) == 648.27
    assert round(pairs[4][0] - cap, 2) == 161.30
    assert pairs[4][0] == pairs[4][1]


@pytest.mark.parametrize("dataset", figures.DATASETS)
def test_amortization_uses_each_required_index_once(dataset):
    data = figures.cost.read_json(figures.SUMMARY / "routing-cost.json")
    e4 = figures.cost.read_json(figures.SUMMARY / "e4-cost.json", figures.cost.E4_PIN)
    policies = figures.archived_panels()[dataset]
    rows = list(figures.costs(dataset, policies, e4))
    assert len(rows) == 5 * len(policies)
    for item in rows:
        if item["questions"] == "ready":
            assert item["llm_complete"] and item["bge_complete"]
            continue
        policy = policies[item["policy"]]
        inputs = data["datasets"][dataset]["index_build_costs"]
        for channel in ("llm", "bge"):
            costs = [inputs[branch][channel] for branch in policy.methods]
            expected = (
                getattr(policy.query, channel).value
                + sum(c["known"] for c in costs) / item["questions"]
            )
            assert item[channel + "_known"] == pytest.approx(expected)
            assert item[channel + "_complete"] is all(c["complete"] for c in costs)
        assert item["pareto_ready_only"] == ""


def test_case_selection_only_uses_archived_switches():
    from scripts.routing_examples import select

    def pair(f1):
        return {
            "dense": {"f1": 0.5, "recall": 0.1},
            "hippo": {"f1": f1, "recall": 0.25},
        }

    rows = {"a": pair(0), "d": pair(0.9), "c": pair(0.6), "b": pair(0.5)}
    predictions = {q: {"C_Ridge": {"graph": q != "a"}} for q in rows}
    assert select(rows, predictions) == {
        "F1 вырос": "c",
        "Recall вырос без выигрыша F1": "b",
    }
    del predictions["a"]
    with pytest.raises(ValueError, match="unpaired"):
        select(rows, predictions)


def test_example_distinguishes_reader_failure_from_low_quality():
    from scripts.routing_examples import branch_details

    result = branch_details(
        {
            "dense": dict(llm=12345.0, status="completed", f1=0, recall=0),
            "hippo": dict(llm=51009, status="attempted_failed", f1=0, recall=1),
        }
    )
    assert result == [
        "0 / 0",
        "0 / 1",
        "12 345 / 51 009",
        "completed / attempted_failed",
    ]
