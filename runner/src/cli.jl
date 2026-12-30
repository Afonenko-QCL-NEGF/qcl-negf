function _validate_configuration_cli(sources)
    isempty(sources) && throw(ArgumentError("validate-config expects CONFIG.yaml [OVERRIDE.yaml ...]"))
    configuration = load_run_configuration(sources)
    println("configuration=", configuration.name)
    println("classification=", configuration.classification)
    println("output_directory=", configuration_output_directory(configuration))
    println("requested_julia_threads=", configuration.execution.julia_threads)
    println("requested_blas_threads=", configuration.execution.blas_threads)
    println("julia_threads=", Threads.nthreads(:default))
    println("blas_threads=", BLAS.get_num_threads())
    return 0
end

# Код процесса не зависит от того, сошлись ли уравнения. Для успеха нужны
# все запрошенные точки и завершённые операции записи и обработки.
function _series_exit_code(series, expected_ids, required_optics=())
    status = series["status"]
    status == "cancelled" && return 130
    status == "paused" && return 75
    completed = ("completed", "completed_with_warnings")
    status in completed || return 1
    rows = series["points"]
    length(expected_ids) == series["expected_point_count"] ==
        series["available_point_count"] == length(rows) > 0 || return 1
    [row["id"] for row in rows] == expected_ids || return 1
    for row in rows
        String(row["status"]) in completed || return 1
        if row["id"] in required_optics
            optical = get(row["postprocessing"], "optical", nothing)
            optical !== nothing && optical["status"] == "completed" || return 1
            get(row["data"], "optical", nothing) isa AbstractString || return 1
        end
        for operation in values(row["postprocessing"])
            operation["status"] in ("completed", "not_requested") || return 1
        end
    end
    return 0
end

function _run_plan_cli(plan, output; execution_id, scratch_root, strict_build)
    result = execute_scientific_plan_staged(plan, output; strict_build, execution_id, scratch_root)
    expected_ids = [p.id for p in plan.points if execution_id === nothing || p.execution_id == execution_id]
    required_optics = Set(id for e in plan.executions if e.outputs.optical for id in e.point_ids)
    code = _series_exit_code(result, expected_ids, required_optics)
    if iszero(code)
        # При создании поколения проверены хеши и HDF5. На конечном пути
        # сверяем лёгкий индекс и привязку точек к опубликованным поколениям.
        recorded, _ = try
            QCLScientificWorkflow._read_series(output)
        catch exception
            exception isa Union{ArgumentError,ConfigurationError} || rethrow()
            error("published series could not be verified: ", sprint(showerror, exception))
        end
        recorded["plan_fingerprint"] == plan.fingerprint &&
            recorded["status"] == result["status"] &&
            get(recorded, "selected_execution_id", nothing) == execution_id &&
            iszero(_series_exit_code(recorded, expected_ids, required_optics)) &&
            all(a[key] == b[key] for (a, b) in zip(recorded["points"], result["points"])
                for key in ("attempt", "scientific_status", "data", "postprocessing")) ||
            error("published series differs from the completed run")
    else
        println(stderr, "run-plan status=", result["status"], " exit_code=", code)
    end
    write_scientific_result(stdout, result)
    return code
end

function _strict_build_arguments(arguments)
    count(==("--strict-build"), arguments) <= 1 || throw(ArgumentError("duplicate --strict-build"))
    return filter(!=("--strict-build"), arguments), "--strict-build" in arguments
end

function _cli_options(arguments, allowed)
    iseven(length(arguments)) || throw(ArgumentError("each option requires a value"))
    options = Dict{String,String}()
    for index in 1:2:length(arguments)
        key = arguments[index]
        key in allowed || throw(ArgumentError("unknown option $key"))
        haskey(options, key) && throw(ArgumentError("duplicate option $key"))
        value = arguments[index+1]
        isempty(value) && throw(ArgumentError("empty value for $key"))
        options[key] = value
    end
    return options
end

function _plan_cli(arguments)
    args, strict_build = _strict_build_arguments(arguments)
    isempty(args) && throw(ArgumentError("plan expects CONFIG [--max-runs N]"))
    options = _cli_options(args[2:end], ("--max-runs",))
    limit = tryparse(Int, get(options, "--max-runs", "10000"))
    limit !== nothing && limit > 0 || throw(ArgumentError("--max-runs must be a positive integer"))
    plan = resolve_scientific_plan(args[1]; maximum_solver_runs=limit, strict_build)
    write_scientific_plan(stdout, plan)
    return 0
end

function _compare_plans_cli(arguments)
    length(arguments) == 2 || throw(ArgumentError("compare-plans expects LEFT RIGHT"))
    left, right = _load_yaml_mapping.(arguments)
    _light_json(stdout, compare_scientific_plans(left, right))
    println()
    return 0
end

function _run_plan_cli(arguments)
    args, strict_build = _strict_build_arguments(arguments)
    length(args) >= 2 || throw(ArgumentError("run-plan expects PLAN OUTPUT"))
    options = _cli_options(args[3:end], ("--execution-id", "--scratch-root"))
    return _run_plan_cli(load_scientific_plan(args[1]; strict_build), args[2];
        strict_build,
        execution_id=get(options, "--execution-id", nothing),
        scratch_root=get(options, "--scratch-root", nothing))
end

function _linked_study_cli(arguments)
    length(arguments) >= 2 || throw(ArgumentError("linked-study expects CARD OUTPUT"))
    options = _cli_options(arguments[3:end], ("--input", "--historical-recipe", "--check", "--case"))
    check = haskey(options, "--check")
    check && options["--check"] != "true" && throw(ArgumentError("--check only accepts true"))
    path(key) = haskey(options, key) ? abspath(options[key]) : nothing
    plan = resolve_linked_study(arguments[1]; output_directory=arguments[2],
        input_override=path("--input"),
        recipe_override=path("--historical-recipe"),
        case_id=get(options, "--case", nothing))
    if check
        print(stdout, preflight_linked_study(plan))
        return 0
    end
    return run_linked_study(plan)
end

function _linked_freeze_cli(arguments)
    length(arguments) == 2 || throw(ArgumentError("linked-freeze expects CARD OUTPUT"))
    println(freeze_linked_input(arguments[1], arguments[2]))
    return 0
end

function _analyze_cli(arguments)
    length(arguments) in (1, 2) || throw(ArgumentError("analyze expects RESULTS [OUTPUT]"))
    output = length(arguments) == 2 ? arguments[2] : joinpath(arguments[1], "analysis")
    postprocess_series(arguments[1]; output_directory=output)
    println(joinpath(abspath(output), "report.md"))
    return 0
end

# Отдельные обработчики сохраняют разные физические маршруты. При разборе
# входа Julia не требуется выводить типы всех ветвей большого решателя.
const _CLI_COMMANDS = Dict{String,Function}(
    "validate-config" => _validate_configuration_cli,
    "plan" => _plan_cli,
    "compare-plans" => _compare_plans_cli,
    "run-plan" => _run_plan_cli,
    "run-linked" => _run_linked_cli,
    "linked-study" => _linked_study_cli,
    "linked-freeze" => _linked_freeze_cli,
    "modular" => _modular_cli,
    "modular-phases" => _modular_phases_cli,
    "equilibrium" => _equilibrium_cli,
    "equilibrium-replay" => _equilibrium_replay_cli,
    "equilibrium-causal" => _equilibrium_causal_cli,
    "equilibrium-bdd-observable" => _equilibrium_observable_cli,
    "equilibrium-causal-zero" => _equilibrium_zero_cli,
    "equilibrium-pair" => _equilibrium_pair_cli,
    "equilibrium-profile" => _equilibrium_profile_cli,
    "equilibrium-compare" => _equilibrium_compare_cli,
    "analyze" => _analyze_cli,
)

const _CLI_USAGE = """
usage: qcl-negf COMMAND
    validate-config CONFIG [OVERRIDE ...]
    plan CONFIG [--max-runs N] [--strict-build]
    compare-plans LEFT RIGHT
    run-plan PLAN OUTPUT [--execution-id ID] [--scratch-root DIRECTORY] [--strict-build]
    $_LINKED_USAGE
    linked-study CARD OUTPUT [--case ID] [--input PATH] [--historical-recipe TOML] [--check true]
    linked-freeze CARD OUTPUT
    modular CARD OUTPUT [--check true] [--allow-centres true] [--restart PREVIOUS [--from used|fresh|history]]
    modular-phases CARD OUTPUT [--check true] [--restart PREVIOUS --sha256 HASH --from used|fresh] [--repeat true]
    equilibrium CARD OUTPUT [--check true] [--restart RESULT]
    equilibrium-replay CARD RESULT OUTPUT [--mode step|dyson|integrate|poisson|feedback|basis|tails|joint]
        [--state prepared|used|free] [--step N] [--profile FILE] [--probes FILE] [--control FILE]
        [--cell-continuation native|cut|pad|full] [--drive-boundary window_paired|shared_paired]
        [--cell-restart PREVIOUS] [--check true]
        Для --step нужен --state free. Профиль --profile задают для poisson, --probes для step.
        Ключ --control применим к basis, tails и joint.
        Для native в step, dyson и integrate доступен --drive-boundary shared_paired без --probes.
        Для --cell-restart нужен step с cut, pad или full.
    equilibrium-causal-zero CARD OUTPUT [--prepare-history 0|3] [--reclose-steps N] [--zero-steps 1|5] [--check true]
    equilibrium-bdd-observable CARD SOURCE STEP OUTPUT --restart PREVIOUS [--check true]
    equilibrium-causal CARD RESULT OUTPUT [--subdivisions 1|2|4] [--mode neutral|free|driven]
        [--interpolation linear|hermite5] [--area-order N] [--area-rule gauss|midpoint] [--area-stencil 5|7]
        [--area-refine true] [--compare-refinement true] [--width-mix ALPHA] [--prepare-steps N] [--prepare-history D]
        [--prepare-metric width|joint|joint_floor|guarded|root|contour|contour_floor] [--contour-charge true]
        [--prepare-charge true|--prepare-kinetic true|--prepare-constrained true]
        [--source-steps N] [--source-history D] [--source-budget N]
        [--probe-role pair|potential] [--probe-zero RESULT] [--drive-boundary window|shared|window_paired|shared_paired]
        [--thermal-scattering direct|real] [--limiter dyadic|continuous] [--restart PREVIOUS] [--check true]
    equilibrium-pair CARD OUTPUT [--check true] [--evidence true]
    equilibrium-profile CARD PRIMARY OUTPUT [--check true] [--evidence true]
    equilibrium-compare OUTPUT [--primary PRIMARY]
    analyze RESULTS [OUTPUT]"""

"""Выполнить команду `qcl-negf` и вернуть код выхода процесса."""
function main(arguments::AbstractVector{<:AbstractString}=ARGS)
    try
        isempty(arguments) && throw(ArgumentError(_CLI_USAGE))
        if length(arguments) == 1 && first(arguments) in ("--help", "-h")
            println(_CLI_USAGE)
            return 0
        end
        command = first(arguments)
        handler = get(_CLI_COMMANDS, command, nothing)
        handler === nothing && throw(ArgumentError("unknown command: $command"))
        return handler(arguments[2:end])
    catch error
        error isa InterruptException && return 130
        if error isa Union{ArgumentError,ConfigurationError}
            println(stderr, sprint(showerror, error))
            return 2
        end
        rethrow()
    end
end
