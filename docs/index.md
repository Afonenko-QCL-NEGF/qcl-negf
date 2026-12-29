# Документация QCL NEGF

| Задача | С чего начать |
|---|---|
| Разобрать модели функций Грина и маршруты Solver | [От одного уровня до тока в поле](green-functions.md) |
| Установить действующие параметры запуска и рестарта | [Маршруты от источника до Analysis](routes.md) |
| Выбрать Ванье или БДД, уточнить рассеяние и проверить поле | [Модульный Solver, E0 и M1–M10](modular.md) |
| Выполнить локальную проверку | [Первый расчёт](../README.md) и [команды Runner](../runner/README.md) |
| Проверить ход исследования | [Текущее состояние](../research/CURRENT.md) и [проверка выводов](research-workflow.md) |
| Задать исследование и проверить параметры | [Конфигурация и план](../runner/docs/src/user/configuration.md), [примеры YAML](../runner/examples/config/) |
| Продолжить расчёт | [Контрольные точки](../runner/docs/src/user/results.md), [ресурсы](../runner/docs/src/user/resources.md) |
| Прочитать и сравнить результаты | [Python и форматы данных](../analysis/README.md), [сопоставимость](../runner/docs/src/user/comparison.md), [графики](../runner/docs/src/user/plotting.md) |
| Запустить задание на вычислительной станции | [Лаборатория HTCondor](../lab/README.md) |
| Изменить приложение | [Архитектура](architecture.md), [API Runner](../runner/docs/src/api/public.md), [проверки](../CONTRIBUTING.md) |
| Проверить прежние решения и возвраты | [Исследовательский цикл](research-cycle.md) |
| Изучить ревизию от 12 декабря 2026 года | [Физика](../research/transport-review-2026-12-12.md), [Runner и скрипты](runner-review-2026-12-12.md), [производительность](performance-review-2026-12-12.md) |

## Физическая модель

Уравнения и методы описаны в
[руководстве ядра](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/tree/main/docs/src).
Версию ядра для конкретного расчёта определяйте по его плану и манифесту.
Документация ветки `main` может описывать более новую реализацию.

## Поиск прежней работы

Исторические исследования, отчёты и планы доступны в
[снимке до реорганизации](https://github.com/Afonenko-QCL-NEGF/qcl-negf/tree/archive/pre-clean-2026-12-12).
Для проверки старого вывода найдите исходный опыт и ревизии расчёта.
Действующие решения собраны в [текущем состоянии](../research/CURRENT.md).
