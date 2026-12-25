"""Offline E6 cross-fitted cascade on the frozen tuning folds."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import tracemalloc
import unicodedata

from scripts import dense_error_signal as e5
from scripts import routing_cost as cost

FOLD_PINS = {
    "musique": "bc54498018e4c04ba2549fe9b761e6d56270301958f50a4ae790f86654d059c3",
    "hotpotqa": "60befe6e913b3c6f60a2e0efed851db04fd1ed9465788b672cc4d56ce937ce9e",
}
GRID = ("none", *range(0, 101, 5), "all")
NER_MIN_ENTITIES = 2


def digest(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def load_pairs(artifact_root, dataset):
    public = cost.ROOT / "results/summary"
    e4 = cost.read_json(public / "e4-cost.json", cost.E4_PIN)
    e3 = cost.read_json(
        public / "e3.json", cost.pin_by_name(e4["inputs"]["files"], "e3.json")
    )
    split = cost.read_json(
        cost.ROOT / f"data/ids/{dataset}_comparison_split.json",
        cost.SPLIT_PINS[dataset],
    )
    ids = split["signal_tuning_ids"]
    meta = e3["inputs"][dataset]
    sha = cost.pin_by_name(meta["files"], "evaluation.json")
    result = cost.read_json(
        artifact_root / f"results/raw/e2-{dataset}-s500-unattempted-v1/evaluation.json",
        sha,
    )
    if (
        len(ids) != 300
        or not result["comparison_complete"]
        or result["run_id"] != meta["run_id"]
    ):
        raise ValueError("invalid saved tuning run")
    pairs = cost.join_pairs(
        dataset, ids, result["question_results"], e3["question_scores"]
    )
    dense_rows = {
        row["question_id"]: row
        for row in result["question_results"]
        if row["dataset"] == dataset
        and row["method"] == "dense"
        and row["question_id"] in pairs
    }
    return pairs, dense_rows, {"run_id": result["run_id"], "evaluation_sha256": sha}


def frozen_folds(questions):
    groups = {}
    for qid, question in questions.items():
        key = " ".join(unicodedata.normalize("NFKC", question).casefold().split())
        groups.setdefault(key, []).append(qid)
    ordered = sorted(
        groups.values(),
        key=lambda group: (
            hashlib.sha256(f"42\n{min(group)}".encode()).digest(),
            min(group),
        ),
    )
    folds = [[] for _ in range(5)]
    for group in ordered:
        min(folds, key=len).extend(group)
    return [sorted(fold) for fold in folds]


def saved_signal(row):
    scores = (row.get("retrieval") or {}).get("scores")
    return None if not scores else e5.error_signal(tuple(scores))


def ner_choices(questions, recognize):
    """Use only question text. Inject the approved recognizer or a test fixture."""
    return {
        qid
        for qid, text in questions.items()
        if len(recognize(text)) >= NER_MIN_ENTITIES
    }


def check_ner_meta(meta):
    if (meta.get("lang"), meta.get("name"), meta.get("version")) != (
        "en",
        "core_web_sm",
        "3.8.0",
    ):
        raise ValueError("require en_core_web_sm 3.8.0")


def spacy_entities(model):
    """Adapt an already loaded local pipeline."""
    check_ner_meta(model.meta)
    if "ner" not in model.pipe_names:
        raise ValueError("local pipeline has no NER component")
    return lambda text: model(text).ents


def ner_tree_sha256(directory):
    """Hash a sorted manifest of path and file SHA pairs for an unpacked model."""
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError("require a local model directory without symlinks")
    entries = []
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise ValueError("NER model directory contains a symlink")
        if path.is_file():
            entries.append(
                [
                    path.relative_to(directory).as_posix(),
                    hashlib.sha256(path.read_bytes()).hexdigest(),
                ]
            )
    return digest(sorted(entries))


def load_ner(directory, expected_sha256, expected_spacy):
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ValueError("invalid NER SHA-256")
    if ner_tree_sha256(directory) != expected_sha256:
        raise ValueError("NER directory SHA-256 mismatch")
    check_ner_meta(cost.read_json(directory / "meta.json"))
    import spacy

    if spacy.__version__ != expected_spacy:
        raise ValueError("spaCy version pin mismatch")
    return spacy_entities(spacy.load(directory))


def process_peak_rss_bytes():
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("size", wintypes.DWORD),
                ("faults", wintypes.DWORD),
                ("working_set_peak", ctypes.c_size_t),
                ("other", ctypes.c_size_t * 7),
            ]

        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        query = ctypes.WinDLL("psapi").GetProcessMemoryInfo
        query.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
        info = Counters()
        info.size = ctypes.sizeof(info)
        if not query(kernel.GetCurrentProcess(), ctypes.byref(info), info.size):
            return None
        return info.working_set_peak
    try:
        import resource
    except ImportError:
        return None
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss if sys.platform == "darwin" else rss * 1024


def measure(action, *args):
    tracemalloc.start()
    started = time.process_time()
    try:
        result = action(*args)
        seconds = time.process_time() - started
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return result, {
        "cpu_seconds": seconds,
        "python_peak_bytes": peak,
        "process_peak_rss_bytes": process_peak_rss_bytes(),
    }


def record_entities(questions, recognize, folder, config):
    """Resume only matching, locally persisted question decisions."""
    folder.mkdir(parents=True, exist_ok=True)
    if ".cache" not in folder.resolve().parts:
        raise ValueError("private NER decisions must stay in .cache")
    decisions, counts, fingerprints = set(), {}, []
    for qid, text in questions.items():
        path = folder / (digest(qid) + ".json")
        binding = {
            "question_id": qid,
            "question_sha256": digest(text),
            "config": config,
        }
        if path.exists():
            row = cost.read_json(path)
            if any(row[key] != value for key, value in binding.items()):
                raise ValueError("NER checkpoint differs from frozen inputs")
        else:
            start = time.process_time()
            types = [ent.label_ for ent in recognize(text)]
            row = {
                **binding,
                "cpu_seconds": time.process_time() - start,
                "types": types,
                "count": len(types),
                "route": "hipporag2" if len(types) >= NER_MIN_ENTITIES else "dense",
            }
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as stream:
                stream.write(json.dumps(row, sort_keys=True).encode())
            os.link(stream.name, path)
            Path(stream.name).unlink()
        count = len(row["types"])
        use_graph = count >= NER_MIN_ENTITIES
        if row["count"] != count or row["route"] != (
            "hipporag2" if use_graph else "dense"
        ):
            raise ValueError("NER checkpoint inconsistent")
        if use_graph:
            decisions.add(qid)
        counts[str(count)] = counts.get(str(count), 0) + 1
        fingerprints.append([qid, digest(row["types"])])
    return decisions, counts, digest(sorted(fingerprints))


def ner_report(pairs, questions, recognize, *, private_dir=None, config=None):
    if private_dir is None:
        graph_ids, resources = measure(ner_choices, questions, recognize)
        stats = {}
    else:
        (graph_ids, counts, tree), resources = measure(
            record_entities, questions, recognize, private_dir, config
        )
        stats = {"entity_count_distribution": counts, "types_by_id_sha256": tree}
    dense = cost.evaluate(pairs, set())
    hippo = cost.evaluate(pairs, set(pairs))
    result = cost.evaluate(pairs, graph_ids)
    status, equal_cost = cost.random_at_cost(dense, hippo, result.query.llm)
    equal_share = cost.random_mixture(dense, hippo, result.graph_share)
    return {
        **stats,
        "policy": report_policy(result, hippo, hippo_cap(pairs)),
        "decision_sha256": digest(sorted(graph_ids)),
        "resources": resources,
        "equal_cost_status": status,
        "f1_minus_random_equal_cost": result.f1 - equal_cost.f1 if equal_cost else None,
        "f1_minus_random_equal_share": result.f1 - equal_share.f1,
        "random_equal_share": report_policy(equal_share, hippo, hippo_cap(pairs)),
        "random_equal_cost": report_policy(equal_cost, hippo, hippo_cap(pairs))
        if equal_cost is not None
        else None,
    }


def thresholds(signals):
    scores = sorted(value for value in signals.values() if value is not None)
    result = {"none": "none", "all": "all"}
    for point in range(0, 101, 5):
        index = max(0, (point * len(scores) + 99) // 100 - 1)
        result[point] = scores[index] if scores else "none"
    return result


def decisions(signals, threshold):
    if threshold == "none":
        return set()
    if threshold == "all":
        return set(signals)
    return {
        qid for qid, score in signals.items() if score is not None and score > threshold
    }


def hippo_cap(pairs):
    reference = cost.evaluate(pairs, set(pairs)).query.llm.value
    return None if reference is None else cost.BUDGET_FRACTION * reference


def fit(pairs, signals):
    candidates = []
    limit = hippo_cap(pairs)
    grid = thresholds(signals)
    for threshold in dict.fromkeys(grid.values()):
        row = cost.evaluate(pairs, decisions(signals, threshold), mode="cascade")
        if cost.budget_status(row.query.llm, limit) == "within":
            key = (
                math.inf
                if threshold == "none"
                else -math.inf
                if threshold == "all"
                else threshold
            )
            candidates.append(
                ((row.f1, -row.query.llm.known, -row.graph_share, key), threshold)
            )
    return (max(candidates)[1], True) if candidates else ("none", False)


def crossfit(pairs, signals, folds):
    ids = [qid for fold in folds for qid in fold]
    if (
        not all(folds)
        or len(ids) != len(set(ids))
        or set(ids) != pairs.keys()
        or signals.keys() != pairs.keys()
    ):
        raise ValueError("invalid fold coverage")
    selected, fixed_hippo, curve = set(), set(), {point: set() for point in GRID}
    details = []
    for holdout in folds:
        held = set(holdout)
        training = {qid: pair for qid, pair in pairs.items() if qid not in held}
        train_signal = {qid: signals[qid] for qid in training}
        test_signal = {qid: signals[qid] for qid in holdout}
        threshold, feasible = fit(training, train_signal)
        selected.update(decisions(test_signal, threshold))
        limit = hippo_cap(training)
        fixed = cost.best_fixed(
            cost.evaluate(training, set()),
            cost.evaluate(training, set(training)),
            limit,
        )
        if fixed and fixed[0] == "always_hippo":
            fixed_hippo.update(held)
        for point, cut in thresholds(train_signal).items():
            curve[point].update(decisions(test_signal, cut))
        details.append(
            {
                "train_n": len(training),
                "evaluation_n": len(holdout),
                "threshold": threshold,
                "training_limit": limit,
                "training_feasible": feasible,
                "fixed_choice": fixed[0] if fixed else None,
            }
        )
    return selected, fixed_hippo, curve, details


def report_policy(result, hippo, limit):
    observed_cost = result.query.llm.value
    return {
        **result.as_dict(),
        "budget_status": cost.budget_status(result.query.llm, limit),
        "f1_minus_95pct_hippo": result.f1 - 0.95 * hippo.f1,
        "llm_minus_60pct_hippo": None
        if observed_cost is None or limit is None
        else observed_cost - limit,
    }


def compare(pairs, signals, folds):
    dense = cost.evaluate(pairs, set())
    hippo = cost.evaluate(pairs, set(pairs))
    selected, fixed_hippo, curve, fold_rows = crossfit(pairs, signals, folds)
    limit = hippo_cap(pairs)
    e6 = cost.evaluate(pairs, selected, mode="cascade")
    share = cost.random_mixture(dense, hippo, e6.graph_share)
    status, equal = cost.random_at_cost(dense, hippo, e6.query.llm)
    policies = {
        "dense": dense,
        "hippo": hippo,
        "fixed_crossfit": cost.evaluate(pairs, fixed_hippo),
        "e6_crossfit": e6,
        "random_equal_share": share,
        "random_equal_cost": equal,
    }
    return {
        "n": len(pairs),
        "missing_signal": sum(s is None for s in signals.values()),
        "limit": limit,
        "quality_target": 0.95 * hippo.f1,
        "folds": fold_rows,
        "decision_sha256": digest(sorted(selected)),
        "policies": {
            name: report_policy(row, hippo, limit) if row else None
            for name, row in policies.items()
        },
        "equal_cost_status": status,
        "e6_minus_random_equal_share": e6.f1 - share.f1,
        "e6_minus_random_equal_cost": e6.f1 - equal.f1 if equal else None,
        "curve": [
            {
                "percentile": point,
                **report_policy(
                    cost.evaluate(pairs, ids, mode="cascade"), hippo, limit
                ),
            }
            for point, ids in curve.items()
        ],
    }


def build_reports(root, *, recognize=None, ner_metadata=None, private_dir=None):
    datasets, ner_datasets = {}, {}
    for ds, pin in FOLD_PINS.items():
        pairs, rows, inputs = load_pairs(root, ds)
        questions = {qid: row["question"] for qid, row in rows.items()}
        folds = frozen_folds(questions)
        if [len(fold) for fold in folds] != [60] * 5 or digest(folds) != pin:
            raise ValueError("protocol fold pin mismatch")
        ds_report = compare(
            pairs, {qid: saved_signal(r) for qid, r in rows.items()}, folds
        )
        if recognize is not None:
            ner_datasets[ds] = ner_report(
                pairs,
                questions,
                recognize,
                private_dir=private_dir / ds if private_dir else None,
                config={
                    "dataset": ds,
                    "source": inputs,
                    "fold_sha256": pin,
                    "model": ner_metadata.get("model_tree_sha256"),
                    "spacy": ner_metadata.get("spacy_version"),
                    "threshold": NER_MIN_ENTITIES,
                },
            )
        datasets[ds] = {
            **ds_report,
            "inputs": {
                **inputs,
                "fold_sha256": pin,
                "split_sha256": cost.SPLIT_PINS[ds],
            },
        }
    code = hashlib.sha256(
        Path(__file__).read_text(encoding="utf-8").encode()
    ).hexdigest()
    cost_code = hashlib.sha256(
        Path(cost.__file__).read_text(encoding="utf-8").encode()
    ).hexdigest()
    baseline = {
        "status": "preliminary",
        "offline_run_id": digest(
            [code, cost_code, [r["inputs"] for r in datasets.values()]]
        ),
        "routing_cost_code_sha256_lf": cost_code,
        "protocol_commit": cost.PROTOCOL_COMMIT,
        "signal": e5.VERSION,
        "code_sha256_lf": code,
        "model_requests": 0,
        "datasets": datasets,
    }
    if recognize is None:
        return baseline, None
    return baseline, {
        "status": "measured",
        "model": "en_core_web_sm 3.8.0",
        "min_entities": NER_MIN_ENTITIES,
        **ner_metadata,
        "baseline_run_id": baseline["offline_run_id"],
        "datasets": ner_datasets,
    }


def build(root):
    return build_reports(root)[0]


def write_report(report, output):
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


def protect_tree(root, *paths):
    if root is None:
        return

    def key(path):
        return tuple(
            unicodedata.normalize("NFD", part).casefold()
            for part in path.resolve().parts
        )

    base = key(root)
    for path in paths:
        if path is None:
            continue
        if key(path)[: len(base)] == base or any(
            parent.samefile(root)
            for parent in (path, *path.parents)
            if parent.exists() and root.exists()
        ):
            raise ValueError(
                "output paths must stay outside the NER model directory or protected snapshot"
            )


def validate_outputs(*paths, protected_root=None):
    protect_tree(protected_root, *paths)
    requested = [path for path in paths if path is not None]
    resolved = [path.resolve() for path in requested]
    # Default APFS and Windows often alias case and canonical Unicode variants.
    keys = {unicodedata.normalize("NFD", str(target)).casefold() for target in resolved}
    if len(keys) != len(resolved):
        raise ValueError("output paths must be distinct")
    for path in requested:
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"refusing to overwrite {path}")


def save_figure(figure, output):
    with output.open("xb") as stream:
        figure.savefig(stream, format=output.suffix.lstrip(".") or "png", dpi=160)


def write_table(report, output, *, ner=None):
    ner_status = "measured" if ner is not None else "not run"
    parts = ["# E6 offline report", "", f"NER status: {ner_status}", ""]
    names = {
        "random_equal_share": "Random at E6 graph share",
        "random_equal_cost": "Random at E6 cost",
        "ner_router": "NER-Router",
        "random_at_ner_share": "Random at NER graph share",
        "random_at_ner_cost": "Random at NER cost",
    }
    for dataset, rows in report["datasets"].items():
        parts.extend(
            [
                f"## {dataset}",
                "",
                "| Policy | EM (%) | F1 (%) | Graph (%) | LLM tokens | BGE tokens |",
                "|---|---:|---:|---:|---:|---:|",
            ]
        )
        ner_rows = ner["datasets"][dataset] if ner is not None else None
        policies = dict(rows["policies"])
        if ner_rows is not None:
            policies.update(
                ner_router=ner_rows["policy"],
                random_at_ner_share=ner_rows["random_equal_share"],
                random_at_ner_cost=ner_rows["random_equal_cost"],
            )
        for name, row in policies.items():
            if row is None:
                continue
            score = [f"{100 * row[k]:.2f}" for k in ("em", "f1", "graph_share")]
            price = [
                str(row["query_tokens_per_question"][k]["value"])
                for k in ("llm", "bge")
            ]
            parts.append(
                "| " + " | ".join((names.get(name, name), *score, *price)) + " |"
            )
        if ner_rows is not None:
            parts.append("")
            for kind in ("share", "cost"):
                delta = ner_rows[f"f1_minus_random_equal_{kind}"]
                value = "unavailable" if delta is None else f"{100 * delta:+.2f} pp"
                parts.append(f"NER minus random at equal {kind}: {value}")
        parts.append("")
    if ner is not None:
        parts.extend(
            [
                "## NER resources",
                "",
                "| Stage | Process CPU (s) | Peak Python allocations (bytes) | Process peak RSS (bytes) |",
                "|---|---:|---:|---:|",
            ]
        )
        stages = [("Model loading", ner["load_resources"])]
        stages.extend(
            (ds, ner["datasets"][ds]["resources"]) for ds in report["datasets"]
        )
        for name, profile in stages:
            parts.append(
                f"| {name} | {profile['cpu_seconds']:.6f} | "
                f"{profile['python_peak_bytes']} | {profile['process_peak_rss_bytes']} |"
            )
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write("\n".join(parts) + "\n")


def resource_stages(report, ner):
    datasets = report["datasets"]
    if ner["datasets"].keys() != datasets.keys():
        raise ValueError("NER resource dataset mismatch")
    return ["Load", *datasets], [
        ner["load_resources"],
        *(ner["datasets"][ds]["resources"] for ds in datasets),
    ]


def plot(report, output, *, ner=None):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    measured = ner is not None
    fig, axes = plt.subplots(
        2 if measured else 1,
        2,
        figsize=(11, 7 if measured else 4.3),
        layout="constrained",
    )
    quality_axes = axes[0] if measured else axes
    for ax, (dataset, rows) in zip(
        quality_axes, report["datasets"].items(), strict=True
    ):

        def xy(row):
            return row["query_tokens_per_question"]["llm"]["value"], 100 * row["f1"]

        curve = sorted(xy(row) for row in rows["curve"])
        ax.plot(
            *zip(*curve, strict=True),
            color="#377d8a",
            linewidth=1.8,
            label="Cross-fit threshold grid",
        )
        for key, label, marker, color in (
            ("dense", "Always Dense", "o", "#484848"),
            ("hippo", "Always HippoRAG2", "s", "#8a532a"),
            ("e6_crossfit", "Selected E6", "D", "#aa2849"),
            ("random_equal_share", "Random at E6 graph share", "^", "#397337"),
            ("random_equal_cost", "Random at E6 cost", "v", "#4c50a4"),
        ):
            row = rows["policies"].get(key)
            if row:
                ax.scatter(*xy(row), label=label, marker=marker, color=color, zorder=3)
        if measured:
            ner_rows = ner["datasets"][dataset]
            for key, label, marker, color in (
                ("policy", "NER-Router", "P", "#8a4997"),
                ("random_equal_share", "Random at NER graph share", "h", "#aa5c19"),
                ("random_equal_cost", "Random at NER cost", "X", "#167970"),
            ):
                row = ner_rows[key]
                if (
                    row is not None
                    and row["query_tokens_per_question"]["llm"]["value"] is not None
                ):
                    ax.scatter(
                        *xy(row), label=label, marker=marker, color=color, zorder=3
                    )
        ax.axvline(
            rows["limit"], color="#6e6681", linestyle="--", label="60% of Hippo cost"
        )
        ax.axhline(
            100 * rows["quality_target"],
            color="#6e6681",
            linestyle=":",
            label="95% of Hippo F1",
        )
        ax.set(
            title={"musique": "MuSiQue", "hotpotqa": "HotpotQA"}[dataset],
            xlabel="LLM tokens per question",
            ylabel="Answer F1 (%)",
        )
        ax.grid(alpha=0.18)
    if measured:
        labels, profiles = resource_stages(report, ner)
        axes[1, 0].bar(labels, [p["cpu_seconds"] for p in profiles], color="#377d8a")
        axes[1, 0].set(title="NER process CPU by stage", ylabel="Seconds")
        axes[1, 1].bar(
            labels,
            [p["python_peak_bytes"] / 1024**2 for p in profiles],
            color="#8a4997",
        )
        axes[1, 1].set(title="NER peak Python allocations by stage", ylabel="MiB")
    legend = {}
    for ax in quality_axes:
        handles, labels = ax.get_legend_handles_labels()
        for handle, label in zip(handles, labels, strict=True):
            legend.setdefault(label, handle)
    fig.legend(
        legend.values(), legend.keys(), loc="outside lower center", ncol=4, fontsize=8
    )
    try:
        save_figure(fig, output)
    finally:
        plt.close(fig)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--figure", type=Path)
    parser.add_argument("--table", type=Path)
    parser.add_argument(
        "--ner-output",
        type=Path,
        help="Separate NER results linked to the baseline SHA-256",
    )
    parser.add_argument("--ner-private-dir", type=Path)
    parser.add_argument("--ner-saved", type=Path)
    parser.add_argument("--ner-saved-sha256")
    parser.add_argument("--ner-model-dir", type=Path)
    parser.add_argument("--ner-sha256")
    parser.add_argument("--spacy-version")
    args = parser.parse_args(argv)
    ner_args = (args.ner_model_dir, args.ner_sha256, args.spacy_version)
    requested = (*ner_args, args.ner_output)
    if any(requested) and not all(requested):
        parser.error(
            "NER requires --ner-model-dir, --ner-sha256, --spacy-version and --ner-output"
        )
    if args.ner_private_dir and not args.ner_output:
        parser.error("private NER checkpoints require explicit NER mode")
    if args.ner_saved or args.ner_saved_sha256:
        if not (args.ner_saved and args.ner_saved_sha256) or any(requested):
            parser.error(
                "replay requires saved NER JSON and SHA, without model arguments"
            )
    if args.ner_private_dir:
        protect_tree(args.ner_model_dir, args.ner_private_dir)
        if ".cache" not in args.ner_private_dir.resolve().parts:
            raise ValueError("private NER decisions must stay in .cache")
        for ds in FOLD_PINS:
            dest = args.ner_private_dir / ds
            protect_tree(args.ner_model_dir, dest)
            if dest.is_symlink() or any(
                x.is_symlink() or (x.is_file() and x.stat().st_nlink > 1)
                for x in dest.glob("*.json")
            ):
                raise ValueError("unsafe private NER path")
    validate_outputs(
        args.output,
        args.figure,
        args.table,
        args.ner_output,
        protected_root=args.ner_model_dir,
    )
    recognize = metadata = None
    if args.ner_model_dir is not None:
        recognize, profile = measure(load_ner, *ner_args)
        metadata = {
            "model_tree_sha256": args.ner_sha256,
            "spacy_version": args.spacy_version,
            "load_resources": profile,
        }
    baseline, ner = build_reports(
        args.artifact_root,
        recognize=recognize,
        ner_metadata=metadata,
        private_dir=args.ner_private_dir,
    )
    if args.ner_saved:
        ner = cost.read_json(args.ner_saved, args.ner_saved_sha256)
        raw = json.dumps(baseline, indent=2, sort_keys=True, allow_nan=False) + "\n"
        if (
            ner["baseline_sha256"] != hashlib.sha256(raw.encode()).hexdigest()
            or ner["baseline_run_id"] != baseline["offline_run_id"]
        ):
            raise ValueError("saved NER baseline mismatch")
    write_report(baseline, args.output)
    if args.ner_output:
        ner["baseline_sha256"] = hashlib.sha256(args.output.read_bytes()).hexdigest()
        write_report(ner, args.ner_output)
    if args.figure:
        plot(baseline, args.figure, ner=ner)
    if args.table:
        write_table(baseline, args.table, ner=ner)


if __name__ == "__main__":
    main()
