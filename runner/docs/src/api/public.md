```@meta
CurrentModule = QCLNEGFRunner
```

# Публичный API

## Типы и операции

```@docs
ExecutionConfiguration
ProgressOutputConfiguration
DeviceGeometryConfiguration
OutputConfiguration
ConvergenceStudyConfiguration
StudyMethodConfiguration
StudyConfiguration
ResolvedRunConfiguration
ConfigurationProvenance
ConfigurationError
ConfiguredProblem
ConfiguredRunResult
ConfiguredExecutionResult
ProductionStudyResult
ProgressMetric
ProgressSnapshot
ProgressReporter
MethodDescriptor
MethodPoint
MethodRun
MethodComparisonRow
ExpertComparison
run_production_sweep
load_run_configuration
configuration_source
resolved_configuration_dict
physical_parameters
numerical_parameters
solver_options
production_options
algorithm_options
configuration_output_directory
configure_execution!
build_configured_problem
run_from_configuration
run_comparison_study
run_convergence_study
run_production_study
save_checkpoint
load_checkpoint
load_production_restart
save_production_summary
save_optical_response
save_kernel_diagnostics
plot_band_profile
plot_spectral_map
plot_convergence
plot_current_spectrum
plot_conditioning
plot_reference_figure3a
plot_reference_iv
plot_reference_gain
compact_number
latest_progress
begin_progress_stage!
update_progress!
end_progress_stage!
save_progress_snapshot
save_progress_dashboard
load_method_run
load_method_catalog
compare_method_runs
save_expert_report
generate_expert_report
plot_method_comparison
save_production_study_plots
```

## Модели и научные расчёты

```@docs
QCLNEGFRunner.QCLScientificWorkflow.ScientificPointResult
QCLNEGFRunner.QCLScientificWorkflow.postprocess_series
QCLNEGFRunner.QCLScientificWorkflow.render_saved_snapshot
QCLNEGFRunner.QCLScientificWorkflow
QCLNEGFRunner.QCLScientificWorkflow.load_scientific_plan
QCLNEGFRunner.QCLScientificWorkflow.resolve_scientific_plan
QCLNEGFRunner.QCLScientificWorkflow.compare_scientific_plans
QCLNEGFRunner.scientific_variant_grid
QCLNEGFRunner.QCLScientificWorkflow.VoltageContinuation
QCLNEGFRunner.QCLScientificWorkflow.ScientificPoint
QCLNEGFRunner.QCLScientificWorkflow.execute_scientific_plan
QCLNEGFRunner.QCLScientificWorkflow.write_scientific_plan
QCLNEGFRunner.QCLScientificWorkflow.differential_conductance
QCLNEGFRunner.QCLScientificWorkflow.write_scientific_result
QCLNEGFRunner.QCLScientificWorkflow.is_scientific_definition
QCLNEGFRunner.configured_resource_plan
```

## Входы и планы LinkedTransport

```@docs
QCLNEGFRunner.freeze_linked_input
QCLNEGFRunner.resolve_linked_study
QCLNEGFRunner.run_equilibrium
```

## Подготовка и повторная проверка БДД

Для оценки ресурсов одной заявки используйте `plan_equilibrium_pair`.
Сохраните план и передайте его через `frozen` при выполнении пары.
С параметром `evidence=true` в обеих операциях можно проверить в Analysis
каждый свободный шаг исходного расчёта и рестарта.

В карточке БДД с полем укажите `bdd_start = "first-map-v2"`, чтобы
сохранить первую подстановку. Параметр независим от `evidence`.
План учитывает дополнительную память `start_work` и диск `start_disk`
каждой роли. Без этого ключа сохраняется прежний формат и смета.

Если первая подстановка поля выполнена, `bdd_start.toml` содержит
источник, параметры, проверяемые контрольные суммы и измеренный профиль
до подгонки заряда. Файлы `bdd_start_{r,n,p,h,U}.bin` хранят вход
в E₀ на осях ранг × ранг × энергия × кольцо, U по ячейкам.
`bdd_start_{occupied,empty,upper}.bin` хранят обе плотности и комплексную
диагональ верхней линии в E₀⁻¹ по ячейкам, центральным энергиям и кольцам.
Для профиля применяется мера gₛ wₖ h/(2π N₀) на том же входе. Массивы
хранятся по столбцам. Нормировки, порядок байтов, геометрия, модель и
правило должны совпасть при независимом чтении. До проверки профиля и
заполнения различие хешей само по себе не подтверждает второй старт.

При переносе из всей занятой компоненты запись `transfer` содержит
`thermal_response` вместе с полным откликом `response`, равным прямому
числу до переноса. В истории это пара `occupied_transfer`. Деление
неудачного пробного шага разрешено только в подготовке после первого
шага. В `halving.rejected` для каждой пробы записаны разность числа
с целью, тепловой отклик и запас занятой компоненты в долях N₀.
В `halving.fraction` записана принятая доля шага. При первичном
чтении и рестарте проверяются границы переноса и исходный вход.

Вторая версия индекса `qcl-bdd-start/v2` содержит `zero_transfer` с
номером последнего нулевого шага и SHA-256 по каждому r, n, p, h, U
у опоры, использованного состояния и последнего свежего предложения.
Эти отпечатки сняты до выбора и повторены в `matsubara.continuation`.
Для первичной задачи выбранный набор должен совпасть с пятью файлами
входа. При рестарте сами файлы сравниваются с подготовленной точкой.

В `matsubara.continuation` правило `start_rule = "first-map-v2"` требует
`start_sha256` текущего индекса и `start_origin_sha256` исходного.
Последний входит в печать контрольной точки. На первичной траектории
их значения совпадают. Источник `fresh` означает успешный нуль, `anchor`
означает диагностическое продолжение с опоры. При рестарте источник
`prepared` связан с матрицами подготовленного состояния и SHA предыдущей
сводки. Перезапуск не образует второй старт. Заблокированный переход
не создаёт индекс первой подстановки.

Функция `profile_equilibrium` повторяет свободный участок готовой
первичной траектории. Для одного измерения на сохранённых матрицах
используйте `replay_equilibrium_state`. Совпадение траекторий и выполнение
физических критериев проверяются отдельно.

```@docs
QCLNEGFRunner.plan_equilibrium_pair
QCLNEGFRunner.run_equilibrium_pair
QCLNEGFRunner.profile_equilibrium
QCLNEGFRunner.compare_equilibrium_pair
QCLNEGFRunner.replay_equilibrium_state
```

## Адаптер численного решателя

`QCLNEGF.solve_production` принимает функцию обратного вызова для передачи
контрольной точки в памяти. Runner записывает состояние на диск и
проверяет совместимость данных при возобновлении.

```@docs
QCLNEGFRunner.solve_production
```

## Запуск из командной строки и перенос файлов с узла

```@docs
QCLNEGFRunner.main
QCLNEGFRunner.execute_scientific_plan_staged
QCLNEGFRunner.stage_result_tree
scattering_options(::ResolvedRunConfiguration)
```
