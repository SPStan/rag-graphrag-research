"""Audit saved cascade inputs and shortlist questions on frozen indexes, offline."""

import argparse
import json
from collections import Counter
from pathlib import Path, PureWindowsPath
import re
import unicodedata

from data.make_subsample import canonical_key, json_bytes, passage_id, supporting_keys
from scripts import dense_error_signal, full_experiment, run_dense as dense
from scripts.download_data import verify
from scripts.e1_indexers import load_ready_e1
from scripts.run_dense_target import digest

ROOT = Path(__file__).resolve().parents[1]
DATASETS = {"musique": "id", "hotpotqa": "_id"}
OPERATIONS = {
    "dense": ("query_embedding", "reader"),
    "hipporag2": ("query_embedding", "filter", "reader"),
}
METRICS = ("em", "f1", "passage_recall_at_5")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def text_key(question):
    return " ".join(unicodedata.normalize("NFKC", question).casefold().split())


def support_ids(dataset, question, corpus_ids):
    supported = set()
    for group in supporting_keys(dataset, question):
        matches = {passage_id(key) for key in group} & corpus_ids
        if len(matches) != 1:
            return None
        supported.update(matches)
    return supported or None


def select_candidates(dataset, questions, s500_ids, corpus, used_ids, used_texts):
    corpus_ids = {row["id"] for row in corpus}
    by_id = {row[DATASETS[dataset]]: row for row in questions}
    require(len(by_id) == len(questions), "Duplicate source question ID")
    require(s500_ids <= by_id.keys(), "S500 question absent from pinned source")
    original_support = set()
    for qid in s500_ids:
        support = support_ids(dataset, by_id[qid], corpus_ids)
        require(support is not None, "S500 support does not match frozen corpus")
        original_support.update(support)
    titles = {row["id"]: row["title"] for row in corpus}
    original_titles = {titles[pid] for pid in original_support}
    used_ids = used_ids | s500_ids
    used_texts = used_texts | {
        text_key(by_id[qid]["question"]) for qid in used_ids & by_id.keys()
    }
    counts = Counter(source=len(questions), outside_s500=len(questions) - len(s500_ids))
    covered = []
    for qid in sorted(by_id.keys() - used_ids):
        counts["after_history"] += 1
        question = by_id[qid]
        key = text_key(question["question"])
        if not key or key in used_texts:
            counts["used_text_or_empty"] += 1
            continue
        try:
            support = support_ids(dataset, question, corpus_ids)
        except ValueError:
            counts["invalid_support_annotation"] += 1
            continue
        if support is None:
            counts["missing_or_ambiguous_support"] += 1
            continue
        covered.append((qid, key, support))
    counts["full_support"] = len(covered)
    selected, new_support, seen = [], set(), set()
    for qid, key, support in covered:
        if key in seen:
            counts["candidate_duplicate"] += 1
            continue
        selected.append(qid)
        seen.add(key)
        new_support.update(support)
        counts["shares_support_id"] += bool(support & original_support)
        counts["shares_support_title"] += any(
            titles[pid] in original_titles for pid in support
        )
    counts["shared_unique_support_ids"] = len(new_support & original_support)
    counts["selected"] = len(selected)
    return selected, dict(counts)


def history(roots, dataset):
    ids, texts, files = set(), set(), {}
    # Legacy result streams and manifests use these dataset-specific filenames.
    # Usage journals and reader payloads are outside this scan.
    pattern = re.compile(rf"^(dense|hipporag2?)-{dataset}-.+(?<!\.tokens)\.jsonl$")
    for number, root in enumerate(roots):
        for path in sorted((root / "results/raw").glob(f"*-{dataset}-*")):
            if path.name.endswith(".manifest.json"):
                obj = dense.read_json(path)
                if obj.get("dataset") != dataset:
                    continue
                ids.update(obj.get("expected_question_ids", []))
            elif pattern.fullmatch(path.name):
                with path.open(encoding="utf-8") as stream:
                    for line in stream:
                        if not line.strip():
                            continue
                        row = json.loads(line)
                        if row.get("dataset") != dataset or "question_id" not in row:
                            continue
                        ids.add(row["question_id"])
                        ids.update(row.get("planned_question_ids", []))
                        if isinstance(row.get("question"), str):
                            texts.add(text_key(row["question"]))
            else:
                continue
            files[f"{number}/{path.name}"] = dense.sha256_file(path)
    return ids, texts, files


def operation_usage(row, operation):
    matches = [op for op in row.get("operations", []) if op["operation"] == operation]
    require(len(matches) <= 1, "Duplicate logical operation")
    if not matches:
        return "missing", {}
    op = matches[0]
    usage = op.get("logical_usage") or {}
    keys = (
        ("embedding_input_tokens",)
        if operation == "query_embedding"
        else ("llm_input_tokens", "llm_output_tokens")
    )
    values = [usage.get(key) for key in keys]
    require(
        all(value is None or type(value) is int and value >= 0 for value in values),
        "Invalid logical usage",
    )
    known = {key: value for key, value in zip(keys, values) if value is not None}
    if any(value is None for value in values):
        return "unknown", known
    return ("known_zero" if sum(values) == 0 else "known_positive"), known


def audit_pairs(dataset, rows, ordered_ids, tuning, indexes):
    by_method = {method: {} for method in OPERATIONS}
    for row in rows:
        method, qid = row["method"], row["question_id"]
        if method not in by_method:
            continue
        require(row["dataset"] == dataset, "Case dataset mismatch")
        require(
            qid in ordered_ids and qid not in by_method[method],
            "Unexpected or duplicate case",
        )
        by_method[method][qid] = row
    for records in by_method.values():
        require(
            list(records) == [qid for qid in ordered_ids if qid in records],
            "Case order mismatch",
        )
    fields = {method: Counter() for method in OPERATIONS}
    usage = {
        method: {op: Counter() for op in ops} for method, ops in OPERATIONS.items()
    }
    target_counts = {
        name: Counter() for name in ("dense_error", "delta_recall", "delta_f1")
    }
    run_ids = set()
    pairs = 0
    for qid in tuning:
        selected = {}
        for method, records in by_method.items():
            row = records.get(qid)
            if row is None:
                fields[method]["missing"] += 1
                continue
            require(
                row["index_manifest_sha256"] == indexes[method], "Case index mismatch"
            )
            fields[method]["present"] += 1
            fields[method][
                "completed" if row["status"] == "completed" else "failed"
            ] += 1
            if row.get("error"):
                fields[method]["with_error_marker"] += 1
            if row.get("run_id"):
                fields[method]["with_run_id"] += 1
                run_ids.add(row["run_id"])
            metrics = row.get("metrics") or {}
            selected[method] = {k: metrics.get(k) for k in METRICS}
            for key in METRICS:
                value = metrics.get(key)
                require(
                    value is None or type(value) in (int, float) and 0 <= value <= 1,
                    "Invalid metric",
                )
                fields[method][key if value is not None else f"missing_{key}"] += 1
            for op in usage[method]:
                state, known = operation_usage(row, op)
                usage[method][op].update(known)
                usage[method][op][state] += 1
            if method == "dense":
                try:
                    dense_error_signal.error_signal(
                        tuple((row.get("retrieval") or {}).get("scores") or ())
                    )
                except ValueError:
                    fields[method]["missing_or_invalid_signal"] += 1
                else:
                    fields[method]["signal"] += 1
        if len(selected) == 2:
            pairs += 1
        a, b = (selected.get(method, {}) for method in OPERATIONS)
        for name, key in (
            ("dense_error", "em"),
            ("delta_recall", "passage_recall_at_5"),
            ("delta_f1", "f1"),
        ):
            x, y = a.get(key), b.get(key)
            value = (
                None
                if x is None
                else 1 - x
                if name == "dense_error"
                else None
                if y is None
                else y - x
            )
            sign = (
                "missing"
                if value is None
                else "positive"
                if value > 0
                else "negative"
                if value < 0
                else "zero"
            )
            target_counts[name][sign] += 1
    return {
        "tuning": len(tuning),
        "pairs": pairs,
        "fields": fields,
        "usage": usage,
        "targets": target_counts,
        "case_run_ids": sorted(run_ids),
    }


def check_pin(path, files):
    expected = [
        sha for name, sha in files.items() if PureWindowsPath(name).name == path.name
    ]
    require(
        expected == [dense.sha256_file(path)], f"E3 input SHA mismatch: {path.name}"
    )


def audit_dataset(dataset, args, locked, e3):
    root = args.data_root
    artifact = args.artifact_root
    ids_path = ROOT / f"data/ids/{dataset}_s500.json"
    split_path = ROOT / f"data/ids/{dataset}_comparison_split.json"
    ids = dense.read_json(ids_path)
    split = dense.read_json(split_path)
    ordered = ids["question_ids"]
    full_experiment.check_split(ordered, split)
    require(
        split["source_sha256"] == dense.sha256_file(ids_path),
        "Split source SHA mismatch",
    )
    require(
        ids["source_revision"] == locked["revision"], "Raw source revision mismatch"
    )
    source_path = root / f"data/raw/{dataset}.json"
    raw_bytes = source_path.read_bytes()
    verify(
        raw_bytes,
        next(entry for entry in locked["files"] if entry["name"] == source_path.name),
    )
    corpus_path = root / f"data/processed/{dataset}/corpus.json"
    corpus = dense.read_json(corpus_path)
    require(
        [row["id"] for row in corpus] == ids["passage_ids"],
        "Corpus passage order mismatch",
    )
    for row in corpus:
        require(
            row["id"] == passage_id(canonical_key(row["title"], row["text"])),
            "Corpus content ID mismatch",
        )

    meta = e3["inputs"][dataset]
    output = artifact / f"results/raw/e2-{dataset}-s500-unattempted-v1"
    plan_path = artifact / f".cache/e2-{dataset}-s500-unattempted-plan.json"
    require(not (output / "running.lock").exists(), "Terminal E2 artifacts required")
    for path in (
        plan_path,
        output / "manifest.json",
        output / "evaluation.json",
        output / "usage.jsonl",
        ids_path,
    ):
        check_pin(path, meta["files"])
    plan, manifest = map(dense.read_json, (plan_path, output / "manifest.json"))
    config = plan["datasets"][dataset]
    require(
        manifest["status"] == "completed" and manifest["run_id"] == meta["run_id"],
        "E2 terminal manifest mismatch",
    )
    require(
        manifest["plan_sha256"] == digest(plan), "E2 execution plan digest mismatch"
    )
    require(
        config["question_ids"] == ordered
        and config["split_sha256"] == dense.sha256_file(split_path),
        "E2 dataset split mismatch",
    )
    require(
        config["corpus_sha256"] == dense.sha256_file(corpus_path),
        "E2 corpus SHA mismatch",
    )
    e1_path = args.index_root / ".cache" / PureWindowsPath(plan["e1_plan"]).name
    require(
        plan["e1_plan_sha256"] == dense.sha256_file(e1_path), "E1 plan SHA mismatch"
    )
    e1_plan = dense.read_json(e1_path)
    indexes = {}
    for index in config["indexes"]:
        method = index["method"]
        if method not in OPERATIONS:
            continue
        row = index["e1_row"]
        path = args.index_root / row["output"] / "manifest.json"
        require(
            index["manifest_sha256"] == dense.sha256_file(path),
            "E1 index manifest SHA mismatch",
        )
        require(
            index["artifacts_sha256"] == digest(dense.read_json(path)["artifacts"]),
            "E1 artifact manifest mismatch",
        )
        load_ready_e1(e1_plan, row, corpus, args.index_root)
        indexes[method] = index["manifest_sha256"]
    require(indexes.keys() == OPERATIONS.keys(), "Both method indexes are required")
    evaluation = dense.read_json(output / "evaluation.json")
    require(
        evaluation["comparison_complete"]
        and evaluation["run_id"] == manifest["run_id"],
        "E2 evaluation mismatch",
    )
    audit = audit_pairs(
        dataset,
        evaluation["question_results"],
        ordered,
        split["signal_tuning_ids"],
        indexes,
    )
    used_ids, used_texts, history_files = history(args.history_root, dataset)
    candidates, counts = select_candidates(
        dataset, json.loads(raw_bytes), set(ordered), corpus, used_ids, used_texts
    )
    audit.update(
        terminal_run_id=manifest["run_id"],
        filtering=counts,
        legacy_files=len(history_files),
        legacy_history_sha256=digest(history_files),
        evaluation_sha256=dense.sha256_file(output / "evaluation.json"),
        split_sha256=dense.sha256_file(split_path),
        corpus_sha256=dense.sha256_file(corpus_path),
        e1_manifests=indexes,
        protocol={
            key: plan[key]
            for key in (
                "reader_model",
                "reader_version",
                "reader_templates",
                "reader_options",
                "embedding_model",
                "embedding_digest",
                "evaluator",
                "hippo_commit",
                "hippo",
                "top_k",
            )
        },
        evaluator_code_sha256=e3["metric_function_sha256"],
    )
    return audit, candidates


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--artifact-root", type=Path, required=True)
    parser.add_argument("--index-root", type=Path, required=True)
    parser.add_argument("--history-root", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.output.resolve()
    require(
        output.is_relative_to((args.data_root / ".cache").resolve()),
        "Output must be under data-root/.cache",
    )
    require(not output.exists(), "Choose a new output directory")
    locked = dense.read_json(ROOT / "data/sources.lock.json")
    e3 = dense.read_json(ROOT / "results/summary/e3.json")
    datasets = {
        dataset: audit_dataset(dataset, args, locked, e3) for dataset in DATASETS
    }
    output.mkdir(parents=True)
    summary = {}
    for dataset, (audit, candidates) in datasets.items():
        path = output / f"{dataset}-candidates.json"
        path.write_bytes(json_bytes(candidates))
        audit["candidates_sha256"] = dense.sha256_file(path)
        summary[dataset] = audit
    payload = json_bytes(summary)
    (output / "summary.json").write_bytes(payload)
    print(payload.decode("utf-8"), end="")


if __name__ == "__main__":
    main()
