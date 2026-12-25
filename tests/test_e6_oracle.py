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


def test_oracle_uses_strict_baseline_exported_alongside_ner(tmp_path, monkeypatch):
    import hashlib
    import json
    import pytest
    from scripts import e6_cascade as e6, e6_oracle

    questions = {str(i): f"Question_{i} second" for i in range(300)}
    rows = {qid: {"question": question} for qid, question in questions.items()}
    dense = Outcome(0, 0, Cost(Tokens(1)))
    hippo = Outcome(1, 1, Cost(Tokens(4)))
    pairs = {qid: Pair(dense, hippo) for qid in questions}
    monkeypatch.setattr(
        e6, "FOLD_PINS", {"musique": e6.digest(e6.frozen_folds(questions))}
    )
    monkeypatch.setattr(
        e6, "load_pairs", lambda *_: (pairs, rows, {"run_id": "fixture"})
    )
    baseline, ner = e6.build_reports(
        tmp_path, recognize=str.split, ner_metadata={"model_tree_sha256": "fixture"}
    )
    file, sidecar, report = [
        tmp_path / f"{name}.json" for name in ("e6", "ner", "oracle")
    ]
    e6.write_report(baseline, file)
    ner["baseline_sha256"] = hashlib.sha256(file.read_bytes()).hexdigest()
    e6.write_report(ner, sidecar)
    assert ner["datasets"]["musique"]["policy"]["f1"] == 1

    args = ["--artifact-root", str(tmp_path), "--output", str(report)]
    e6_oracle.main([*args, "--e6-report", str(file)])
    result = json.loads(report.read_bytes())
    assert result["e6_sha256"] == ner["baseline_sha256"]
    assert "ner_router" not in result["datasets"]["musique"]["policies"]
    with pytest.raises(ValueError, match="baseline differs"):
        e6_oracle.build(tmp_path, sidecar)

    for i, (section, key, value) in enumerate(
        (
            ("policies", "e6_crossfit", {"f1": 0.99}),
            (None, "decision_sha256", "tampered"),
            ("inputs", "fold_sha256", "tampered"),
        )
    ):
        changed = json.loads(file.read_bytes())
        target = changed["datasets"]["musique"]
        if section:
            target = target[section]
        target[key] = value
        invalid = tmp_path / f"invalid-{i}.json"
        e6.write_report(changed, invalid)
        with pytest.raises(ValueError, match="baseline differs"):
            e6_oracle.build(tmp_path, invalid)


def test_measured_ner_bound_to_baseline(tmp_path):
    import pytest
    from scripts import e6_oracle

    root = e6_oracle.cost.ROOT / "results/summary"
    side = root / "e6-ner.json"
    baseline = (root / "e6-cascade.json").read_bytes().replace(b"\r\n", b"\n")
    pinned = tmp_path / "saved.json"
    pinned.write_bytes(side.read_bytes().replace(b"\r\n", b"\n"))
    assert set(e6_oracle.measured(pinned, baseline)) == set(e6_oracle.e6.FOLD_PINS)
    with pytest.raises(ValueError, match="baseline mismatch"):
        e6_oracle.measured(pinned, baseline + b" ")
    pinned.write_bytes(pinned.read_bytes() + b" ")
    with pytest.raises(ValueError, match="SHA"):
        e6_oracle.measured(pinned, baseline)


def test_exact_certificate_contains_displayed_feasible_mean():
    def pair(x):
        outcome = Outcome(1, x, Cost(Tokens(1)))
        return Pair(outcome, outcome)

    pairs = {str(i): pair(x) for i, x in enumerate([0.1, 0.2, 0.3])}
    value = summarize_mode(pairs, "direct", 3, 0.0)
    assert value["exact"]
    assert value["upper_f1"] >= value["feasible"]["f1"]
    assert value["f1_gap_to_e6"][1] >= value["f1_gap_to_e6"][0]


def test_published_oracle_is_sealed_to_replayed_cascade():
    import hashlib
    from pathlib import Path
    from scripts import e6_oracle as oracle

    def sha(p):
        return hashlib.sha256(p.read_text(encoding="utf8").encode()).hexdigest()

    directory = oracle.cost.ROOT / "results/summary"
    baseline = directory / "e6-cascade.json"
    ner = directory / "e6-ner.json"
    report = oracle.cost.read_json(directory / "e6-oracle.json")
    current = oracle.cost.read_json(baseline)
    assert current["code_sha256_lf"] == sha(Path(oracle.e6.__file__))
    assert report["code_sha256_lf"] == sha(Path(oracle.__file__))
    assert report["ner_sha256"] == oracle.NER_SHA == sha(ner)
    assert report["e6_sha256"] == sha(baseline)
    assert report["offline_run_id"] == oracle.e6.digest(
        [sha(Path(oracle.__file__)), current["offline_run_id"], oracle.NER_SHA]
    )
    signals = oracle.measured(ner, baseline.read_bytes().replace(b"\r\n", b"\n"))
    for ds, side in signals.items():
        policies = report["datasets"][ds]["policies"]
        assert policies["ner_router"] == side["policy"]
        assert policies["ner_random_share"] == side["random_equal_share"]
        assert policies["ner_random_cost"] == side["random_equal_cost"]
