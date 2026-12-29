"""Three-arm analysis and a fully invented rehearsal. Never read a receiving split."""

import argparse
from pathlib import Path
import socket
import time
import tracemalloc

from scripts import router_ablation as router

e7 = router.e7


def contrast_table(rows, routes, components, replicates=10000):
    """Require full paired coverage and resample the same blocks for every policy."""
    router.expect(set(routes) == set(router.ARM), "missing arm")
    output = {}
    usable = {}
    for key, model in routes.items():
        if model["status"] == "unavailable":
            output[key] = {"status": "unavailable"}
            continue
        router.expect(model["status"] == "sealed", "unsealed")
        batch = model["decisions"]
        stats = router.paired(sorted(rows), rows, batch)
        output[key] = dict(status="evaluated", **stats)
        if stats["budget"] != "unknown":
            usable[key] = batch
    uncertainty = {}
    if usable:
        for name, parts in (
            ("questions", [[i] for i in sorted(rows)]),
            ("support", components),
        ):
            uncertainty[name] = router.intervals(rows, usable, parts, replicates)
    differences = {}
    for first, second in (
        (router.SUBSET, router.BASE),
        (router.EA, router.SUBSET),
        (router.BASE, router.EA),
    ):
        x, y = output[first], output[second]
        if x["status"] != "evaluated" or y["status"] != "evaluated":
            continue
        values = {}
        for k in ("em", "f1", "llm", "bge"):
            u, v = x["policy"][k], y["policy"][k]
            values[k] = None if None in (u, v) else u - v
        for k in ("G", "share"):
            values[k] = None if None in (x[k], y[k]) else x[k] - y[k]
        differences[first + "-" + second] = values
    return dict(
        point=output,
        paired=differences,
        intervals=uncertainty,
        n=len(rows),
        replicates=replicates,
        seed=42,
    )


def join_nested(folder, pin, rows, components, replicates=10000):
    blocks = router.read_sealed(folder, pin)
    router.expect(len(blocks) == 5, "missing held fold")
    policies = {}
    for policy in router.ARM:
        if any(b[policy]["status"] == "unavailable" for b in blocks):
            policies[policy] = {"status": "unavailable"}
            continue
        choices = {}
        for part in blocks:
            record = part[policy]
            router.expect(record["status"] == "sealed", "unsealed")
            one = record["decisions"]
            router.restore_choice(
                {"choice": record, "attainable": record["attainable"]}, one
            )
            router.expect(not choices.keys() & one.keys(), "duplicate prediction")
            choices.update(one)
        policies[policy] = {"status": "sealed", "decisions": choices}
    return contrast_table(rows, policies, components, replicates)


def join_direction(folder, pin, target, components, replicates=10000):
    rows = router.report_transfer(folder, pin, target)
    choices = router.read_sealed(folder, pin)
    report = contrast_table(target, choices, components, replicates)
    for policy, status in rows.items():
        if status["status"] == "evaluated":
            router.expect(
                all(status[k] == v for k, v in report["point"][policy].items()),
                "transfer reconciliation",
            )
    report["settings"] = rows
    return report


def display(x, scale=1):
    return "—" if x is None else f"{scale * x:.3f}"


def report(title, sections):
    lines = [
        title,
        "",
        "| Block | Policy | Source threshold | N | EM % | F1 % | Graph % | LLM | BGE | 60% H | Status | Random same share % | Random same cost % | G pp |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|",
    ]
    for block, entry in sections.items():
        for arm, point in entry["point"].items():
            if point["status"] == "unavailable":
                lines.append(
                    f"| {block} | {arm} | — | — | — | — | — | — | — | — | unavailable | — | — | — |"
                )
                continue
            rule = entry.get("settings", {}).get(arm)
            threshold = str(rule["threshold"]) if rule else "per fold"
            s = point["policy"]
            data = [
                block,
                arm,
                threshold,
                str(point["n"]),
                display(s["em"], 100),
                display(s["f1"], 100),
                display(point["share"], 100),
                display(s["llm"]),
                display(s["bge"]),
                display(point["budget_llm"]),
                point["budget"],
                display(point["random_at_share"], 100),
                display(point["random_at_cost"], 100),
                display(point["G"], 100),
            ]
            lines.append("| " + " | ".join(data) + " |")
    lines += [
        "",
        "| Block | Paired contrast | F1 pp | ID 95% | Support 95% | LLM | ΔG pp |",
        "|---|---|---:|---|---|---:|---:|",
    ]
    for block, entry in sections.items():
        for name, metrics in entry["paired"].items():
            cis = []
            for kind in ("questions", "support"):
                v = entry["intervals"].get(kind, {}).get(name, {}).get("f1", {})
                cis.append(
                    "…"
                    if not v.get("ci95")
                    else ", ".join(display(z, 100) for z in v["ci95"])
                )
            fields = [
                block,
                name,
                display(metrics["f1"], 100),
                *cis,
                display(metrics["llm"]),
                display(metrics["G"], 100),
            ]
            lines.append("| " + " | ".join(fields) + " |")
    return "\n".join([*lines, ""])


def invented(label):
    """Only intended for testing. No data-file arguments or public outcomes."""
    router.expect(label in ("toy-red", "toy-blue"), "fixture")
    rows = {}
    for i in range(30):
        easy = i % 3 == 0
        hard = i % 3 == 1
        family = "simple" if easy else "graph" if hard else "neutral"
        q = label + str(i)

        def outcome(is_graph, correct):
            return {
                "f1": float(correct) if i % 3 != 2 else (0.25 if is_graph else 0.50),
                "em": int(correct),
                "llm": (500 if is_graph else 95) + i,
                "bge": 11 + 2 * is_graph,
                "recall": float(correct),
            }

        rows[q] = {
            "text": f"{label} {family} signal {i} sample",
            "dense": outcome(False, easy),
            "hippo": outcome(True, hard),
        }
        rows[q]["targets"] = e7.targets(rows[q])
    folds = e7.e6.frozen_folds({q: r["text"] for q, r in rows.items()})
    return rows, folds


def rehearse(folder, replicates=10000):
    """No option reads any dataset or changes the main method."""
    from importlib.metadata import version
    import platform
    import warnings
    from sklearn.exceptions import ConvergenceWarning

    warnings.filterwarnings("error", category=ConvergenceWarning)
    expect = router.expect
    expect(
        not folder.exists() and ".cache" in folder.resolve().parts,
        "fresh private rehearsal folder",
    )
    folder.mkdir(parents=True)
    start = time.process_time()
    tracemalloc.start()
    try:
        invented_rows = {key: invented(key) for key in ("toy-red", "toy-blue")}
        data = {}
        for key, (rows, folds) in invented_rows.items():
            local = folder / key
            cached = {}
            selections = []
            for i, held in enumerate(folds):
                branch = local / "mock50" / str(i)
                trained = {q: r for q, r in rows.items() if q not in held}
                choices = router.fit_source(
                    trained,
                    folds[:i] + folds[i + 1 :],
                    router.BASE,
                    {q: rows[q]["text"] for q in held},
                    branch,
                )
                expect(choices["status"] == "sealed", "synthetic baseline")
                selections.append(
                    e7.cost.read_json(branch / router.BASE / "selection.json")
                )
                cached.update(
                    {
                        q: dict(fold=i, C_Ridge=dec)
                        for q, dec in choices["decisions"].items()
                    }
                )
            runs = router.nested(
                rows, folds, cached, local / "nested", selections=selections
            )
            pin = e7.sha(runs)
            e7.save(local / "source-record.json", dict(seal=pin, choices=selections))
            data[key] = join_nested(
                local / "nested", pin, rows, [[q] for q in sorted(rows)], replicates
            )
        # No target metrics are passed to prepare_direction.
        for a, z in (("toy-red", "toy-blue"), ("toy-blue", "toy-red")):
            rows, folds = invented_rows[a]
            held = invented_rows[z][0]
            lab = folder / (a + "-to-" + z)
            digest = e7.sha(held)
            decisions = router.prepare_direction(
                rows,
                folds,
                {q: r["text"] for q, r in held.items()},
                lab,
                pairs_sha256=digest,
            )
            sealed = e7.sha(decisions)
            branch = folder / (a + "-to-" + z + ".pin.json")
            e7.save(branch, dict(routes=sealed, expected=digest))
            pin = e7.cost.read_json(branch)["routes"]
            data[a + "->" + z] = join_direction(
                lab, pin, held, [[q] for q in sorted(held)], replicates
            )
        e7.save(folder / "comparison.json", data)
        table = report("# SYNTHETIC ONLY · no public benchmark", data)
        with (folder / "comparison.md").open("xb") as out:
            out.write(table.encode())
        meta = dict(
            cpu_seconds=time.process_time() - start,
            python_bytes=tracemalloc.get_traced_memory()[1],
            seed=42,
            real_data=False,
            model_requests=0,
            training_versions={
                m: version(m)
                for m in ("scikit-learn", "numpy", "scipy", "threadpoolctl", "joblib")
            },
            python=platform.python_version(),
            table=e7.sha(table),
        )
        e7.save(folder / "timing.json", meta)
    finally:
        tracemalloc.stop()
    return meta


def main(argv=None):
    def no_network(*a, **kw):
        raise AssertionError("offline")

    socket.socket.connect = socket.socket.connect_ex = socket.getaddrinfo = no_network
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--synthetic", type=Path, required=True)
    args = p.parse_args(argv)
    print(e7.canonical(rehearse(args.synthetic)).decode())


if __name__ == "__main__":
    main()
