# Выборочные проверки Julia

Сценарий [check.jl](check.jl) использует отдельное окружение с локальным
Runner. Ревизия и дерево QCLNEGF в его манифесте должны совпадать с
[рабочим манифестом](../../Manifest.toml). Выполните из корня приложения
на Julia 1.13.x.

```sh
OPENBLAS_NUM_THREADS=1 JULIA_NUM_THREADS=1 julia --startup-file=no --project=runner/tools/quality -e 'using Pkg; Pkg.instantiate(); Pkg.status()'
OPENBLAS_NUM_THREADS=1 JULIA_NUM_THREADS=1 julia --startup-file=no --project=runner/tools/quality runner/tools/quality/check.jl
```

- JET проверяет четыре вызова. Для переноса LO отобраны отчёты с
  конечным кадром в Core.
- ExplicitImports проверяет импорты модуля конфигурации Runner.
  Динамическая диспетчеризация и загрузка исходников ограничивают
  полноту статического анализа.
- Aqua проверяет экспорты и параметры типов. Отдельные тесты проверяют
  принадлежность типов модели ядру и отсутствие зависимостей YAML и HDF5
  в выбранных модулях ядра.

Сохраняйте версию Julia, обе ревизии и вывод рядом с результатом проверки.
Для тестов расчёта и форматов см. [руководство разработчика](../../../CONTRIBUTING.md).
