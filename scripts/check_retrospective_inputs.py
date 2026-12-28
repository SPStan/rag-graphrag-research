"""Read-only inventory of frozen #48–51 inputs. Never fit, grade, or select questions."""

import argparse
from collections import Counter
import json
from pathlib import Path

from scripts import e7_targets as targets
from scripts import e6_cascade as cascade
from scripts import routing_cost as cost
from scripts.routing_cost import read_json

SUMMARY = cost.ROOT / "results/summary"
CONTROLS = {"C_Ridge", "C_Ridge_EM", "EA_logit_EM"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify_ner(folder, rows, report, config):
    require(not folder.is_symlink(), "unexpected NER directory link")
    seen = set()
    selected = set()
    types = []
    counts = Counter()
    for path in sorted(folder.glob("*.json")):
        require(not path.is_symlink(), "unexpected NER link")
        item = read_json(path)
        q = item["question_id"]
        require(q in rows and q not in seen, "unknown or duplicate NER decision")
        require(path.name == cascade.digest(q) + ".json", "NER filename")
        require(item.get("config") == config, "NER configuration")
        seen.add(q)
        require(cascade.digest(rows[q]["text"]) == item["question_sha256"], "NER text")
        count = len(item["types"])
        types.append([q, cascade.digest(item["types"])])
        counts[str(count)] += 1
        graph = count >= cascade.NER_MIN_ENTITIES
        require(
            item["count"] == count
            and item["route"] == ("hipporag2" if graph else "dense"),
            "NER route",
        )
        if graph:
            selected.add(q)
    require(seen == rows.keys(), "incomplete NER")
    require(
        cascade.digest(sorted(selected)) == report["decision_sha256"], "NER decisions"
    )
    require(cascade.digest(sorted(types)) == report["types_by_id_sha256"], "NER types")
    require(counts == report["entity_count_distribution"], "NER distribution")
    return len(seen)


def inventory(rows, branch):
    method = "hipporag2" if branch == "hippo" else "dense"
    planned = len(rows)
    statuses = Counter()
    usage = Counter()
    runs = set()
    for row in rows.values():
        item = row[branch]
        require(item["status"] in ("completed", "attempted_failed"), "unknown status")
        statuses[item["status"]] += 1
        if item["status"] == "attempted_failed":
            require(item["em"] == item["f1"] == 0, "nonzero score on failed answer")
        require(bool(item["run_id"]), "missing branch run")
        runs.add(item["run_id"])
        require(set(item["usage"]) == set(cost.OPERATIONS[method]), "missing operation")
        llm = bge = 0
        for phase, record in item["usage"].items():
            if phase == "query_embedding":
                amount = cost.operation_tokens(record, "embedding_input_tokens").value
                require(amount is not None, "unknown BGE cost")
                bge += amount
            else:
                amount = cost.operation_tokens(
                    record, "llm_input_tokens", "llm_output_tokens"
                ).value
                require(amount is not None, "unknown LLM cost")
                llm += amount
            usage[phase] += amount
        require((llm, bge) == (item["llm"], item["bge"]), "branch cost drift")
    return {
        "planned": planned,
        "completed": statuses["completed"],
        "attempted_failed": statuses["attempted_failed"],
        "missing": planned - sum(statuses.values()),
        "distinct_runs": len(runs),
        "runs_sha256": targets.sha(sorted(runs)),
        "tokens_by_operation": dict(usage),
    }


def verify_outer(folds, rows, predictions, blocks, summary):
    require(predictions.keys() == rows.keys(), "OOF coverage")
    require(
        targets.sha(predictions) == summary["decision_sha256"],
        "changed OOF predictions",
    )
    require(len(blocks) == len(folds) == 5, "outer fold count")
    for index, (held, block) in enumerate(zip(folds, blocks, strict=True)):
        require(len(held) == 60 and set(block) == CONTROLS, "outer fold or arms")
        for q in held:
            pred = predictions[q]
            require(pred["fold"] == index, "misassigned outer fold")
            for policy in targets.GRID:
                threshold = summary["folds"][index]["choices"][policy]["threshold"]
                require(
                    targets.gate(pred[policy]["score"], threshold)
                    == pred[policy]["graph"],
                    "OOF rule",
                )
        for policy, arm in block.items():
            require(arm["status"] == "sealed", "missing control")
            choices = arm["decisions"]
            require(set(choices) == set(held), "wrong control fold")
            require(
                all(
                    targets.gate(choice["score"], arm["threshold"]) == choice["graph"]
                    for choice in choices.values()
                ),
                "control rule",
            )
            if policy == "C_Ridge":
                require(
                    all(predictions[q][policy] == choices[q] for q in held),
                    "C changed across studies",
                )


def verify_cascade(folds, rows, report):
    selected = set()
    for held, settings in zip(folds, report["folds"], strict=True):
        signals = {q: rows[q]["signal"] for q in held}
        selected.update(cascade.decisions(signals, settings["threshold"]))
    require(
        cascade.digest(sorted(selected)) == report["decision_sha256"], "E6 route drift"
    )


def audit(inputs):
    # The lock and restoration code are owned by #51. Fail closed until available.
    try:
        from scripts import e7_locked as locked
        from scripts import router_ablation as ablation
    except ImportError as exc:
        raise RuntimeError(
            "Full verification needs the #51 code and lock. See docs/RETROSPECTIVE_INPUTS.md"
        ) from exc
    require(set(ablation.ARM) == CONTROLS, "unexpected #51 controls")
    snapshot = inputs / "training"
    private = inputs / ".cache/decisions51"
    lock = read_json(locked.PROOF)
    require(
        ablation.text_sha(locked.PROOF) == locked.ORIGINAL_LOCK, "external commitment"
    )
    config, env, sets = locked.authenticate(snapshot)
    require(
        locked.verify_replay_binding(
            locked.binding(config, env, sets, private),
            lock,
            locked.ORIGINAL_LOCK,
            config,
        ),
        "study binding",
    )
    ner = read_json(SUMMARY / "e6-ner.json")
    baseline = read_json(SUMMARY / "e6-cascade.json")
    require(ner["baseline_run_id"] == baseline["offline_run_id"], "NER baseline")
    require(
        ner["baseline_sha256"] == ablation.text_sha(SUMMARY / "e6-cascade.json"),
        "NER baseline SHA",
    )
    require(ner["min_entities"] == cascade.NER_MIN_ENTITIES, "NER threshold")
    report = read_json(SUMMARY / "e7-targets.json")
    result = {}
    for name, (rows, folds, _) in sets.items():
        source, groups, meta = targets.inputs(inputs / "e2", name)
        require(source == rows and folds == groups, "E2 or fold mismatch")
        require(
            {**meta, "pairs_sha256": targets.sha(rows)}
            == report["config"]["inputs"][name],
            "source pin",
        )
        predictions = read_json(snapshot / name / "predictions.json")
        blocks = ablation.read_sealed(private / name, lock["decisions"][name])
        verify_outer(folds, rows, predictions, blocks, report["datasets"][name])
        for block in blocks:
            for arm in block.values():
                ablation.restore_choice(
                    {"choice": arm, "attainable": arm["attainable"]}, arm["decisions"]
                )
        verify_cascade(folds, rows, baseline["datasets"][name])
        ner_config = {
            "dataset": name,
            "source": meta,
            "fold_sha256": cascade.FOLD_PINS[name],
            "model": ner["model_tree_sha256"],
            "spacy": ner["spacy_version"],
            "threshold": cascade.NER_MIN_ENTITIES,
        }
        count = verify_ner(
            inputs / "ner-questions" / name, rows, ner["datasets"][name], ner_config
        )
        result[name] = {
            "evaluation": meta,
            "pairs": len(rows),
            "fold_sizes": list(map(len, folds)),
            "fold_sha256": cascade.FOLD_PINS[name],
            "missing_signals": sum(row["signal"] is None for row in rows.values()),
            "ner_decisions": count,
            "nested_50": len(predictions) * len(targets.GRID),
            "nested_51": len(rows) * len(ablation.ARM),
            "branches": {k: inventory(rows, k) for k in ("dense", "hippo")},
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.inputs.resolve(strict=True)), indent=2))
