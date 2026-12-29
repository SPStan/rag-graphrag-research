"""Display anonymous cases from existing out-of-fold decisions on the data owner's machine."""

import argparse
from pathlib import Path

from scripts import e7_targets as e7
from scripts import routing_figures as figures
from scripts.routing_cost import read_json


def select(rows, predictions):
    """One example of each event in stable ID order, never by effect size."""
    if rows.keys() != predictions.keys():
        raise ValueError("unpaired decisions")
    cases = {}
    for q in sorted(rows):
        if not predictions[q]["C_Ridge"]["graph"]:
            continue
        d, h = rows[q]["dense"], rows[q]["hippo"]
        if h["f1"] > d["f1"]:
            cases.setdefault("F1 вырос", q)
        if h["f1"] < d["f1"]:
            cases.setdefault("F1 снизился", q)
        if h["recall"] > d["recall"] and h["f1"] <= d["f1"]:
            cases.setdefault("Recall вырос без выигрыша F1", q)
    return cases


def branch_details(row):
    """Preserve exact costs and distinguish failed attempts from scored errors."""
    dense, hippo = row["dense"], row["hippo"]
    values = [f"{dense[key]:.4g} / {hippo[key]:.4g}" for key in ("f1", "recall")]
    for branch in (dense, hippo):
        value = branch["llm"]
        if (
            type(value) not in (int, float)
            or value < 0
            or not float(value).is_integer()
        ):
            raise ValueError("invalid token count")
    values.append(f"{dense['llm']:,.0f} / {hippo['llm']:,.0f}".replace(",", " "))
    values.append(f"{dense['status']} / {hippo['status']}")
    return values


def examples(training):
    report = read_json(figures.SUMMARY / "e7-targets.json", figures.E7_PIN)
    seal = read_json(training / "sealed-run.json")
    if e7.sha(seal) != report["snapshot_sha256"]:
        raise ValueError("snapshot drift")
    lines = [
        "# Примеры из сохранённых решений C",
        "",
        "Только для локальной проверки. Для каждого события взят первый в сортировке по ID вопрос, "
        "на котором C выбрал граф. Категории могут пересекаться. "
        "Score сопоставляется с порогом своего внешнего фолда. В каждой ячейке с парой слева Dense, справа HippoRAG 2.",
        "",
        "| Набор | Событие | Фолд | Score | Порог | F1 | Recall@5 | Токены LLM | Статус |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for ds in ("musique", "hotpotqa"):
        block = report["datasets"][ds]
        pairs, preds = [
            read_json(training / path, seal["files"][path])
            for path in (f"{ds}/pairs.json", f"{ds}/predictions.json")
        ]
        if e7.sha(preds) != block["decision_sha256"]:
            raise ValueError("decision drift")
        cases = select(pairs, preds)
        for label in ("F1 вырос", "F1 снизился", "Recall вырос без выигрыша F1"):
            if label not in cases:
                lines.append(
                    f"| {ds} | {label} (0 случаев) | — | — | — | — | — | — | — |"
                )
                continue
            q = cases[label]
            fold = preds[q]["fold"]
            threshold = block["folds"][fold]["choices"]["C_Ridge"]["threshold"]
            score = preds[q]["C_Ridge"]["score"]
            if not e7.gate(score, threshold):
                raise ValueError("route mismatch")
            row = pairs[q]
            values = branch_details(row)
            lines.append(
                f"| {ds} | {label} | {fold} | {score:.6f} | {threshold} | "
                + " | ".join(values)
                + " |"
            )
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--training", type=Path, required=True)
    args = parser.parse_args()
    print(examples(args.training))
