"""Recreate the #51 overview from authenticated aggregate tables. No model loading."""

import argparse
from pathlib import Path

from scripts import router_ablation as r


def draw(summary, lock, file):
    from matplotlib import pyplot as plt

    r.expect(
        summary["lock_sha256"] == r.text_sha(lock), "unexpected external commitment"
    )
    directions = r.e7.cost.read_json(lock)["directions"]
    names = {"musique": "MuSiQue", "hotpotqa": "HotpotQA"}
    sections = summary["sections"]
    fig, axes = plt.subplots(2, 2, figsize=(11.5, 6.9), layout="constrained")
    try:
        for i, (src, dst) in enumerate(directions):
            row = sections[src + "-to-" + dst]
            left, right = axes[i]
            left.set_title(
                f"{names[src]} → {names[dst]} · 300", loc="left", fontweight="bold"
            )
            right.set_title(
                "LLM tokens relative to Hippo", loc="left", fontweight="bold"
            )
            left.axvline(0, ls=":", c="#505050")
            right.axvline(60, ls="--", c="#505050", lw=1.4)
            for j, arm in enumerate(r.ARM):
                obs = row["point"][arm]
                lo, hi = row["intervals"]["questions"][arm]["G"]["ci95"]
                color = "#104c81" if not j else "#547685"
                g = 100 * obs["G"]
                left.plot([100 * lo, 100 * hi], [j, j], lw=2, c=color)
                left.scatter(g, j, marker="o", c=color, s=55)
                left.text(
                    g, j - 0.16, f"{g:+.2f}", color=color, ha="center", va="bottom"
                )
                cost = obs["price_fraction"] * 100
                bar = "#ac381c" if obs["budget"] == "over" else "#1a715c"
                right.barh(j, cost - 40, left=40, height=0.31, color=bar)
                right.text(cost + 0.5, j, f"{cost:.2f}%", va="center", color=bar)
            left.set(
                yticks=range(3),
                yticklabels=list(r.ARM),
                xlim=(-6, 2.6),
                ylim=(2.5, -0.68),
                xlabel="F1 minus random at equal price, pp (95% paired ID CI)",
            )
            right.set(
                yticks=[],
                xlim=(40, 72),
                ylim=(2.5, -0.68),
                xlabel="Source threshold held fixed · dashed line = 60% cap",
            )
            for ax in (left, right):
                ax.spines[["right", "top"]].set_visible(False)
        fig.suptitle(
            "Offline transfer on development questions · fixed source policies",
            fontweight="bold",
        )
        with file.open("xb") as stream:
            fig.savefig(stream, format="png", dpi=155)
    finally:
        plt.close(fig)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--figure", type=Path, required=True)
    args = cli.parse_args()
    draw(
        r.e7.cost.read_json(r.SUMMARY / "e7-transfer-paired.json"),
        r.SUMMARY / "e7-study-lock.json",
        args.figure,
    )
