# Выбор между Dense RAG и HippoRAG 2

[Слайды](https://github.com/SPStan/rag-graphrag-research/blob/588841f9edcccee0ba91646876a099de9f41526e/docs/demo/routing.pptx) · [PDF](https://github.com/SPStan/rag-graphrag-research/blob/588841f9edcccee0ba91646876a099de9f41526e/docs/demo/routing.pdf) · [Препринт](https://github.com/SPStan/rag-graphrag-research/blob/62edb076e7b41e1152742af5fdd3071ba10cece6/paper/routing/routing.pdf) · [Демонстрация](https://github.com/SPStan/rag-graphrag-research/blob/588841f9edcccee0ba91646876a099de9f41526e/docs/demo/index.html) · [Форма репетиции](rehearsal/README.md)

## Результат

На 500 вопросах каждого набора граф повысил F1. На MuSiQue он стоил 3,11 цены Dense при лимите 3, а на HotpotQA прирост 5,67 п.п. превысил ожидаемые 2. По токенам на точный ответ окупаемости в модели E4 нет. Первая гипотеза не подтвердилась.

В согласованной ретроспективе на 300 + 300 вопросах разработки проверил исходные внешние прогнозы C_Ridge. Правило не подтвердило одновременно 95% качества графа и лимит 60% его цены. Выигрыш над смесью той же цены составил +3,13 п.п. F1 на MuSiQue и −2,58 на HotpotQA. Среднее +0,27 п.п. с 95% интервалом от −1,07 до +1,61. При переносе в обе стороны интервалы выигрыша также включают ноль. При переносе на HotpotQA расход составил 63,55% цены графа.

Общие опорные документы между частями разбиений ограничивают вывод. Независимой проверки на новых вопросах не было. Следующий вопрос — как заранее ограничить расход при смене корпуса и сохранить выигрыш над случайным выбором той же цены?

## Версии для сверки

| Задача | Сохранённый материал |
|---|---|
| База | [Код и README](https://github.com/SPStan/rag-graphrag-research/tree/8b21161592e512fd6be9aedd8047407c84ca51e3) · [Протокол](ROUTER_PROTOCOL.md) · [E3](../results/summary/e3.md) · [E4](../results/summary/e4-cost.md) |
| #51 | [Перенос a877aa7](https://github.com/SPStan/rag-graphrag-research/blob/a877aa778cc3edd02440fd95253330de78f5a7cb/results/summary/e7-transfer-paired.md) · [CI](https://github.com/SPStan/rag-graphrag-research/actions/runs/52278929882) |
| #52 | [Журнал retro52-oof-v1](https://github.com/SPStan/rag-graphrag-research/blob/b53c20ecb50239dfdea86af0c2cc57f900158ee3/docs/RETROSPECTIVE_INPUTS.md) · [Сводка](https://github.com/SPStan/rag-graphrag-research/blob/b53c20ecb50239dfdea86af0c2cc57f900158ee3/results/summary/retrospective-c-ridge.json) |
| #53 | [Проверка четырёх условий](https://github.com/SPStan/rag-graphrag-research/blob/c615f32b87e8bab2320fe0d6ea16d555fef7d386/results/summary/routing-evidence.md) |
| #54 | [Фактические затраты, рисунки и переключения](https://github.com/SPStan/rag-graphrag-research/blob/a44f4f357702048f89322de3e4d1cf6577e354c7/docs/ROUTING_FIGURES.md) |
| #55 | [Воспроизведение из чистой копии](https://github.com/SPStan/rag-graphrag-research/blob/69eb3f5ab965050991db856cfc1b67da20a19ae6/docs/PUBLIC_REPLAY.md) |
| #56 | [Исходники и проверка статьи](https://github.com/SPStan/rag-graphrag-research/blob/62edb076e7b41e1152742af5fdd3071ba10cece6/paper/routing/README.md) · [Сборка routing56-review2](https://github.com/SPStan/rag-graphrag-research/blob/62edb076e7b41e1152742af5fdd3071ba10cece6/paper/routing/BUILD.md) |
| #57 | [Сценарий demo57-review2](https://github.com/SPStan/rag-graphrag-research/blob/588841f9edcccee0ba91646876a099de9f41526e/docs/demo/README.md) · [Суммы файлов](https://github.com/SPStan/rag-graphrag-research/blob/588841f9edcccee0ba91646876a099de9f41526e/docs/demo/SHA256SUMS) |
| #58 | [Порядок репетиции](rehearsal/README.md) |

## Контрольная сборка 28 декабря 2026 года

Временная сборка review58-v1 объединяет опубликованные файлы задач #51–57 без слияния веток. Для проверки возьмите исходники #51, добавьте файлы соответствующих задач из указанных версий по их путям. Команды для среды воспроизведения из #55 выполняются из корня в новые каталоги.

```sh
python -B -m scripts.public_replay --transfer --out ../audit58
python -B -m scripts.routing_evidence --study results/summary > ../summary58.md
cmp ../summary58.md results/summary/routing-evidence.md
python -B -m scripts.routing_figures --study results/summary --from-reports --out ../plots58
cmp ../plots58/costs.csv results/summary/routing54/costs.csv
(cd paper/routing && shasum -a 256 -c SHA256SUMS)
(cd docs/demo && shasum -a 256 -c SHA256SUMS)
```

Совпали 9/9 SHA базы и 3/3 SHA переноса. Для E7 получена публичная часть таблицы до расчёта общей опоры. Для самого пересечения нужны приватные входы. Таблица #53, 130 строк CSV #54, три PNG и три PDF графиков совпали побайтно. Проверены шесть сумм статьи и три суммы демо. В совмещённой копии прошли 39 тестов воспроизведения, ретроспективы, стоимости, сравнения, графиков и демо.

## Подготовка к выступлению

Семь основных слайдов рассчитаны на 4 мин 30 с, ещё пять предназначены для вопросов. 28 декабря в Яндекс Браузере 26.12 на Mac без сети проверены оба режима демо на каждом наборе, раскрытие веток, уравнивание цены и двукратное скачивание тестовой записи с остановленным таймером. Неотмеченные поля попадают в файл. Подсказки в ответы не копируются.

По карточкам #52–58 ориентир в среднем 3 часа на задачу (21 ч на семь задач). Активное время отдельно не измерялось. Это оценка по плану. Время машинных команд приведено в журналах, оно не заменяет время студента.

**Остаётся выполнить** реальное выступление с таймером и записью, добавить собственные ответы, замечания, исправления и фактическую длительность. Перед сдачей повторить проверку ссылок, показать именную презентацию руководителю в чате и получить его отзыв и оценку.
