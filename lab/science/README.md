# Малый расчёт Runner через HTCondor

Пример проверяет путь от YAML до возвращённого результата. Нужны Linux,
Julia 1.13 и зависимости из `runner/Manifest.toml`, доступные для учётной
записи задания на исполнителе. [Скрипт запуска](payload.sh) использует
один поток Julia и один поток OpenBLAS. [Файл подачи](short-run.submit)
запрашивает 1 CPU, 5 ГиБ памяти и 256 МиБ диска. Политика удаления срабатывает
для выполняющегося задания после 600 секунд в этом состоянии.

## Подготовить входы

Создайте [каталог попытки](../README.md) на узле подачи. В примере `run`
содержит его абсолютный путь, а `checkout` указывает на локальную копию
приложения на том же узле. Если на узле нет исходников, подготовьте комплект
на рабочем компьютере и перенесите в каталог попытки до проверки HTCondor.

Команды берут файлы из выбранного коммита, без незакоммиченных изменений,
локальных окружений и старых результатов.

```sh
(
  set -eu
  : "${checkout:?Specify the repository path}" "${run:?Specify the attempt path}"
  cd "$run"
  test ! -e runner && test ! -e plan.json || exit 1
  git -C "$checkout" rev-parse HEAD > revision.txt
  git -C "$checkout" archive -o "$run/inputs.tar" "$(cat revision.txt)" runner lab/science
  tar -xf inputs.tar
  cp lab/science/short-run.submit lab/science/payload.sh .
  julia --startup-file=no --project=runner -e 'using Pkg; Pkg.instantiate()'
  julia --startup-file=no --project=runner runner/bin/qcl-negf plan \
    runner/examples/config/stationary-smoke.yaml > plan.json
  sha256sum plan.json runner/Manifest.toml short-run.submit payload.sh > SHA256SUMS
)
```

## Проверить и подать

В каталоге попытки проверьте состав входов и выходов. Первый шаг не создаёт
задание в очереди.

```sh
cd "$run" && sha256sum -c SHA256SUMS && condor_submit -dry-run short-run.ad short-run.submit
```

В `short-run.ad` проверьте рабочую папку, ограничения ресурсов, входы
`runner` и `plan.json`, возврат `result` при завершении. Для реальной подачи
выполните один раз из той же папки.

```sh
condor_submit -terse short-run.submit > jobid.txt
cat jobid.txt
```

Сохраните идентификатор `ClusterId.ProcId` из первой колонки. При задержке
ответа проверьте `condor_q -nobatch` и журнал до повторной подачи.

## Прочитать результат

Проверьте `condor_history "$job" -limit 1 -af JobStatus ExitBySignal ExitCode LastRemoteHost`,
подставив идентификатор в переменную `job`. Сверьте журнал `scientific.*.log`,
стандартные потоки `.out` и `.err` и файл `result/series_result.json`.
При штатном завершении процесса всё ещё возможны несходимость или отказ точки.
Проверьте [формат и качество результата](../../runner/docs/src/user/results.md)
и [независимое чтение в Python](../../analysis/README.md).
Для [продолжения по контрольной точке](../checkpoint-storage.md) нужна
отдельная настройка передачи файлов.
