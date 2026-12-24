"""Offline E6 cross-fitted cascade on the frozen tuning folds."""

import argparse
import hashlib
import json
import math
from pathlib import Path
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


def spacy_entities(model):
    """Adapt an already loaded, approved local pipeline. Never load one implicitly."""
    if (model.meta.get("lang"), model.meta.get("name"), model.meta.get("version")) != (
        "en",
        "core_web_sm",
        "3.8.0",
    ):
        raise ValueError("require en_core_web_sm 3.8.0")
    return lambda text: model(text).ents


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


def build(root):
    datasets = {}
    for ds, pin in FOLD_PINS.items():
        pairs, rows, inputs = load_pairs(root, ds)
        folds = frozen_folds({qid: row["question"] for qid, row in rows.items()})
        if [len(fold) for fold in folds] != [60] * 5 or digest(folds) != pin:
            raise ValueError("protocol fold pin mismatch")
        ds_report = compare(
            pairs, {qid: saved_signal(r) for qid, r in rows.items()}, folds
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
    return {
        "status": "preliminary",
        "offline_run_id": digest(
            [code, cost_code, [r["inputs"] for r in datasets.values()]]
        ),
        "routing_cost_code_sha256_lf": cost_code,
        "protocol_commit": cost.PROTOCOL_COMMIT,
        "signal": e5.VERSION,
        "code_sha256_lf": code,
        "model_requests": 0,
        "ner": {
            "status": "pending_approval",
            "model": "en_core_web_sm 3.8.0",
            "min_entities": NER_MIN_ENTITIES,
        },
        "datasets": datasets,
    }


def write_report(report, output):
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


def plot(report, output):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.3), layout="constrained")
    for ax, (dataset, rows) in zip(axes, report["datasets"].items(), strict=True):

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
            ("random_equal_share", "Random, same share", "^", "#397337"),
            ("random_equal_cost", "Random, same cost", "v", "#4c50a4"),
        ):
            row = rows["policies"][key]
            if row:
                ax.scatter(*xy(row), label=label, marker=marker, color=color, zorder=3)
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
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="outside lower center", ncol=4, fontsize=8)
    fig.savefig(output, dpi=160)
    plt.close(fig)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--figure", type=Path)
    args = parser.parse_args(argv)
    report = build(args.artifact_root)
    write_report(report, args.output)
    if args.figure:
        plot(report, args.figure)


if __name__ == "__main__":
    main()
