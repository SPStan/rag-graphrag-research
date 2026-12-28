"""Describe the #46 criteria using only published development aggregates, without rerunning E7."""

import argparse
import hashlib
import json
import math
from pathlib import Path

from scripts import routing_cost as cost

SUMMARY = cost.ROOT / "results/summary"
LINEAGE = "864fc8cf4f42bdf64d3712362a3d3422d145f7eb48686cef0d80add8388c8810"
PAIRED = "d186e977b732ffcaa0c97e7fe02632dcc061b41f0e74a3626d74bb988fb8bd92"
LOCK = "ed9ea5baef48c8514aa63ad5e2b9f4735848de1e499c0e7deeb80a608f597ef4"
NAMES = {"musique": "MuSiQue", "hotpotqa": "HotpotQA", "macro": "Макросреднее"}
CRITERIA = {
    "C_Ridge.f1_margin": ("F1 C − 0,95 × F1 Hippo, п.п.", 100, 0),
    "C_Ridge.llm_margin": ("Цена C − 0,60 × цена Hippo, ток.", 1, 0),
    "C-A.f1": ("F1 C − F1 A, п.п.", 100, 0.01),
    "C_Ridge.G": ("F1 C − случайная смесь той же цены, п.п.", 100, 0.01),
}
PAIRED_DIFFERENCES = {
    "C-A.llm": ("Расход C − A, ток.", 1),
    "C-A.G": ("G(C) − G(A), п.п.", 100),
}


def pinned(path, digest):
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"SHA mismatch: {path.name}")
    return json.loads(raw)


def reports(study=None):
    lineage = pinned(SUMMARY / "e7-replay-pins.json", LINEAGE)
    data = {}
    for path, digest in lineage["current"].items():
        if path.startswith("results/summary/"):
            data[Path(path).stem] = pinned(cost.ROOT / path, digest)
    if study:
        transfer = pinned(study / "e7-transfer-paired.json", PAIRED)
        lock = pinned(study / "e7-study-lock.json", LOCK)
        if (
            transfer["lock_sha256"] != LOCK
            or lock["snapshot"] != lineage["training_snapshot"]
        ):
            raise ValueError("incompatible study snapshot")
        data["study"] = transfer["sections"]
    return data


def policy_from_report(item):
    tokens = item["query_tokens_per_question"]
    channels = [
        cost.Tokens(tokens[k]["known"], tokens[k]["complete"]) for k in ("llm", "bge")
    ]
    return cost.Estimate(
        item["em"],
        item["f1"],
        item["graph_share"],
        cost.Cost(*channels),
        frozenset(item["methods"]),
    )


def direct_policy(point, share):
    methods = frozenset(
        k
        for k, fraction in (("dense", 1 - share), ("hipporag2", share))
        if fraction > 0
    )
    return cost.Estimate(
        point["em"],
        point["f1"],
        share,
        cost.Cost(cost.Tokens(point["llm"]), cost.Tokens(point["bge"])),
        methods,
    )


def policies(data, dataset):
    e6 = data["e6-cascade"]["datasets"][dataset]
    source = data["e7-targets"]["datasets"][dataset]
    oracle = data["e6-oracle"]["datasets"][dataset]
    if not (e6["n"] == source["n"] == oracle["n"] == 300):
        raise ValueError("inconsistent denominators")
    point = source["point"]
    estimates = {
        key: policy_from_report(e6["policies"][key])
        for key in ("dense", "hippo", "fixed_crossfit", "e6_crossfit")
    }
    estimates["NER"] = policy_from_report(data["e6-ner"]["datasets"][dataset]["policy"])
    for key in ("A_Ridge", "B_Ridge", "C_Ridge", "A_logit"):
        fields = {
            field: point[f"{key}.{field}"] for field in ("f1", "em", "llm", "bge")
        }
        estimates[key] = direct_policy(fields, point[key + ".share"])
    dense, hippo, c = (estimates[k] for k in ("dense", "hippo", "C_Ridge"))
    estimates["random_share_C"] = cost.random_mixture(dense, hippo, c.graph_share)
    status, matched = cost.random_at_cost(dense, hippo, c.query.llm)
    if status != "matched" or not math.isclose(
        matched.f1, point["C_Ridge.random_cost_f1"], abs_tol=1e-12
    ):
        raise ValueError("no consistent equal-cost control")
    estimates["random_cost_C"] = matched
    if "study" in data:
        section = data["study"][dataset]
        control = section["point"]["C_Ridge"]
        if section["n"] != 300 or not math.isclose(
            control["policy"]["f1"], c.f1, abs_tol=1e-12
        ):
            raise ValueError("inconsistent nested control")
        for name in ("C_Ridge_EM", "EA_logit_EM"):
            item = section["point"][name]
            estimates[name] = direct_policy(item["policy"], item["share"])
    return estimates


def decision(interval, key):
    if interval["invalid"] or interval["ci95"] is None:
        return "нет оценки"
    lo, hi = interval["ci95"]
    if not (math.isfinite(lo) and math.isfinite(hi) and lo <= hi):
        raise ValueError("invalid interval")
    limit = CRITERIA[key][2]
    if key == "C_Ridge.llm_margin":
        return "да" if hi <= limit else "нет" if lo > limit else "неопределённо"
    return "да" if lo >= limit else "нет" if hi < limit else "неопределённо"


def display(value, scale=1):
    if value is None:
        return "—"
    # Preserve the sign of the small negative F1 margin on MuSiQue.
    x = value * scale
    if abs(x) < 1e-10:
        return "0,00"
    return (f"{x:.4f}" if 0 < abs(x) < 0.005 else f"{x:.2f}").replace(".", ",")


def bounds(interval, scale):
    if interval["invalid"] or interval["ci95"] is None:
        return "—"
    return " … ".join(display(x, scale) for x in interval["ci95"])


def table(estimates, oracle):
    lines = [
        "| Правило | F1, % | EM, % | Граф, % | LLM | BGE | Остаток цены | G, п.п. | До oracle, п.п. |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    dense, hippo = estimates["dense"], estimates["hippo"]
    for name, policy in estimates.items():
        llm = policy.query.llm.value
        _, mix = cost.random_at_cost(dense, hippo, policy.query.llm)
        gain = None if mix is None else (policy.f1 - mix.f1) * 100
        bound = oracle["cascade" if name == "e6_crossfit" else "direct"]
        excess = None if llm is None else llm - oracle["limit"]
        gap = None
        if bound["exact"] and excess is not None and excess <= 0:
            gap = (bound["feasible"]["f1"] - policy.f1) * 100
        cells = [
            100 * policy.f1,
            100 * policy.em,
            100 * policy.graph_share,
            llm,
            policy.query.bge.value,
            excess,
            gain,
            gap,
        ]
        lines.append("| " + name + " | " + " | ".join(map(display, cells)) + " |")
    return lines


def render(data):
    lines = [
        "# Маршрутизация на сохранённых данных разработки",
        "",
        "Предварительная сводка для #53 по результатам #48–50. "
        "На каждом наборе 300 вопросов и пять внешних фолдов. "
        "Правила сравниваются на готовых индексах. Отдельного теста на новых вопросах здесь нет.",
        "",
        "Протокол [#46](../../docs/ROUTER_PROTOCOL.md). Для воспроизведения из корня используйте "
        + (
            "`python -B -m scripts.routing_evidence --study ../study51/results/summary`, где `../study51` — отдельная копия "
            "[PR #65](https://github.com/SPStan/rag-graphrag-research/pull/65) на `a877aa7`."
            if "study" in data
            else "`python -B -m scripts.routing_evidence`."
        ),
        "Команда читает сохранённые оценки и интервалы без повторного обучения или генерации выборок. "
        "Согласованная [ретроспектива #52](https://github.com/SPStan/rag-graphrag-research/blob/b53c20ecb50239dfdea86af0c2cc57f900158ee3/results/summary/retrospective-c-ridge.json) "
        "использует сохранённые внешние прогнозы C_Ridge на тех же 300 + 300 вопросах (retro52-oof-v1). "
        "Она не добавляет независимых наблюдений. Фактические часы автора не зафиксированы.",
        "",
        "## Четыре условия протокола #46",
        "",
        "Для F1 нижняя граница интервала остатка должна быть ≥ 0, для цены верхняя ≤ 0. "
        "Для обоих выигрышей требуется нижняя граница ≥ 1 п.п. "
        "«Нет» означает, что весь интервал за границей в противоположную сторону. "
        "В остальных спорных случаях вывод неопределён. Последние два сравнения описательны, если первый этап не пройден.",
        "",
        "| Набор | Критерий | Оценка | 95% ДИ по ID | 95% ДИ по опоре | Недоступно, ID / опора | Условие по ID |",
        "|---|---|---:|---:|---:|---:|---|",
    ]
    for ds, title in NAMES.items():
        result = data["e7-targets"]["datasets"][ds]
        for key, (label, scale, _) in CRITERIA.items():
            value = display(result["point"][key], scale)
            by_id, support = result["id"][key], result["support"][key]
            lines.append(
                f"| {title} | {label} | {value} | {bounds(by_id, scale)} | {bounds(support, scale)} | "
                f"{by_id['invalid']} / {support['invalid']} | {decision(by_id, key)} |"
            )
    price = data["e7-targets"]["datasets"]["musique"]["point"]["C_Ridge.llm_margin"]
    lines += [
        "",
        f"На MuSiQue C превысил лимит на {display(price)} токена на вопрос. "
        "Для общего решения используется макросреднее. По обоим начальным условиям его интервалы пересекают ноль. "
        "Оба дополнительных интервала включают ноль и требуемый один процентный пункт.",
        "",
        "## Парные различия между C и A",
        "",
        "У C и A один предельный бюджет, но разные фактические расходы. G каждого правила рассчитан относительно "
        "случайной смеси его собственной цены. Для двух разностей ниже отдельного порога принятия нет.",
        "",
        "| Набор | Величина | Оценка | 95% ДИ по ID | 95% ДИ по опоре | Недоступно, ID / опора |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for ds, title in NAMES.items():
        result = data["e7-targets"]["datasets"][ds]
        for key, (label, scale) in PAIRED_DIFFERENCES.items():
            by_id, support = result["id"][key], result["support"][key]
            lines.append(
                f"| {title} | {label} | {display(result['point'][key], scale)} | "
                f"{bounds(by_id, scale)} | {bounds(support, scale)} | {by_id['invalid']} / {support['invalid']} |"
            )
    lines += [
        "",
        "Показаны сохранённые парные интервалы #50. Колонка «Недоступно» показывает число повторов без оценки. "
        "Для каждого типа ресэмплинга использованы 10 000 повторов PCG64, seed 42. "
        "Случайную смесь рассчитывали отдельно по наборам в каждой реплике. Вес каждого набора в макросреднем равен ½. "
        "ДИ условны на обученных моделях. На этих данных составной критерий не подтверждён.",
        "",
        "## Качество и цена на вопрос",
        "",
        "LLM и BGE указаны в токенах. У E6 при переключении оплачены обе ветки. "
        "Положительный остаток цены означает превышение лимита 60%. G показывает выигрыш F1 над случайной смесью той же ожидаемой цены. "
        "Две строки random используют долю графа или цену C соответственно. "
        "Последняя колонка показывает разрыв до oracle при общем потолке 60% для соответствующего типа выбора. "
        "При перерасходе сравнение с этим потолком опущено. Oracle использует известные исходы и служит верхней границей.",
    ]
    if "study" in data:
        lines += [
            "",
            "Две дополнительные строки по расхождениям EM взяты из вложенных фолдов PR #65 (a877aa7, на ревью). "
            "Перенос порогов сюда не входит.",
        ]
    for ds in ("musique", "hotpotqa"):
        lines += ["", "### " + NAMES[ds], ""]
        lines += table(policies(data, ds), data["e6-oracle"]["datasets"][ds])
    lines += ["", "Идентификатор сводки входов #50 (SHA-256) — `" + LINEAGE + "`."]
    if "study" in data:
        lines += ["SHA-256 отчёта #51 — `" + PAIRED + "`."]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--study", type=Path, help="Optional results/summary of the pinned #51 revision"
    )
    args = parser.parse_args()
    print(render(reports(args.study)), end="")
