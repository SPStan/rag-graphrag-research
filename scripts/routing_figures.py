"""Rebuild trade-offs and sensitivity plots from the archived development reports."""

import argparse
import csv
import hashlib
from pathlib import Path

from scripts import routing_cost as cost

SUMMARY = cost.ROOT / "results/summary"
NAMES = {"musique": "MuSiQue", "hotpotqa": "HotpotQA"}
CSV_PIN = "9966d12e3390bf292fceb978509d7f2b3aef0dedc4d0c6dd6e2dbadeb62fcfc4"
E7_PIN = "7c5c8e0754c16a038e12e2751e6db186a3d7d68b21165bb1615e288bfa9de358"
PAIRED = "d186e977b732ffcaa0c97e7fe02632dcc061b41f0e74a3626d74bb988fb8bd92"

DATASETS = ("musique", "hotpotqa")
LABELS = {
    "dense": "Dense",
    "hippo": "Hippo",
    "A_Ridge": "A",
    "B_Ridge": "B",
    "C_Ridge": "C",
    "NER": "NER",
    "e6_crossfit": "E6",
}
INK = "#18334a"
TEAL = "#006f68"
RUST = "#b64922"
GREY = "#627389"


def archived_panels(*, include_study=False):
    """Read only the ready-index rows. Recompute all other costs from E4."""
    data = (SUMMARY / "routing54/costs.csv").read_text(encoding="utf8")
    if hashlib.sha256(data.encode()).hexdigest() != CSV_PIN:
        raise ValueError("routing54 CSV drift")
    panels = {ds: {} for ds in DATASETS}
    for row in csv.DictReader(data.splitlines()):
        if row["questions"] != "ready":
            continue
        if not include_study and row["policy"] in {"C_Ridge_EM", "EA_logit_EM"}:
            continue
        share = float(row["graph_share"])
        methods = frozenset(
            key for key, p in (("dense", 1 - share), ("hipporag2", share)) if p > 0
        )
        if row["llm_complete"] != "True" or row["bge_complete"] != "True":
            raise ValueError("incomplete query cost")
        panels[row["dataset"]][row["policy"]] = cost.Estimate(
            float(row["em"]),
            float(row["f1"]),
            share,
            cost.Cost(
                cost.Tokens(float(row["llm_known"])),
                cost.Tokens(float(row["bge_known"])),
            ),
            methods,
        )
    return panels


def frontier(points):
    """Non-dominated outcomes at observed prices, with tied prices reduced first."""
    best = float("-inf")
    for price, quality in sorted(points, key=lambda item: (item[0], -item[1])):
        if quality > best:
            best = quality
            yield price, quality


def costs(ds, rows, e4):
    ids, bills = cost.read_index_costs(ds, e4)
    efficient = set(frontier((r.query.llm.value, r.f1) for r in rows.values()))
    for name, row in rows.items():
        for n in (None, *cost.LIFETIMES):
            tokens = row.query if n is None else cost.amortize(row, ids, bills, n)
            yield {
                "dataset": ds,
                "policy": name,
                "questions": "ready" if n is None else n,
                "pareto_ready_only": (row.query.llm.value, row.f1) in efficient
                if n is None
                else "",
                "f1": row.f1,
                "em": row.em,
                "graph_share": row.graph_share,
                "llm_known": tokens.llm.known,
                "llm_complete": tokens.llm.complete,
                "bge_known": tokens.bge.known,
                "bge_complete": tokens.bge.complete,
            }


def finish(fig, path):
    from matplotlib import pyplot as plt

    fig.savefig(
        path.with_suffix(".pdf"), metadata={"CreationDate": None}, bbox_inches="tight"
    )
    fig.savefig(path.with_suffix(".png"), dpi=185, bbox_inches="tight")
    plt.close(fig)


def tradeoff(panels, output):
    from matplotlib import pyplot as plt
    from matplotlib import patheffects
    from matplotlib.lines import Line2D

    fig, axes = plt.subplots(1, 2, figsize=(10.8, 4.8))
    offsets = {
        "musique": {
            "dense": (0, -13),
            "hippo": (-37, 5),
            "A_Ridge": (-24, -3),
            "B_Ridge": (-15, 2),
            "C_Ridge": (8, 3),
            "NER": (7, -7),
            "e6_crossfit": (-21, -9),
        },
        "hotpotqa": {
            "dense": (7, -13),
            "hippo": (-40, 5),
            "A_Ridge": (-21, 0),
            "B_Ridge": (8, 10),
            "C_Ridge": (-11, -15),
            "NER": (6, -10),
            "e6_crossfit": (-26, -12),
        },
    }
    for ax, ds in zip(axes, DATASETS, strict=True):
        policies = panels[ds]
        hippo = policies["hippo"]
        points = {
            k: (
                100 * policies[k].query.llm.value / hippo.query.llm.value,
                100 * policies[k].f1 / hippo.f1,
            )
            for k in LABELS
        }
        ymin = 78 if ds == "musique" else 89
        ax.set(
            xlim=(26, 105),
            ylim=(ymin, 102),
            xticks=[30, 45, 60, 75, 90, 100],
            yticks=[80, 85, 90, 95, 100] if ds == "musique" else [90, 92, 95, 97, 100],
        )
        ax.fill_between([26, 60], 95, 102, color="#d6eee2", zorder=0)
        ax.text(29, 100.25, "95/60", color=TEAL, weight="bold", va="center")
        ax.axvline(60, color=TEAL, lw=0.85, ls=":")
        ax.axhline(95, color=TEAL, lw=0.85, ls=":")
        ax.plot(
            *zip(points["dense"], points["hippo"]),
            color=GREY,
            lw=1.6,
            ls="--",
            zorder=1,
        )
        ax.step(
            *zip(*frontier(points.values())),
            where="post",
            lw=1.6,
            color="#7b9aaa",
            zorder=2,
        )
        for name, coords in points.items():
            color = RUST if name == "C_Ridge" else TEAL if name == "B_Ridge" else INK
            ax.scatter(
                *coords,
                s=72 if name == "C_Ridge" else 42,
                facecolors=color,
                edgecolors="white",
                linewidths=0.9,
                zorder=3,
                marker="D" if name == "C_Ridge" else "o",
            )
            ax.annotate(
                LABELS[name],
                coords,
                xytext=offsets[ds][name],
                textcoords="offset points",
                color=color,
                weight="bold",
                fontsize=10,
                path_effects=[patheffects.withStroke(linewidth=3, foreground="white")],
            )
        ax.set_title(NAMES[ds], loc="left", pad=11, weight="bold")
        ax.set_xlabel("LLM tokens per question (% of Hippo)")
    axes[0].set_ylabel("Answer F1 (% of Hippo)")
    fig.legend(
        [
            Line2D([], [], color="#7b9aaa", drawstyle="steps-post"),
            Line2D([], [], color=GREY, ls="--"),
        ],
        [
            "Best observed F1 under each budget (seven rules shown)",
            "Expected random mixture",
        ],
        ncol=2,
        loc="lower center",
        frameon=False,
        fontsize=10,
    )
    fig.tight_layout(rect=(0, 0.08, 1, 1))
    finish(fig, output / "frontier")


def spend_columns(base, section, transfer):
    """LLM tokens for the first rule, its comparator and the 60% limit."""
    cap = 0.6 * base["hippo.llm"]
    c = base["C_Ridge.llm"]
    restricted = section["C_Ridge_EM"]["policy"]["llm"]
    ea = section["EA_logit_EM"]["policy"]["llm"]
    moved = transfer["C_Ridge"]["policy"]["llm"]
    return cap, [
        (c, base["A_Ridge.llm"]),
        (c, c),
        (restricted, c),
        (ea, restricted),
        (moved, moved),
    ]


def contrasts(data, output):
    from matplotlib import pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(14, 5.1), sharex=True, sharey=True)
    for ax, ds in zip(axes, DATASETS, strict=True):
        base = data["e7-targets"]["datasets"][ds]
        section = data["study"][ds]
        source = "hotpotqa" if ds == "musique" else "musique"
        transfer = data["study"][source + "-to-" + ds]
        values = []
        for key in ("C-A.f1", "C_Ridge.G"):
            values.append((base["point"][key], base["id"][key], base["support"][key]))
        for key in ("C_Ridge_EM-C_Ridge", "EA_logit_EM-C_Ridge_EM"):
            values.append(
                (
                    section["paired"][key]["f1"],
                    section["intervals"]["questions"][key]["f1"],
                    section["intervals"]["support"][key]["f1"],
                )
            )
        values.append(
            (
                transfer["point"]["C_Ridge"]["G"],
                transfer["intervals"]["questions"]["C_Ridge"]["G"],
                transfer["intervals"]["support"]["C_Ridge"]["G"],
            )
        )
        cap, costs_by_row = spend_columns(
            base["point"], section["point"], transfer["point"]
        )
        transform = ax.get_yaxis_transform()
        for x, name in zip(
            (1.32, 1.65, 2.00), ("Rule", "Base", "Over cap"), strict=True
        ):
            ax.text(
                x,
                4.72,
                name,
                ha="right",
                va="center",
                transform=transform,
                weight="bold",
            )
        ax.axvline(0, color=INK, lw=1)
        for i, (estimate, questions, groups) in enumerate(values):
            spend, comparator = costs_by_row[i]
            over = spend > cap
            for x, value, alert in [
                (1.32, f"{spend:,.2f}", over),
                (1.65, f"{comparator:,.2f}", False),
                (2.00, f"+{spend - cap:.2f}" if over else "—", over),
            ]:
                ax.text(
                    x,
                    4 - i,
                    value,
                    ha="right",
                    va="center",
                    transform=transform,
                    color=RUST if alert else INK,
                    weight="bold" if alert else "normal",
                )
            for shift, record, color, label in [
                (0.11, questions, TEAL, "Question IDs"),
                (-0.11, groups, RUST, "Support components"),
            ]:
                if record["invalid"] or record["ci95"] is None:
                    raise ValueError("unavailable interval")
                lo, hi = record["ci95"]
                ax.plot([lo * 100, hi * 100], [4 - i + shift] * 2, color=color, lw=2)
                ax.scatter(
                    100 * estimate,
                    4 - i + shift,
                    c=color,
                    s=29,
                    label=label if not i else None,
                    zorder=3,
                )
        ax.set_title(NAMES[ds], loc="left", pad=10, weight="bold")
        ax.text(
            1.52,
            -1.04,
            f"Tokens/question (cap {cap:,.2f})",
            ha="center",
            transform=transform,
        )
        ax.set(
            xlim=(-7, 7),
            ylim=(-0.45, 4.45),
            xticks=[-6, -3, 0, 3, 6],
            xlabel="F1 difference (pp)",
        )
        ax.grid(axis="x", lw=0.4, color="#b6c2c6")
    axes[0].set_yticks(
        [4, 3, 2, 1, 0],
        [
            "C − A  (ΔF1)",
            "C − random  (G)",
            "C on EM gaps − C  (ΔF1)",
            "EA − C on EM gaps  (ΔF1)",
            "Transferred C − random  (G)",
        ],
    )
    fig.legend(
        *axes[0].get_legend_handles_labels(), loc="lower center", ncol=2, frameon=False
    )
    fig.subplots_adjust(left=0.186, right=0.795, wspace=1.23, bottom=0.23, top=0.9)
    finish(fig, output / "contrasts")


def amortization(records, output):
    from matplotlib import pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(10.8, 4.4), sharey=True)
    for ax, ds in zip(axes, DATASETS, strict=True):
        for policy, label, color, marker in [
            ("dense", "Dense", INK, "o"),
            ("hippo", "Hippo (minimum)", TEAL, "s"),
            ("C_Ridge", "C (minimum)", RUST, "D"),
        ]:
            rows = [
                r
                for r in records
                if r["dataset"] == ds
                and r["policy"] == policy
                and r["questions"] != "ready"
            ]
            ax.plot(
                [str(r["questions"]) for r in rows],
                [r["llm_known"] for r in rows],
                label=label,
                color=color,
                marker=marker,
                ms=6,
                lw=1.8,
            )
        ax.set_yscale("log")
        ax.set_yticks(
            [1500, 3000, 6000, 12000, 24000, 48000, 96000],
            ["1.5k", "3k", "6k", "12k", "24k", "48k", "96k"],
        )
        ax.set_ylim(1100, 110000)
        ax.grid(axis="y", color="#c9d1d5", lw=0.55)
        ax.set_title(NAMES[ds], loc="left", pad=10, weight="bold")
        ax.set_xlabel("Questions served over the index lifetime")
        ax.set_xticks(range(4), ["100", "1,000", "10,000", "100,000"])
    axes[0].set_ylabel("LLM tokens per question (log scale)")
    fig.legend(
        *axes[0].get_legend_handles_labels(), loc="lower center", ncol=3, frameon=False
    )
    fig.tight_layout(rect=(0, 0.08, 1, 1))
    finish(fig, output / "lifetime")


def build(study, output, from_reports=False):
    import matplotlib as mpl

    mpl.use("Agg")
    mpl.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 11,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.edgecolor": "#b7c1c8",
            "axes.labelcolor": INK,
            "text.color": INK,
            "xtick.color": INK,
            "ytick.color": INK,
            "pdf.fonttype": 42,
        }
    )
    e4 = cost.read_json(SUMMARY / "e4-cost.json", cost.E4_PIN)
    if from_reports:
        from scripts import routing_evidence as evidence

        data = evidence.reports(study)
        panels = {ds: evidence.policies(data, ds) for ds in DATASETS}
    else:
        panels = archived_panels(include_study=study is not None)
        data = {"e7-targets": cost.read_json(SUMMARY / "e7-targets.json", E7_PIN)}
        if study:
            data["study"] = cost.read_json(study / "e7-transfer-paired.json", PAIRED)[
                "sections"
            ]
    records = [
        row for ds, policies in panels.items() for row in costs(ds, policies, e4)
    ]
    output.mkdir(mode=0o700)
    with (output / "costs.csv").open("x", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
    tradeoff(panels, output)
    amortization(records, output)
    if study:
        contrasts(data, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--study",
        type=Path,
        help="PR #65 results/summary to include archived ablations",
    )
    parser.add_argument("--out", type=Path, required=True, help="New output directory")
    parser.add_argument(
        "--from-reports",
        action="store_true",
        help="Rebuild the ready-index rows as well. Requires scripts.routing_evidence from #53.",
    )
    args = parser.parse_args()
    build(args.study, args.out, args.from_reports)
