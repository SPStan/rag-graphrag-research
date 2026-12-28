# Публичная проверка E6 и E7 · #55

[Протокол #46](ROUTER_PROTOCOL.md) · [Исходные SHA](../results/summary/e7-replay-pins.json) · [Условия E7](E7_TARGETS.md)

## Запуск из корня чистого клона

Подготовьте окружение заранее. Проверено на macOS arm64 26.6.2 с Python 3.12.6,
NumPy 2.2.6, Matplotlib 3.11.2, Pillow 13.0.0, requests 2.32.5 и python-dotenv 1.1.1.
Для отдельного запуска тестов нужен pytest. Ключи, файлы .env и сервисы не требуются.

```sh
python -B -m scripts.public_replay --out ../replay55
python -B -m pytest -p no:cacheprovider -q tests/test_public_replay.py tests/test_routing_cost.py
```

Каждый запуск требует нового выходного каталога вне клона. При различии PNG
команда возвращает ошибку и оставляет файл для сравнения. На другой платформе
шрифты, FreeType или версия Matplotlib могут изменить растеризацию. Для отдельной
сверки чисел выполните `python -B -m scripts.public_replay --tables-only --out ../tables55`.
Допуск нулевой для всех отображённых знаков. Для Markdown и исходников Python
CRLF приводятся к LF. JSON и PNG проверяются по исходным байтам.
Порядок строк восстановлен по правилам публикации до сортировки ключей JSON.
Случайной выборки при выводе нет. Seed 42 относится к исходному протоколу.

## Журнал · 27 декабря 2026, UTC

Два локальных клона без жёстких ссылок. В каждый добавлен только код проверки,
в первый также тесты. Запуск с пустым окружением через env -i, временными HOME
и MPLCONFIGDIR, Python -B и обработчиком sys.addaudithook, отклоняющим события
socket.* и открытие путей приватных входов, сырых журналов и .env.
Сетевых обращений Python не зарегистрировано. Изоляция проверялась на уровне Python.
Указано время команд с прогретым кэшем шрифтов, без клонирования.

- master `8b21161592e512fd6be9aedd8047407c84ca51e3` с локальным scripts/public_replay.py (SHA-256 `d4200e3691804ffaa3ca970a9096183a5cafb05cebced3f9dd3bd8f0b62dddad`). За 0,61 с совпали все 9 SHA current, ссылка на снимок #50, четыре полных файла и публичная часть таблицы.
- Отдельный клон #65 `8571234fc61c68e3bc2b416a1532f00f8f86041a` с тем же файлом команды. В его корне выполнено `python -B -m scripts.public_replay --transfer --out ../transfer55`. За 0,73 с повторены базовые совпадения и сверены три дополнительных JSON, привязка к study-lock, две таблицы и рисунок. Флаг требует исходников и агрегатов #65 в том же клоне. После изменения версии входов проверка останавливается.
- 17 целевых тестов прошли за 0,23 с. Четыре теста команды, восемь из test_routing_cost и пять отдельных проверок ниже. Ruff check и format --check пройдены на двух новых файлах Python.

```sh
python -B -m pytest -p no:cacheprovider -q tests/test_public_replay.py tests/test_routing_cost.py \
  tests/test_e6_cascade.py::test_folds_group_normalized_duplicates \
  tests/test_e6_cascade.py::test_thresholds_and_missing_signals \
  tests/test_e6_oracle.py::test_measured_ner_bound_to_baseline \
  tests/test_e7_targets.py::test_signed_difference_and_branch_cost \
  tests/test_e7_targets.py::test_replay_chain_and_pretraining_barrier
```

Проверены пропущенные и повторные исходы, неизвестный расход, повторный учёт операций,
состав разбиения, изменение SHA, граница доступной таблицы и отказ перезаписать каталог.

| Версия | Артефакт | Совпадение | SHA-256 полученных байтов |
|---|---|---|---|
| master | e6-cascade.md | Байт в байт | `b56565eb16693ededba4f565899dbfe4bae4111a744dfaa8525ba5d8f3074df4` |
| master | e6-cascade.png | Байт в байт | `5d432cf86447cfab8d6cacaf3b70b390644297e363150e5831dca6663f96b41b` |
| master | e6-oracle.png | Байт в байт | `b06b75621ff4436c8c2a16d11fec84e22101c27bbfc144bb33914a2e14078bd0` |
| master | e7-targets.png | Байт в байт | `536a03036a20610d6c63c62a714d6d5c28b893acd2b00dc60dec8f4cf7dda9eb` |
| master | e7-targets.public.md | Префикс | `10107627bc625f3c63034d389b1e5ced74538f5b87b3aaf9e30c8705fd317355` |
| #65 | e7-transfer-paired.md | Байт в байт | `861c4bf19bbdc485353ad2a4579b919d5419102526712ab7f0dde04df7b50ba4` |
| #65 | e7-transfer-paired.png | Байт в байт | `cab840a5fd7f648c68fe2cf09fe0e1fccb4a0d103126886632b05d5365782ecc` |
| #65 | e7-transfer.md | Байт в байт | `7e308c87c304a0af49979da123da0c22aea1c241df113f91817530df98ad0bd5` |

### Повторная проверка после фиксации хеша манифеста

Второй запуск в двух новых клонах включал дополнительную проверку SHA-256
самого e7-replay-pins.json (`864fc8cf4f42bdf64d3712362a3d3422d145f7eb48686cef0d80add8388c8810`).
Итоговый SHA-256 scripts/public_replay.py — `d787a4db4c8d79c4a5688c68042b4e6e92679f3f90026f8631f625d6df8a5ffe`.
Все перечисленные совпадения подтверждены, прошли 17 тестов.

Отдельно на машине владельца собрана полная таблица e7-targets.md. Файлы
support.json и predictions.json обоих наборов прошли проверку по sealed-run.json,
а его канонический SHA совпал с snapshot_sha256 в e7-targets.json.
Функции markdown и overlap_table дали точное совпадение всех байтов с Git,
SHA-256 `2d6841091bf20b1d805de25fcd55aca46ae0eed53fe3670ea687dceece449200`.
Этот шаг требует согласованного доступа к закрытым данным у Елисея Иванова.

## Границы проверки

- В e7-targets.public.md есть все строки политик и интервалов до раздела об общей опоре. Для воспроизведения оставшихся строк функция overlap_table требует приватные support.json и predictions.json по ID. Команда показывает PREFIX и SKIP. Из опубликованной таблицы для сравнения читается только эталон, значения формируются из JSON.
- Публичные агрегаты позволяют проверить отображение сохранённых чисел. Пересчёт метрик, стоимости и интервалов по отдельным ответам требует закрытых пар, журналов и решений. Процедура доступа к исходным данным подлежит согласованию с хранителем. Условия закрытого воспроизведения приведены в [E6](E6_CASCADE.md) и [E7](E7_TARGETS.md).
- Обучение, извлечение сущностей и генерация ответов в команду не входят. Полный прогон с моделями требует отдельных входов, разрешения и лимита по [протоколу](ROUTER_PROTOCOL.md). Для #52–54 нужны согласованные результаты этих этапов.
