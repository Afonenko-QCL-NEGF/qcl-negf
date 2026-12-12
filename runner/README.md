# QCLNEGFRunner.jl

Runner запускает [QCLNEGF.jl](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl)
в Julia 1.13.x. [Project.toml](Project.toml) задаёт источник ядра, а
[Manifest.toml](Manifest.toml) фиксирует дерево пакета и зависимости.

## Выбор команды

Начните с [локального расчёта](../README.md). Ниже приведены аргументы
для `julia --startup-file=no runner/bin/qcl-negf` из корня приложения.

| Аргументы | Назначение |
|---|---|
| `plan CONFIG --max-runs N` | Разрешить входы YAML, проверить лимит числа расчётов, вывести план JSON |
| `compare-plans LEFT RIGHT` | Сопоставить параметры и реализации двух планов без решения уравнений |
| `run-plan PLAN OUTPUT` | Выполнить план и записать результаты. Для одного расчёта добавить `--execution-id ID` |
| `analyze RESULTS OUTPUT` | Создать отчёт по записанным данным |
| `run-linked INPUT OUTPUT` | Выполнить связанное обновление с подготовленным входом |
| `linked-study CARD.toml OUT --check true` | Проверить входы связанного исследования до расчёта |

Для строгой проверки сборки передайте `--strict-build` обеим командам
`plan` и `run-plan`. Для проверки составного плана используйте
[пример с двумя расчётами](../examples/experiment-contract-smoke.yaml)
и `--max-runs 2`.

## Одна точка из общей карточки

Передайте путь к карточке, отдельный каталог вывода и идентификатор
независимого случая вместо `CARD.toml`, `OUT` и `ID`.

```bash
julia --startup-file=no runner/bin/qcl-negf linked-study CARD.toml OUT --case ID --check true
julia --startup-file=no runner/bin/qcl-negf linked-study CARD.toml OUT --case ID
```

Runner проверяет структуру всей карточки и сохраняет исходные имена файлов
выбранного случая. Для сохранённого источника доступны `--input` и
`--historical-recipe`. Случаи с `resume`, `requires`, `current_gate` или
`assertion` выполняются в составе полного исследования.

При условном пропуске статус случая равен `skipped`, а его собственной
оценки — `not_evaluated`. При отмене исследование сохраняет событие
`cancelled`, прекращает запуск новых случаев и возвращает код 130.

[Конфигурация](docs/src/user/configuration.md) · [Результаты и возобновление](docs/src/user/results.md) ·
[Ресурсы](docs/src/user/resources.md) · [Независимый анализ](../analysis/README.md) ·
[Архитектура](docs/src/developer/architecture.md) · [Лицензия MIT](LICENSE)
