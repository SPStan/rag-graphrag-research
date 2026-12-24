"""Offline routing cost on pinned E2 outcomes, with E4 index attribution."""

import argparse
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
AUDIT_COMMIT = "5919cf28aa50fc216d12aee570f530cadafdfdb6"
PROTOCOL_COMMIT = "fd1fd102c7d8a9205968bbe0d624a21508963d2b"
SPLIT_PINS = {
    "musique": "4a89a6215282ce8c51a6704b6153f9df404c0ae645286d88eab5f531fb65d64b",
    "hotpotqa": "197d0b06a78a799869538b012c3e01da7fb46b9d8c04815d1f5dd68fc7ffcb56",
}
E4_PIN = "3c09a7a54027918c850d4d3313caae1fa177fb76aed27fa99bf6193688d92d0a"
OPERATIONS = {
    "dense": ("query_embedding", "reader"),
    "hipporag2": ("query_embedding", "filter", "reader"),
}
# Published tuning-only totals from the pinned audit.
AUDIT_TOTALS = {
    "musique": ((449706, 7936), (469440 + 930858, 7936)),
    "hotpotqa": ((420185, 7332), (431245 + 932154, 7332)),
}
LIFETIMES = (100, 1000, 10000, 100000)
BUDGET_FRACTION = 0.60


@dataclass(frozen=True)
class Tokens:
    known: float = 0
    complete: bool = True

    def __post_init__(self):
        if not math.isfinite(self.known) or self.known < 0:
            raise ValueError("invalid token count")

    @property
    def value(self):
        return self.known if self.complete else None

    def as_dict(self):
        return {"known": self.known, "complete": self.complete, "value": self.value}

    def scaled(self, weight):
        return Tokens(self.known * weight, self.complete or weight == 0)

    @classmethod
    def sum(cls, values):
        values = tuple(values)
        return cls(math.fsum(v.known for v in values), all(v.complete for v in values))


@dataclass(frozen=True)
class Cost:
    llm: Tokens = Tokens()
    bge: Tokens = Tokens()

    def scaled(self, weight):
        return Cost(self.llm.scaled(weight), self.bge.scaled(weight))

    def as_dict(self):
        return {"llm": self.llm.as_dict(), "bge": self.bge.as_dict()}

    @classmethod
    def sum(cls, values):
        values = tuple(values)
        return cls(Tokens.sum(x.llm for x in values), Tokens.sum(x.bge for x in values))


@dataclass(frozen=True)
class Outcome:
    em: float
    f1: float
    cost: Cost


@dataclass(frozen=True)
class Pair:
    dense: Outcome
    hippo: Outcome


@dataclass(frozen=True)
class Estimate:
    em: float
    f1: float
    graph_share: float
    query: Cost
    methods: frozenset

    def as_dict(self):
        return {
            "em": self.em,
            "f1": self.f1,
            "graph_share": self.graph_share,
            "query_tokens_per_question": self.query.as_dict(),
            "methods": sorted(self.methods),
        }


def operation_tokens(usage, *fields):
    values = [(usage or {}).get(field) for field in fields]
    if any(v is not None and (type(v) is not int or v < 0) for v in values):
        raise ValueError("invalid logical usage")
    return Tokens(sum(v for v in values if v is not None), None not in values)


def outcome(row):
    operations = {}
    for op in row["operations"]:
        name = op["operation"]
        if name in operations:
            raise ValueError("duplicate logical operation")
        operations[name] = op.get("logical_usage")
    expected = OPERATIONS[row["method"]]
    if operations.keys() - set(expected):
        raise ValueError("unexpected logical operation")
    cost = Cost(
        Tokens.sum(
            operation_tokens(
                operations.get(name), "llm_input_tokens", "llm_output_tokens"
            )
            for name in expected
            if name != "query_embedding"
        ),
        operation_tokens(operations.get("query_embedding"), "embedding_input_tokens"),
    )
    return Outcome(row["metrics"]["em"], row["metrics"]["f1"], cost)


def evaluate(pairs, graph_ids, *, mode="direct", decision=None):
    """Replay a fixed assignment. Decision usage, when supplied, covers every ID."""
    if not pairs or graph_ids - pairs.keys() or mode not in {"direct", "cascade"}:
        raise ValueError("invalid policy or question IDs")
    if decision is not None and decision.keys() != pairs.keys():
        raise ValueError("decision ledger must match question IDs")
    methods = set()
    costs, em, f1 = [], [], []
    for qid, pair in pairs.items():
        graph = qid in graph_ids
        chosen = pair.hippo if graph else pair.dense
        methods.add("hipporag2" if graph else "dense")
        costs.append(chosen.cost)
        if graph and mode == "cascade":
            # Dense has already run. Non-escalations include it through chosen.
            costs.append(pair.dense.cost)
            methods.add("dense")
        if decision is not None:
            costs.append(decision[qid])
        em.append(chosen.em)
        f1.append(chosen.f1)
    n = len(pairs)
    return Estimate(
        math.fsum(em) / n,
        math.fsum(f1) / n,
        len(graph_ids) / n,
        Cost.sum(costs).scaled(1 / n),
        frozenset(methods),
    )


def random_mixture(dense, hippo, share):
    """Expected direct routing across the same paired IDs; no stochastic run."""
    if not 0 <= share <= 1:
        raise ValueError("invalid graph share")
    if share == 0:
        return dense
    if share == 1:
        return hippo
    return Estimate(
        (1 - share) * dense.em + share * hippo.em,
        (1 - share) * dense.f1 + share * hippo.f1,
        share,
        Cost.sum((dense.query.scaled(1 - share), hippo.query.scaled(share))),
        dense.methods | hippo.methods,
    )


def equal_cost(a, b):
    # Allow only floating-point arithmetic noise, not an operational tolerance.
    return abs(a - b) <= 4 * max(math.ulp(a), math.ulp(b))


def random_at_cost(dense, hippo, target):
    """Return an expected mixture or an explicit reason no value is available."""
    d, h, goal = dense.query.llm.value, hippo.query.llm.value, target.value
    if None in (d, h, goal):
        return "unknown_usage", None
    if equal_cost(d, h) and equal_cost(goal, d):
        return "matched", random_mixture(dense, hippo, 0.5)
    if equal_cost(goal, d):
        return "matched", dense
    if equal_cost(goal, h):
        return "matched", hippo
    if not min(d, h) <= goal <= max(d, h):
        return "unreachable", None
    return "matched", random_mixture(dense, hippo, (goal - d) / (h - d))


def budget_status(cost, limit):
    if limit is None:
        return "unknown"
    if cost.known > limit and not equal_cost(cost.known, limit):
        return "over"
    return "within" if cost.complete else "unknown"


def best_fixed(dense, hippo, limit):
    eligible = [
        (name, result)
        for name, result in (("always_dense", dense), ("always_hippo", hippo))
        if budget_status(result.query.llm, limit) == "within"
    ]
    return max(
        eligible, key=lambda item: (item[1].f1, -item[1].query.llm.known), default=None
    )


def amortize(estimate, index_ids, index_costs, n):
    if n <= 0:
        raise ValueError("invalid lifetime")
    required = {idx for method in estimate.methods for idx in index_ids[method]}
    build = Cost.sum(index_costs[idx] for idx in sorted(required))
    return Cost.sum((estimate.query, build.scaled(1 / n)))


def read_json(path, expected=None):
    data = path.read_bytes()
    if expected is not None and hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"input SHA-256 mismatch: {path.name}")
    return json.loads(data)


def pin_by_name(pins, filename):
    matches = [
        value
        for key, value in pins.items()
        if PurePosixPath(key.replace("\\", "/")).name == filename
    ]
    if len(matches) != 1:
        raise ValueError(f"missing or ambiguous source pin: {filename}")
    return matches[0]


def join_pairs(dataset, ids, evaluation, scores):
    """Select tuning outcomes before reading metrics or operation usage."""
    keys = set(ids)
    expected = {(qid, method) for qid in ids for method in OPERATIONS}
    if len(keys) != len(ids):
        raise ValueError("duplicate tuning question ID")

    def indexed(rows):
        result = {}
        for row in rows:
            key = row["question_id"], row["method"]
            if row["dataset"] != dataset or key not in expected:
                continue
            if key in result:
                raise ValueError("duplicate paired outcome")
            result[key] = row
        if result.keys() != expected:
            raise ValueError("missing paired outcome")
        return result

    public = indexed(scores)
    rows = indexed(evaluation)
    for key, row in rows.items():
        e3 = public[key]
        if row["status"] not in {"completed", "attempted_failed"} or any(
            row[field] != e3[field] for field in ("status", "metrics")
        ):
            raise ValueError("saved outcome differs from E3")
    return {
        qid: Pair(*(outcome(rows[qid, method]) for method in OPERATIONS)) for qid in ids
    }


def read_index_costs(dataset, e4):
    index_ids, index_costs = {}, {}
    for method in OPERATIONS:
        (config,) = [
            c
            for c in e4["configurations"]
            if (c["dataset"], c["method"]) == (dataset, method)
        ]
        (index_run,) = config["index_run_ids"]
        index_ids[method] = (index_run,)
        channels = [config["channels"][name]["I"] for name in ("llm", "embedding")]
        cost = Cost(*(Tokens(c["known"], c["complete"]) for c in channels))
        if index_run in index_costs and index_costs[index_run] != cost:
            raise ValueError("conflicting E4 index attribution")
        index_costs[index_run] = cost
    return index_ids, index_costs


def policy_report(pairs, index_ids, index_costs):
    dense = evaluate(pairs, set())
    hippo = evaluate(pairs, set(pairs))
    limit = (
        BUDGET_FRACTION * hippo.query.llm.value if hippo.query.llm.complete else None
    )
    best = best_fixed(dense, hippo, limit)
    # Illustrative assignment frozen before reading usage, independent of answer/retrieval scores.
    ordered = sorted(
        pairs, key=lambda q: (hashlib.sha256(f"42\n{q}".encode()).digest(), q)
    )
    selected = set(ordered[: len(pairs) // 4])
    direct = evaluate(pairs, selected)
    e6 = evaluate(pairs, selected, mode="cascade")
    d_status, d_equal = random_at_cost(dense, hippo, direct.query.llm)
    e_status, e_equal = random_at_cost(dense, hippo, e6.query.llm)
    policies = {
        "always_dense": dense,
        "always_hippo": hippo,
        "best_fixed": best[1] if best else None,
        "hash_direct": direct,
        "random_equal_share": random_mixture(dense, hippo, direct.graph_share),
        "random_equal_cost_direct": d_equal,
        "hash_cascade": e6,
        "random_equal_cost_cascade": e_equal,
    }
    return {
        "n": len(pairs),
        "limit_llm_tokens_per_question": limit,
        "best_fixed_choice": best[0] if best else None,
        "equal_cost_status": {"hash_direct": d_status, "hash_cascade": e_status},
        "index_build_costs": {
            name: index_costs[ids[0]].as_dict() for name, ids in index_ids.items()
        },
        "policies": {
            name: (
                {
                    **value.as_dict(),
                    "budget_status": budget_status(value.query.llm, limit),
                    "amortized_tokens_per_question": {
                        str(n): amortize(value, index_ids, index_costs, n).as_dict()
                        for n in LIFETIMES
                    },
                }
                if value is not None
                else None
            )
            for name, value in policies.items()
        },
    }


def build(artifact_root):
    public = ROOT / "results/summary"
    e4_path = public / "e4-cost.json"
    e4 = read_json(e4_path, E4_PIN)
    e3_path = public / "e3.json"
    e3_sha = pin_by_name(e4["inputs"]["files"], "e3.json")
    e3 = read_json(e3_path, e3_sha)
    datasets, inputs = {}, {}
    for dataset, split_sha in SPLIT_PINS.items():
        split = read_json(ROOT / f"data/ids/{dataset}_comparison_split.json", split_sha)
        ids = split["signal_tuning_ids"]
        if len(ids) != 300:
            raise ValueError("expected 300 frozen tuning IDs")
        meta = e3["inputs"][dataset]
        evaluation_sha = pin_by_name(meta["files"], "evaluation.json")
        saved = read_json(
            artifact_root
            / f"results/raw/e2-{dataset}-s500-unattempted-v1/evaluation.json",
            evaluation_sha,
        )
        if not saved["comparison_complete"] or saved["run_id"] != meta["run_id"]:
            raise ValueError("unexpected or incomplete E2 run")
        pairs = join_pairs(
            dataset, ids, saved["question_results"], e3["question_scores"]
        )
        totals = (
            Cost.sum(pair.dense.cost for pair in pairs.values()),
            Cost.sum(pair.hippo.cost for pair in pairs.values()),
        )
        if (
            tuple((cost.llm.value, cost.bge.value) for cost in totals)
            != AUDIT_TOTALS[dataset]
        ):
            raise ValueError("tuning logical usage differs from the pinned audit")
        index_ids, index_costs = read_index_costs(dataset, e4)
        datasets[dataset] = policy_report(pairs, index_ids, index_costs)
        inputs[dataset] = {
            "run_id": saved["run_id"],
            "evaluation_sha256": evaluation_sha,
            "split_sha256": split_sha,
            "index_run_ids": {m: list(ids) for m, ids in index_ids.items()},
            "branch_totals": {
                m: total.as_dict() for m, total in zip(OPERATIONS, totals)
            },
        }
    code_sha = hashlib.sha256(
        Path(__file__).read_text(encoding="utf-8").encode()
    ).hexdigest()
    pins = {
        "audit_commit": AUDIT_COMMIT,
        "protocol_commit": PROTOCOL_COMMIT,
        "e3_sha256": e3_sha,
        "e4_sha256": E4_PIN,
        "datasets": inputs,
    }
    run_id = hashlib.sha256(
        json.dumps([code_sha, pins], sort_keys=True).encode()
    ).hexdigest()
    return {
        "version": "routing-cost-v1",
        "status": "preliminary_pending_protocol_approval",
        "offline_run_id": run_id,
        "code_sha256_lf": code_sha,
        "inputs": pins,
        "candidate_questions_used": 0,
        "model_requests": 0,
        "datasets": datasets,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    report = build(args.artifact_root)
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write("\n")


if __name__ == "__main__":
    main()
