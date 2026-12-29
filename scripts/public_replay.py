"""Render public E6/E7 aggregates in a fresh directory, without fitting or inference."""

import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SUMMARY = ROOT / "results/summary"
LINEAGE_SHA = "864fc8cf4f42bdf64d3712362a3d3422d145f7eb48686cef0d80add8388c8810"
CURRENT = {
    f"{folder}/{name}.{suffix}"
    for folder, suffix, names in [
        (
            "results/summary",
            "json",
            "routing-cost e6-cascade e6-ner e6-oracle e7-targets",
        ),
        ("scripts", "py", "routing_cost e6_cascade e6_oracle e7_targets"),
    ]
    for name in names.split()
}
# Public inputs from #65 at 8571234. The private decisions are outside this check.
TRANSFER = {
    "e7-study-lock.json": "ed9ea5baef48c8514aa63ad5e2b9f4735848de1e499c0e7deeb80a608f597ef4",
    "e7-ablation-plan.json": "4adcd0f08ba27fcb575e8999f5a235e5a0d9fd62919d77b08ad065d11bacd53d",
    "e7-transfer-paired.json": "d186e977b732ffcaa0c97e7fe02632dcc061b41f0e74a3626d74bb988fb8bd92",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verified(path, expected):
    raw = path.read_bytes()
    if path.suffix == ".py":
        raw = raw.replace(b"\r\n", b"\n")
    if digest(raw) != expected:
        raise ValueError(f"SHA-256 mismatch: {path.name}")
    return raw


def inputs():
    raw = (SUMMARY / "e7-replay-pins.json").read_bytes()
    pins = json.loads(raw)
    if set(pins["current"]) != CURRENT:
        raise ValueError("unexpected current manifest")
    if digest(raw) != LINEAGE_SHA:
        raise ValueError("SHA-256 mismatch: e7-replay-pins.json")
    reports = {}
    for name, expected in pins["current"].items():
        raw = verified(ROOT / name, expected)
        if name.endswith(".json"):
            reports[Path(name).stem] = json.loads(raw)
    if reports["e7-targets"]["snapshot_sha256"] != pins["training_snapshot"]:
        raise ValueError("snapshot mismatch")
    return reports


def transfer(out, figures, data):
    from scripts import e7_ablation_study, e7_locked, e7_transfer_plot, router_ablation

    paired = data["e7-transfer-paired.json"]
    if paired["lock_sha256"] != TRANSFER["e7-study-lock.json"]:
        raise ValueError("transfer lock mismatch")
    plan = data["e7-ablation-plan.json"]
    keys = [f"{src}-to-{dst}" for src, dst in plan["directions"]] + list(
        plan["datasets"]
    )
    sections = {key: paired["sections"][key] for key in keys}
    r = router_ablation
    contrasts = ((r.SUBSET, r.BASE), (r.EA, r.SUBSET), (r.BASE, r.EA))
    for section in sections.values():
        values = section["paired"]
        section["paired"] = {k: values[k] for k in (f"{a}-{b}" for a, b in contrasts)}
    text = e7_ablation_study.report("# E7 · 300 + 300 · tuning", sections)
    text += e7_locked.settings_table(sections)
    (out / "e7-transfer-paired.md").write_bytes(text.encode())
    settings = router_ablation.summary(plan)
    (out / "e7-transfer.md").write_bytes(settings.encode())
    if figures:
        e7_transfer_plot.draw(
            paired, SUMMARY / "e7-study-lock.json", out / "e7-transfer-paired.png"
        )


def render(out, reports, figures):
    from scripts import e6_cascade, e6_oracle, e7_targets

    baseline = reports["e6-cascade"]
    # JSON publication sorts keys. Restore the display order used before serialization.
    baseline["datasets"] = {ds: baseline["datasets"][ds] for ds in e6_cascade.FOLD_PINS}
    order = (
        "dense",
        "hippo",
        "fixed_crossfit",
        "e6_crossfit",
        "random_equal_share",
        "random_equal_cost",
    )
    for row in baseline["datasets"].values():
        if set(row["policies"]) != set(order):
            raise ValueError("unexpected E6 policies")
        row["policies"] = {name: row["policies"][name] for name in order}
    ner = reports["e6-ner"]
    e6_oracle.measured(
        SUMMARY / "e6-ner.json", (SUMMARY / "e6-cascade.json").read_bytes()
    )
    e6_cascade.write_table(baseline, out / "e6-cascade.md", ner=ner)
    targets = reports["e7-targets"]
    blocks = targets["datasets"]
    blocks["macro"] = blocks.pop("macro")
    (out / "e7-targets.public.md").write_bytes(e7_targets.markdown(targets).encode())
    if figures:
        e6_cascade.plot(baseline, out / "e6-cascade.png", ner=ner)
        e6_oracle.plot(reports["e6-oracle"], out / "e6-oracle.png")
        e7_targets.plot(targets, out / "e7-targets.png")


def compare(path):
    actual = path.read_bytes()
    partial = path.name == "e7-targets.public.md"
    reference = SUMMARY / ("e7-targets.md" if partial else path.name)
    expected = reference.read_bytes()
    if path.suffix == ".md":
        expected = expected.replace(b"\r\n", b"\n")
    if partial:
        marker = b"\n### Shared supporting passages across training and validation\n"
        expected, found, _ = expected.partition(marker)
        if not found:
            raise ValueError("missing E7 overlap boundary")
    status = "PREFIX" if partial else "OK"
    if actual != expected:
        status = "DIFF"
    print(status, path.name, digest(actual), "expected", digest(expected))
    return actual == expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--tables-only", action="store_true")
    parser.add_argument("--transfer", action="store_true", help="also require PR #65")
    args = parser.parse_args()
    out = args.out.resolve()
    if out.is_relative_to(ROOT) or any(
        parent.exists() and parent.samefile(ROOT) for parent in out.parents
    ):
        parser.error("choose a new directory outside the checkout")
    reports = inputs()
    print(f"SHA-256 current: {len(CURRENT)}/{len(CURRENT)}")
    if args.transfer:
        data = {
            name: json.loads(verified(SUMMARY / name, h))
            for name, h in TRANSFER.items()
        }
        print("SHA-256 #65: 3/3")
    out.mkdir(mode=0o700)
    if not args.tables_only:
        import matplotlib

        matplotlib.use("Agg")
        matplotlib.rcdefaults()
    render(out, reports, not args.tables_only)
    if args.transfer:
        transfer(out, not args.tables_only, data)
    expected = {"e6-cascade.md", "e7-targets.public.md"}
    if not args.tables_only:
        expected.update(("e6-cascade.png", "e6-oracle.png", "e7-targets.png"))
    if args.transfer:
        expected.update(("e7-transfer.md", "e7-transfer-paired.md"))
        if not args.tables_only:
            expected.add("e7-transfer-paired.png")
    if {path.name for path in out.iterdir()} != expected:
        raise ValueError("missing or extra output")
    matches = [compare(out / name) for name in sorted(expected)]
    print("SKIP E7 overlap: private support.json and predictions.json required")
    return 0 if all(matches) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, ImportError) as exc:
        sys.exit(f"Replay failed: {exc}")
