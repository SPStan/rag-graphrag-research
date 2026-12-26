"""Fixed-protocol E7. Private immutable fold checkpoints, aggregate-only publication."""

import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import socket
import tempfile
import unicodedata
from importlib.metadata import version

import numpy as np

from scripts import e6_cascade as e6
from scripts import routing_cost as cost

GRID = {
    "A_Ridge": [10, 1, 0.1],
    "B_Ridge": [10, 1, 0.1],
    "C_Ridge": [10, 1, 0.1],
    "A_logit": [0.1, 1, 10],
}
FEATURES = dict(
    ngram_range=(1, 2),
    lowercase=False,
    min_df=2,
    max_features=10000,
    sublinear_tf=True,
    norm="l2",
    token_pattern=r"(?u)\b\w\w+\b",
)
SOLVER = dict(tol=1e-6, max_iter=10000, fit_intercept=True)


def canonical(obj):
    return json.dumps(
        obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def sha(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()


def save(path, value):
    """Never replace a successful checkpoint, even in a concurrent writer."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = canonical(value) + b"\n"
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError(f"changed checkpoint {path.name}")
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.link(f.name, path)
    finally:
        Path(f.name).unlink()


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def targets(row):
    d, h = row["dense"], row["hippo"]
    return {
        "A_Ridge": 1 - d["em"],
        "B_Ridge": h["recall"] - d["recall"],
        "C_Ridge": h["f1"] - d["f1"],
        "A_logit": 1 - d["em"],
    }


def inputs(root, ds):
    pairs, records, pins = e6.load_pairs(root, ds)
    questions = {q: r["question"] for q, r in records.items()}
    folds = e6.frozen_folds(questions)
    if e6.digest(folds) != e6.FOLD_PINS[ds] or list(map(len, folds)) != [60] * 5:
        raise ValueError("unexpected tuning folds")
    raw = cost.read_json(
        root / f"results/raw/e2-{ds}-s500-unattempted-v1/evaluation.json",
        pins["evaluation_sha256"],
    )
    rows = {
        q: {"text": questions[q], "signal": e6.saved_signal(records[q])}
        for q in sorted(pairs)
    }
    for r in raw["question_results"]:
        q, m = r["question_id"], r["method"]
        if r["dataset"] != ds or q not in rows or m not in cost.OPERATIONS:
            continue
        name = "dense" if m == "dense" else "hippo"
        result = getattr(pairs[q], name)
        recall = r["metrics"]["passage_recall_at_5"]
        if (
            name in rows[q]
            or recall is None
            or result.cost.llm.value is None
            or result.cost.bge.value is None
            or r["question"] != questions[q]
        ):
            raise ValueError("incomplete or misaligned pair")
        rows[q][name] = dict(
            em=result.em,
            f1=result.f1,
            recall=recall,
            llm=result.cost.llm.value,
            bge=result.cost.bge.value,
            status=r["status"],
            run_id=r["run_id"],
            usage={op["operation"]: op["logical_usage"] for op in r["operations"]},
        )
    for row in rows.values():
        row["targets"] = targets(row)
    return rows, folds, pins


def predict(train, texts, specs):
    """The inference interface accepts only held-out question strings."""
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression, Ridge

    ids = sorted(train)
    if (
        not ids
        or not texts
        or set(ids) & texts.keys()
        or {normalize(train[q]["text"]) for q in ids}
        & {normalize(t) for t in texts.values()}
    ):
        raise ValueError("empty or overlapping questions")
    test = sorted(texts)
    vectorizer = TfidfVectorizer(**FEATURES)
    try:
        x = vectorizer.fit_transform([normalize(train[q]["text"]) for q in ids])
    except ValueError as exc:
        if not any(
            k in str(exc)
            for k in ("empty vocabulary", "After pruning", "max_df corresponds")
        ):
            raise
        x = None
    transform = {}
    if x is not None:
        z = vectorizer.transform([normalize(texts[q]) for q in test])
        transform = {
            "terms": vectorizer.get_feature_names_out().tolist(),
            "idf": vectorizer.idf_.tolist(),
        }
    models = {}
    for key, values in specs.items():
        y = np.array([train[q]["targets"][key] for q in ids], dtype=float)
        if not np.isfinite(y).all():
            raise ValueError("missing target")
        models[key] = {}
        for reg in values:
            logistic = key == "A_logit"
            if x is None or (logistic and np.unique(y).size == 1):
                scores = np.full(len(test), y.mean())
                params = {"constant": float(y.mean())}
            else:
                estimator = (
                    LogisticRegression(
                        C=reg, solver="liblinear", random_state=42, **SOLVER
                    )
                    if logistic
                    else Ridge(alpha=reg, solver="lsqr", **SOLVER)
                )
                estimator.fit(x, y)
                scores = (
                    estimator.predict_proba(z)[:, 1]
                    if logistic
                    else estimator.predict(z)
                )
                params = {
                    "coef": estimator.coef_.ravel().tolist(),
                    "intercept": float(np.ravel(estimator.intercept_)[0]),
                    "iterations": int(np.ravel(estimator.n_iter_)[0]),
                }
            models[key][str(reg)] = {
                "parameters": params,
                "scores": dict(zip(test, scores.tolist(), strict=True)),
            }
    return {"train": ids, "test": test, "transform": transform, "models": models}


def checkpoint(path, train, texts, specs):
    binding = sha([train, texts, specs])
    if path.exists():
        record = cost.read_json(path)
        if record["binding"] != binding or sha(record["payload"]) != record["sha256"]:
            raise ValueError("inconsistent fit checkpoint")
        return record["payload"]
    payload = predict(train, texts, specs)
    save(path, dict(binding=binding, payload=payload, sha256=sha(payload)))
    return payload


def gate(score, threshold):
    return threshold == "hippo" or (threshold != "dense" and score > threshold)


def tune(train, by_reg):
    budget = 3 * sum(r["hippo"]["llm"] for r in train.values())
    candidates = []
    for strength, (reg, scores) in enumerate(by_reg.items()):
        if scores.keys() != train.keys() or not all(
            map(math.isfinite, scores.values())
        ):
            raise ValueError("OOF IDs or scores")
        grid = np.quantile(
            list(scores.values()), np.arange(21) / 20, method="inverted_cdf"
        ).tolist()
        for rank, t in enumerate(["hippo", *grid, "dense"]):
            selected = [q for q in sorted(train) if gate(scores[q], t)]
            graph = set(selected)
            chosen = [
                train[q]["hippo" if q in graph else "dense"] for q in sorted(train)
            ]
            tokens = sum(x["llm"] for x in chosen)
            quality = math.fsum(x["f1"] for x in chosen)
            candidates.append(
                dict(
                    reg=reg,
                    threshold=t,
                    tokens=tokens,
                    n=len(graph),
                    f1=quality / len(train),
                    feasible=5 * tokens <= budget,
                    rank=[quality, -tokens, -len(graph), -strength, rank],
                )
            )
    valid = [r for r in candidates if r["feasible"]]
    best = (
        max(valid, key=lambda r: r["rank"])
        if valid
        else next(r for r in candidates if r["threshold"] == "dense")
    )
    return {"choice": best, "grid": candidates, "attainable": bool(valid)}


def outer(train, texts, groups, folder):
    if set(train) & texts.keys() or sorted(
        q for fold in groups for q in fold
    ) != sorted(train):
        raise ValueError("invalid partition")
    oof = {key: {str(v): {} for v in grid} for key, grid in GRID.items()}
    for j, held in enumerate(groups):
        inner = {q: r for q, r in train.items() if q not in held}
        model = checkpoint(
            folder / f"inner-{j}.json", inner, {q: train[q]["text"] for q in held}, GRID
        )
        for key, grid in model["models"].items():
            for reg, fit in grid.items():
                oof[key][reg].update(fit["scores"])
    selection = {k: tune(train, v) for k, v in oof.items()}
    save(folder / "selection.json", selection)
    best = {k: [float(v["choice"]["reg"])] for k, v in selection.items()}
    model = checkpoint(folder / "refit.json", train, texts, best)
    decisions = {}
    for key, grid in model["models"].items():
        scores = next(iter(grid.values()))["scores"]
        threshold = selection[key]["choice"]["threshold"]
        decisions[key] = {
            q: {"score": s, "graph": gate(s, threshold)} for q, s in scores.items()
        }
    save(folder / "sealed.json", decisions)
    return decisions


def seal(rows, folds, folder):
    predictions = {}
    for i, held in enumerate(folds):
        train = {q: r for q, r in rows.items() if q not in held}
        texts = {q: rows[q]["text"] for q in held}
        result = outer(train, texts, folds[:i] + folds[i + 1 :], folder / str(i))
        for q in held:
            if q in predictions:
                raise ValueError("duplicate OOF ID")
            predictions[q] = {"fold": i, **{m: result[m][q] for m in GRID}}
    if predictions.keys() != rows.keys():
        raise ValueError("missing OOF")
    save(folder / "predictions.json", predictions)
    return predictions


def direct_overlap(labels, held_fold):
    if labels.keys() != held_fold.keys() or not all(labels.values()):
        raise ValueError("invalid support coverage")
    owners = {}
    for q, passages in labels.items():
        for passage in passages:
            owners.setdefault(passage, set()).add(held_fold[q])
    return sum(
        any(len(owners[p]) > 1 for p in passages) for passages in labels.values()
    )


def components(labels):
    parent = {q: q for q in labels}

    def find(q):
        while q != parent[q]:
            parent[q] = parent[parent[q]]
            q = parent[q]
        return q

    owner = {}
    for q in sorted(labels):
        if not labels[q]:
            raise ValueError("missing support")
        for src in labels[q]:
            parent[find(q)] = find(owner.setdefault(src, q))
    groups = {}
    for q in sorted(labels):
        groups.setdefault(find(q), []).append(q)
    return list(groups.values())


def supports(data, ds, ids):
    meta = cost.read_json(cost.ROOT / "results/summary/e3.json")["inputs"][ds]
    raw = cost.read_json(
        data / f"data/processed/{ds}/labels.json",
        cost.pin_by_name(meta["files"], "labels.json"),
    )
    result = {r["id"]: r["supporting_ids"] for r in raw if r["id"] in ids}
    if result.keys() != ids:
        raise ValueError("missing tuning labels")
    return result


def features(rows, preds):
    if rows.keys() != preds.keys():
        raise ValueError("misaligned predictions")
    cols = {}
    for q, r in sorted(rows.items()):
        for k in ["dense", "hippo", *GRID]:
            graph = k == "hippo" or (k in GRID and preds[q][k]["graph"])
            branch = r["hippo" if graph else "dense"]
            for field in ("em", "f1", "llm", "bge", "recall"):
                cols.setdefault(k + "." + field, []).append(branch[field])
            cols.setdefault(k + ".share", []).append(float(graph))
    return cols


def statistics(values):
    out = dict(values)
    for m in GRID:
        for what, factor in (("f1", 0.95), ("llm", 0.60)):
            out[m + "." + what + "_margin"] = (
                values[m + "." + what] - factor * values["hippo." + what]
            )
        delta = values["hippo.llm"] - values["dense.llm"]
        price = values[m + ".llm"] - values["dense.llm"]
        p = np.divide(
            price, delta, where=delta != 0, out=np.full_like(delta, 0.5, dtype=float)
        )
        p = np.where(((delta == 0) & (price != 0)) | (p < 0) | (p > 1), np.nan, p)
        out[m + ".random_share_for_cost"] = p
        out[m + ".random_cost_f1"] = values["dense.f1"] + p * (
            values["hippo.f1"] - values["dense.f1"]
        )
        out[m + ".G"] = values[m + ".f1"] - out[m + ".random_cost_f1"]
        out[m + ".random_share_f1"] = values["dense.f1"] + values[m + ".share"] * (
            values["hippo.f1"] - values["dense.f1"]
        )
    for field in ("f1", "em", "llm", "G"):
        out["C-A." + field] = out["C_Ridge." + field] - out["A_Ridge." + field]
    return out


def resample(cols, groups, rng, n=10000):
    names = list(cols)
    data = np.array(list(cols.values()), dtype=float).T
    if sorted(i for g in groups for i in g) != list(range(len(data))):
        raise ValueError("invalid components")
    sums = np.array([data[g].sum(axis=0) for g in groups])
    matrix = np.column_stack((sums, list(map(len, groups))))
    batches = []
    for start in range(0, n, 200):
        ids = rng.integers(len(groups), size=(min(200, n - start), len(groups)))
        total = matrix[ids].sum(axis=1)
        batches.append(total[:, :-1] / total[:, [-1]])
    return statistics(dict(zip(names, np.vstack(batches).T, strict=True)))


def interval(draws):
    bad = int((~np.isfinite(draws)).sum())
    return {
        "invalid": bad,
        "ci95": None if bad else np.percentile(draws, [2.5, 97.5]).tolist(),
    }


def aggregate(values):
    return {k: float(x) if np.isfinite(x) else None for k, x in values.items()}


def describe(values):
    return {
        "n": len(values),
        "min": min(values),
        "max": max(values),
        "mean": math.fsum(values) / len(values),
        "sign": dict(
            Counter(
                "positive" if x > 0 else "negative" if x < 0 else "zero" for x in values
            )
        ),
    }


def analyze(folder):
    report = {}
    columns = {}
    clusters = {}
    for ds in sorted(e6.FOLD_PINS):
        path = folder / ds
        rows = cost.read_json(path / "pairs.json")
        predictions = cost.read_json(path / "predictions.json")
        ids = sorted(rows)
        labels = cost.read_json(path / "support.json")
        groups = components(labels)
        positions = {q: i for i, q in enumerate(ids)}
        clusters[ds] = [[positions[q] for q in g] for g in groups]
        columns[ds] = features(rows, predictions)
        folds = []
        for i in range(5):
            held = [q for q in ids if predictions[q]["fold"] == i]
            if len(held) != 60 or cost.read_json(path / str(i) / "sealed.json") != {
                k: {q: predictions[q][k] for q in held} for k in GRID
            }:
                raise ValueError("invalid sealed fold")
            selection = cost.read_json(path / str(i) / "selection.json")
            folds.append(
                {
                    "choices": {
                        k: dict(v["choice"], attainable=v["attainable"])
                        for k, v in selection.items()
                    },
                    "test": aggregate(
                        statistics(
                            {
                                k: np.mean([v[positions[q]] for q in held])
                                for k, v in columns[ds].items()
                            }
                        )
                    ),
                }
            )
        report[ds] = dict(
            n=len(rows),
            failed=sum(r["hippo"]["status"] != "completed" for r in rows.values()),
            components=len(groups),
            largest=max(map(len, groups)),
            overlap=sum(
                len(g) for g in groups if len({predictions[q]["fold"] for q in g}) > 1
            ),
            distribution={
                k: describe([r["targets"][k] for r in rows.values()]) for k in GRID
            },
            folds=folds,
            decision_sha256=sha(predictions),
            point=aggregate(
                statistics({k: np.mean(v) for k, v in columns[ds].items()})
            ),
        )
    report["macro"] = {
        "point": {
            k: None
            if any(t["point"][k] is None for t in report.values())
            else sum(t["point"][k] for t in report.values()) / 2
            for k in report["musique"]["point"]
        }
    }
    for mode in ("id", "support"):
        rng = np.random.Generator(np.random.PCG64(42))
        samples = {}
        for ds, cols in columns.items():
            samples[ds] = resample(
                cols,
                clusters[ds] if mode == "support" else [[i] for i in range(300)],
                rng,
            )
        samples["macro"] = {
            k: (v + samples["musique"][k]) / 2 for k, v in samples["hotpotqa"].items()
        }
        for ds, draws in samples.items():
            report[ds][mode] = {k: interval(v) for k, v in draws.items()}
    return report


def markdown(report):
    lines = [
        "# E7 · Offline tuning, 5 × 4",
        "",
        "Means per question. G and Δ in percentage points. Equal-price random uses each dataset separately.",
        "",
        "| Dataset | Policy | EM % | F1 % | Recall@5 % | Hippo % | LLM | BGE | Random F1 at cost % | G |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for ds, item in report["datasets"].items():
        p = item["point"]
        for key in ("dense", "hippo", *GRID):
            fields = []
            for metric in (
                "em",
                "f1",
                "recall",
                "share",
                "llm",
                "bge",
                "random_cost_f1",
                "G",
            ):
                value = p.get(key + "." + metric)
                fields.append(
                    "—"
                    if value is None
                    else f"{value * (1 if metric in ('llm', 'bge') else 100):.2f}"
                )
            lines.append(f"| {ds} | {key} | " + " | ".join(fields) + " |")
    lines += [
        "",
        "| Dataset | Contrast | Mean | 95% ID | 95% support |",
        "|---|---|---:|---:|---:|",
    ]
    for ds, item in report["datasets"].items():
        for key in (
            "C-A.f1",
            "C-A.llm",
            "C-A.G",
            "C_Ridge.G",
            "A_Ridge.G",
            "C_Ridge.f1_margin",
            "C_Ridge.llm_margin",
        ):
            scale = 1 if "llm" in key else 100

            def fmt(x):
                return "undefined" if x is None else f"{scale * x:.2f}"

            cells = [fmt(item["point"][key])]
            for kind in ("id", "support"):
                interval_row = item[kind][key]
                cells.append(
                    ", ".join(map(fmt, interval_row["ci95"]))
                    if interval_row["ci95"]
                    else f"undefined ({interval_row['invalid']} invalid)"
                )
            lines.append(f"| {ds} | {key} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def plot(report, target):
    from matplotlib import pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.6), layout="constrained", sharey=True)
    for ax, ds in zip(axes, ("musique", "hotpotqa"), strict=True):
        row = report["datasets"][ds]
        for j, key in enumerate(GRID):
            for kind, offset, color in (
                ("id", -0.1, "#136391"),
                ("support", 0.1, "#b85011"),
            ):
                ci = row[kind][key + ".G"]["ci95"]
                if ci:
                    ax.plot(np.array(ci) * 100, [j + offset] * 2, color=color, lw=2)
                ax.scatter(
                    100 * row["point"][key + ".G"],
                    j + offset,
                    color=color,
                    label=kind if j == 0 else None,
                )
        ax.axvline(0, color="black", lw=0.8)
        ax.axvline(1, color="gray", ls="--", lw=0.8)
        ax.set(
            yticks=range(4),
            yticklabels=list(GRID),
            title=ds,
            xlabel="F1 gain over equal-cost random (pp), 95% CI",
        )
        ax.grid(axis="x", alpha=0.2)
    axes[0].legend()
    try:
        e6.save_figure(fig, target)
    finally:
        plt.close(fig)


def overlap_table(folder):
    lines = [
        "",
        "### Shared supporting passages across training and validation",
        "",
        "| Dataset | Direct | Mixed component | Total |",
        "|---|---:|---:|---:|",
    ]
    for ds in sorted(e6.FOLD_PINS):
        labels = cost.read_json(folder / ds / "support.json")
        pred = cost.read_json(folder / ds / "predictions.json")
        held = {q: r["fold"] for q, r in pred.items()}
        direct = direct_overlap(labels, held)
        linked = sum(
            len(g) for g in components(labels) if len({held[q] for q in g}) > 1
        )
        lines.append(f"| {ds} | {direct} | {linked} | {len(labels)} |")
    lines.extend(
        [
            "",
            "Direct counts questions sharing a supporting passage with a training question in their outer fold. Mixed components include indirect links. New question IDs do not imply unseen evidence.",
            "",
        ]
    )
    return "\n".join(lines)


def publish(folder, output, figure=None):
    e6.protect_tree(
        folder, output.with_suffix(".json"), output.with_suffix(".md"), figure
    )
    manifest = cost.read_json(folder / "sealed-run.json")
    actual = {
        f.relative_to(folder).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in folder.rglob("*.json")
        if f.name != "sealed-run.json"
    }
    if manifest["files"] != actual:
        raise ValueError("incomplete or changed private snapshot")
    report = {
        "config": cost.read_json(folder / "config.json"),
        "snapshot_sha256": sha(manifest),
        "datasets": analyze(folder),
        "retrospective": True,
        "model_requests": 0,
    }
    save(output.with_suffix(".json"), report)
    table = output.with_suffix(".md")
    content = (markdown(report) + overlap_table(folder)).encode()
    if table.exists() and table.read_bytes() != content:
        raise ValueError("table exists")
    if not table.exists():
        with table.open("xb") as stream:
            stream.write(content)
    if figure:
        plot(report, figure)


def run(root, data, folder):
    from scripts import e6_oracle

    if ".cache" not in folder.resolve().parts:
        raise ValueError("private checkpoint directory required")
    if version("scikit-learn") != "1.7.2" or platform.python_version_tuple()[:2] != (
        "3",
        "12",
    ):
        raise ValueError("unexpected training versions")
    if (
        cost.build(root)
        != cost.read_json(cost.ROOT / "results/summary/routing-cost.json")
        or e6.build(root)
        != cost.read_json(cost.ROOT / "results/summary/e6-cascade.json")
        or e6_oracle.build(root)
        != cost.read_json(cost.ROOT / "results/summary/e6-oracle.json")
    ):
        raise ValueError("baseline replay mismatch")
    sources = {
        m.__name__: hashlib.sha256(
            Path(m.__file__).read_text(encoding="utf8").encode()
        ).hexdigest()
        for m in (e6, e6_oracle, cost)
    }
    sources["e7"] = hashlib.sha256(
        Path(__file__).read_text(encoding="utf8").encode()
    ).hexdigest()
    prepared = {ds: inputs(root, ds) for ds in sorted(e6.FOLD_PINS)}
    config = dict(
        protocol=cost.PROTOCOL_COMMIT,
        seed=42,
        grid=GRID,
        features=FEATURES,
        solver=SOLVER,
        python=platform.python_version(),
        platform=platform.platform(),
        versions={
            m: version(m)
            for m in ("numpy", "scipy", "scikit-learn", "joblib", "threadpoolctl")
        },
        sources=sources,
        folds=e6.FOLD_PINS,
        inputs={
            ds: {**pins, "pairs_sha256": sha(rows)}
            for ds, (rows, _, pins) in prepared.items()
        },
    )
    save(folder / "config.json", config)
    for ds, (rows, folds, _) in prepared.items():
        save(folder / ds / "pairs.json", rows)
        save(folder / ds / "folds.json", folds)
        seal(rows, folds, folder / ds)
    for ds, (rows, _, _) in prepared.items():
        save(folder / ds / "support.json", supports(data, ds, rows.keys()))
    save(
        folder / "sealed-run.json",
        {
            "files": {
                f.relative_to(folder).as_posix(): hashlib.sha256(
                    f.read_bytes()
                ).hexdigest()
                for f in folder.rglob("*.json")
                if f.name != "sealed-run.json"
            }
        },
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private", type=Path, required=True)
    parser.add_argument("--artifact-root", type=Path)
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--figure", type=Path)
    parser.add_argument("--fit", action="store_true")
    args = parser.parse_args(argv)
    e6.protect_tree(
        args.private,
        args.output.with_suffix(".json"),
        args.output.with_suffix(".md"),
        args.figure,
    )
    if args.figure:
        e6.validate_outputs(
            args.figure,
            args.output.with_suffix(".json"),
            args.output.with_suffix(".md"),
        )

    def forbidden(*a, **kw):
        raise RuntimeError("network forbidden")

    socket.socket.connect = socket.socket.connect_ex = socket.getaddrinfo = forbidden
    if args.fit:
        if not args.artifact_root or not args.data_root:
            parser.error("missing offline artifacts")
        run(args.artifact_root, args.data_root, args.private)
    publish(args.private, args.output, args.figure)


if __name__ == "__main__":
    main()
