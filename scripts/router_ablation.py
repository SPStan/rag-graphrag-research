"""Preflight for #51. No CLI for fitting or inspecting a receiving dataset."""

import argparse
import hashlib
import math
from pathlib import Path


from scripts import e7_targets as e7

HERE = Path(__file__)
SUMMARY = e7.cost.ROOT / "results/summary"
BASE = "C_Ridge"
SUBSET = "C_Ridge_EM"
EA = "EA_logit_EM"
ARM = {BASE: BASE, SUBSET: BASE, EA: "A_logit"}


def text_sha(path):
    return hashlib.sha256(path.read_text(encoding="utf8").encode()).hexdigest()


def file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def expect(ok, reason):
    if not ok:
        raise ValueError(reason)


def preflight(folder, config):
    """Authenticate saved tuning ID lists, never open the pairs or read answers."""
    e7_summary = SUMMARY / "e7-targets.json"
    expect(text_sha(e7_summary) == config["summary"], "summary drift")
    expect(
        config["profile"] == "offline-preflight"
        and not config["candidate_access"]
        and config["source_folds"] == 5,
        "scope",
    )
    report = e7.cost.read_json(e7_summary)
    expect(
        config["baseline_commit"].startswith("7a19398")
        and config["label_counts_protocol"] == [54, 39]
        and set(config["datasets"]) == set(report["config"]["inputs"])
        and e7.sha(e7.FEATURES) == e7.sha(config["versions_train"]["features"])
        and e7.SOLVER == config["versions_train"]["solver"],
        "binding changed",
    )
    for key, value in report["config"]["sources"].items():
        # E6 and Oracle are presentation replays on a different revision.
        if key == "e7":
            expect(text_sha(Path(e7.__file__)) == value, "target script drift")

    seal = e7.cost.read_json(folder / "sealed-run.json")
    expect(
        e7.sha(seal) == config["seal"] == report["snapshot_sha256"], "snapshot drift"
    )
    expect(
        e7.cost.PROTOCOL_COMMIT == config["protocol"] == report["config"]["protocol"],
        "protocol",
    )
    expect(
        config["versions_train"]
        == {k: report["config"][k] for k in ("python", "seed", "solver", "features")}
        and config["versions_train"]["seed"] == 42,
        "environment drift",
    )
    expect(report["config"]["versions"] == config["versions"], "package pins")
    expect(
        config["grid"] == {m: e7.GRID[k] for m, k in ARM.items()}
        and config["seed"] == 42
        and config["cap"] == [3, 5],
        "protocol settings",
    )
    expect(
        config["main"] == BASE
        and config["transfer"] == "pending"
        and config["directions"] == [["musique", "hotpotqa"], ["hotpotqa", "musique"]],
        "policy",
    )
    expect(set(config["datasets"]) == set(e7.e6.FOLD_PINS), "dataset")
    for name, pin in config["code"].items():
        expect(name == Path(name).name and name.endswith(".py"), "unsafe path")
        expect(text_sha(HERE.parent / name) == pin, "code drift")
    for name in (
        "e7_targets.py",
        "e6_cascade.py",
        "routing_cost.py",
        "e6_oracle.py",
        "router_ablation.py",
    ):
        expect(name in config["code"], "missing code pin")
    for ds, entry in config["datasets"].items():

        def checked(name):
            p = folder / ds / name
            expect(file_sha(p) == seal["files"][ds + "/" + name], "file drift")
            return p

        groups = e7.cost.read_json(checked("folds.json"))
        ids = sorted(q for fold in groups for q in fold)
        expect(
            len(set(ids)) == len(ids) == entry["n"] == 300
            and list(map(len, groups)) == [60] * 5
            and e7.sha(ids) == entry["sorted_ids_sha256"]
            and e7.e6.digest(groups) == entry["folds"] == e7.e6.FOLD_PINS[ds],
            "split drift",
        )
        expect(file_sha(checked("pairs.json")) == entry["pairs_file"], "pair pin")
        saved = e7.cost.read_json(checked("predictions.json"))
        expect(
            set(ids) == saved.keys()
            and e7.sha(saved) == report["datasets"][ds]["decision_sha256"],
            "saved decisions",
        )
        for i, g in enumerate(groups):
            choice = e7.cost.read_json(checked(f"{i}/selection.json"))[BASE]["choice"]
            expect(
                {f: choice[f] for f in ("reg", "threshold")}
                == entry["outer_thresholds_50"][i],
                "old threshold",
            )
            expect(
                all(
                    saved[q]["fold"] == i
                    and e7.gate(saved[q][BASE]["score"], choice["threshold"])
                    == saved[q][BASE]["graph"]
                    for q in g
                ),
                "old routes",
            )
    return {
        "preflight": "verified",
        "training": 0,
        "transfer": "pending",
        "requests": 0,
    }


def groups_ok(rows, groups):
    expect(
        all(groups) and sorted(q for g in groups for q in g) == sorted(rows),
        "partition",
    )
    order = {}
    for i, g in enumerate(groups):
        for q in g:
            key = e7.normalize(rows[q]["text"])
            expect(key and order.setdefault(key, i) == i, "normalized duplicate")


def subset(rows, arm):
    chosen = {}
    for q, r in sorted(rows.items()):
        dense, h = r["dense"], r["hippo"]
        expect(
            all(b["em"] in (0, 1) and 0 <= b["f1"] <= 1 for b in (dense, h)), "outcome"
        )
        if arm != BASE and dense["em"] == h["em"]:
            continue
        key = ARM[arm]
        y = h["em"] if arm == EA else h["f1"] - dense["f1"]
        chosen[q] = {"text": r["text"], "targets": {key: y}}
    return chosen


def fit_source(rows, folds, arm, texts, folder):
    """Only source has labels. Test inputs are ID -> text, and contain no outcomes."""
    groups_ok(rows, folds)
    expect(
        not rows.keys() & texts.keys()
        and not {e7.normalize(x["text"]) for x in rows.values()}
        & {e7.normalize(x) for x in texts.values()},
        "overlapping test",
    )
    e7.save(
        (folder / arm) / "source-inputs.json",
        dict(
            script=text_sha(HERE),
            source=e7.sha(rows),
            target_text_sha=e7.sha(texts),
            folds=e7.sha(folds),
            main=BASE,
            grid=e7.GRID,
        ),
    )
    spec = ARM[arm]
    values = e7.GRID[spec]
    folder = folder / arm
    scores = {str(c): {} for c in values}
    training = subset(rows, arm)
    counts = []
    for j, held in enumerate(folds):
        inner = {q: r for q, r in training.items() if q not in held}
        counts.append(len(inner))
    meta = {
        "eligible": len(training),
        "available_by_fold": counts,
        "validation_sizes": list(map(len, folds)),
    }
    if not training or not all(counts):
        e7.save(folder / "unavailable.json", meta)
        return dict(**meta, status="unavailable")
    for j, held in enumerate(folds):
        inner = {q: r for q, r in training.items() if q not in held}
        oof = e7.checkpoint(
            folder / f"inner-{j}.json",
            inner,
            {q: rows[q]["text"] for q in held},
            {spec: values},
        )
        for reg, model in oof["models"][spec].items():
            expect(model["scores"].keys() == set(held), "inner coverage")
            scores[reg].update(model["scores"])
    selected = e7.tune(rows, scores)
    e7.save(folder / "selection.json", selected)
    choice = selected["choice"]
    fitted = e7.checkpoint(
        folder / "refit.json", training, texts, {spec: [float(choice["reg"])]}
    )
    fits = fitted["models"][spec]
    expect(
        len(fits) == 1 and float(next(iter(fits))) == float(choice["reg"]),
        "wrong penalty",
    )
    fit = next(iter(fits.values()))
    expect(set(fit["scores"]) == texts.keys(), "bad refit IDs")
    frozen = {
        "selection": choice,
        "attainable": selected["attainable"],
        "transform": fitted["transform"],
        "weights": fit["parameters"],
        "inputs": e7.sha(sorted(training)),
        "policy": arm,
        "target_text_sha": e7.sha(texts),
    }
    e7.save(folder / "frozen.json", frozen)
    decisions = route(fit["scores"], choice["threshold"])
    expect(decisions.keys() == texts.keys(), "missing predictions")
    e7.save(folder / "decisions.json", decisions)
    return dict(
        **meta,
        status="sealed",
        frozen=e7.sha(frozen),
        threshold=choice["threshold"],
        reg=choice["reg"],
        attainable=selected["attainable"],
        decisions=decisions,
    )


def route(scores, threshold):
    expect(all(math.isfinite(v) for v in scores.values()), "non-finite prediction")
    return {q: dict(score=s, graph=e7.gate(s, threshold)) for q, s in scores.items()}


def prepare_direction(rows, folds, texts, folder):
    """Exclude text overlap before creating source-only validation forecasts."""
    groups_ok(rows, folds)
    collisions = {e7.normalize(t) for t in texts.values()}
    source = {
        q: r for q, r in rows.items() if e7.normalize(r["text"]) not in collisions
    }
    blocks = [[q for q in f if q in source] for f in folds]
    binding = {
        "removed": len(rows) - len(source),
        "training_sha256": e7.sha(sorted(source)),
        "fold_sha256": e7.sha(blocks),
        "target_text_sha256": e7.sha(texts),
        "source_sha256": e7.sha(source),
    }
    expect(
        len(folds) == 5
        and bool(texts)
        and all(isinstance(t, str) and e7.normalize(t) for t in texts.values()),
        "source CV",
    )
    binding["script_sha256"] = text_sha(HERE)
    binding["e7_sha256"] = text_sha(Path(e7.__file__))
    binding["excluded_sha256"] = e7.sha(sorted(rows.keys() - source.keys()))
    e7.save(folder / "binding.json", binding)
    if not source or not all(blocks):
        invalid = {
            m: {
                "status": "unavailable",
                "eligible": len(subset(source, m)),
                "reason": "empty source fold",
            }
            for m in ARM
        }
        e7.save(folder / "all-sealed.json", invalid)
        return invalid
    groups_ok(source, blocks)
    results = {m: fit_source(source, blocks, m, texts, folder) for m in ARM}
    e7.save(folder / "all-sealed.json", results)
    return results


def nested(rows, folds, cached, folder):
    """Reuse #50 decisions for the same-ID full-pair control without refitting."""
    groups_ok(rows, folds)
    expect(len(folds) == 5 and rows.keys() == cached.keys(), "OOF input")
    decisions = []
    for i, held in enumerate(folds):
        train = {q: r for q, r in rows.items() if q not in held}
        texts = {q: rows[q]["text"] for q in held}
        expect(all(cached[q]["fold"] == i for q in held), "reused test mismatch")
        held_results = {
            BASE: {
                "status": "sealed",
                "eligible": len(train),
                "decisions": {q: cached[q][BASE] for q in held},
            }
        }
        for method in (SUBSET, EA):
            held_results[method] = fit_source(
                train, folds[:i] + folds[i + 1 :], method, texts, folder / str(i)
            )
        decisions.append(held_results)
    e7.save(folder / "all-sealed.json", decisions)
    save_selection_table(folder, folds, decisions)
    return decisions


def paired(ids, rows, choices):
    """Join after sealing every route. Do not use target costs for dispatch."""
    expect(
        ids and set(ids) == rows.keys() == choices.keys() and len(ids) == len(rows),
        "coverage",
    )
    n = len(ids)
    expect(
        all(type(item["graph"]) is bool for item in choices.values()),
        "route must be boolean",
    )
    value = {}
    for key in ("dense", "hippo", "policy"):
        branches = [
            rows[q][
                ("hippo" if choices[q]["graph"] else "dense")
                if key == "policy"
                else key
            ]
            for q in sorted(ids)
        ]
        record = {}
        for name in ("f1", "em", "llm", "bge"):
            nums = [branch[name] for branch in branches]
            if name in ("em", "f1"):
                expect(None not in nums, "missing answer metric")
            if None in nums:
                record[name] = None
            else:
                expect(
                    all(
                        math.isfinite(x)
                        and x >= 0
                        and (x <= 1 if name in ("em", "f1") else int(x) == x)
                        for x in nums
                    ),
                    "invalid score or usage",
                )
                record[name] = math.fsum(nums) / n
        value[key] = record
    dense, hippo, policy = (value[k] for k in ("dense", "hippo", "policy"))
    p = sum(x["graph"] for x in choices.values()) / n
    value.update(
        n=n,
        share=p,
        random_at_share=(1 - p) * dense["f1"] + p * hippo["f1"],
        budget="unknown",
        price_share=None,
        random_at_cost=None,
        G=None,
        excess=None,
    )
    a, b, c = dense["llm"], hippo["llm"], policy["llm"]
    value["G_share"] = policy["f1"] - value["random_at_share"]
    value["price_fraction"] = None
    if None not in (a, b, c):
        dtotal = sum(r["dense"]["llm"] for r in rows.values())
        htotal = sum(r["hippo"]["llm"] for r in rows.values())
        total = sum(
            r["hippo" if choices[q]["graph"] else "dense"]["llm"]
            for q, r in rows.items()
        )
        value["price_fraction"] = total / htotal if htotal else None
        value.update(
            budget="within" if 5 * total <= 3 * htotal else "over", excess=c - 3 * b / 5
        )
        share = (
            (total - dtotal) / (htotal - dtotal)
            if htotal != dtotal
            else (0.5 if total == dtotal else None)
        )
        if share is not None and 0 <= share <= 1:
            random = dense["f1"] + share * (hippo["f1"] - dense["f1"])
            value.update(
                price_share=share, random_at_cost=random, G=policy["f1"] - random
            )
    return value


def score_block(rows, folds):
    by_policy = {}
    for arm in ARM:
        if any(f[arm]["status"] == "unavailable" for f in folds):
            by_policy[arm] = {"status": "unavailable"}
            continue
        all_decisions = {}
        for f in folds:
            batch = f[arm]["decisions"]
            expect(not all_decisions.keys() & batch.keys(), "duplicate held ID")
            all_decisions.update(batch)
        by_policy[arm] = paired(sorted(rows), rows, all_decisions)
    return by_policy


def read_sealed(folder, pin):
    data = e7.cost.read_json(folder / "all-sealed.json")
    expect(e7.sha(data) == pin, "snapshot mismatch")
    return data


def save_selection_table(folder, folds, policies):
    records = []
    for i, arms in enumerate(policies):
        for m, row in arms.items():
            records.append(
                dict(
                    fold=i,
                    method=m,
                    eligible=row["eligible"],
                    validation=len(folds[i]),
                    threshold=row.get("threshold"),
                    available=row.get("available_by_fold"),
                    reg=row.get("reg"),
                    feasible=row.get("attainable"),
                    status=row["status"],
                )
            )
    e7.save(folder / "thresholds.json", records)
    return records


def summary(config):
    report = e7.cost.read_json(SUMMARY / "e7-targets.json")
    expect(text_sha(SUMMARY / "e7-targets.json") == config["summary"], "summary drift")
    lines = [
        "# E7 · #51 — фиксация до проверки переноса",
        "",
        "## Сохранённый C_Ridge из #50",
        "",
        "Показаны внешние решения разработки. У каждого из пяти фолдов собственный порог.",
        "",
        "| Набор | α и порог по фолдам 0–4 | Граф, % | LLM/вопрос | BGE/вопрос | 60% H | F1, % | Случ. той же цены, % | G, п.п. |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for ds, entry in config["datasets"].items():
        d = report["datasets"][ds]["point"]
        thresholds = " · ".join(
            str(r["reg"]) + "/" + str(r["threshold"])
            for r in entry["outer_thresholds_50"]
        )

        def fmt(k, f=1):
            v = d[BASE + "." + k]
            return "—" if v is None else f"{v * f:.2f}"

        lines.append(
            f"| {ds} | {thresholds} | {fmt('share', 100)} | {fmt('llm')} | {fmt('bge')} | {0.6 * d['hippo.llm']:.2f} | {fmt('f1', 100)} | {fmt('random_cost_f1', 100)} | {fmt('G', 100)} |"
        )
    lines += [
        "",
        "## Перенос · ожидается согласование",
        "",
        "Численные пороги источников будут выбраны отдельно. Прочерки обозначают отсутствие измерения.",
        "",
        "| Источник → приёмник | Метод | Порог | N оценки | Граф, % | LLM | BGE | 60% H | Бюджет | F1 | Случ. той же цены | G |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|",
    ]
    for src, dst in config["directions"]:
        for name in ARM:
            lines.append(
                f"| {src} → {dst} | {name} | — | — | — | — | — | — | ожидается решение | — | — | — |"
            )
    lines += [
        "",
        "Метки, тексты и списки ID хранятся локально. SHA и версии см. [план](e7-ablation-plan.json). Порог на принимающей стороне не корректируется.",
        "",
    ]
    return "\n".join(lines)


def frozen_table(routes, snapshot_hash, outcomes):
    """Accessible only after the private routes were sealed. No optimization here."""
    verify = e7.sha(routes)
    expect(verify == snapshot_hash and set(routes) == set(ARM), "seal differs")
    stats = {}
    for arm, result in routes.items():
        if result["status"] == "unavailable":
            stats[arm] = {"status": "unavailable", "eligible": result["eligible"]}
            continue
        expect(result["status"] == "sealed", "missing release")
        threshold = result["threshold"]
        decisions = result["decisions"]
        expected = route({q: row["score"] for q, row in decisions.items()}, threshold)
        expect(expected == decisions, "threshold changed")
        stats[arm] = dict(
            status="evaluated",
            reg=result["reg"],
            threshold=threshold,
            training=result["eligible"],
            source_feasible=result["attainable"],
            model=result["frozen"],
            **paired(sorted(outcomes), outcomes, decisions),
        )
    return stats


def report_transfer(path, artifact_sha, target):
    """Rows are loaded only after the sealed file passes the approved SHA."""
    frozen = read_sealed(path, artifact_sha)
    expect(
        set(frozen) == set(ARM)
        and all(v["status"] in ("unavailable", "sealed") for v in frozen.values()),
        "seal all methods",
    )
    for arm, model in frozen.items():
        if model["status"] == "unavailable":
            continue
        trained = e7.cost.read_json(path / arm / "frozen.json")
        expect(
            e7.sha(trained) == model["frozen"]
            and trained["selection"]["threshold"] == model["threshold"]
            and trained["selection"]["reg"] == model["reg"]
            and trained["target_text_sha"]
            == e7.sha({q: v["text"] for q, v in target.items()}),
            "model or text changed",
        )
        expect(
            e7.cost.read_json(path / arm / "decisions.json") == model["decisions"],
            "decisions changed",
        )
    return frozen_table(frozen, artifact_sha, target)


def intervals(rows, policies, components, replicates=10000):
    """All policies see the same ID draws. G is recomputed for every draw."""
    import numpy as np

    expect(bool(policies) and replicates > 0, "empty policy list")
    ids = sorted(rows)
    number = {q: i for i, q in enumerate(ids)}
    expect(
        all(components) and sorted(q for g in components for q in g) == ids, "partition"
    )
    groups = [[number[q] for q in g] for g in components]
    samples = {}
    for arm, predictions in policies.items():
        paired(ids, rows, predictions)
        repeated = {q: {key: predictions[q] for key in e7.GRID} for q in ids}
        cols = e7.features(rows, repeated)
        rng = np.random.Generator(np.random.PCG64(42))
        draws = e7.resample(cols, groups, rng, replicates)
        samples[arm] = {
            k: draws[BASE + "." + k] for k in ("f1", "llm", "G", "em", "share")
        }
    result = {
        name: {k: e7.interval(v) for k, v in values.items()}
        for name, values in samples.items()
    }
    for left, right in ((SUBSET, BASE), (EA, SUBSET), (BASE, EA)):
        if left in samples and right in samples:
            result[left + "-" + right] = {
                k: e7.interval(v - samples[right][k]) for k, v in samples[left].items()
            }
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--snapshot", type=Path, required=True)
    p.add_argument("--table", type=Path)
    args = p.parse_args(argv)
    config = e7.cost.read_json(SUMMARY / "e7-ablation-plan.json")
    state = preflight(args.snapshot, config)
    if args.table:
        expect(
            args.table.suffix.lower() == ".md"
            and not args.table.resolve().is_relative_to(args.snapshot.resolve()),
            "report path",
        )
        with args.table.open("xb") as stream:
            stream.write(summary(config).encode())
    print(e7.canonical(state).decode())


if __name__ == "__main__":
    main()
