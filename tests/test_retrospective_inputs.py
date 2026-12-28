import json

import pytest

from scripts import check_retrospective_inputs as audit


def test_ner_rejects_missing_duplicate_or_rebound_decisions(tmp_path):
    rows = {"a": {"text": "Example"}}
    digest = audit.cascade.digest
    types = ["PERSON", "GPE"]
    config = {"source": "saved", "threshold": 2}
    record = {
        "config": config,
        "question_id": "a",
        "types": types,
        "count": 2,
        "question_sha256": digest("Example"),
        "route": "hipporag2",
    }
    report = {
        "decision_sha256": digest(["a"]),
        "types_by_id_sha256": digest([["a", digest(types)]]),
        "entity_count_distribution": {"2": 1},
    }
    with pytest.raises(ValueError, match="incomplete"):
        audit.verify_ner(tmp_path, rows, report, config)
    path = tmp_path / (digest("a") + ".json")
    path.write_text(json.dumps(record))
    assert audit.verify_ner(tmp_path, rows, report, config) == 1
    with pytest.raises(ValueError, match="configuration"):
        audit.verify_ner(tmp_path, rows, report, {**config, "source": "changed"})
    with pytest.raises(ValueError, match="text"):
        audit.verify_ner(tmp_path, {"a": {"text": "Different"}}, report, config)
    (tmp_path / "z.json").write_text(json.dumps(record))
    with pytest.raises(ValueError, match="duplicate"):
        audit.verify_ner(tmp_path, rows, report, config)


def test_inventory_preserves_failed_answers_and_costs():
    item = dict(
        status="attempted_failed",
        run_id="fake",
        f1=0,
        em=0,
        llm=11,
        bge=5,
        usage={
            "reader": {"llm_input_tokens": 10, "llm_output_tokens": 1},
            "query_embedding": {"embedding_input_tokens": 5},
        },
    )
    rows = {"a": {"dense": item}}
    counts = audit.inventory(rows, "dense")
    assert counts["tokens_by_operation"] == {"reader": 11, "query_embedding": 5}
    assert counts["attempted_failed"] == 1 and counts["missing"] == 0
    item["llm"] = 0
    with pytest.raises(ValueError, match="cost drift"):
        audit.inventory(rows, "dense")
    item["usage"]["reader"] = None
    with pytest.raises(ValueError, match="unknown LLM"):
        audit.inventory(rows, "dense")
    item["f1"] = 1
    with pytest.raises(ValueError, match="failed answer"):
        audit.inventory(rows, "dense")


def test_outer_requires_identical_routes_and_held_sets():
    folds = [[str(60 * i + j) for j in range(60)] for i in range(5)]
    choice = {"score": 0.2, "graph": False}
    predictions = {
        q: {"fold": i, **{key: choice for key in audit.targets.GRID}}
        for i, fold in enumerate(folds)
        for q in fold
    }
    summary = {
        "decision_sha256": audit.targets.sha(predictions),
        "folds": [
            {"choices": {k: {"threshold": 0.2} for k in audit.targets.GRID}}
            for _ in folds
        ],
    }
    blocks = [
        {
            k: {
                "threshold": 0.2,
                "reg": "1",
                "attainable": True,
                "status": "sealed",
                "decisions": {q: choice for q in fold},
            }
            for k in audit.CONTROLS
        }
        for fold in folds
    ]
    audit.verify_outer(folds, predictions, predictions, blocks, summary)
    controls = blocks[0]["C_Ridge"]["decisions"]
    controls["0"] = {"score": 0.3, "graph": False}
    with pytest.raises(ValueError, match="control rule"):
        audit.verify_outer(folds, predictions, predictions, blocks, summary)
    controls["0"] = {"score": 0.3, "graph": True}
    with pytest.raises(ValueError, match="C changed"):
        audit.verify_outer(folds, predictions, predictions, blocks, summary)
    del controls["0"]
    with pytest.raises(ValueError, match="wrong control fold"):
        audit.verify_outer(folds, predictions, predictions, blocks, summary)


def test_cascade_replays_each_threshold_without_tuning():
    folds = [["a"], ["b"]]
    rows = {"a": {"signal": 0.1}, "b": {"signal": 0.1}}
    report = {
        "decision_sha256": audit.cascade.digest(["b"]),
        "folds": [{"threshold": 0.1}, {"threshold": 0.0}],
    }
    audit.verify_cascade(folds, rows, report)
    report["folds"].reverse()
    with pytest.raises(ValueError, match="E6 route"):
        audit.verify_cascade(folds, rows, report)


def test_only_saved_held_predictions_charge_the_selected_branch():
    usage = {"llm_input_tokens": 2, "llm_output_tokens": 1}
    d = dict(
        status="completed",
        f1=0.5,
        em=0,
        recall=0.4,
        bge=1,
        llm=3,
        usage={"reader": usage},
    )
    h = dict(
        status="attempted_failed",
        f1=0,
        em=0,
        recall=0.8,
        bge=1,
        llm=6,
        usage={"reader": usage, "filter": usage},
    )
    rows = {q: dict(dense=d, hippo=h) for q in ["a", "b"]}
    pred = {
        q: dict(fold=i, C_Ridge=dict(graph=i == 1, score=0.2))
        for i, q in enumerate(rows)
    }
    summary, records = audit.frozen_choices(rows, pred, ["b", "a"], [0.2, 0.1])
    assert records[0]["question_id"] == "b" and summary["graph"] == 1
    assert summary["attempted_failed"] == 1 and summary["mean"]["llm"] == 4.5
    assert (
        summary["mean"]["f1"] == 0.25
        and summary["switches"]["higher_recall_without_higher_f1"] == 1
    )
    with pytest.raises(ValueError, match="coverage"):
        audit.frozen_choices(rows, pred, ["b", "b"], [0.2, 0.1])
    with pytest.raises(ValueError, match="drift"):
        audit.frozen_choices(rows, pred, ["a", "b"], [0.2, 0.2])


def test_private_rows_never_overwrite_or_enter_git(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".git").touch()
    with pytest.raises(ValueError, match="outside Git"):
        audit.save_private(root / "out", [{}])
    assert not (root / "out").exists()
    path = tmp_path / "new"
    audit.save_private(path, [{"fold": 1}])
    with pytest.raises(FileExistsError):
        audit.save_private(path, [])
    assert json.loads((path / "pairs.jsonl").read_text()) == {"fold": 1}


def test_approved_plan_is_fixed():
    plan = audit.read_json(audit.SUMMARY / "retrospective-plan.json", audit.PLAN_SHA)
    assert (
        plan["main"] == "C_Ridge"
        and plan["model_calls_allowed"] == 0
        and not plan["fit_allowed"]
    )
    assert set(plan["inputs"]) == {"musique", "hotpotqa"}
    assert all(len(ds["thresholds"]) == 5 for ds in plan["inputs"].values())
