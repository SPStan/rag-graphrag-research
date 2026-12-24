import pytest

from scripts.routing_cost import (
    Cost,
    Outcome,
    Pair,
    Tokens,
    amortize,
    best_fixed,
    budget_status,
    evaluate,
    join_pairs,
    outcome,
    pin_by_name,
    random_at_cost,
    random_mixture,
)


def cost(llm, bge=0):
    return Cost(Tokens(llm), Tokens(bge))


def examples():
    return {
        "a": Pair(Outcome(0, 0.2, cost(2, 1)), Outcome(1, 1, cost(10, 3))),
        "b": Pair(Outcome(1, 1, cost(6, 2)), Outcome(0, 0.4, cost(14, 4))),
    }


def test_constant_policies_and_hand_calculated_random_mixtures():
    pairs = examples()
    dense, hippo = evaluate(pairs, set()), evaluate(pairs, set(pairs))
    assert dense.query == cost(4, 1.5)
    assert hippo.query == cost(12, 3.5)
    assert (dense.em, dense.f1, hippo.em, hippo.f1) == (0.5, 0.6, 0.5, 0.7)
    target = evaluate(pairs, {"a"})
    assert target.query == cost(8, 2.5)
    assert target.f1 == 1
    same_share = random_mixture(dense, hippo, target.graph_share)
    assert same_share.query == cost(8, 2.5)
    assert same_share.f1 == pytest.approx(0.65)

    target = evaluate(pairs, {"a"}, decision={"a": cost(2), "b": cost(2)})
    status, same_cost = random_at_cost(dense, hippo, target.query.llm)
    assert status == "matched"
    assert same_cost.graph_share == 0.75
    assert same_cost.query == cost(10, 3)
    assert same_cost.f1 == pytest.approx(0.675)
    assert random_mixture(dense, hippo, 0) is dense
    assert random_mixture(dense, hippo, 1) is hippo


def test_cascade_and_decision_are_charged_once_per_question():
    pairs = examples()
    decision = {"a": cost(2, 4), "b": cost(4, 6)}
    cascade = evaluate(pairs, {"a"}, mode="cascade", decision=decision)
    assert cascade.query == cost(12, 8)
    assert cascade.f1 == 1
    assert evaluate(pairs, set(), mode="cascade") == evaluate(pairs, set())
    full = evaluate(pairs, set(pairs), mode="cascade")
    assert full.query == cost(16, 5)
    assert full.f1 == evaluate(pairs, set(pairs)).f1
    with pytest.raises(ValueError, match="decision ledger"):
        evaluate(pairs, {"a"}, decision={"a": cost(0)})


def test_index_amortization_uses_union_including_shared_producer_only_once():
    pairs = examples()
    cascade = evaluate(pairs, {"a"}, mode="cascade")
    ids = {"dense": ("shared",), "hipporag2": ("shared", "hippo")}
    index = {"shared": cost(100, 200), "hippo": cost(300, 400)}
    assert amortize(cascade, ids, index, 100) == cost(13, 9)
    assert amortize(evaluate(pairs, set()), ids, index, 100) == cost(5, 3.5)
    index["hippo"] = Cost(Tokens(300, False), Tokens(400))
    long_run = amortize(cascade, ids, index, 100)
    assert long_run.llm.known == 13
    assert long_run.llm.value is None
    assert long_run.bge.value == 9


def test_unknown_usage_and_duplicate_operations():
    row = {
        "method": "hipporag2",
        "metrics": {"em": 0, "f1": 0},
        "operations": [
            {"operation": "filter", "logical_usage": {"llm_input_tokens": 7}},
            {
                "operation": "reader",
                "logical_usage": {"llm_input_tokens": 4, "llm_output_tokens": 2},
            },
        ],
    }
    missing = outcome(row)
    assert missing.cost.llm.as_dict() == {"known": 13, "complete": False, "value": None}
    assert missing.cost.bge.as_dict() == {"known": 0, "complete": False, "value": None}
    assert budget_status(missing.cost.llm, 15) == "unknown"
    assert budget_status(missing.cost.llm, 12) == "over"
    pairs = {"a": Pair(examples()["a"].dense, missing)}
    dense = evaluate(pairs, set())
    hippo = evaluate(pairs, {"a"})
    assert random_at_cost(dense, hippo, dense.query.llm) == ("unknown_usage", None)
    assert random_mixture(dense, hippo, 0).query.llm.complete
    assert random_mixture(dense, hippo, 0.5).query.llm.value is None
    row["operations"].append(row["operations"][0])
    with pytest.raises(ValueError, match="duplicate logical operation"):
        outcome(row)


def test_budget_infeasible_equal_and_reversed_prices():
    pairs = examples()
    dense, hippo = evaluate(pairs, set()), evaluate(pairs, set(pairs))
    assert best_fixed(dense, hippo, 3) is None
    assert best_fixed(dense, hippo, 7.2) == ("always_dense", dense)
    assert random_at_cost(dense, hippo, Tokens(2)) == ("unreachable", None)
    assert random_at_cost(dense, hippo, Tokens(18)) == ("unreachable", None)
    assert random_at_cost(dense, hippo, Tokens(4)) == ("matched", dense)
    assert random_at_cost(dense, hippo, Tokens(12)) == ("matched", hippo)
    assert random_at_cost(dense, dense, Tokens(4))[1].graph_share == 0.5
    assert random_at_cost(hippo, dense, Tokens(6))[1].graph_share == 0.75


def test_join_uses_only_tuning_ids_and_rejects_mismatch():
    rows = [
        {
            "dataset": "hotpotqa",
            "question_id": "a",
            "method": method,
            "status": "attempted_failed",
            "metrics": {"em": 0, "f1": 0},
            "operations": [],
        }
        for method in ("dense", "hipporag2")
    ]
    unrelated = {"dataset": "hotpotqa", "question_id": "reserved", "method": "dense"}
    result = join_pairs("hotpotqa", ["a"], [unrelated, *rows], rows)
    assert result["a"].hippo.f1 == 0 and result["a"].hippo.cost.llm.value is None
    with pytest.raises(ValueError, match="missing paired outcome"):
        join_pairs("hotpotqa", ["a"], rows[:1], rows)
    with pytest.raises(ValueError, match="duplicate paired outcome"):
        join_pairs("hotpotqa", ["a"], [rows[0], *rows], rows)
    with pytest.raises(ValueError, match="differs from E3"):
        join_pairs(
            "hotpotqa", ["a"], [{**rows[0], "metrics": {"em": 1}}, rows[1]], rows
        )


def test_input_pin_names_match_across_platforms():
    assert pin_by_name({r"C:\store\foo.json": "x"}, "foo.json") == "x"
    assert pin_by_name({"/srv/store/foo.json": "y"}, "foo.json") == "y"
    with pytest.raises(ValueError, match="ambiguous"):
        pin_by_name({"a/foo.json": "x", "b/foo.json": "y"}, "foo.json")


def test_budget_equality_and_rounding_at_both_mixture_endpoints():
    limit = 0.60 * (1350030 / 300)
    cost_at_cap = 810018 * (1 / 300)
    assert cost_at_cap > limit
    assert budget_status(Tokens(cost_at_cap), limit) == "within"
    assert budget_status(Tokens(cost_at_cap, False), limit) == "unknown"
    assert budget_status(Tokens(limit + 1 / 300), limit) == "over"

    pairs = examples()
    dense, hippo = evaluate(pairs, set()), evaluate(pairs, set(pairs))
    assert random_at_cost(dense, hippo, Tokens(3.9999999999999996)) == (
        "matched",
        dense,
    )
    assert random_at_cost(dense, hippo, Tokens(12.000000000000002)) == (
        "matched",
        hippo,
    )
    assert random_at_cost(dense, hippo, Tokens(12 + 1 / 300)) == ("unreachable", None)
