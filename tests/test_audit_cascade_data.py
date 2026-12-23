import json
from pathlib import PureWindowsPath

import pytest

from data.make_subsample import normalize_corpus
from scripts.audit_cascade_data import (
    audit_pairs,
    check_pin,
    history,
    operation_usage,
    select_candidates,
)
from scripts.run_dense import sha256_file
from scripts.e2_evaluation import Calls, case_key
from scripts.run_dense_target import digest
from scripts.token_accounting import Journal


def test_candidates_deduplicate_and_require_full_passage_identity():
    corpus = list(
        normalize_corpus(
            [
                {"title": "Shared", "text": "indexed text"},
                {"title": "Other", "text": "elsewhere"},
            ]
        ).values()
    )

    def question(qid, text, support="indexed text"):
        return {
            "id": qid,
            "question": text,
            "paragraphs": [
                {"title": "Shared", "paragraph_text": support, "is_supporting": True}
            ],
        }

    rows = [
        question("s500", "old text"),
        question("used", "used by a legacy run"),
        question("clone", " OLD   TEXT "),
        question("new-a", "Ａ new Text"),
        question("new-b", "a new text"),
        question("wrong", "same title, different passage", "missing text"),
    ]
    selected, counts = select_candidates(
        "musique", rows, {"s500"}, corpus, {"used"}, set()
    )
    assert selected == ["new-a"]
    assert (
        select_candidates("musique", rows[::-1], {"s500"}, corpus, {"used"}, set())[0]
        == selected
    )
    assert counts["after_history"] == 4
    assert counts["used_text_or_empty"] == counts["candidate_duplicate"] == 1
    assert counts["missing_or_ambiguous_support"] == counts["shares_support_id"] == 1


def test_pairs_use_tuning_only_and_retain_signed_delta_and_failure():
    def row(method, qid, f1, status="completed"):
        return {
            "method": method,
            "dataset": "musique",
            "question_id": qid,
            "index_manifest_sha256": method,
            "status": status,
            "metrics": {"em": int(f1 == 1), "f1": f1, "passage_recall_at_5": 1},
        }

    rows = [
        row("dense", "a", 1),
        row("dense", "b", 0),
        {**row("dense", "protected", 0), "metrics": object()},
        row("hipporag2", "a", 0, "failed"),
        row("hipporag2", "b", 1),
    ]
    order = ["a", "b", "protected"]
    pins = {"dense": "dense", "hipporag2": "hipporag2"}
    report = audit_pairs("musique", rows, order, order[:2], pins)
    assert report["targets"]["delta_f1"] == {"negative": 1, "positive": 1}
    assert report["targets"]["delta_recall"] == {"zero": 2}
    assert report["fields"]["hipporag2"]["failed"] == 1
    assert report["pairs"] == 2
    with pytest.raises(ValueError, match="duplicate case"):
        audit_pairs("musique", rows + [rows[0]], order, order[:2], pins)
    with pytest.raises(ValueError, match="order mismatch"):
        audit_pairs("musique", rows[::-1], order, order[:2], pins)


def test_usage_distinguishes_absent_partial_and_zero():
    def row(usage):
        return {"operations": [{"operation": "reader", "logical_usage": usage}]}

    assert operation_usage({}, "reader") == ("missing", {})
    assert operation_usage(row(None), "reader") == ("unknown", {})
    assert operation_usage(row({"llm_input_tokens": 7}), "reader") == (
        "unknown",
        {"llm_input_tokens": 7},
    )
    assert (
        operation_usage(row({"llm_input_tokens": 0, "llm_output_tokens": 0}), "reader")[
            0
        ]
        == "known_zero"
    )


def test_e3_pin_rejects_changed_bytes(tmp_path):
    file = tmp_path / "evaluation.json"
    file.write_text("first", encoding="utf-8")
    pins = {str(PureWindowsPath("C:/old/run/evaluation.json")): sha256_file(file)}
    check_pin(file, pins)
    file.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA mismatch"):
        check_pin(file, pins)


@pytest.mark.parametrize(
    "make_root,error", [(False, "history root"), (True, "history results/raw")]
)
def test_missing_history_directories_fail(tmp_path, make_root, error):
    root = tmp_path / "history"
    if make_root:
        root.mkdir()
    with pytest.raises(ValueError, match=error):
        history([root], "musique")


def test_accessible_empty_history(tmp_path):
    (tmp_path / "results/raw").mkdir(parents=True)
    result = history([tmp_path], "musique")
    assert result.planned == result.executed == result.diagnostic == set()
    assert result.gaps == {}


def test_nested_e2_distinguishes_plan_results_and_non_attempted(tmp_path):
    run = tmp_path / "results/raw/e2-test"
    run.mkdir(parents=True)
    plans = tmp_path / ".cache"
    plans.mkdir()
    plan = {"datasets": {"musique": {"question_ids": ["used", "planned"]}}}

    def write(path, obj):
        path.write_text(json.dumps(obj), encoding="utf-8")

    write(plans / "e2-test-plan.json", plan)
    row = {
        "dataset": "musique",
        "method": "dense",
        "question_id": "used",
        "status": "completed",
        "run_id": "run",
    }
    key = case_key("musique", "dense", "used")
    result_path = run / f"question-{key}.json"
    write(result_path, row)
    write(
        run / "manifest.json",
        {
            "run_id": "run",
            "plan_sha256": digest(plan),
            "status": "failed",
            "results": {key: sha256_file(result_path)},
        },
    )
    write(
        run / "evaluation.json",
        {
            "run_id": "run",
            "question_results": [
                row,
                {**row, "question_id": "planned", "status": "not_attempted"},
            ],
        },
    )
    result = history([tmp_path], "musique")
    assert result.executed == result.e2_executed == {"used"}
    assert result.planned - result.executed == {"planned"}
    assert result.gaps == {"missing_e2_journal": 1}
    result_path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="checkpoint SHA mismatch"):
        history([tmp_path], "musique")


def test_support_overlap_categories_and_order():
    corpus = list(
        normalize_corpus([{"title": title, "text": title} for title in "abc"]).values()
    )

    def row(qid, support):
        return {
            "id": qid,
            "question": qid,
            "paragraphs": [
                {"title": title, "paragraph_text": title, "is_supporting": True}
                for title in support
            ],
        }

    rows = [row("s500", "a"), row("full", "a"), row("some", "ab"), row("none", "bc")]
    selection, counts = select_candidates(
        "musique", rows, {"s500"}, corpus, set(), set()
    )
    assert selection == ["full", "none", "some"]
    assert select_candidates("musique", rows[::-1], {"s500"}, corpus, set(), set()) == (
        selection,
        counts,
    )
    assert {
        key: counts[key]
        for key in ("all_support_shared", "some_support_shared", "no_support_shared")
    } == {
        "all_support_shared": 1,
        "some_support_shared": 1,
        "no_support_shared": 1,
    }


def write_json(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")
    return sha256_file(path)


def start_reader(journal, object_id, operation="reader"):
    attempt = journal.start(
        phase="reader" if operation == "reader" else "index",
        operation=operation,
        provider="target_api",
        model="fixture",
        kind="llm" if operation == "reader" else "embedding",
        object_id=object_id,
    )
    journal.finish(attempt, status="success")
    return attempt["attempt_id"]


def test_shared_e2_journal_resolves_both_datasets_and_outcome_status(tmp_path):
    run = tmp_path / "results/raw/e2-test"
    plans = tmp_path / ".cache"
    plans.mkdir()
    plan = {
        "datasets": {
            "musique": {"question_ids": ["failed", "planned", "started"]},
            "hotpotqa": {"question_ids": ["hot"]},
        }
    }
    write_json(plans / "e2-test-plan.json", plan)
    calls = Calls(run, plan, run_id="shared")
    cases = (
        ("musique", "dense", "failed", "attempted_failed", "a"),
        ("musique", "dense", "planned", "not_attempted", None),
        ("musique", "hipporag2", "started", "not_attempted", "b"),
        ("hotpotqa", "raptor", "hot", "completed", "c"),
    )
    results, rows = {}, []
    for dataset, method, qid, status, object_id in cases:
        operations = []
        if object_id is not None:
            start_reader(calls.journal, object_id)
            operations = [{"journal_object_id": object_id, "operation": "reader"}]
        row = {
            "dataset": dataset,
            "method": method,
            "question_id": qid,
            "status": status,
            "operations": operations,
            "run_id": "shared",
        }
        key = case_key(dataset, method, qid)
        results[key] = write_json(run / f"question-{key}.json", row)
        rows.append(row)
    write_json(
        run / "manifest.json",
        {
            "run_id": "shared",
            "status": "failed",
            "results": results,
            "plan_sha256": digest(plan),
            "token_accounting": calls.journal.reference(),
        },
    )
    write_json(run / "evaluation.json", {"run_id": "shared", "question_results": rows})
    mu = history([tmp_path], "musique")
    hot = history([tmp_path], "hotpotqa")
    assert mu.executed == {"failed", "started"}
    assert mu.planned - mu.executed == {"planned"}
    assert hot.executed == {"hot"}
    assert set(mu.attempts.values()) == {"failed", "started"}
    assert set(hot.attempts.values()) == {"hot"}
    assert mu.gaps == hot.gaps == {}


def test_stopped_diagnostic_links_frozen_payload_and_surfaces_unbound_attempt(tmp_path):
    run = tmp_path / "results/raw/e2-diagnostic"
    plans = tmp_path / ".cache"
    plans.mkdir()
    payload = {"model": "fixture"}
    cases = [
        {
            "dataset": "musique",
            "method": "dense",
            "question_id": qid,
            "payload": payload,
            "payload_sha256": digest(payload),
        }
        for qid in ("used", "planned")
    ]
    plan = {"cases": cases}
    write_json(plans / "e2-diagnostic-plan.json", plan)
    calls = Calls(run, plan, run_id="diagnostic")
    object_id = digest(
        {
            "plan": digest(plan),
            "dataset": "musique",
            "method": "dense",
            "qid": "used",
            "operation": "reader",
            "payload": payload,
        }
    )
    start_reader(calls.journal, object_id)
    unbound = start_reader(calls.journal, "unmapped")
    write_json(
        run / "manifest.json",
        {
            "run_id": "diagnostic",
            "status": "failed",
            "results": [],
            "plan_sha256": digest(plan),
            "token_accounting": calls.journal.reference(),
        },
    )
    result = history([tmp_path], "musique")
    assert result.diagnostic == {"used"}
    assert result.planned - result.diagnostic == {"planned"}
    assert set(result.attempts.values()) == {"used", None}
    assert result.gaps == {"unbound_e2_attempts": 1}
    assert result.shared_unbound_attempts == {("diagnostic", unbound)}


def test_legacy_target_failed_reader_is_a_used_question(tmp_path):
    raw = tmp_path / "results/raw"
    raw.mkdir(parents=True)
    journal = Journal(
        raw / "dense-musique-old.tokens.jsonl",
        run_id="old",
        dataset="musique",
        method="dense",
    )
    start_reader(journal, "used")
    start_reader(journal, "service", operation="index_embedding")
    response = raw / "response.json"
    sha = write_json(response, {"choices": [{"finish_reason": "length"}]})
    write_json(
        raw / "dense-musique-old.manifest.json",
        {
            "run_id": "old",
            "dataset": "musique",
            "mode": "target-functionality-smoke",
            "status": "failed",
            "expected_question_ids": ["used", "untouched"],
            "question_outcomes": [
                {"question_id": "used", "status": "failed"},
                {"question_id": "untouched", "status": "not_attempted_after_stop"},
            ],
            "failed_reader_response": {
                "question_id": "used",
                "file": response.name,
                "sha256": sha,
            },
            "token_accounting": journal.reference(),
        },
    )
    result = history([tmp_path], "musique")
    assert result.executed == {"used"}
    assert result.planned - result.executed == {"untouched"}
    assert list(result.attempts.values()) == ["used"]
    assert result.gaps == {}


def test_concrete_e2_journal_rejects_mismatched_method(tmp_path):
    run = tmp_path / "results/raw/e2-test"
    plans = tmp_path / ".cache"
    plans.mkdir()
    plan = {"datasets": {"musique": {"question_ids": ["qid"]}}}
    write_json(plans / "e2-test-plan.json", plan)
    journal = Journal(
        run / "usage.jsonl", run_id="run", method="dense", dataset="musique"
    )
    start_reader(journal, "object")
    key = case_key("musique", "hipporag2", "qid")
    checkpoint_sha = write_json(
        run / f"question-{key}.json",
        {
            "dataset": "musique",
            "method": "hipporag2",
            "question_id": "qid",
            "run_id": "run",
            "status": "attempted_failed",
            "operations": [
                {"journal_object_id": "object", "operation": "reader"},
            ],
        },
    )
    write_json(
        run / "manifest.json",
        {
            "run_id": "run",
            "status": "failed",
            "results": {key: checkpoint_sha},
            "plan_sha256": digest(plan),
            "token_accounting": journal.reference(),
        },
    )
    with pytest.raises(ValueError, match="attempt scope or operation mismatch"):
        history([tmp_path], "musique")


def test_legacy_nonempty_unreferenced_journal_blocks_history_admission(tmp_path):
    raw = tmp_path / "results/raw"
    raw.mkdir(parents=True)
    journal = Journal(
        raw / "dense-musique-active.tokens.jsonl",
        run_id="run",
        dataset="musique",
        method="dense",
    )
    path = raw / "dense-musique-active.manifest.json"
    manifest = {
        "run_id": "run",
        "dataset": "musique",
        "mode": "target-functionality-smoke",
        "status": "starting",
        "expected_question_ids": ["used", "untouched"],
    }
    write_json(path, manifest)
    (raw / "dense-musique-active.jsonl").touch()
    (raw / "dense-musique-empty.tokens.jsonl").touch()
    assert not history([tmp_path], "musique").gaps

    attempt = journal.start(
        phase="retrieval",
        operation="retrieval_embedding",
        provider="local_ollama",
        model="fixture",
        kind="embedding",
        object_id="used",
    )
    journal.finish(attempt, status="success")
    incomplete = history([tmp_path], "musique")
    assert incomplete.gaps == {"unreferenced_legacy_journals": 1}
    assert incomplete.planned == {"used", "untouched"}
    assert not incomplete.executed and not incomplete.attempts

    write_json(
        path, {**manifest, "status": "failed", "token_accounting": journal.reference()}
    )
    verified = history([tmp_path], "musique")
    assert not verified.gaps
    assert verified.executed == {"used"}
    assert verified.planned - verified.executed == {"untouched"}
    assert list(verified.attempts.values()) == ["used"]
