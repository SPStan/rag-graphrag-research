from fractions import Fraction as F
from itertools import product
import random

from scripts.e6_oracle import Choice, choices_for, solve, summarize_mode
from scripts.routing_cost import Cost, Outcome, Pair, Tokens


def brute(items, cap, fixed):
    results = []
    for bits in product((False, True), repeat=len(items)):
        price = fixed + sum(
            item.hippo_cost if use_hippo else item.dense_cost
            for use_hippo, item in zip(bits, items.values(), strict=True)
        )
        if price <= cap:
            results.append(
                sum(
                    item.hippo_f1 if use_hippo else item.dense_f1
                    for use_hippo, item in zip(bits, items.values(), strict=True)
                )
            )
    return max(results, default=None)


def test_exact_small_case_with_negative_and_zero_deltas_and_fixed_overhead():
    items = {
        "cheap_hippo": Choice(10, 1, F(1), F(0)),
        "free_upgrade": Choice(3, 3, F(0), F(1)),
        "expensive": Choice(1, 4, F(0), F(1, 2)),
    }
    cap, fixed = 11, 3
    result = solve(items, cap, fixed)
    assert result.graph == {"cheap_hippo", "free_upgrade", "expensive"}
    assert result.cost == cap
    assert result.feasible_f1_sum == result.upper_f1_sum == brute(items, cap, fixed)
    assert solve(items, 7, fixed) is None


def test_fractional_upper_is_not_labeled_exact():
    items = {
        "a": Choice(0, 6, F(0), F(4, 5)),
        "b": Choice(0, 5, F(0), F(3, 5)),
        "c": Choice(0, 5, F(0), F(3, 5)),
    }
    result = solve(items, 10)
    assert result.feasible_f1_sum < brute(items, 10, 0) < result.upper_f1_sum
    assert result.upper_f1_sum == F(32, 25)


def test_certified_interval_contains_exhaustive_optimum():
    rng = random.Random(42)
    for _ in range(25):
        items = {
            str(i): Choice(
                rng.randrange(4),
                rng.randrange(9),
                F(rng.randrange(6), 5),
                F(rng.randrange(6), 5),
            )
            for i in range(7)
        }
        fixed, cap = 2, rng.randrange(5, 30)
        truth = brute(items, cap, fixed)
        bound = solve(items, cap, fixed)
        if truth is None:
            assert bound is None
        else:
            assert bound.feasible_f1_sum <= truth <= bound.upper_f1_sum
            assert bound.cost <= cap
            assert (
                sum(
                    item.hippo_f1 if q in bound.graph else item.dense_f1
                    for q, item in items.items()
                )
                == bound.feasible_f1_sum
            )


def test_cascade_reserves_dense_and_unknown_usage_preserves_status():
    d = Outcome(0, 0, Cost(Tokens(3)))
    h = Outcome(1, 1, Cost(Tokens(4)))
    pairs = {"a": Pair(d, h)}
    assert choices_for(pairs, "direct")["a"].hippo_cost == 4
    assert choices_for(pairs, "cascade")["a"].hippo_cost == 7
    feasible = summarize_mode(pairs, "cascade", 3, 0)
    assert feasible["feasible"]["graph_share"] == 0
    assert feasible["exact"]
    assert summarize_mode(pairs, "cascade", 2, 0)["status"] == "infeasible"
    unknown = {"a": Pair(d, Outcome(1, 1, Cost(Tokens(3, False))))}
    assert summarize_mode(unknown, "direct", 5, 0)["status"] == "unknown_usage"


def test_oracle_chart_combines_coincident_optima():
    from scripts.e6_oracle import oracle_points

    row = {"query_tokens_per_question": {"llm": {"value": 2}}, "f1": 0.5}
    model = {"status": "bounded", "exact": True, "unconstrained": row, "feasible": row}
    assert oracle_points(model) == [((2, 50), "capped = uncapped", True)]
    lower = {**row, "f1": 0.25}
    assert oracle_points({**model, "exact": False, "feasible": lower}) == [
        ((2, 25), "feasible", True),
        ((2, 50), "uncapped", False),
    ]


def test_oracle_cli_refuses_figure_overwrite_and_collision(tmp_path, monkeypatch):
    import pytest
    from scripts import e6_oracle

    output = tmp_path / "report.json"
    existing = tmp_path / "existing.png"
    existing.write_bytes(b"keep")
    monkeypatch.setattr(e6_oracle, "build", lambda *_: pytest.fail("build executed"))
    args = ["--artifact-root", str(tmp_path), "--output", str(output)]
    with pytest.raises(ValueError, match="distinct"):
        e6_oracle.main([*args, "--figure", str(output)])
    with pytest.raises(FileExistsError):
        e6_oracle.main([*args, "--figure", str(existing)])
    assert not output.exists() and existing.read_bytes() == b"keep"
