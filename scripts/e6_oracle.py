"""Offline oracle bounds for the direct router and the post-Dense cascade."""

import argparse
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
from pathlib import Path

from scripts import e6_cascade as e6
from scripts import routing_cost as cost


@dataclass(frozen=True)
class Choice:
    dense_cost: int
    hippo_cost: int
    dense_f1: Fraction
    hippo_f1: Fraction


@dataclass(frozen=True)
class Bound:
    graph: frozenset
    cost: Fraction
    feasible_f1_sum: Fraction
    upper_f1_sum: Fraction


def solve(choices, limit, fixed=0):
    """Cheapest assignment + greedy feasible choices and fractional upper bound.

    Each remaining item buys a gain over the cheapest assignment. When Hippo
    is cheaper the item buys Dense instead. Gains use exact saved F1 fractions.
    """
    graph, upgrades = set(), []
    baseline_cost, baseline_f1 = Fraction(fixed), Fraction(0)
    for qid, item in choices.items():
        dc, hc = item.dense_cost, item.hippo_cost
        df, hf = item.dense_f1, item.hippo_f1
        hippo_is_cheapest = hc < dc or (hc == dc and hf > df)
        if hippo_is_cheapest:
            graph.add(qid)
            baseline_cost += hc
            baseline_f1 += hf
            weight, gain = dc - hc, df - hf
        else:
            baseline_cost += dc
            baseline_f1 += df
            weight, gain = hc - dc, hf - df
        if weight > 0 and gain > 0:
            upgrades.append((gain / weight, qid, weight, gain))
    slack = limit - baseline_cost
    if slack < 0:
        return None
    upgrades.sort(key=lambda item: (-item[0], item[1]))
    upper, feasible, used = baseline_f1, baseline_f1, baseline_cost
    fractional_slack = slack
    for ratio, qid, weight, gain in upgrades:
        piece = min(weight, fractional_slack)
        upper += ratio * piece
        fractional_slack -= piece
        if weight <= slack:
            slack -= weight
            used += weight
            feasible += gain
            graph.symmetric_difference_update({qid})
    return Bound(frozenset(graph), used, feasible, upper)


def unconstrained(pairs, mode):
    def choose_hippo(pair):
        d, h = pair.dense, pair.hippo
        if h.f1 != d.f1:
            return h.f1 > d.f1
        dv, hv = d.cost.llm.value, h.cost.llm.value
        return mode == "direct" and dv is not None and hv is not None and hv < dv

    return {qid for qid, pair in pairs.items() if choose_hippo(pair)}


def choices_for(pairs, mode):
    if mode not in {"direct", "cascade"}:
        raise ValueError("unknown oracle mode")
    choices = {}
    for qid, pair in pairs.items():
        d, h = pair.dense, pair.hippo
        dv, hv = d.cost.llm.value, h.cost.llm.value
        if dv is None or hv is None:
            return None
        if dv != int(dv):
            raise ValueError("expected whole token counts")
        if hv != int(hv):
            raise ValueError("expected whole token counts")
        choices[qid] = Choice(
            int(dv),
            int(hv) + (int(dv) if mode == "cascade" else 0),
            Fraction(d.f1),
            Fraction(h.f1),
        )
    return choices


def summarize_mode(pairs, mode, cap, e6_f1):
    ideal = cost.evaluate(pairs, unconstrained(pairs, mode), mode=mode)
    result = {"unconstrained": ideal.as_dict()}
    choices = choices_for(pairs, mode)
    if cap is None or choices is None:
        return {**result, "status": "unknown_usage"}
    lower = solve(choices, cap)
    if lower is None:
        return {**result, "status": "infeasible"}
    n = len(pairs)
    lower_row = cost.evaluate(pairs, lower.graph, mode=mode)
    if not cost.equal_cost(lower_row.query.llm.value, float(lower.cost / n)):
        raise ValueError("oracle cost disagrees with #47")
    upper_f1 = max(lower_row.f1, float(lower.upper_f1_sum / n))
    dense_price = sum(item.dense_cost for item in choices.values())
    at_dense_price = solve(choices, dense_price)
    return {
        **result,
        "status": "bounded",
        "feasible": lower_row.as_dict(),
        "upper_f1": upper_f1,
        "proof_gap_f1": float((lower.upper_f1_sum - lower.feasible_f1_sum) / n),
        "exact": lower.upper_f1_sum == lower.feasible_f1_sum,
        "f1_gap_to_e6": [lower_row.f1 - e6_f1, upper_f1 - e6_f1],
        "at_dense_price": {
            "llm_tokens_per_question": dense_price / n,
            "graph_share_feasible": len(at_dense_price.graph) / n,
            "f1_upper": float(at_dense_price.upper_f1_sum / n),
        },
        "minimum_tokens_per_question": sum(
            min(c.dense_cost, c.hippo_cost) for c in choices.values()
        )
        / n,
        "cheaper_hippo_cases": sum(
            c.hippo_cost < c.dense_cost for c in choices.values()
        ),
        "equal_price_cases": sum(
            c.hippo_cost == c.dense_cost for c in choices.values()
        ),
    }


NER_SHA = "6f70bb1c09b270833adf71d613a4e0654c9dc559f0223346c898d8fd122e0d70"


def measured(path, baseline):
    ner = cost.read_json(path, NER_SHA)
    if (
        ner["baseline_sha256"] != hashlib.sha256(baseline).hexdigest()
        or ner["baseline_run_id"] != json.loads(baseline)["offline_run_id"]
        or set(ner["datasets"]) != set(e6.FOLD_PINS)
    ):
        raise ValueError("NER baseline mismatch")
    return ner["datasets"]


def build(root, e6_report_path=None):
    path = e6_report_path or cost.ROOT / "results/summary/e6-cascade.json"
    data = path.read_bytes().replace(b"\r\n", b"\n")
    e6_report = json.loads(data)
    expected = e6.build(root)
    normalized = {"sort_keys": True, "separators": (",", ":"), "allow_nan": False}
    if json.dumps(e6_report, **normalized) != json.dumps(expected, **normalized):
        raise ValueError("E6 baseline differs from replay on pinned real inputs")
    datasets = {}
    ner = (
        measured(cost.ROOT / "results/summary/e6-ner.json", data)
        if e6_report_path is None
        or hashlib.sha256(data).hexdigest()
        == cost.read_json(cost.ROOT / "results/summary/e6-ner.json", NER_SHA)[
            "baseline_sha256"
        ]
        else {}
    )
    for ds, e6_rows in e6_report["datasets"].items():
        pairs, _, source = e6.load_pairs(root, ds)
        dense = cost.evaluate(pairs, set())
        hippo = cost.evaluate(pairs, set(pairs))
        direct = choices_for(pairs, "direct")
        cap = (
            None
            if direct is None
            else Fraction(3, 5) * sum(x.hippo_cost for x in direct.values())
        )
        e6_f1 = e6_rows["policies"]["e6_crossfit"]["f1"]
        direct_limit = None if cap is None else float(cap / len(pairs))
        random_status, random_limit = (
            ("unknown_usage", None)
            if direct_limit is None
            else cost.random_at_cost(dense, hippo, cost.Tokens(direct_limit))
        )
        policies = dict(e6_rows["policies"])
        if ner:
            r = ner[ds]
            policies.update(
                ner_router=r["policy"],
                ner_random_share=r["random_equal_share"],
                ner_random_cost=r["random_equal_cost"],
            )
        datasets[ds] = {
            "n": len(pairs),
            "inputs": source,
            "limit": direct_limit,
            "policies": policies,
            "random_at_budget": random_limit.as_dict() if random_limit else None,
            "random_at_budget_status": random_status,
            "direct": summarize_mode(pairs, "direct", cap, e6_f1),
            "cascade": summarize_mode(pairs, "cascade", cap, e6_f1),
        }
    return {
        "status": "preliminary",
        "protocol_commit": cost.PROTOCOL_COMMIT,
        "code_sha256_lf": hashlib.sha256(
            Path(__file__).read_text(encoding="utf-8").encode()
        ).hexdigest(),
        "ner_sha256": NER_SHA if ner else None,
        "e6_sha256": hashlib.sha256(data).hexdigest(),
        "offline_run_id": e6.digest(
            [
                hashlib.sha256(
                    Path(__file__).read_text(encoding="utf-8").encode()
                ).hexdigest(),
                e6_report["offline_run_id"],
                NER_SHA if ner else None,
            ]
        ),
        "model_requests": 0,
        "datasets": datasets,
    }


def chart_point(value):
    return value["query_tokens_per_question"]["llm"]["value"], 100 * value["f1"]


def oracle_points(bound):
    uncapped = chart_point(bound["unconstrained"])
    if bound["status"] != "bounded":
        return [(uncapped, "uncapped", False)]
    feasible = chart_point(bound["feasible"])
    if bound["exact"] and feasible == uncapped:
        return [(feasible, "capped = uncapped", True)]
    return [(feasible, "feasible", True), (uncapped, "uncapped", False)]


def plot(report, output):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(12, 5.6), layout="constrained")
    for ax, dataset in zip(axes, e6.FOLD_PINS, strict=True):
        row = report["datasets"][dataset]

        for key, label, marker, color in (
            ("ner_router", "NER", "*", "#ca5a13"),
            ("ner_random_share", "Random at NER graph share", "h", "#d39c3f"),
            ("ner_random_cost", "Random at NER cost", "+", "#14777c"),
            ("dense", "Dense", "o", "#555555"),
            ("hippo", "HippoRAG2", "s", "#895630"),
            ("e6_crossfit", "E6", "D", "#aa2849"),
            ("random_equal_share", "Random at E6 graph share", "^", "#397337"),
            ("random_equal_cost", "Random at E6 cost", "v", "#4c50a4"),
        ):
            estimate = row["policies"].get(key)
            if estimate:
                ax.scatter(
                    *chart_point(estimate), label=label, marker=marker, color=color
                )
        if row["random_at_budget"] is not None:
            ax.scatter(
                *chart_point(row["random_at_budget"]),
                label="Random at 60% of Hippo cost",
                marker="X",
                color="#94742f",
                zorder=4,
            )
        uppers = set()
        for mode, color, marker in (
            ("direct", "#317986", "^"),
            ("cascade", "#35734f", "P"),
        ):
            bound = row[mode]
            for point, description, filled in oracle_points(bound):
                ax.scatter(
                    *point,
                    label=f"{mode.title()} oracle ({description})",
                    marker=marker,
                    edgecolors=color,
                    facecolors=color if filled else "none",
                )
            if bound["status"] == "bounded" and not bound["exact"]:
                uppers.add(bound["upper_f1"])
        for i, upper in enumerate(sorted(uppers)):
            ax.scatter(
                row["limit"],
                100 * upper,
                marker="_",
                s=145,
                color="#333333",
                label="Certified upper bound" if i == 0 else None,
            )
        if row["limit"] is not None:
            ax.axvline(
                row["limit"], linestyle="--", color="#666666", label="60% of Hippo cost"
            )
        ax.axhline(
            95 * row["policies"]["hippo"]["f1"],
            linestyle="-.",
            color="#777777",
            label="95% of Hippo F1",
        )
        ax.set(
            title={"musique": "MuSiQue", "hotpotqa": "HotpotQA"}[dataset],
            xlabel="LLM tokens per question",
            ylabel="Answer F1 (%)",
        )
        ax.grid(alpha=0.18)
    legend = {}
    for ax in axes:
        handles, labels = ax.get_legend_handles_labels()
        for handle, label in zip(handles, labels, strict=True):
            legend.setdefault(label, handle)
    fig.legend(
        legend.values(), legend.keys(), loc="outside lower center", ncol=4, fontsize=8
    )
    try:
        e6.save_figure(fig, output)
    finally:
        plt.close(fig)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--figure", type=Path)
    parser.add_argument(
        "--e6-report", type=Path, help="Optional path to the strict E6 baseline JSON"
    )
    args = parser.parse_args(argv)
    e6.validate_outputs(args.output, args.figure)
    report = build(args.artifact_root, args.e6_report)
    e6.write_report(report, args.output)
    if args.figure:
        plot(report, args.figure)


if __name__ == "__main__":
    main()
