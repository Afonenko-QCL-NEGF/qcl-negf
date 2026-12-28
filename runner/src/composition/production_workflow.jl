function _validate_production_checkpoint_prefix(checkpoint_prefix::AbstractString)
    occursin(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$", checkpoint_prefix) ||
        throw(ArgumentError("checkpoint_prefix is not a portable filename stem"))
    return checkpoint_prefix
end

function _production_checkpoint_name(
    output_directory::AbstractString,
    checkpoint_prefix::AbstractString,
    temperature_index::Integer,
    voltage_index::Integer,
)
    _validate_production_checkpoint_prefix(checkpoint_prefix)
    return joinpath(
        output_directory,
        "$(checkpoint_prefix)_T$(temperature_index)_V$(voltage_index).h5",
    )
end

function _configured_optical_response!(
    metrics::Dict{Symbol,Float64},
    solution::NEGFSolution,
    photon_energies,
    path::Union{Nothing,AbstractString};
    edge_tolerance::Real = 1e-4,
    threaded::Bool = true,
)
    response =
        bare_bubble_optical_response(solution, photon_energies; edge_tolerance, threaded)
    path === nothing || save_optical_response(path, response)
    metrics[:optical_trusted_fraction] = count(response.trusted) / length(response.trusted)
    metrics[:optical_max_edge_loss] = maximum(response.edge_loss)
    eligible = findall(response.trusted)
    if isempty(eligible)
        metrics[:gain_peak_per_cm] = NaN
        metrics[:gain_peak_energy_eV] = NaN
        metrics[:gain_peak_frequency_Hz] = NaN
    else
        peak = peak_gain(response)
        metrics[:gain_peak_per_cm] = Float64(ustrip(u"cm^-1", peak.gain))
        metrics[:gain_peak_energy_eV] = _electronvolts(peak.photon_energy)
        metrics[:gain_peak_frequency_Hz] = Float64(ustrip(u"Hz", peak.frequency))
    end
    return response
end

_inferred_lo_temperature(p, temperature) = p.Tᴸᴼ == p.Tᴸ ? temperature : p.Tᴸᴼ

function _sweep_process_status(records)
    any(r -> r.status === :execution_failed, records) && return :failed
    return all(r -> r.converged && isempty(r.warnings), records) ?
        :completed : :completed_with_warnings
end

function _sweep_axes(p, voltage, temperature, lo = _inferred_lo_temperature(p, temperature))
    return (
        voltage_per_period_V = Float64(ustrip(u"V", voltage)),
        temperature_K = _kelvin(temperature),
        lo_temperature_K = _kelvin(lo),
    )
end

function _retarget_point(base::NEGFProblem, algorithms::AlgorithmOptions, point)
    algorithms.embedding === :periodic_surface && !iszero(point.voltage_per_period_V) &&
        throw(ArgumentError("periodic_surface requires zero bias"))
    return retarget_problem(
        base;
        V_period = point.voltage_per_period_V*u"V",
        Tᴸ = point.temperature_K*u"K",
        Tᴸᴼ = point.lo_temperature_K*u"K",
        energy_shift = algorithms.energy_shift,
    )
end

# Adjacent voltages share all other discretization settings. Adaptation can
# change both the number of energy nodes and the energies at those nodes.
_same_voltage_grid(source, target) =
    source.N_E == target.N_E && source.E_min == target.E_min && source.E_max == target.E_max

function _strict_voltage_state(solution)
    return solution.converged && solution.scba.converged &&
           solution.scba.status === :converged &&
           solution.scba.quality === :strictly_converged
end

function _sweep_contract(options, production, adaptation, kernels; terminal)
    adaptive = adaptation.mode !== :none
    return Dict{String,Any}(
        "schema"=>"qcl-negf-sweep-restart-v1",
        "verify_fft_roundoff"=>production.verify_fft_roundoff,
        "domain_adaptation"=>adaptive ? _runtime_typed_identity(adaptation)["fields"] : nothing,
        "adaptive_kernel_options"=>adaptive ? _runtime_typed_identity(kernels) : nothing,
        # An interrupted solve can continue with an extended iteration budget.
        # Reusing a returned report under a different budget would skip work.
        "iteration_budget"=>terminal ? [options.max_scba, options.max_poisson] : nothing,
    )
end

function _check_sweep_adaptation(n, saved, policy)
    adaptation = saved.adaptation
    if policy.mode === :none
        adaptation === nothing || _restart_mismatch("unexpected adaptive energy checkpoint")
        return 0
    end
    adaptation isa AbstractDict &&
        get(adaptation, "policy", nothing) == _runtime_typed_identity(policy)["fields"] ||
        _restart_mismatch("missing or incompatible energy adaptation policy")
    count = get(adaptation, "expansions", nothing)
    revisions = get(adaptation, "revisions", nothing)
    count isa Int && 0 <= count <= policy.maximum_expansions &&
        revisions isa AbstractVector && length(revisions) == count + saved.completed &&
        all(i -> get(revisions[i], "revision", nothing) == i - 1, eachindex(revisions)) ||
        _restart_mismatch("incomplete or out-of-budget energy adaptation history")
    matches(row, axis) = row["NE"] == axis.N_E &&
        row["E_min_eV"] == _electronvolts(axis.E_min) &&
        row["E_max_eV"] == _electronvolts(axis.E_max)
    isempty(revisions) || matches(first(revisions), n) ||
        _restart_mismatch("energy adaptation started on a different grid")
    if saved.completed
        get(adaptation, "energy_coverage_met", nothing) isa Bool &&
            last(revisions)["source"] == "measured_state" && matches(last(revisions), saved) ||
            _restart_mismatch("returned solution lacks the final energy coverage measurement")
    end
    if count == 0
        _same_voltage_grid(n, saved) ||
            _restart_mismatch("energy grid changed without an expansion")
    else
        n.N_E < saved.N_E <= policy.maximum_energy_nodes &&
            isfinite(saved.E_min) && isfinite(saved.E_max) && saved.E_min < saved.E_max ||
            _restart_mismatch("restart energy grid exceeds the admitted adaptive domain")
        # A scaled-to-eV round trip can shift an unchanged edge by a few ulps.
        tolerance = 128eps(Float64) * max(abs(n.E_min), abs(n.E_max), 1.0u"eV")
        saved.E_min <= n.E_min + tolerance && saved.E_max >= n.E_max - tolerance ||
            _restart_mismatch("adapted energy grid no longer contains the declared domain")
    end
    return count
end

function _restore_sweep_problem(problem, saved, options, production, policy, kernels)
    expected = _sweep_contract(options, production, policy, kernels; terminal = saved.completed)
    saved.contract == expected ||
        _restart_mismatch("sweep FFT verification, adaptation, or returned iteration budget differs")
    n = problem.numerical
    _check_sweep_adaptation(n, saved, policy) == 0 && return problem
    numerical = NumericalParameters(; (
        name => (name in (:N_E, :E_min, :E_max) ? getfield(saved, name) : getfield(n, name))
        for name in fieldnames(NumericalParameters)
    )...)
    rebuilt = build_configured_scattering_problem(
        physical = problem.physical, numerical = numerical, scales = problem.scales,
        scattering = problem.scattering, algorithms = production.algorithms,
        kernel_options = kernels, physical_models = problem.models,
    ).problem
    estimate_production_memory(rebuilt; options = production).peak_bytes <= production.memory_budget_bytes ||
        throw(ArgumentError("saved adaptive domain exceeds the production memory budget"))
    return rebuilt
end

function _sweep_resume_adaptation(restart)
    restart === nothing && return nothing
    adaptation = restart.adaptation
    # A build transition invalidates the last measurement and requires a
    # fresh solve on that domain. Keep only the preceding expansion decisions.
    if adaptation !== nothing && restart.transition !== nothing && haskey(adaptation, "energy_coverage_met")
        return Dict(
            "policy"=>adaptation["policy"], "expansions"=>adaptation["expansions"],
            "revisions"=>adaptation["revisions"][1:end-1],
        )
    end
    return adaptation
end

"""
    run_production_sweep(base_problem, voltages, temperatures; ...)

Последовательно рассчитать серии напряжений и температур для опорной
структуры. Во всей серии переиспользуются статическая задача и развёрнутые
ядра. `voltages` принимает падения напряжения на период, `temperatures`
принимает температуры. Обе величины задаются через Unitful. Полные
состояния записываются по одному, в результате остаются скалярные записи
[`ProductionSweepRecord`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/main/docs/src/api/public.md).
`checkpoint_prefix` задаёт имена файлов HDF5 точек. При
`save_full_state=false` решатель не получает путь контрольной точки.
При `save_csv=false` сводка и оптическая диагностика остаются в памяти.
Если в исходной задаче температуры решётки и LO равны, температура LO следует
за решёткой. Иначе температура LO сохраняется. Явная функция `Tᴸᴼ_of_Tᴸ`
имеет приоритет.

При `resume_from_checkpoints=true` совместимая контрольная точка имеет
приоритет над начальным приближением из решения на предыдущем напряжении.
При повторном использовании завершённой точки Runner восстанавливает плотность
и наблюдаемые из сохранённых полей. Статус, сходимость и отчёт о физических
критериях берутся из файла. Для нового расчёта задайте
`resume_from_checkpoints=false`. Смена проверки FFT, политики адаптации или
бюджета завершённой точки исключает повторное использование отчёта.
При расширении энергетического окна сохраняется итог измерения хвостов.
На соседнем напряжении с другой сеткой расчёт начинается с нуля.
По умолчанию повреждённая или несовместимая контрольная точка завершает
рабочую точку ошибкой. При `fail_fast=false` ошибка фиксируется как
`:execution_failed`, и независимые точки продолжают расчёт без её состояния.
При `fail_fast=true` исключение передаётся вызывающему коду и последующие
точки не запускаются. Ошибки конфигурации до начала перебора и прерывание
пользователем всегда передаются вызывающему коду. Выбор политики
`incompatible_checkpoint` доступен в прямом интерфейсе Julia.
Выполнение по конфигурации всегда отклоняет несовместимые контрольные точки.

В границе сохранения состояния решатель может вызвать переданную функцию
`checkpoint_request(context, temperature_index, voltage_index)`.
Она возвращает `:none`, `:state_only`, `:state_and_markers` для SCBA
или `:state_and_analysis` для внешней границы. `observation_sink` получает
компактный профиль, а `checkpoint_observer` заимствует тяжёлое состояние
для синхронного чтения.
`point_start(problem, it, iv, resume)` настраивает часы сохранения и может вернуть
проверенное поколение с полями `path`, `sha256`, `restore_history` для продолжения.

См. [серийные расчёты и возобновление](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/main/docs/src/theory/19_production.md)
и [схему контрольных точек HDF5](@ref native-result-formats).
"""
function run_production_sweep(
    base_problem::NEGFProblem,
    voltages,
    temperatures;
    output_directory::AbstractString = "production_results",
    options::SolverOptions = baseline_options(),
    production_options::ProductionOptions = QCLNumerics._default_production_options(base_problem),
    resume_from_checkpoints::Bool = true,
    checkpoint_prefix::AbstractString = "state",
    save_full_state::Bool = true,
    save_csv::Bool = true,
    Tᴸᴼ_of_Tᴸ::Function = T -> _inferred_lo_temperature(base_problem.physical, T),
    fail_fast::Bool = false,
    photon_energies = nothing,
    optical_edge_tolerance::Real = 1e-4,
    incompatible_checkpoint::Symbol = :error,
    strict_build::Bool = false,
    observation_sink::Union{Nothing,Function} = nothing,
    checkpoint_observer::Union{Nothing,Function} = nothing,
    point_start::Union{Nothing,Function} = nothing,
    checkpoint_request::Union{Nothing,Function} = nothing,
    history_observer::Union{Nothing,Function} = nothing,
    domain_adaptation::DomainAdaptationPolicy = DomainAdaptationPolicy(),
    kernel_options::Union{Nothing,ProductionKernelOptions} = nothing,
)
    voltage_values = collect(voltages)
    temperature_values = collect(temperatures)
    isempty(voltage_values) && throw(ArgumentError("voltage sweep is empty"))
    isempty(temperature_values) && throw(ArgumentError("temperature sweep is empty"))
    production_options.algorithms.solver_backend === :production ||
        throw(ArgumentError("run_production_sweep requires production algorithms"))
    _validate_solver_capabilities(production_options.algorithms, domain_adaptation, voltage_values)
    if domain_adaptation.mode !== :none
        kernel_options = QCLNumerics._adaptive_kernel_options(base_problem, production_options, kernel_options)
    end
    _validate_production_checkpoint_prefix(checkpoint_prefix)
    resume_from_checkpoints &&
        !save_full_state &&
        throw(ArgumentError("resume_from_checkpoints requires save_full_state=true"))
    incompatible_checkpoint in (:error, :ignore, :quarantine) || throw(
        ArgumentError("incompatible_checkpoint must be :error, :ignore, or :quarantine"),
    )
    mkpath(output_directory)

    base_cache = build_production_cache(base_problem; options = production_options)
    records = ProductionSweepRecord[]
    summary_path = save_csv ? joinpath(output_directory, "sweep_summary.csv") : ""
    total_points = length(temperature_values) * length(voltage_values)
    owns_sweep_stage = _begin_solver_stage(
        production_options,
        :sweep;
        label = "reference design operating points",
        total = total_points,
    )
    point_index = 0
    for (it, temperature) in pairs(temperature_values)
        previous = nothing
        for (iv, voltage) in pairs(voltage_values)
            point_index += 1
            voltage_mV = Float64(ustrip(u"mV", uconvert(u"mV", voltage)))
            point_label =
                "T=$(compact_number(_kelvin(temperature))) K, " *
                "Vₚ=$(compact_number(voltage_mV)) mV"
            owns_point_stage = _begin_solver_stage(
                production_options,
                :point;
                label = point_label,
                iteration = point_index,
                total = total_points,
            )
            point_started = time_ns()
            try
                axes = _sweep_axes(base_problem.physical, voltage, temperature, Tᴸᴼ_of_Tᴸ(temperature))
                problem = _retarget_point(base_problem, production_options.algorithms, axes)
                checkpoint =
                    save_full_state ?
                    _production_checkpoint_name(
                        output_directory,
                        checkpoint_prefix,
                        it,
                        iv,
                    ) : ""
                restart = nothing
                initial_outer_history = OuterIteration[]
                resume_scba = false
                source = point_start === nothing ? nothing :
                    point_start(problem, it, iv, resume_from_checkpoints)
                recovery = source === nothing ? checkpoint : source.path
                if resume_from_checkpoints && (source !== nothing || isfile(recovery))
                    restart = _load_compatible_production_restart(
                        recovery,
                        problem;
                        incompatible = source === nothing ? incompatible_checkpoint : :error,
                        strict_build,
                        archive_sha256 = source === nothing ? nothing : source.sha256,
                        algorithms = production_options.algorithms,
                        solver_options = options,
                        restore_problem = function (requested, saved)
                            restored = _restore_sweep_problem(
                                requested, saved, options, production_options, domain_adaptation, kernel_options,
                            )
                            if source !== nothing && hasproperty(source, :verify_problem)
                                source.verify_problem(restored)
                            end
                            return restored
                        end,
                    )
                    if restart !== nothing
                        problem = restart.problem
                        if source !== nothing
                            if restart.transition === nothing
                                restart.completed || source.restore_history(restart)
                            else
                                restart.transition["previous_checkpoint"] = relpath(recovery, output_directory)
                            end
                            restart.completed && (checkpoint = recovery)
                        elseif restart.transition !== nothing
                            original = checkpoint * ".prior-" * restart.transition["checkpoint_sha256"] * ".h5"
                            isfile(original) || hardlink(checkpoint,original)
                            _verify_production_checkpoint(original) == restart.transition["checkpoint_sha256"] ||
                                throw(ArgumentError("previous checkpoint changed before preservation"))
                            _sync_artifact_directory(dirname(original))
                            restart.transition["previous_checkpoint"] = basename(original)
                        end
                        initial_outer_history = restart.outer_history
                        resume_scba = restart.resume_scba
                        production_options.event_sink === nothing &&
                            @info("Resuming $point_label from $(relpath(recovery, output_directory))")
                    end
                end
                initial_warnings = restart === nothing ? Dict{String,Any}[] : restart.warnings
                cold_fallback = restart === nothing && previous !== nothing &&
                    !_same_voltage_grid(previous.problem.numerical, problem.numerical)
                if cold_fallback
                    push!(initial_warnings, Dict{String,Any}(
                        "code"=>"VOLTAGE_GRID_COLD_START",
                        "scope"=>"point",
                        "message"=>"Predecessor used a different energy grid. Starting cold.",
                    ))
                    previous = nothing
                end
                seed = restart === nothing ? previous : restart
                initial_Uᴴ = seed === nothing ? nothing : seed.Uᴴ
                initial_scba = seed === nothing ? nothing : seed.scba
                reused = restart !== nothing && restart.completed
                cache = if reused
                    nothing
                elseif _same_voltage_grid(base_problem.numerical, problem.numerical)
                    retarget_production_cache(base_cache, problem)
                else
                    build_production_cache(problem; options = production_options)
                end
                !reused && production_options.event_sink === nothing && @info(
                    "Solving $point_label | initial grid peak≤$(compact_number(cache.estimate.peak_bytes / 1024.0^3)) GiB"
                )
                solve_started = time_ns()
                point_checkpoint = if checkpoint_observer === nothing && !save_full_state
                    nothing
                else
                    function (state, analysis)
                        terminal = !(state.status in (:running, :running_scba))
                        adaptation = if terminal && domain_adaptation.mode !== :none
                            state.observables[:domain_adaptation]
                        else
                            get(state.observables, :adaptation_checkpoint, nothing)
                        end
                        state = _with_checkpoint_metadata(
                            state;
                            sweep_contract = _sweep_contract(
                                options, production_options, domain_adaptation, kernel_options; terminal,
                            ),
                            adaptation_checkpoint = adaptation,
                        )
                        checkpoint_observer === nothing ||
                            checkpoint_observer(state, analysis, it, iv)
                        if save_full_state && (checkpoint_observer === nothing || terminal)
                            _atomic_checkpoint(checkpoint, state; strict_build)
                        end
                        return nothing
                    end
                end
                # Solver emits a terminal callback for each trial domain. Only
                # publish a terminal state after the entire adaptation returns.
                intermediate_checkpoint = point_checkpoint === nothing ? nothing :
                    ((state, analysis) -> state.status in (:running, :running_scba) ?
                        point_checkpoint(state, analysis) : nothing)
                intermediate_observation = observation_sink === nothing ? nothing :
                    (measurement -> measurement.stage === :terminal ? nothing :
                        observation_sink(measurement, it, iv))
                point_options =
                    checkpoint_request === nothing ? production_options :
                    with_production_options(
                        production_options;
                        checkpoint_request = context -> checkpoint_request(context, it, iv),
                    )
                solution = if reused
                    _completed_restart_solution(problem, options, restart)
                else
                    solve_adaptive_production(
                        problem;
                        domain_adaptation,
                        kernel_options,
                        options,
                        production_options = point_options,
                        cache,
                        initial_Uᴴ,
                        initial_scba,
                        checkpoint_sink = intermediate_checkpoint,
                        initial_adaptation = _sweep_resume_adaptation(restart),
                        initial_outer_history,
                        initial_warnings,
                        resume_scba,
                        resume_outer = restart !== nothing && restart.resume_outer,
                        initial_poisson_streak = restart === nothing ? nothing : restart.poisson_streak,
                        history_observer = history_observer===nothing ? nothing :
                                           (
                            (kind, outer, row, source)->history_observer(
                                kind,
                                outer,
                                row,
                                source,
                                it,
                                iv,
                            )
                        ),
                        observation_sink = intermediate_observation,
                    )
                end
                if cold_fallback && !any(w -> get(w, "code", "") == "VOLTAGE_GRID_COLD_START",
                                         solution.observables[:warnings])
                    # Expansion starts a fresh set of solver warnings.
                    push!(solution.observables[:warnings], first(initial_warnings))
                end
                observation_sink === nothing || observation_sink(ProductionObservation(solution), it, iv)
                reused || point_checkpoint === nothing || point_checkpoint(solution, true)
                wall_seconds = (time_ns() - solve_started) * 1e-9
                current =
                    Float64(ustrip(u"A/m^2", solution.observables[:electron_flow_current]))
                metrics = _solution_report_metrics(solution)
                push!(
                    records,
                    ProductionSweepRecord(
                        _kelvin(temperature),
                        Float64(ustrip(u"V", uconvert(u"V", voltage))),
                        _volts_per_metre(problem.physical.F_bias),
                        current,
                        solution.converged,
                        solution.status,
                        solution.scba.quality,
                        length(solution.outer_history),
                        length(solution.scba.history),
                        estimate_production_memory(solution.problem; options = production_options).peak_bytes,
                        wall_seconds,
                        metrics,
                        checkpoint,
                        get(solution.observables, :warnings, Dict{String,Any}[]),
                    ),
                )
                save_csv && save_production_summary(
                    summary_path,
                    ProductionSweepResult(copy(records), summary_path),
                )
                # The stationary record is committed before optional optical analysis.
                # An optical failure cannot replace a completed current with NaN.
                if photon_energies !== nothing && solution.converged
                    try
                        optical_path =
                            save_csv ?
                            joinpath(output_directory, "optical_T$(it)_V$(iv).csv") :
                            nothing
                        _configured_optical_response!(
                            metrics,
                            solution,
                            photon_energies,
                            optical_path;
                            edge_tolerance = optical_edge_tolerance,
                            threaded = production_options.parallel_backend === :threads,
                        )
                    catch optical_error
                        optical_error isa InterruptException && rethrow()
                        push!(
                            records[end].warnings,
                            Dict{String,Any}(
                                "code"=>"OPTIONAL_OPTICS_FAILED",
                                "scope"=>"postprocessing",
                                "message"=>sprint(showerror, optical_error),
                            ),
                        )
                    end
                    save_csv && save_production_summary(
                        summary_path,
                        ProductionSweepResult(copy(records), summary_path),
                    )
                end
                if owns_point_stage
                    _end_solver_stage(
                        production_options,
                        :point,
                        true;
                        status = solution.converged ? :completed :
                                 solution.status === :approximate ? :completed_with_warnings :
                                 :incomplete,
                        iteration = point_index,
                        total = total_points,
                        metrics = SolverMetric(
                            :J,
                            _solver_current_density(current),
                            "A/cm^2",
                        ),
                        message = String(solution.status),
                    )
                end
                if owns_sweep_stage
                    _update_solver_stage(
                        production_options,
                        :sweep;
                        iteration = point_index,
                        total = total_points,
                        metrics = SolverMetric(:completed_points, point_index),
                    )
                end
                if fail_fast && !(solution.converged || solution.status === :approximate)
                    error(
                        "production point T=$(temperature), Vp=$(voltage) " *
                        "failed with status $(solution.status)",
                    )
                end
                # Cross-point reuse is deliberately stricter than same-point
                # checkpoint recovery: diagnostic or otherwise incomplete states
                # never seed a different physical operating point.
                previous = _strict_voltage_state(solution) ? solution : nothing
            catch error
                error isa InterruptException && rethrow()
                error isa _NativePhasePressure && rethrow()
                fail_fast && rethrow()
                failure = Dict{String,Any}(
                    "code"=>"CASE_FAILED",
                    "scope"=>"point",
                    "message"=>sprint(showerror, error),
                    "temperature_K"=>_kelvin(temperature),
                    "voltage_per_period_V"=>Float64(ustrip(u"V", voltage)),
                )
                push!(
                    records,
                    ProductionSweepRecord(
                        _kelvin(temperature),
                        Float64(ustrip(u"V", voltage)),
                        NaN,
                        NaN,
                        false,
                        :execution_failed,
                        :invalid,
                        0,
                        0,
                        0,
                        (time_ns()-point_started)*1e-9,
                        Dict{Symbol,Float64}(),
                        "",
                        [failure],
                    ),
                )
                save_csv && save_production_summary(
                    summary_path,
                    ProductionSweepResult(copy(records), summary_path),
                )
                _end_solver_stage(
                    production_options,
                    :point,
                    owns_point_stage;
                    status = :failed,
                    iteration = point_index,
                    total = total_points,
                    message = sprint(showerror, error),
                )
                previous = nothing
                @warn "independent point failed; continuing sweep" exception=(
                    error,
                    catch_backtrace(),
                )
            end
        end
        previous = nothing
        GC.gc()
    end
    if owns_sweep_stage
        _end_solver_stage(
            production_options,
            :sweep,
            true;
            status = _sweep_process_status(records),
            iteration = total_points,
            total = total_points,
            metrics = SolverMetric(:points, total_points),
        )
    end
    return ProductionSweepResult(records, summary_path)
end

"""
    save_optical_response(path, response)

Атомарно записать одну кривую оптического отклика в CSV с явными
единицами СИ и эВ в названиях столбцов. Поля `trusted` и `edge_loss`
помогают исключить из итогового анализа точки под влиянием края
энергетического окна.

См. [оптический отклик](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/main/docs/src/theory/18_optical_response.md)
и [графики и сохранённые данные](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/main/docs/src/theory/19_production.md).
"""
function save_optical_response(path::AbstractString, response::OpticalResponse)
    directory = dirname(abspath(path))
    mkpath(directory)
    temporary, stream = mktemp(directory)
    try
        println(
            stream,
            join(
                (
                    "photon_energy_eV",
                    "frequency_Hz",
                    "susceptibility_real",
                    "susceptibility_imag",
                    "gain_per_m",
                    "gain_per_cm",
                    "trusted",
                    "edge_loss",
                ),
                ',',
            ),
        )
        for q in eachindex(response.photon_energy)
            values = (
                _electronvolts(response.photon_energy[q]),
                Float64(ustrip(u"Hz", response.frequency[q])),
                real(response.susceptibility[q]),
                imag(response.susceptibility[q]),
                Float64(ustrip(u"m^-1", response.gain[q])),
                Float64(ustrip(u"cm^-1", response.gain[q])),
                response.trusted[q],
                response.edge_loss[q],
            )
            println(stream, join(_csv_field.(values), ','))
        end
        close(stream)
        _atomic_replace_file(temporary, path)
    catch
        isopen(stream) && close(stream)
        isfile(temporary) && rm(temporary; force = true)
        rethrow()
    end
    return path
end

"""
    save_kernel_diagnostics(path, diagnostics)

Атомарно записать измеренную диагностику построения ядер, которую вернул
[`build_kernels_production`](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/main/docs/src/api/public.md).
Для каждого включённого механизма создаётся одна строка CSV. Значения
внутри полей истории уточнения разделяются точкой с запятой. Невязки
безразмерны. `direct_q_evaluations` точно считает прямые вычисления при
адаптивном построении и проверке.

См. [микроскопические ядра](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/main/docs/src/theory/08_kernels.md)
и [диагностику расчётных ядер](https://github.com/Afonenko-QCL-NEGF/QCLNEGF.jl/blob/main/docs/src/theory/19_production.md).
"""
function save_kernel_diagnostics(
    path::AbstractString,
    diagnostics::ProductionKernelDiagnostics,
)
    directory = dirname(abspath(path))
    mkpath(directory)
    temporary, stream = mktemp(directory)
    try
        println(
            stream,
            join(
                (
                    "mechanism",
                    "construction",
                    "lookup_nodes",
                    "direct_q_evaluations",
                    "sampled_global_relative_residual",
                    "sampled_pointwise_relative_residual",
                    "sampled_angular_relative_residual",
                    "angular_quadrature_checked",
                    "angular_quadrature_relative_error",
                    "accepted",
                    "node_history",
                    "residual_history",
                ),
                ',',
            ),
        )
        for mechanism in sort!(collect(keys(diagnostics.mechanisms)); by = string)
            diagnostic = diagnostics.mechanisms[mechanism]
            values = (
                diagnostic.mechanism,
                diagnostic.construction,
                diagnostic.lookup_nodes,
                diagnostic.direct_q_evaluations,
                diagnostic.sampled_global_relative_residual,
                diagnostic.sampled_pointwise_relative_residual,
                diagnostic.sampled_angular_relative_residual,
                diagnostic.angular_quadrature_checked,
                something(diagnostic.angular_quadrature_relative_error, ""),
                diagnostic.accepted,
                join(diagnostic.node_history, ';'),
                join(diagnostic.residual_history, ';'),
            )
            println(stream, join(_csv_field.(values), ','))
        end
        close(stream)
        _atomic_replace_file(temporary, path)
    catch
        isopen(stream) && close(stream)
        isfile(temporary) && rm(temporary; force = true)
        rethrow()
    end
    if !isnothing(diagnostics.longitudinal)
        _observability_atomic_text(joinpath(directory,"lo_longitudinal_quadrature.json")) do io
            _light_json(io,diagnostics.longitudinal)
            println(io)
        end
    end
    return path
end


function _completed_restart_solution(problem::NEGFProblem, options::SolverOptions, restart)
    restart.completed || throw(ArgumentError("only a returned solver result can be reused"))
    scba = restart.scba
    observables = _collect_observables(problem, scba, restart.Uᴴ)
    observables[:warnings] = deepcopy(get(restart, :warnings, Dict{String,Any}[]))
    observables[:restart_contract] = scba.restart_contract
    observables[:poisson_convergence_streak] = restart.poisson_streak
    observables[:acceptance_measurement_context] = restart.measurement_context
    if restart.adaptation !== nothing
        observables[:adaptation_checkpoint] = restart.adaptation
        haskey(restart.adaptation, "energy_coverage_met") &&
            (observables[:domain_adaptation] = restart.adaptation)
    end
    QCLNEGF._publish_charge_diagnostics!(observables, restart.report)
    push!(
        observables[:warnings],
        Dict{String,Any}(
            "code"=>"COMPLETED_CHECKPOINT_REUSED",
            "scope"=>"point",
            "message"=>"Completed compatible case reused without solver iterations or a fresh acceptance audit.",
            "restored"=>["report", "converged", "status", "scba_quality", "outer_history", "scba_history"],
            "recomputed"=>["electron_density", "electron_flow_current"],
        ),
    )
    n = _electron_density_bar(problem, scba.green.Gˡ)
    result = NEGFSolution(
        problem,
        options,
        restart.Uᴴ,
        n,
        scba,
        restart.outer_history,
        observables,
        restart.report,
        restart.converged,
        restart.status,
    )
    observables[:quality] = solution_quality(result)
    observables[:termination_reason] = String(restart.status)
    return result
end
