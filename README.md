# QCL NEGF

Приложение для расчёта квантового транспорта в квантово-каскадных лазерах
методом неравновесных функций Грина. [Runner](runner/README.md) готовит
входы и вызывает [физическое ядро](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl).
[Пакет анализа](analysis/README.md) независимо проверяет сохранённые результаты.

[Функции Грина и маршруты Solver](docs/green-functions.md) ·
[Библиотека источников и проверок NEGF](research/knowledge/literature/README.md) ·
[План сходимости V843](research/program/convergence.md) · [Состояние исследования](research/CURRENT.md) ·
[Инструменты исследования](docs/research-cycle.md) · [Документация](docs/index.md) ·
[Лаборатория HTCondor](lab/README.md) · [Разработка](CONTRIBUTING.md)

## Текущая программа V843

С 29 декабря ведём [проверку ВАХ через S3 и M6](research/program/iv29.md).
Сначала проверяем [фактическую задачу на старте и при рестарте](docs/routes.md), спектр
и обмен энергией. Затем сопоставляем токи на общем входе и уточняем
первое плечо. [Текущий статус](research/CURRENT.md) содержит первый
отказ и ближайшее решение. Прошлые смены остаются в истории.

Для новых серий проверяем совместимость опубликованных `main` приложения
и единого Solver. В [матрице внедрения](AGENTS.md#внедрение-метода) отдельно
отмечаем проверку метода через общую карточку, CLI, Solver, рестарт и Analysis,
а также его применение в самой серии.

Строгий результат показывает, какие точки прошли все критерии. Отдельная
качественная карта показывает тенденции и ограничения по данным, которые
Analysis читает независимо. Диагностические точки на карте остаются вне
числа принятых.

## Первый локальный расчёт

Нужны Julia 1.13.x и доступ к зависимостям при первой установке.
Выполните из корня проекта в оболочке Bash. Каждый запуск получает
отдельный временный каталог. Очередь и архив расчётов не требуются.

```bash
julia --startup-file=no --project=runner -e 'using Pkg; Pkg.instantiate()'
run_dir=$(mktemp -d)
julia --startup-file=no runner/bin/qcl-negf plan \
    runner/examples/config/stationary-smoke.yaml --max-runs 1 > "$run_dir/plan.json"
julia --startup-file=no runner/bin/qcl-negf run-plan \
    "$run_dir/plan.json" "$run_dir/result" > "$run_dir/run.json"
julia --startup-file=no runner/bin/qcl-negf analyze \
    "$run_dir/result" "$run_dir/report"
```

Последняя команда выводит путь к `report.md`. Сверьте параметры плана
и статус точки в отчёте. [Пример](runner/examples/config/stationary-smoke.yaml)
ограничен двумя итерациями SCBA. Он проверяет запуск и чтение результата.
Для вывода о сходимости и физической достоверности нужны
[отдельные проверки](docs/research-workflow.md).

В той же оболочке можно прочитать метаданные средствами Python 3.14 и uv.
Передайте фактический статус из `run.json`. Без него команда
[предполагает, что задание продолжается](analysis/README.md).

```bash
status=$(python3 -c 'import json, sys; print(json.load(sys.stdin)["status"])' < "$run_dir/run.json")
uv run --project analysis --locked qcl-negf-results preview "$run_dir/result" --status "$status"
```

Для этого примера ожидаются `completed_with_warnings` и одна точка
с `quality = unconverged`. Значение `complete` относится к комплектности
файлов выбранного профиля.

[Лицензия MIT](LICENSE)
