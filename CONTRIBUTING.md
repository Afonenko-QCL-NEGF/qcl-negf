# Работа с приложением

Начните с [архитектуры](docs/architecture.md). Вклад в модель, численные
операторы и решатель обсуждается в
[QCLNEGF.jl](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl).
Отделяйте изменение модели от реорганизации файлов и исправлений запуска.

## Проверки из корня проекта

Выберите проверку по затронутому коду. Для расчётов установите
[зависимости Runner](README.md). Для тестов Python понадобится uv, для сборки
руководства через задачу проекта — Deno.

| Область | Команда |
|---|---|
| [Все команды Runner, карточки V843 и генератор](docs/routes.md) без решения | `julia --startup-file=no --project=runner --check-bounds=yes runner/test/contracts/route_inventory.jl` |
| Роли и происхождение входов фазовой серии | `julia --startup-file=no --project=runner --check-bounds=yes runner/test/integration/modular_phase_series.jl` |
| Реестр и сводка опыта | `python3 -B -m unittest discover -s research/tests -v` |
| [План сравнения сеток M и S](docs/grid-check.md) | `python3 -B -m unittest discover -s research/tests -p test_grid_check.py -v` |
| Диагностические карты и окно расчёта | `python3 -IB lab/next/ms30/test_cards.py` и `python3 -IB lab/next/ms30/night/test_night.py` |
| Планирование и мониторинг без доступа к пулу | `python3 -B -m unittest discover -s lab/next -v` |
| Сборка серии на закреплённом Solver без решения | `QCL_TEST_JULIA=1 python3 -B -m unittest discover -s lab/next -p test_series.py -v` |
| Повторное чтение с общей памятью | `python3 -B research/qcl.py --db "$(mktemp -d)/memory.db" cycle --verify-files --samples 2 --interval 1` при наличии архива |
| Архив V843 при наличии локальных данных | `python3 research/qcl.py review` по [описанию](docs/research-cycle.md) |
| Runner | `julia --startup-file=no --project=runner -e 'using Pkg; Pkg.test(; julia_args=["--threads=2", "--check-bounds=yes"])'` |
| Читатель и контракты | `(cd analysis && uv run --locked --extra test pytest tests contracts-tests)` |
| Сквозное чтение результата Julia | `(cd analysis && uv run --locked --extra test pytest integration)` |
| Четыре длинные регрессии БДД с рестартом и чтением 8 + 8 шагов. Сравнение узлов и интегрирования по площади можно выбрать через `-k 'midpoint or radial'` | `(cd analysis && OPENBLAS_NUM_THREADS=1 uv run --locked --extra test pytest regression/test_bdd_pair.py)` |
| Руководство Runner с Documenter | `(cd runner && deno task docs)` |

Для изменения формата проверьте реальный файл производителя, независимое
чтение в Python и отказ на повреждённом входе. При обновлении Core через
Julia Pkg сверяйте ревизию и дерево в манифесте, фактически загруженный пакет
и зависимости в `runner/docs` и `runner/tools/quality`. Перед передачей
серии проверьте все три окружения командой `python3 research/qcl.py gates`
с аргументом `--core` и путём к Git-копии Solver. Воспроизведите [локальный пример](README.md).

## Что приложить к изменению

Укажите цель, изменившееся поведение, команды и их результаты. Отметьте,
что осталось непроверенным. Включайте только необходимые тестовые данные.
Крупные результаты, рабочие журналы, среды и настройки площадки храните
вне Git. Для научных выводов укажите условия, меру, единицы, допуск,
[контрольный пример и ограничения](docs/research-workflow.md).
