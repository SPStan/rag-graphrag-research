# Как проверить результаты исследования

Начните с [отчёта для защиты](DEFENSE.md). В нём собраны выводы, ограничения, версии материалов, затраты времени и оставшиеся шаги.

[Препринт](../paper/routing/routing.pdf) · [Слайды](demo/routing.pdf) · [Демонстрация](demo/README.md) · [Проверка без вызовов моделей](PUBLIC_REPLAY.md)

## От результата к исходным данным

| Что проверить | Где посмотреть |
|---|---|
| Как сравнивали Dense RAG, HippoRAG 2 и RAPTOR на 500 вопросах каждого набора | [Выборки](DATA.md) · [Качество ответов](../results/summary/e3.md) · [Токены на точный ответ](../results/summary/e4-cost.md) |
| Почему для маршрутизации взяли 300 вопросов из тех же 500 | [Аудит данных](CASCADE_DATA_AUDIT.md) · [Протокол](ROUTER_PROTOCOL.md) · [Сохранённые прогнозы](RETROSPECTIVE_INPUTS.md) |
| Как проверяли одновременное выполнение порогов качества и расхода | [Критерии 95/60 и интервалы](../results/summary/routing-evidence.md) · [Затраты по стратегиям](../results/summary/routing54/costs.csv) |
| Как менялся результат при смене набора вопросов | [Три цели обучения](E7_TARGETS.md) · [Перенос между наборами](../results/summary/e7-transfer-paired.md) |

Проверка маршрутизации ретроспективная. В ней использованы сохранённые ответы на вопросы разработки. Границы публичного воспроизведения и перечень закрытых входов указаны в [инструкции](PUBLIC_REPLAY.md).

## Как менялась работа в течение семестра

| Этап | Обсуждение и изменения |
|---|---|
| Сентябрь · локальный стенд | [Первый коммит](https://github.com/SPStan/rag-graphrag-research/commit/6879ec2c1c78b284c17e13fb8aa6b3094eebe540) · [Диагностическое сравнение, PR #1](https://github.com/SPStan/rag-graphrag-research/pull/1) |
| Октябрь · протокол, индексы и первые сравнения | [Разбиение данных, #24](https://github.com/SPStan/rag-graphrag-research/pull/24) · [Индексы, #33](https://github.com/SPStan/rag-graphrag-research/pull/33) · [MuSiQue, #38](https://github.com/SPStan/rag-graphrag-research/pull/38) |
| Ноябрь · второй набор, качество и стоимость | [HotpotQA, #39](https://github.com/SPStan/rag-graphrag-research/pull/39) · [Парные интервалы, #40](https://github.com/SPStan/rag-graphrag-research/pull/40) · [Окупаемость, #41](https://github.com/SPStan/rag-graphrag-research/pull/41) |
| Декабрь · маршрутизация и материалы защиты | [Каскад, #62](https://github.com/SPStan/rag-graphrag-research/pull/62) · [Перенос, #65](https://github.com/SPStan/rag-graphrag-research/pull/65) · [Препринт, #72](https://github.com/SPStan/rag-graphrag-research/pull/72) · [Слайды, #70](https://github.com/SPStan/rag-graphrag-research/pull/70) |

В PR #62 можно проследить исправление от [замечаний 25 декабря](https://github.com/SPStan/rag-graphrag-research/pull/62#pullrequestreview-6508640261) до [повторного ревью 26 декабря](https://github.com/SPStan/rag-graphrag-research/pull/62#pullrequestreview-6513858148). В [коммите fb99aa7](https://github.com/SPStan/rag-graphrag-research/commit/fb99aa748d8b6422d4795cbb7779b4f95f8964f0) отчёт E6 пересобран из сохранённых данных E2. Измерение NER и его происхождение сохранены. [Как это проверить](E6_CASCADE.md).

[Журнал передачи работы](HANDOFF.md) и [список задач](TASKS.md) содержат записи на разные даты. В частности, отметка Draft для #62–65 относится к этапу ревью. Все четыре PR вошли в [историю master](https://github.com/SPStan/rag-graphrag-research/commits/master/). Текущий статус смотрите в [задачах](https://github.com/SPStan/rag-graphrag-research/issues) и [PR](https://github.com/SPStan/rag-graphrag-research/pulls).
