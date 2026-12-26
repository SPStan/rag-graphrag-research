"""Audit saved cascade inputs and shortlist questions on frozen indexes, offline."""

import argparse
import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
import re
import unicodedata

from data.make_subsample import canonical_key, json_bytes, passage_id, supporting_keys
from scripts import dense_error_signal, e2_evaluation, full_experiment, token_accounting
from scripts import run_dense as dense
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
    counts = Counter(
        source=len(questions),
        outside_s500=len(questions) - len(s500_ids),
        all_support_shared=0,
        some_support_shared=0,
        no_support_shared=0,
    )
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
        shared = support & original_support
        counts["shares_support_id"] += bool(shared)
        if shared == support:
            counts["all_support_shared"] += 1
        elif shared:
            counts["some_support_shared"] += 1
        else:
            counts["no_support_shared"] += 1
        counts["shares_support_title"] += any(
            titles[pid] in original_titles for pid in support
        )
    counts["shared_unique_support_ids"] = len(new_support & original_support)
    counts["selected"] = len(selected)
    return selected, dict(counts)


@dataclass
class History:
    planned: set = field(default_factory=set)
    executed: set = field(default_factory=set)
    diagnostic: set = field(default_factory=set)
    texts: set = field(default_factory=set)
    legacy_files: dict = field(default_factory=dict)
    e2_files: dict = field(default_factory=dict)
    e2_executed: set = field(default_factory=set)
    gaps: Counter = field(default_factory=Counter)
    attempts: dict = field(default_factory=dict)
    shared_unbound_attempts: set = field(default_factory=set)

    def observe_attempt(self, row, case, *, diagnostic=False, nested=False):
        key = (row["run_id"], row["attempt_id"])
        qid = case["question_id"] if case is not None else None
        require(
            key not in self.attempts or self.attempts[key] == qid,
            "Conflicting historical attempt binding",
        )
        if key not in self.attempts and qid is None:
            self.gaps[
                "unbound_e2_attempts" if nested else "unbound_legacy_attempts"
            ] += 1
        self.attempts[key] = qid
        if case is not None:
            self.observe(case, diagnostic=diagnostic, nested=nested)

    def observe_outcome(self, row, *, nested=False):
        status = row["status"]
        self.planned.add(row["question_id"])
        if status in {"completed", "attempted_failed", "failed"}:
            self.observe(row, nested=nested)
        else:
            require(
                status.startswith("not_attempted"), "Unknown historical case status"
            )

    def observe(self, row, diagnostic=False, nested=False):
        qid = row["question_id"]
        require(isinstance(qid, str) and bool(qid), "Invalid historical question ID")
        if diagnostic:
            self.diagnostic.add(qid)
        else:
            self.executed.add(qid)
            if nested:
                self.e2_executed.add(qid)
        if isinstance(row.get("question"), str):
            self.texts.add(text_key(row["question"]))


def history_plans(roots):
    plans = {}
    for root in (*roots, ROOT):
        for folder in (root / ".cache", root / "results/summary"):
            for path in sorted(folder.glob("e2-*-plan.json")):
                plan = dense.read_json(path)
                if "datasets" in plan or "cases" in plan:
                    plans[digest(plan)] = plan
    return plans


def add_e2_history(directory, dataset, plan_catalog, record, source):
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        record.gaps["missing_e2_manifest"] += 1
        return
    manifest = dense.read_json(manifest_path)
    require(
        manifest["status"] != "running" and not (directory / "running.lock").exists(),
        "History requires a stopped E2 run",
    )
    plan_sha = manifest["plan_sha256"]
    plan = plan_catalog.get(plan_sha)
    results = manifest["results"]
    diagnostic = isinstance(results, list)
    if plan:
        if diagnostic or "remaining_cases" in plan:
            cases = plan["cases"] if diagnostic else plan["remaining_cases"]
            record.planned.update(
                c["question_id"] for c in cases if c["dataset"] == dataset
            )
        else:
            record.planned.update(
                plan["datasets"].get(dataset, {}).get("question_ids", [])
            )
    else:
        record.gaps["missing_e2_plan"] += 1
    record.e2_files[f"{source}/manifest.json"] = dense.sha256_file(manifest_path)
    operation_ids = {}
    if diagnostic:
        for case in (plan or {}).get("cases", []):
            require(
                digest(case["payload"]) == case["payload_sha256"],
                "Diagnostic payload SHA mismatch",
            )
            key = digest(
                {
                    "plan": plan_sha,
                    "method": case["method"],
                    "dataset": case["dataset"],
                    "qid": case["question_id"],
                    "operation": "reader",
                    "payload": case["payload"],
                }
            )
            operation_ids[key] = (case, "reader")
        planned_diagnostics = {
            (c["method"], c["question_id"], c["payload_sha256"])
            for c in (plan or {}).get("cases", [])
            if c["dataset"] == dataset
        }
        for row in results:
            if row["dataset"] == dataset:
                require(
                    plan is None
                    or (row["method"], row["question_id"], row["payload_sha256"])
                    in planned_diagnostics,
                    "Diagnostic result differs from pinned plan",
                )
                record.observe(row, diagnostic=True)
    else:
        for key, sha in results.items():
            require(re.fullmatch(r"[0-9a-f]{64}", key), "Invalid E2 checkpoint key")
            path = directory / f"question-{key}.json"
            if not path.is_file():
                record.gaps["missing_e2_checkpoint"] += 1
                continue
            data = path.read_bytes()
            require(
                hashlib.sha256(data).hexdigest() == sha,
                "Historical E2 checkpoint SHA mismatch",
            )
            row = json.loads(data)
            require(
                e2_evaluation.case_key(
                    row["dataset"], row["method"], row["question_id"]
                )
                == key
                and row.get("run_id") == manifest["run_id"],
                "Historical E2 checkpoint identity mismatch",
            )
            if row["dataset"] == dataset:
                record.observe_outcome(row, nested=True)
            for op in row.get("operations", []):
                if not op.get("reused") and op.get("journal_object_id"):
                    binding = (row, op["operation"])
                    object_id = op["journal_object_id"]
                    require(
                        operation_ids.get(object_id, binding) == binding,
                        "Conflicting E2 operation binding",
                    )
                    operation_ids[object_id] = binding

    evaluation_path = directory / "evaluation.json"
    if evaluation_path.is_file():
        evaluation = dense.read_json(evaluation_path)
        require(
            evaluation["run_id"] == manifest["run_id"],
            "Historical E2 evaluation run mismatch",
        )
        for row in evaluation["question_results"]:
            if row["dataset"] == dataset:
                record.observe_outcome(row, nested=True)
        record.e2_files[f"{source}/evaluation.json"] = dense.sha256_file(
            evaluation_path
        )

    reference = manifest.get("token_accounting")
    if reference is None or not (directory / reference["journal_file"]).is_file():
        record.gaps["missing_e2_journal"] += 1
        return
    verified = token_accounting.verified_reference(manifest, manifest_path)
    journal = verified["path"]
    if verified["status"] != "verified":
        record.gaps["torn_e2_journal"] += 1
    record.e2_files[f"{source}/{journal.name}"] = reference["journal_sha256"]
    for row in token_accounting.read_records(journal):
        if row["event"] != "started":
            continue
        scope = (row["dataset"], row["method"])
        shared = scope == ("both", "shared_e2")
        binding = operation_ids.get(row.get("object_id"))
        case = None
        if binding is not None:
            case, operation = binding
            require(
                (shared or scope == (case["dataset"], case["method"]))
                and row["operation"] == operation,
                "Historical E2 attempt scope or operation mismatch",
            )
        if case is not None and case["dataset"] != dataset:
            continue
        if case is None and not shared and row["dataset"] != dataset:
            continue
        record.observe_attempt(row, case, diagnostic=diagnostic, nested=True)
        if shared and case is None:
            record.shared_unbound_attempts.add((row["run_id"], row["attempt_id"]))


def add_legacy_manifest(path, obj, dataset, record, source):
    planned = set(obj.get("expected_question_ids", []))
    record.planned.update(planned)
    if obj.get("mode") == "target-functionality-smoke":
        for row in obj.get("question_outcomes", []):
            require(row["question_id"] in planned, "Legacy outcome outside frozen plan")
            if row["status"] == "completed":
                record.observe(row)
            else:
                require(
                    row["status"] == "failed"
                    or row["status"].startswith("not_attempted"),
                    "Unknown legacy outcome status",
                )
        failure = obj.get("failed_reader_response")
        if failure is not None:
            require(
                failure["question_id"] in planned, "Legacy failure outside frozen plan"
            )
            name = failure["file"]
            require(Path(name).name == name, "Invalid legacy response name")
            response = path.parent / name
            if response.is_file():
                require(
                    dense.sha256_file(response) == failure["sha256"],
                    "Legacy failed response SHA mismatch",
                )
                record.observe(failure)
            else:
                record.gaps["missing_legacy_failed_response"] += 1
    reference = obj.get("token_accounting")
    if reference is None:
        return
    name = reference["journal_file"]
    require(Path(name).name == name, "Invalid legacy journal name")
    if not (path.parent / name).is_file():
        record.gaps["missing_legacy_journal"] += 1
        return
    verified = token_accounting.verified_reference(obj, path)
    if verified["status"] != "verified":
        record.gaps["torn_legacy_journal"] += 1
    record.legacy_files[f"{source}/{name}"] = reference["journal_sha256"]
    method = path.name.split("-", 1)[0]
    for row in token_accounting.read_records(verified["path"]):
        if row["event"] != "started" or row["phase"] not in {"reader", "retrieval"}:
            continue
        require(
            row["dataset"] == dataset and row["method"] == method,
            "Legacy journal scope mismatch",
        )
        qid = row.get("object_id")
        case = {"question_id": qid} if qid in planned else None
        record.observe_attempt(row, case)


def history(roots, dataset):
    history_root_entries = []
    for root in roots:
        require(root.is_dir(), f"Missing or inaccessible history root: {root}")
        raw = root / "results/raw"
        require(raw.is_dir(), f"Missing or inaccessible history results/raw: {raw}")
        # iterdir raises on access denial. An accessible empty directory is valid.
        history_root_entries.append(sorted(raw.iterdir()))
    plans = history_plans(roots)
    record = History()
    pattern = re.compile(rf"^(dense|hipporag2?)-{dataset}-.+(?<!\.tokens)\.jsonl$")
    journals = re.compile(rf"^(dense|hipporag2?)-{dataset}-.+\.tokens\.jsonl$")
    for number, paths in enumerate(history_root_entries):
        for path in paths:
            if path.is_dir() and path.name.startswith("e2-"):
                add_e2_history(path, dataset, plans, record, f"{number}/{path.name}")
                continue
            if f"-{dataset}-" not in path.name or not path.is_file():
                continue
            if path.name.endswith(".manifest.json"):
                obj = dense.read_json(path)
                if obj.get("dataset") != dataset:
                    continue
                add_legacy_manifest(path, obj, dataset, record, str(number))
            elif pattern.fullmatch(path.name):
                with path.open(encoding="utf-8") as stream:
                    for line in stream:
                        if not line.strip():
                            continue
                        row = json.loads(line)
                        if row.get("dataset") == dataset and "question_id" in row:
                            record.observe(row)
                            record.planned.update(row.get("planned_question_ids", []))
            else:
                continue
            record.legacy_files[f"{number}/{path.name}"] = dense.sha256_file(path)
        # A crash can leave a journal before the manifest records its hash.
        # Detect it without reading or trusting potentially live journal rows.
        for path in paths:
            if (
                journals.fullmatch(path.name)
                and f"{number}/{path.name}" not in record.legacy_files
                and path.is_file()
                and path.stat().st_size
            ):
                record.gaps["unreferenced_legacy_journals"] += 1
    return record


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
    saved_history = history(args.history_root, dataset)
    candidates, counts = select_candidates(
        dataset,
        json.loads(raw_bytes),
        set(ordered),
        corpus,
        saved_history.executed | saved_history.diagnostic,
        saved_history.texts,
    )
    bound_ids = {qid for qid in saved_history.attempts.values() if qid is not None}
    unresolved = sum(qid is None for qid in saved_history.attempts.values())
    overlap = set(candidates) & (saved_history.executed | saved_history.diagnostic)
    require(not overlap, "Candidate overlaps verified history")
    audit.update(
        terminal_run_id=manifest["run_id"],
        filtering=counts,
        legacy_files=len(saved_history.legacy_files),
        legacy_history_sha256=digest(saved_history.legacy_files),
        history={
            "planned": len(saved_history.planned),
            "executed": len(saved_history.executed),
            "planned_only": len(
                saved_history.planned
                - saved_history.executed
                - saved_history.diagnostic
            ),
            "e2_executed": len(saved_history.e2_executed),
            "diagnostic": len(saved_history.diagnostic),
            "e2_files": len(saved_history.e2_files),
            "e2_history_sha256": digest(saved_history.e2_files),
            "gaps": dict(saved_history.gaps),
            "attempts": {
                "started": len(saved_history.attempts),
                "bound": len(saved_history.attempts) - unresolved,
                "unresolved": unresolved,
                "unresolved_shared_scope": len(saved_history.shared_unbound_attempts),
                "bound_question_ids": len(bound_ids),
                "bound_candidate_overlap": len(set(candidates) & bound_ids),
                "verified_history_candidate_overlap": len(overlap),
            },
            "history_admission_complete": not saved_history.gaps,
        },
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
