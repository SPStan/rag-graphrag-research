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
from scripts.e2_evaluation import case_key
from scripts.run_dense_target import digest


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
