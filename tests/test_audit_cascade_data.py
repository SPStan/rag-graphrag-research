from pathlib import PureWindowsPath

import pytest

from data.make_subsample import normalize_corpus
from scripts.audit_cascade_data import (
    audit_pairs,
    check_pin,
    operation_usage,
    select_candidates,
)
from scripts.run_dense import sha256_file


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
