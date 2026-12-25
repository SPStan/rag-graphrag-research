"""#51: private offline fit and subsequent replay with an external commitment."""

from pathlib import Path
import argparse
from importlib.metadata import version
import platform
import socket

from scripts import router_ablation as r, e7_ablation_study as study

e7 = r.e7
read = e7.cost.read_json
check = r.expect
PLAN = r.SUMMARY / "e7-ablation-plan.json"
PLAN_SHA = "f7a390a52d53234eda8a2f1bd6eeefe2b84bf6263c9eac8007150424ec77aee0"
PLAN_CONFIG_SHA = "df91dbb0200f7265d7e51ffcb6d8c1fbd0ea55581237630b30f6d0b90d1a75d0"
PROOF = r.SUMMARY / "e7-study-lock.json"


def runtime(config):
    check(
        platform.python_version() == config["versions_train"]["python"]
        and {k: version(k) for k in config["versions"]} == config["versions"],
        "runtime versions changed",
    )
    return dict(
        python=platform.python_version(),
        packages=config["versions"],
        seed=config["seed"],
    )


def authenticated(folder, pins, name):
    check(name in pins and not (folder / name).is_symlink(), "unapproved input")
    return read(folder / name, pins[name])


def authenticate(folder):
    check(r.text_sha(PLAN) == PLAN_SHA, "unapproved configuration")
    config = read(PLAN)
    check(e7.sha(config) == PLAN_CONFIG_SHA, "changed configuration")
    r.preflight(folder, config)
    env = runtime(config)
    manifest = read(folder / "sealed-run.json")
    check(e7.sha(manifest) == config["seal"], "changed manifest")
    pins = manifest["files"]

    def load(name):
        return authenticated(folder, pins, name)

    check(
        load("config.json") == read(r.SUMMARY / "e7-targets.json")["config"],
        "input configuration",
    )
    for name in pins:
        check(
            not Path(name).is_absolute()
            and ".." not in Path(name).parts
            and (folder / name).resolve().is_relative_to(folder.resolve())
            and r.file_sha(folder / name) == pins[name],
            "unauthenticated #50 artifact",
        )
    verified = {}
    for name, entry in config["datasets"].items():
        rows, folds, support = [
            load(name + "/" + file + ".json") for file in ("pairs", "folds", "support")
        ]
        check(
            e7.sha(rows) == r.outcome_pin(config, name)
            and e7.e6.digest(folds) == entry["folds"],
            "pairs or folds drift",
        )
        r.groups_ok(rows, folds)
        check(
            support.keys() == rows.keys()
            and all(v["targets"] == e7.targets(v) for v in rows.values()),
            "support or label drift",
        )
        components = e7.components(support)
        verified[name] = (rows, folds, components)
    return config, env, verified


def inventory(private):
    check(private.is_dir() and not private.is_symlink(), "invalid private output")
    check(not any(p.is_symlink() for p in private.rglob("*")), "artifact alias")

    return {
        f.relative_to(private).as_posix(): r.file_sha(f)
        for f in sorted(private.rglob("*.json"))
    }


def binding(config, env, sets, private):
    return dict(
        plan=r.text_sha(PLAN),
        snapshot=config["seal"],
        versions=env,
        code={
            n: r.text_sha(Path(__file__).parent / n)
            for n in (*config["code"], "e7_locked.py")
        },
        sources={
            ds: dict(
                pairs=e7.sha(rows), folds=e7.sha(groups), support_groups=e7.sha(parts)
            )
            for ds, (rows, groups, parts) in sets.items()
        },
        artifacts=e7.sha(inventory(private)),
        decisions={
            path.parent.name: e7.sha(read(path))
            for path in sorted(private.glob("*/all-sealed.json"))
        },
        directions=config["directions"],
        replicates=10000,
    )


def freeze(snapshot, private, lock):
    from sklearn.exceptions import ConvergenceWarning
    import warnings

    warnings.filterwarnings("error", category=ConvergenceWarning)
    check(
        not private.exists()
        and not lock.exists()
        and ".cache" in private.resolve().parts,
        "new private folder required",
    )
    config, env, sets = authenticate(snapshot)
    for a, b in config["directions"]:
        src, folds, _ = sets[a]
        texts = {q: x["text"] for q, x in sets[b][0].items()}
        r.prepare_direction(
            src,
            folds,
            texts,
            private / (a + "-to-" + b),
            pairs_sha256=r.outcome_pin(config, b),
        )
    for ds, (rows, folds, _) in sets.items():
        predictions, settings = r.saved_control(snapshot, ds, config)
        r.nested(rows, folds, predictions, private / ds, selections=settings)
    # Include all model files, inner fits, decisions and selection tables in one root.
    record = binding(config, env, sets, private)
    check(
        set(record["decisions"])
        == set(sets) | {a + "-to-" + b for a, b in config["directions"]},
        "both directions and OOF required",
    )
    for key in record["decisions"]:
        for file in (private / key).glob("*/frozen.json"):
            check(
                e7.sha(read(file))
                == read(file.parent.parent / "all-sealed.json")[file.parent.name][
                    "frozen"
                ],
                "model changed before locking",
            )
    e7.save(lock, record)
    print("Both directions sealed", r.text_sha(lock))


def diagnostics(snapshot, ds, config, rows, components):
    """Read only stored #50 A/C routes for the secondary label/model controls."""
    cache, _ = r.saved_control(snapshot, ds, config)
    routes = {
        name: {q: item[name] for q, item in cache.items()}
        for name in ("A_Ridge", r.ARM[r.EA], r.BASE)
    }
    contrasts = [(r.ARM[r.EA], "A_Ridge"), ("A_Ridge", r.BASE)]
    point = {
        name: r.paired(sorted(rows), rows, policy) for name, policy in routes.items()
    }
    history = read(r.SUMMARY / "e7-targets.json")["datasets"][ds]["point"]
    for name, stats in point.items():
        for k in ("em", "f1", "llm", "bge"):
            check(
                abs(stats["policy"][k] - history[name + "." + k]) < 1e-9,
                "control discrepancy",
            )
    draws = {}
    for name, partition in [
        ("questions", [[q] for q in sorted(rows)]),
        ("support", components),
    ]:
        ci = r.intervals(rows, routes, partition, contrasts=contrasts)
        draws[name] = {a + "-" + b: ci[a + "-" + b] for a, b in contrasts}
    return dict(point=point, intervals=draws)


def grade(snapshot, private, lock, digest, out):
    check(r.text_sha(lock) == digest, "external lock digest")
    expected = read(lock)
    check(r.text_sha(lock) == digest and read(lock) == expected, "lock content changed")
    config, env, sets = authenticate(snapshot)
    check(
        binding(config, env, sets, private) == expected, "source or decisions changed"
    )
    sections = {}
    for key, ds, join in [
        (a + "-to-" + b, b, study.join_direction) for a, b in config["directions"]
    ] + [(d, d, study.join_nested) for d in sets]:
        rows, _, components = sets[ds]
        path = private / key

        sections[key] = join(path, expected["decisions"][key], rows, components)
    check(binding(config, env, sets, private) == expected, "modified while evaluating")
    controls = {
        ds: diagnostics(snapshot, ds, config, rows, parts)
        for ds, (rows, _, parts) in sets.items()
    }
    result = dict(
        lock_sha256=digest, sections=sections, controls_50=controls, model_requests=0
    )
    e7.save(out.with_suffix(".json"), result)
    content = study.report("# E7 · 300 + 300 · tuning", sections)
    content += settings_table(sections)
    with out.with_suffix(".md").open("xb") as stream:
        stream.write(content.encode("utf8"))


def settings_table(sections):
    lines = [
        "",
        "## Frozen source settings and receiver budget",
        "",
        "| Direction | Arm | Examples | Regularization | Source threshold | Source feasible | Price / H | LLM minus limit |",
        "|---|---|---:|---:|---:|---|---:|---:|",
    ]
    for key, section in sections.items():
        for arm, row in section.get("settings", {}).items():
            if row["status"] != "evaluated":
                continue
            lines.append(
                f"| {key} | {arm} | {row['training']} | {row['reg']} | {row['threshold']} | {row['source_feasible']} | {study.display(row['price_fraction'], 100)}% | {study.display(row['excess'])} |"
            )
    return "\n".join([*lines, ""])


def main(argv=None):
    def offline(*args, **kwargs):
        raise RuntimeError("network disabled")

    socket.socket.connect = socket.socket.connect_ex = socket.getaddrinfo = offline
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "freeze", "grade"])
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--private", type=Path)
    parser.add_argument("--lock", type=Path, default=PROOF)
    parser.add_argument("--sha")
    parser.add_argument("--output", type=Path)
    a = parser.parse_args(argv)
    if a.action == "check":
        print(authenticate(a.snapshot)[1])
        return
    check(read(PLAN)["transfer"] == "source-locked", "authorization required")
    if a.private is None:
        parser.error("private directory required")
    check(
        ".cache" in a.private.resolve().parts and not a.private.is_symlink(),
        "private output only",
    )
    e7.e6.protect_tree(a.snapshot, a.private, a.lock)
    e7.e6.protect_tree(a.private, a.lock)
    if a.action == "freeze":
        check(not a.output and not a.sha, "no evaluation during fitting")
        freeze(a.snapshot, a.private, a.lock)
        return
    if a.output is None or not a.sha:
        parser.error("external SHA and output required")
    files = [a.output.with_suffix(s) for s in (".json", ".md")]
    for root in (a.snapshot, a.private, a.lock):
        e7.e6.protect_tree(root, *files)
    e7.e6.validate_outputs(*files)
    grade(a.snapshot, a.private, a.lock, a.sha, a.output)


if __name__ == "__main__":
    main()
