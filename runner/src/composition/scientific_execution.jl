struct _ScientificPause <: Exception
    commit_path::Union{Nothing,String}
    reason::Symbol
end
_ScientificPause(path::String) = _ScientificPause(path, :paused)

# A paused execution may carry an older, already verified coherent commit.
# Keep its provenance separate from the current execution attempt; never stamp
# a historical payload with the newer attempt number.
function _scientific_pause_data(
    root,
    directory,
    commit_path,
    attempt;
    resource_pressure = false,
)
    data = Dict{String,Any}(
        "artifact_root" => replace(relpath(directory, root), '\\' => '/'),
        "resume_kind" => commit_path === nothing ? "cold_start" : "checkpoint",
    )
    resource_pressure && (data["pause_reason"] = "resource_pressure")
    commit_path === nothing && return data
    # This path comes only from a successful immutable commit or the verified
    # restart pointer. Read its small envelope; do not rehash gigabytes under
    # memory pressure merely to recover the already committed identity.
    commit = YAML.load_file(commit_path; dicttype = Dict{String,Any})
    get(commit, "schema", nothing) == "qcl-negf.artifact-commit.v2" &&
    get(commit, "contract_set", nothing) == "qcl-negf.results.v1" ||
        throw(ArgumentError("incompatible checkpoint commit envelope"))
    source_attempt = get(commit["identity"], "attempt", nothing)
    source_attempt isa Integer &&
    !(source_attempt isa Bool) &&
    0 < source_attempt <= attempt ||
        throw(ArgumentError("invalid checkpoint source attempt"))
    if source_attempt != attempt
        resource_pressure ||
            throw(ArgumentError("historical checkpoint requires resource-pause provenance"))
        data["checkpoint_source_attempt"] = source_attempt
        data["recovery_origin"] = "last_committed_before_resource_pause"
    end
    _bind_scientific_commit!(data, root, commit_path)
    data["full_state"] =
        replace(relpath(joinpath(dirname(commit_path), "physics.h5"), root), '\\' => '/')
    return data
end

function _scientific_validate_checkpoint_identity(commit, old, point, fingerprint)
    source_attempt = get(old.data, "checkpoint_source_attempt", old.attempt)
    if haskey(old.data, "checkpoint_source_attempt")
        old.status === :paused &&
        get(old.data, "pause_reason", nothing) == "resource_pressure" &&
        get(old.data, "resume_kind", nothing) == "checkpoint" &&
        get(old.data, "recovery_origin", nothing) ==
        "last_committed_before_resource_pause" &&
        source_attempt isa Integer &&
        !(source_attempt isa Bool) &&
        0 < source_attempt < old.attempt ||
            throw(ArgumentError("invalid historical checkpoint provenance"))
    end
    identity = commit["identity"]
    _positive_integer(get(identity, "attempt", nothing), "checkpoint attempt")
    expected = Dict(
        "point_id" => point.id,
        "execution_id" => point.execution_id,
        "plan_fingerprint" => fingerprint,
        "attempt" => source_attempt,
    )
    all(get(identity, key, nothing) == value for (key, value) in expected) ||
        throw(ArgumentError("checkpoint identity differs from the paused point"))
    return nothing
end

function _scientific_checkpoint_file(commit_path, commit, role)
    artifact = only(item for item in commit["artifacts"] if item["role"] == role)
    return normpath(joinpath(dirname(commit_path), artifact["path"]))
end

function _scientific_checkpoint_payload(root, old, commit_path, commit)
    physical = _scientific_checkpoint_file(commit_path, commit, "physics.full")
    normpath(joinpath(root, old.data["full_state"])) == physical ||
        throw(ArgumentError("point history and recovery payload refer to different commits"))
    receipt = only(item["sha256"] for item in commit["artifacts"] if item["role"] == "physics.full")
    return physical, _scientific_checkpoint_file(commit_path, commit, "model"), receipt
end

function _remember_attempt!(history, record)
    index = findlast(r -> r.id == record.id && r.attempt == record.attempt, history)
    index === nothing ? push!(history, record) : (history[index] = record)
    return record
end

function _bind_scientific_commit!(data, root, path)
    data["result_commit"] = replace(relpath(path, root), '\\' => '/')
    data["result_commit_sha256"] = bytes2hex(open(sha256, path))
    return data
end

_scientific_commit_directory(path) = dirname(dirname(dirname(path)))

function _verified_scientific_commit(root, old, point, fingerprint)
    path = _result_path(root, old.data["result_commit"])
    _result_path(realpath(root), realpath(path))
    expected = get(old.data, "result_commit_sha256", nothing)
    expected === nothing || bytes2hex(open(sha256, path)) == expected ||
        throw(ArgumentError("point commit SHA-256 differs from series receipt"))
    commit = verify_point_artifacts(path)
    _scientific_validate_checkpoint_identity(commit, old, point, fingerprint)
    if old.status === :completed
        old.coordinates == _coordinates(point) && String(old.quality) == commit["quality"] &&
            old.scientific_status == commit["scientific_status"] ||
            throw(ArgumentError("saved series point differs from plan or committed status"))
        if get(commit, "checkpoint_ready", false)
            physical = _scientific_checkpoint_file(path, commit, "physics.full")
            h5open(physical, "r") do file
                metadata = file["metadata"]
                Bool(read_attribute(metadata, "converged")) === old.converged ||
                    throw(ArgumentError("series convergence differs from checkpoint"))
                if haskey(metadata, "operating_point_json")
                    YAML.load(read(metadata["operating_point_json"])) ==
                        get(old.observables, "operating_point", nothing) ||
                        throw(ArgumentError("series operating point differs from checkpoint"))
                end
            end
        end
    end
    return path, commit
end

# The per-attempt pointer is atomically published before the series projection.
# A killed process may leave a newer pointer, a failed admission may write a
# newer status, and a flushed history segment may be newer than either. Only
# the pointer binds the accepted generation to its commit digest.
function _scientific_recovery_source(root, point, records, fingerprint)
    parent = joinpath(root, "executions", point.execution_id, point.id)
    latest = 0
    if isdir(parent)
        for name in readdir(parent)
            result = match(r"^attempt-([1-9][0-9]*)$", name)
            result === nothing && continue
            isfile(joinpath(parent, name, "artifacts", "current.json")) || continue
            latest = max(latest, parse(Int, only(result.captures)))
        end
    end
    old_source = maximum((n for (n, record) in records
                          if get(record.data, "result_commit", nothing) !== nothing); init=0)
    latest >= old_source || throw(ArgumentError("saved checkpoint lacks its durable pointer"))
    latest == 0 && return nothing
    old = get(records, latest, nothing)
    directory = joinpath(parent, "attempt-$latest")
    current = _current_point_commit(directory)
    current === nothing && throw(ArgumentError("checkpoint pointer changed during recovery"))
    path, commit, digest = current.path, current.commit, current.sha256
    _result_path(realpath(root), realpath(path))
    generation = commit["generation"]
    if old !== nothing && get(old.data, "result_commit", nothing) !== nothing
        old_path = _result_path(root, old.data["result_commit"])
        if old_path == path
            get(old.data, "result_commit_sha256", digest) == digest ||
                throw(ArgumentError("series and durable pointer reference different commits"))
            _scientific_validate_checkpoint_identity(commit, old, point, fingerprint)
            _scientific_checkpoint_payload(root, old, path, commit)
            old.data["result_commit_sha256"] = digest
            return old
        end
        old_generation = _positive_integer(_load_yaml_mapping(old_path)["generation"], "prior generation")
        old_generation < generation && old.status !== :completed ||
            throw(ArgumentError("checkpoint pointer would roll back or replace an accepted result"))
    end
    # Crash between publication of current.json and series_result.json.
    data = Dict{String,Any}(
        "artifact_root" => replace(relpath(directory, root), '\\' => '/'),
        "result_commit" => replace(relpath(path, root), '\\' => '/'),
        "result_commit_sha256" => digest,
        "full_state" => replace(relpath(_scientific_checkpoint_file(path, commit, "physics.full"), root), '\\' => '/'),
    )
    status = Symbol(commit["scientific_status"]["process"])
    record = if status === :running
        _point_result(point, latest, _initialization("recovered_generation"), :running,
                      Symbol(commit["quality"]), nothing; data)
    elseif status === :completed
        old !== nothing && old.attempt == latest && old.status in (:saving, :failed) ||
            throw(ArgumentError("terminal generation has no matching stationary summary"))
        data["analysis_physics"] = replace(relpath(_scientific_checkpoint_file(path, commit, "physics.analysis"), root), '\\' => '/')
        _point_result(point, latest, old.initialization, :completed, Symbol(commit["quality"]),
                      old.converged; data, observables=old.observables, warnings=old.warnings,
                      postprocessing=old.postprocessing, scientific_status=commit["scientific_status"])
    else
        throw(ArgumentError("unsupported checkpoint process status $status"))
    end
    _scientific_validate_checkpoint_identity(commit, record, point, fingerprint)
    return record
end

function _load_scientific_source(root, old, source, config, point; strict_build, for_analysis)
    path, commit = source
    recovery, saved_inputs, archive_sha256 = _scientific_checkpoint_payload(root, old, path, commit)
    # Rebuild from the requested plan. A saved adaptive window may override
    # only the energy axis, never the material, method or unbudgeted dimensions.
    restored = config
    if config.domain_adaptation.mode !== :none
        raw = _point_resolved_raw(config, point)
        saved = load_resolved_configuration_envelope(saved_inputs)["numerical"]
        nodes = _positive_integer(saved["energy_nodes"], "restart energy nodes")
        cap = config.domain_adaptation.maximum_expansions > 0 ?
              max(config.numerical.N_E, config.domain_adaptation.maximum_energy_nodes) :
              config.numerical.N_E
        config.numerical.N_E <= nodes <= cap ||
            throw(ArgumentError("restart energy grid exceeds the admitted adaptive domain"))
        for key in ("energy_nodes", "energy_min", "energy_max")
            raw["numerical"][key] = saved[key]
        end
        restored = _resolve_configuration(raw, config.provenance)
    end
    base = build_configured_problem(restored).problem
    problem = _configured_operating_point(base, config, point)
    _configured_point_passport(problem, config, point)
    restart = load_production_restart(
        recovery, problem; strict_build, archive_sha256, for_analysis,
        algorithms=config.algorithms, solver_options=config.solver,
    )
    if !for_analysis
        n = problem.numerical
        saved_domain = (; n.N_E, n.E_min, n.E_max, restart.adaptation, restart.completed)
        _check_sweep_adaptation(config.numerical, saved_domain, config.domain_adaptation)
    end
    if restart.transition !== nothing
        restart.transition["previous_checkpoint"] = old.data["full_state"]
    end
    return problem, restart
end

function _scientific_admission(execution, execution_dir)
    config, resource_plan = resolve_execution_strategy(execution.configuration)
    configure_execution!(config)
    save_execution_plan(joinpath(execution_dir, "execution_plan.yaml"), resource_plan)
    reservation = _scientific_memory_reservation(config, resource_plan)
    reservation["observed"] = _admit_execution_resources(;
        memory_bytes=reservation["estimated_peak_bytes"],
        disk_bytes=_execution_disk_estimate(:stationary, config; points=length(execution.point_ids)),
        directory=execution_dir, blas_threads=resource_plan.blas_threads,
    )
    _scientific_json(joinpath(execution_dir, "scientific_memory_reservation.json"), reservation)
    config.execution.solver_backend !== :production && config.domain_adaptation.mode !== :none &&
        throw(ArgumentError("domain adaptation requires the production backend"))
    return config
end

function _complete_scientific_optics!(root, record, solution, config, source)
    path, commit = source
    physical = only(a for a in commit["artifacts"] if a["role"] == "physics.full")
    # Keep the accepted stationary generation immutable. Derived data have
    # their own atomic publication and source hash, including after a retry.
    directory = _scientific_commit_directory(path)
    optical_path = joinpath(directory, "optical.h5")
    _scientific_optical!(solution, config, record.observables, record.postprocessing, record.warnings;
        store = () -> begin
            save_optical_physics(optical_path, solution.observables[:optical_response];
                                 source_sha256=physical["sha256"])
            record.data["optical"] = replace(relpath(optical_path, root), '\\' => '/')
            record.data["optical_sha256"] = bytes2hex(open(sha256, optical_path))
        end)
end

function _verify_scientific_optics(root, record, source)
    get(get(record.postprocessing, "optical", Dict()), "status", nothing) == "completed" ||
        return nothing
    path = _result_path(root, record.data["optical"])
    _result_path(realpath(root), realpath(path))
    commit_path, commit = source
    embedded_path = _scientific_checkpoint_file(commit_path, commit, "physics.analysis")
    embedded = path == embedded_path
    embedded || get(record.data, "optical_sha256", nothing) == bytes2hex(open(sha256, path)) ||
        throw(ArgumentError("optical SHA-256 differs from committed receipt"))
    h5open(path, "r") do file
        haskey(file, "optical") || throw(ArgumentError("missing completed optical response"))
        if !embedded
            _require_native_metadata(file, "qcl-negf-optical-v4")
            physical = only(a for a in commit["artifacts"] if a["role"] == "physics.full")
            String(read_attribute(file["metadata"], "source_sha256")) == physical["sha256"] ||
                throw(ArgumentError("optical source differs from stationary payload"))
        end
    end
    return nothing
end

function _initialization(
    kind::String;
    source = nothing,
    checkpoint = nothing,
    reason = nothing,
)
    return (
        kind = kind,
        source_point_id = source,
        checkpoint = checkpoint,
        fallback_reason = reason,
    )
end
_coordinates(point::ScientificPoint) = (
    temperature_K = point.temperature_K,
    lo_temperature_K = point.lo_temperature_K,
    voltage_per_period_V = point.voltage_per_period_V,
    branch = point.branch,
    branch_id = point.branch_id,
    order = point.order,
)

function _point_result(
    point,
    attempt,
    initialization,
    status,
    quality,
    converged;
    warnings = Dict{String,Any}[],
    observables = Dict{String,Any}(),
    data = Dict{String,Any}(),
    postprocessing = Dict{String,Any}(),
    scientific_status = _point_scientific_status(
        status; assessment = get(observables, "scientific_assessment", nothing),
    ),
)
    _validate_point_scientific_status(scientific_status; process = status)
    return ScientificPointResult(
        point.id,
        point.execution_id,
        attempt,
        _coordinates(point),
        initialization,
        status,
        quality,
        converged,
        scientific_status,
        warnings,
        observables,
        data,
        postprocessing,
    )
end

function _scientific_resume_result(item)
    coordinates=item["coordinates"]
    init=item["initialization"]
    return ScientificPointResult(
        String(item["id"]),
        String(item["execution_id"]),
        _positive_integer(item["attempt"], "series attempt"),
        (
            temperature_K = Float64(coordinates["temperature_K"]),
            lo_temperature_K = Float64(coordinates["lo_temperature_K"]),
            voltage_per_period_V = Float64(coordinates["voltage_per_period_V"]),
            branch = String(coordinates["branch"]),
            branch_id = String(coordinates["branch_id"]),
            order = Int(coordinates["order"]),
        ),
        _initialization(
            String(init["kind"]);
            source = get(init, "source_point_id", nothing),
            checkpoint = get(init, "checkpoint", nothing),
            reason = get(init, "fallback_reason", nothing),
        ),
        Symbol(item["status"]),
        Symbol(item["quality"]),
        item["converged"],
        Dict{String,String}(_validate_point_scientific_status(
            item["scientific_status"]; process = item["status"],
        )),
        Dict{String,Any}[_mapping_input(w, "warning") for w in item["warnings"]],
        _mapping_input(item["observables"], "observables"),
        _mapping_input(item["data"], "data"),
        _mapping_input(item["postprocessing"], "postprocessing"),
    )
end

function _usable_voltage_state(solution, mode, target = nothing)
    mode in (:strict, :research) || return false
    target === nothing || _same_voltage_grid(solution.problem.numerical, target) || return false
    _strict_voltage_state(solution) && return true
    mode === :research || return false
    scba = solution.scba
    # A strict inner solve can also seed research continuation when the
    # outer criterion failed. Neither diagnostic status is a strict pass.
    return (scba.converged, scba.status, scba.quality) in (
               (true, :converged, :strictly_converged),
               (false, :approximate, :approximate_fixed_point),
               (false, :research_continue, :unresolved),
           ) &&
           all(isfinite, solution.Uᴴ) &&
           all(isfinite, solution.scba.green.Gˡ) &&
           all(isfinite, solution.scba.green.Gᴿ)
end


# Reserve a new attempt directory, preserving files left by a killed process.
function _scientific_attempt_directory(parent::AbstractString, first_attempt::Int)
    mkpath(parent)
    attempt=first_attempt
    while true
        path=joinpath(parent, "attempt-$(attempt)")
        try
            mkdir(path)
            return attempt, path
        catch error
            ispath(path) || rethrow()
            attempt+=1
        end
    end
end

function _scientific_memory_reservation(config, resource_plan)
    required=scientific_memory_estimate(FilesystemScientificDefinitions(), config)
    hardware=resource_plan.hardware
    envelope=default_execution_envelope()
    budget=envelope === nothing ?
           min(
        resource_plan.memory_budget_bytes,
        hardware.total_memory_bytes,
        hardware.available_memory_bytes,
    ) : min(resource_plan.memory_budget_bytes, envelope.numerical_memory_bytes)
    required<=budget || throw(
        ArgumentError(
            "scientific execution requires $(required) bytes including declared adaptive domains and retained states; available budget is $(budget) bytes",
        ),
    )
    return Dict{String,Any}(
        "estimated_peak_bytes"=>required,
        "memory_budget_bytes"=>budget,
        "resource_authority"=>envelope === nothing ? "operating_system" : "explicit",
        "runtime_reserve_applied_again"=>false,
        "maximum_energy_nodes"=>config.domain_adaptation.mode===:none ?
                                config.numerical.N_E :
                                max(
            config.numerical.N_E,
            config.domain_adaptation.maximum_energy_nodes,
        ),
        "basis"=>"full estimator at declared node cap plus retained initial, voltage and domain residents",
    )
end

"""Зафиксировать охват спектра гамильтониана до выделения рабочих массивов решателя.

Диагностика позволяет явно проверить слишком узкое окно. Для допуска
стационарного исследования окно должно охватывать заданный спектр
без взаимодействия с запасом для сдвигов. Эта оценка отличается от измерения
хвостов спектра с взаимодействием при итоговой проверке.
"""
function _scientific_representation_preflight(problem)
    c=representation_coverage(problem)
    return Dict{String,Any}(
        "schema"=>"qcl-negf-representation-preflight-v1",
        "discretization_id"=>c.discretization_id,
        "basis_id"=>c.basis_id,
        "hartree_id"=>c.hartree_id,
        "covered"=>c.covered,
        "source"=>String(c.source),
        "energy_unit"=>"E0",
        "energy_min"=>c.energy_min,
        "energy_max"=>c.energy_max,
        "required_min"=>c.required_min,
        "required_max"=>c.required_max,
        "shift_margin"=>c.shift_margin,
        "hilbert_margin"=>c.hilbert_margin,
        "effective_seed"=>Dict(
            String(k)=>v for (k, v) in pairs(effective_seed_parameters(problem))
        ),
    )
end

"""Записать сопоставимые оценки заряда без перенормировки физических массивов."""
function _scientific_charge_observables(solution)
    charge=get(solution.observables, :charge_constraint, Dict())
    fields=Dict{String,Any}()
    raw=get(charge, "raw_charge", nothing)
    factor=get(charge, "lambda", nothing)
    raw isa Real &&
        isfinite(raw) &&
        (fields["raw_sheet_density_per_m2"]=raw/solution.problem.scales.L₀_m^2)
    factor isa Real && isfinite(factor) && (fields["normalization_factor"]=factor)
    # A common 64-position sampling grid gives grid-comparable profiles. The
    # physical z/n arrays remain in the native result; this is an L2 diagnostic.
    x=solution.problem.grids.x
    density=solution.n
    if length(x)==length(density) && length(x)>1 && all(isfinite, density)
        coordinates=collect(range(first(x), last(x); length = 64))
        values=Float64[]
        for coordinate in coordinates
            index=clamp(searchsortedlast(x, coordinate), 1, length(x)-1)
            fraction=(coordinate-x[index])/(x[index+1]-x[index])
            push!(
                values,
                Float64((1-fraction)*density[index]+fraction*density[index+1])/solution.problem.scales.L₀_m^3,
            )
        end
        fields["density_profile_per_m3"]=values
        fields["density_profile_grid"]="64_uniform_positions_in_declared_period_including_endpoints"
    end
    fields["occupied_spectral_quantiles"]=Dict(
        "available"=>false,
        "status"=>"not_measured",
        "reason"=>"occupied spectral quantile estimator is unavailable",
        "units"=>"eV",
    )
    fields["effective_seed"]=Dict(
        String(k)=>v for (k, v) in pairs(effective_seed_parameters(solution.problem))
    )
    return fields
end

function _scientific_progress(root, point, attempt, status, artifact_root; event = nothing)
    # Producer phases have their own append-only timeline. They must not replace
    # the last physical residual row in the current-point progress projection.
    event !== nothing && event.action in (:phase_begin, :phase_end) && return nothing
    data=Dict{String,Any}(
        "schema"=>"qcl-negf-current-point-v1",
        "point_id"=>point.id,
        "execution_id"=>point.execution_id,
        "attempt"=>attempt,
        "status"=>String(status),
        "updated_unix"=>time(),
        "artifact_root"=>replace(relpath(artifact_root, root), '\\'=>'/'),
    )
    if event!==nothing
        data["stage"]=String(event.stage)
        data["iteration"]=event.iteration
        data["total"]=event.total
        data["metrics"]=[
            Dict("name"=>String(m.name), "value"=>m.value, "unit"=>m.unit) for
            m in event.metrics
        ]
        data["message"]=event.message
    end
    try
        pointer=joinpath(root, "current_point.json")
        if isfile(pointer) && (event===nothing || isempty(event.metrics))
            previous=YAML.load_file(pointer; dicttype = Dict{String,Any})
            if get(previous, "point_id", nothing)==point.id &&
               get(previous, "attempt", nothing)==attempt
                keys_to_keep=event===nothing ?
                             ("stage", "iteration", "total", "metrics", "message") :
                             ("metrics",)
                for key in keys_to_keep
                    haskey(previous, key) && (data[key]=previous[key])
                end
            end
        end
        _scientific_json(pointer, data)
    catch error
        error isa InterruptException && rethrow()
        @warn "optional progress publication failed" exception=(error, catch_backtrace())
    end
end

function _scientific_optical!(solution, config, observables, derived, warnings; store = () -> nothing)
    try
        _strict_voltage_state(solution) ||
            throw(ArgumentError("optical response requires a strictly converged stationary solution"))
        get(get(observables, "scientific_assessment", Dict()), "stationary_candidate_accepted", false) === true ||
            throw(ArgumentError("optical response requires an accepted stationary source"))
        study = config.study
        photon_energies = [
            study.photon_energy_min + (i-1)/(study.photon_energy_points-1) *
                (study.photon_energy_max-study.photon_energy_min)
            for i in 1:study.photon_energy_points
        ]
        metrics = Dict{Symbol,Float64}()
        response = _configured_optical_response!(
            metrics, solution, photon_energies, nothing;
            edge_tolerance = config.study.optical_edge_tolerance,
            threaded = config.production.parallel_backend===:threads,
        )
        any(response.trusted) ||
            throw(ArgumentError("optical response has no trusted frequencies"))
        solution.observables[:optical_response] = response
        store()
        merge!(observables, Dict(String(k)=>v for (k,v) in metrics))
        derived["optical"]["status"] = "completed"
    catch error
        error isa InterruptException && rethrow()
        message = sprint(showerror, error)
        derived["optical"]["status"] = "failed"
        derived["optical"]["error"] = message
        push!(warnings, Dict{String,Any}(
            "code"=>"OPTIONAL_OPTICS_FAILED", "scope"=>"postprocessing", "message"=>message,
        ))
    end
    return nothing
end

"""Запустить неизменяемый план Julia. Один запуск использует доступный общий бюджет машины.

Штатная запись с возобновлением фиксирует стационарные данные до оптики.
В режиме с единственной итоговой записью оптический расчёт входит в подготовку
финальных артефактов. Повторный запуск оформляется как отдельная попытка.
Возобновление использует полные состояния точек. Промежуточные данные
для отображения не служат начальным приближением другой рабочей точки.
"""
function execute_scientific_plan(
    plan::ScientificPlan,
    output_directory::AbstractString;
    resume::Bool = true,
    execution_id::Union{Nothing,AbstractString} = nothing,
    strict_build::Bool = false,
)
    # A strict plan keeps its build constraint even if the caller omits the flag.
    strict_build = strict_build || haskey(plan.implementation, "toolchain")
    plan=load_scientific_plan(scientific_plan_dict(plan); strict_build)
    return _with_execution_threads() do
        _execute_scientific_plan(plan, output_directory; resume, execution_id, strict_build)
    end
end

function _execute_scientific_plan(plan, output_directory; resume, execution_id, strict_build)
    executing_implementation = _scientific_implementation(;strict_build, executing=true)
    if strict_build && executing_implementation != plan.implementation
        throw(ArgumentError("active solver toolchain differs from the frozen build"))
    end
    selected_executions=execution_id===nothing ? plan.executions :
                        [e for e in plan.executions if e.id==execution_id]
    isempty(selected_executions) && throw(ArgumentError("unknown selected execution"))
    selected_ids=Set(e.id for e in selected_executions)
    selected_points=[p for p in plan.points if p.execution_id in selected_ids]
    root=abspath(output_directory)
    mkpath(root)
    plan_path=joinpath(root, "scientific_plan.json")
    if isfile(plan_path)
        stored=load_scientific_plan(plan_path)
        stored.fingerprint==plan.fingerprint ||
            throw(ArgumentError("output directory belongs to a different scientific plan"))
    else
        _scientific_json(plan_path, scientific_plan_dict(plan))
    end
    results=ScientificPointResult[]
    history=ScientificPointResult[]
    existing=Dict{String,ScientificPointResult}()
    recovery_records=Dict{String,Dict{Int,ScientificPointResult}}()
    result_path=joinpath(root, "series_result.json")
    if isfile(result_path)
        document, _=_read_series(root)
        document["plan_fingerprint"]==plan.fingerprint ||
            throw(ArgumentError("result/plan fingerprint mismatch"))
        # Import the current projection too. Older writers published a running
        # checkpoint or an optical-pending result before adding it to history.
        for item in Iterators.flatten((get(document, "attempt_history", Any[]), document["points"]))
            record = _scientific_resume_result(item)
            _remember_attempt!(history, record)
            latest = get(existing, record.id, nothing)
            (latest === nothing || record.attempt >= latest.attempt) &&
                (existing[record.id] = record)
            if get(record.data, "full_state", nothing) !== nothing || record.status === :saving ||
               (record.status === :failed && haskey(record.observables, "scientific_assessment"))
                records = get!(recovery_records, record.id, Dict{Int,ScientificPointResult}())
                source_attempt = get(record.data, "checkpoint_source_attempt", record.attempt)
                prior = get(records, source_attempt, nothing)
                (prior === nothing || record.attempt >= prior.attempt) &&
                    (records[source_attempt] = record)
            end
        end
    end
    points=Dict(p.id=>p for p in plan.points)
    function result_document(status)
        document=_series_document(plan, results, status)
        document["executions"]=[
            e for e in document["executions"] if e["id"] in selected_ids
        ]
        document["expected_point_count"]=length(selected_points)
        document["selected_execution_id"]=execution_id
        document["attempt_history"]=_scientific_result_dict.(history)
        document["executing_implementation"]=executing_implementation
        return document
    end
    function publish(status = :running)
        _scientific_json(result_path, result_document(status))
    end
    function publish_cancelled()
        present=Set(record.id for record in results)
        for point in selected_points
            point.id in present && continue
            old=get(existing, point.id, nothing)
            attempt=old===nothing ? 1 : old.attempt+1
            record=_point_result(
                point,
                attempt,
                _initialization("interrupted"),
                :cancelled,
                :unconverged,
                nothing;
                warnings = [
                    Dict{String,Any}(
                        "code"=>"CANCELLED",
                        "scope"=>"point",
                        "message"=>"cooperative cancellation; only already published snapshots are durable",
                    ),
                ],
            )
            push!(results, record)
            _remember_attempt!(history, record)
        end
        publish(:cancelled)
    end
    # Leave the previous durable series untouched until we have a new record.
    isfile(result_path) || publish()
    stop_campaign=false
    for execution in selected_executions
        if stop_campaign
            for point_id in execution.point_ids
                point=points[point_id]
                old=get(existing, point_id, nothing)
                record=_point_result(
                    point,
                    old===nothing ? 1 : old.attempt+1,
                    _initialization("not_started"),
                    :skipped,
                    :unconverged,
                    nothing;
                    warnings = [
                        Dict{String,Any}(
                            "code"=>"CAMPAIGN_STOPPED",
                            "scope"=>"execution",
                            "message"=>"campaign stopped by explicit child failure policy",
                        ),
                    ],
                )
                push!(results, record)
                _remember_attempt!(history, record)
            end
            publish()
            continue
        end
        if execution.operation!==:stationary
            for point_id in execution.point_ids
                point=points[point_id]
                old=get(existing, point_id, nothing)
                attempt=old===nothing ? 1 : old.attempt+1
                if resume && old!==nothing && old.status===:completed
                    path, commit = _verified_scientific_commit(root, old, point, plan.fingerprint)
                    _result_path(root, old.data["operator_checks"]) ==
                        _scientific_checkpoint_file(path, commit, "science.comparison") ||
                        throw(ArgumentError("operator ledger differs from commit"))
                    _bind_scientific_commit!(old.data, root, path)
                    push!(results, old)
                    publish()
                    continue
                end
                attempt, directory=_scientific_attempt_directory(
                    joinpath(root, "executions", execution.id, point_id),
                    attempt,
                )
                _scientific_progress(root, point, attempt, :running, directory)
                checks = try
                    _with_execution_threads() do
                        observed = _admit_execution_resources(;
                            memory_bytes=_operator_memory_estimate(execution.operation, execution.configuration),
                            disk_bytes=_execution_disk_estimate(execution.operation, execution.configuration),
                            directory, blas_threads=1,
                        )
                        _scientific_json(joinpath(directory, "observed_resources.json"), observed)
                        run_operator_diagnostics(execution.operation, execution.configuration; point)
                    end
                catch error
                    error isa InterruptException && rethrow()
                    record = _point_result(point, attempt, _initialization("analytic_fixture"),
                        :failed, :invalid, nothing; warnings=[Dict{String,Any}(
                            "code"=>"OPERATOR_FAILED", "scope"=>"point",
                            "message"=>sprint(showerror, error),
                        )])
                    push!(results, record)
                    _remember_attempt!(history, record)
                    publish()
                    _scientific_progress(root, point, attempt, :failed, directory)
                    execution.policies.on_child_failure === :stop && (stop_campaign = true)
                    continue
                end
                operator_verdict=_operator_verdict(checks)
                identity=Dict{String,Any}(
                    "point_id"=>point.id,
                    "execution_id"=>execution.id,
                    "attempt"=>attempt,
                    "plan_fingerprint"=>plan.fingerprint,
                )
                commit=commit_operator_artifacts(
                    directory,
                    checks;
                    identity,
                    operation = String(execution.operation),
                )
                ledger=joinpath(dirname(commit), "operator_checks.json")
                record=_point_result(
                    point,
                    attempt,
                    _initialization("analytic_fixture"),
                    :completed,
                    :not_evaluated,
                    nothing;
                    scientific_status = _point_scientific_status(
                        :completed; operator = operator_verdict,
                    ),
                    data = Dict{String,Any}(
                        "artifact_root"=>replace(relpath(directory, root), '\\'=>'/'),
                        "operator_checks"=>replace(relpath(ledger, root), '\\'=>'/'),
                        "result_commit"=>replace(relpath(commit, root), '\\'=>'/'),
                    ),
                )
                _bind_scientific_commit!(record.data, root, commit)
                push!(results, record)
                _remember_attempt!(history, record)
                publish()
                _scientific_progress(root, point, attempt, :completed, directory)
            end
            continue
        end
        config=execution.configuration
        execution_dir=joinpath(root, "executions", execution.id)
        mkpath(execution_dir)
        configured=nothing
        base_cache=nothing
        preparation_error=nothing
        admitted=false
        previous=nothing
        previous_source=nothing
        previous_id=nothing
        for point_id in execution.point_ids
            point=points[point_id]
            latest=get(existing, point_id, nothing)
            old=resume ? _scientific_recovery_source(
                root, point, get(recovery_records, point_id, Dict{Int,ScientificPointResult}()), plan.fingerprint,
            ) : nothing
            old === nothing || _remember_attempt!(history, old)
            attempt=1+max(latest===nothing ? 0 : latest.attempt, old===nothing ? 0 : old.attempt)
            initialization=_initialization("cold")
            completed=old!==nothing && old.status===:completed
            pending=completed && execution.outputs.optical &&
                    get(get(old.postprocessing, "optical", Dict()), "status", "pending") == "pending"
            if !completed || pending
                if !admitted && preparation_error===nothing && !stop_campaign
                    try
                        config=_scientific_admission(execution, execution_dir)
                        admitted=true
                    catch error
                        error isa InterruptException && rethrow()
                        preparation_error=sprint(showerror, error)
                    end
                end
                if preparation_error!==nothing || stop_campaign
                    record=_point_result(
                        point, attempt, _initialization("not_started"),
                        stop_campaign ? :skipped : :failed, :invalid, nothing;
                        warnings=[Dict{String,Any}(
                            "code"=>stop_campaign ? "CAMPAIGN_STOPPED" : "PREPARATION_FAILED",
                            "scope"=>"execution",
                            "message"=>stop_campaign ? "campaign stopped by explicit child failure policy" :
                                        preparation_error,
                        )],
                    )
                    push!(results, record)
                    _remember_attempt!(history, record)
                    publish()
                    execution.policies.on_child_failure===:stop && (stop_campaign=true)
                    continue
                end
            end
            if completed
                source = _verified_scientific_commit(root, old, point, plan.fingerprint)
                _result_path(root, old.data["analysis_physics"]) ==
                    _scientific_checkpoint_file(source..., "physics.analysis") ||
                    throw(ArgumentError("analysis and stationary state refer to different commits"))
                previous=nothing
                previous_source=source
                previous_id=point_id
                if pending
                    problem, saved = _load_scientific_source(
                        root, old, source, config, point; strict_build, for_analysis=true,
                    )
                    candidate = _completed_restart_solution(problem, config.solver, saved)
                    old.postprocessing["optical"] = Dict{String,Any}("status"=>"pending", "error"=>nothing)
                    _complete_scientific_optics!(root, old, candidate, config, source)
                    previous=_usable_voltage_state(candidate, execution.policies.voltage.mode, config.numerical) ?
                             candidate : nothing
                    previous_source=nothing
                end
                _verify_scientific_optics(root, old, source)
                push!(results, old)
                _remember_attempt!(history, old)
                publish()
                _scientific_progress(root, point, old.attempt, :completed, _scientific_commit_directory(first(source)))
                execution.policies.on_child_failure===:stop && old.converged!==true && (stop_campaign=true)
                continue
            end
            restoring=old!==nothing
            if !restoring && point.predecessor_id!==nothing &&
               previous_id==point.predecessor_id && previous_source!==nothing
                # Only this successor needs the last state in a completed prefix.
                predecessor=last(results)
                predecessor.id==previous_id || throw(ArgumentError("non-contiguous voltage predecessor"))
                saved_problem, saved = _load_scientific_source(
                    root, predecessor, previous_source, config, points[previous_id]; strict_build, for_analysis=true,
                )
                candidate=_completed_restart_solution(saved_problem, config.solver, saved)
                previous=_usable_voltage_state(candidate, execution.policies.voltage.mode, config.numerical) ?
                         candidate : nothing
            end
            previous_source=nothing
            if restoring
                previous=nothing
                previous_id=nothing
                initialization=_initialization(
                    "checkpoint";
                    checkpoint = old.data["full_state"],
                )
            elseif point.predecessor_id===nothing
                previous=nothing
                previous_id=nothing
            elseif previous_id==point.predecessor_id && previous!==nothing
                initialization=_initialization("predecessor"; source = previous_id)
            else
                policy=execution.policies.voltage.invalid_predecessor
                if policy===:cold_start
                    initialization=_initialization(
                        "cold_fallback";
                        source = point.predecessor_id,
                        reason = "predecessor is not permitted by voltage continuation policy",
                    )
                    previous=nothing
                else
                    record=_point_result(
                        point,
                        attempt,
                        _initialization(
                            "unavailable_predecessor";
                            source = point.predecessor_id,
                        ),
                        :skipped,
                        :unconverged,
                        nothing;
                        warnings = [
                            Dict{String,Any}(
                                "code"=>"DEPENDENCY_UNAVAILABLE",
                                "scope"=>"branch",
                                "message"=>"predecessor did not provide an allowed state; policy=$policy",
                            ),
                        ],
                    )
                    push!(results, record)
                    _remember_attempt!(history, record)
                    publish()
                    continue
                end
            end
            attempt, directory=_scientific_attempt_directory(
                joinpath(execution_dir, point_id),
                attempt,
            )
            solution=nothing
            reporter=nothing
            history_recorder=nothing
            latest_commit=Ref{Union{Nothing,String}}(
                restoring &&
                old !== nothing &&
                get(old.data, "result_commit", nothing) !== nothing ?
                joinpath(root, old.data["result_commit"]) : nothing,
            )
            terminal_status=:failed
            _scientific_progress(root, point, attempt, :running, directory)
            try
                reporter=ProgressReporter(;
                    machine_directory = joinpath(directory, "progress"),
                    human_io = nothing,
                    strict_hierarchy = false,
                )
                begin_progress_stage!(
                    reporter,
                    :point;
                    label = point.id,
                    iteration = 0,
                    total = 1,
                )
                event_sink=_progress_event_sink(
                    reporter;
                    solver_event_observer = event->_scientific_progress(
                        root,
                        point,
                        attempt,
                        :running,
                        directory;
                        event,
                    ),
                )
                intermediate_checkpoints = config.output.intermediate_checkpoints
                runtime_options=with_production_options(
                    config.production;
                    capture_psd_witness = intermediate_checkpoints,
                    event_sink,
                    phase_request = _native_phase_request(reporter.machine_directory),
                )
                restart=nothing
                history_prefix = (paths = String[], scba = 0, outer = 0)
                if restoring
                    source = _verified_scientific_commit(root, old, point, plan.fingerprint)
                    history_prefix = scientific_history_prefix(source...)
                    problem, restart = _load_scientific_source(
                        root, old, source, config, point; strict_build, for_analysis=false,
                    )
                    restart.completed &&
                        throw(ArgumentError("returned result requires reuse through its completed point record"))
                    cache=build_production_cache(problem; options = runtime_options)
                    if restart.transition !== nothing
                        initialization = _initialization(
                            "initial_guess_after_build_change"; checkpoint = old.data["full_state"],
                        )
                        history_prefix = (paths=String[], scba=0, outer=0)
                    end
                    history_prefix.scba >= length(restart.scba.history) &&
                    history_prefix.outer >= length(restart.outer_history) ||
                        throw(ArgumentError("checkpoint history does not cover its accepted logical state"))
                else
                    if configured === nothing
                        configured=build_configured_problem(config)
                        base_cache=config.execution.solver_backend===:production ?
                            build_production_cache(configured.problem; options=config.production) : nothing
                        _scientific_json(joinpath(execution_dir, "representation_preflight.json"),
                                         _scientific_representation_preflight(configured.problem))
                    end
                    problem=_configured_operating_point(configured.problem, config, point)
                    cache=base_cache===nothing ? nothing : retarget_production_cache(base_cache, problem)
                end
                coverage=_scientific_representation_preflight(problem)
                coverage["voltage_per_period_V"]=point.voltage_per_period_V
                coverage["temperature_K"]=point.temperature_K
                coverage["lo_temperature_K"]=point.lo_temperature_K
                coverage["operating_point"]=_configured_point_passport(problem, config, point)
                _scientific_json(
                    joinpath(directory, "representation_preflight.json"),
                    coverage,
                )
                if !coverage["covered"] &&
                   execution.purpose!==:diagnostic &&
                   config.domain_adaptation.mode===:none
                    throw(
                        ArgumentError(
                            "representation_coverage_failed: frozen energy window does not cover the actual point Hamiltonian and shift margins; a new declared diagnostic identity is required",
                        ),
                    )
                end
                identity=Dict{String,Any}(
                    "point_id"=>point.id,
                    "execution_id"=>execution.id,
                    "attempt"=>attempt,
                    "plan_fingerprint"=>plan.fingerprint,
                )
                history_recorder=ScientificHistoryRecorder(
                    directory,
                    identity,
                    Ref(history_prefix.scba),
                    Ref(history_prefix.outer),
                )
                history_paths() = vcat(history_prefix.paths, scientific_history_sources(history_recorder))
                pause_path = joinpath(root, "control", "pause.json")
                function history_observer(kind, outer, row, source)
                    record_scientific_history!(history_recorder, kind, outer, row, source)
                    if !intermediate_checkpoints && isfile(pause_path)
                        stage, iteration, total, metrics = if kind === :scba
                            (:scba, row.ν, config.solver.max_scba, SolverMetric[
                                SolverMetric(:r_K, row.r_K), SolverMetric(:r_Σ, row.r_Σ),
                                SolverMetric(:r_λ, row.r_λ), SolverMetric(:J, row.J / 1e4, "A/cm^2"),
                            ])
                        else
                            (:poisson, row.μ, config.solver.max_poisson, SolverMetric[
                                SolverMetric(:r_P, row.r_P), SolverMetric(:r_U, row.r_U),
                                SolverMetric(:r_n, row.r_n), SolverMetric(:J, row.J / 1e4, "A/cm^2"),
                            ])
                        end
                        event = SolverEvent(:pause, stage, "", :paused, iteration, total, metrics, "cold start")
                        _scientific_progress(root, point, attempt, :paused, directory; event)
                        throw(_ScientificPause(nothing, :paused))
                    end
                    return nothing
                end
                checkpoint_clock=CheckpointDeadline()
                function durable_state(state; analysis = true)
                    state = _with_checkpoint_metadata(
                        state;
                        operating_point = _configured_point_passport(state.problem, config, point),
                        representation_preflight = coverage,
                        model_capabilities = model_capabilities(state.problem, config.algorithms),
                    )
                    _admit_output_storage(directory, config)
                    flush_scientific_history!(history_recorder)
                    commit=commit_point_artifacts(
                        directory,
                        state;
                        identity,
                        strict_build,
                        algorithms = config.algorithms,
                        configuration = _point_resolved_raw(config, point),
                        history_paths = history_paths(),
                        analysis,
                        terminal_status = state.status in
                                          (:running, :running_scba) ? "running" :
                                          "completed",
                        checkpoint_metadata = checkpoint_policy(checkpoint_clock),
                    )
                    checkpoint_completed!(checkpoint_clock)
                    latest_commit[]=commit
                    current_data=Dict{String,Any}(
                        "artifact_root"=>replace(relpath(directory, root), '\\'=>'/'),
                        "result_commit"=>replace(relpath(commit, root), '\\'=>'/'),
                        "full_state"=>replace(
                            relpath(joinpath(dirname(commit), "physics.h5"), root),
                            '\\'=>'/',
                        ),
                    )
                    _bind_scientific_commit!(current_data, root, commit)
                    running_record=_point_result(
                        point,
                        attempt,
                        initialization,
                        :running,
                        Symbol(solution_quality(state)),
                        nothing;
                        data = current_data,
                    )
                    index=findfirst(r->r.id==point.id, results)
                    index===nothing ? push!(results, running_record) :
                    (results[index]=running_record)
                    _remember_attempt!(history, running_record)
                    publish()
                    isfile(pause_path) && throw(_ScientificPause(commit))
                    return nothing
                end
                function checkpoint_request(context)
                    analysis_cadence = config.output.snapshot_every_outer
                    if context.stage === :outer && analysis_cadence > 0 &&
                       (context.iteration == 1 || context.iteration % analysis_cadence == 0)
                        return CHECKPOINT_STATE_AND_ANALYSIS
                    end
                    cadence =
                        context.stage === :scba ? config.production.checkpoint_every_scba :
                        config.production.checkpoint_every_outer
                    due = checkpoint_due(checkpoint_clock) ||
                          isfile(pause_path) ||
                          (cadence > 0 && context.iteration % cadence == 0)
                    return due ? CHECKPOINT_STATE_ONLY : CHECKPOINT_NONE
                end
                runtime_options =
                    with_production_options(runtime_options; checkpoint_request)
                function checkpoint_sink(state, analysis)
                    state.status in (:running, :running_scba) || return nothing
                    durable_state(state; analysis)
                end
                !intermediate_checkpoints && isfile(pause_path) &&
                    throw(_ScientificPause(nothing, :paused))
                started=time_ns()
                solution=if config.execution.solver_backend===:production
                    solve_adaptive_production(
                        problem;
                        domain_adaptation = config.domain_adaptation,
                        kernel_options = config.kernels,
                        options = config.solver,
                        production_options = runtime_options,
                        cache,
                        initial_Uᴴ = restart===nothing ?
                                     (previous===nothing ? nothing : previous.Uᴴ) :
                                     restart.Uᴴ,
                        initial_scba = restart===nothing ?
                                       (previous===nothing ? nothing : previous.scba) :
                                       restart.scba,
                        initial_outer_history = restart===nothing ? OuterIteration[] :
                                                restart.outer_history,
                        initial_warnings = restart===nothing ? Dict{String,Any}[] :
                                           restart.warnings,
                        resume_scba = restart!==nothing && restart.resume_scba,
                        resume_outer = restart!==nothing && restart.resume_outer,
                        initial_poisson_streak = restart===nothing ? nothing : restart.poisson_streak,
                        # A loaded checkpoint belongs exclusively to this
                        # attempt. Transfer its arrays and release this outer
                        # owner before solving; voltage warm starts stay shared
                        # and use the normal copying contract.
                        consume_initial = restoring,
                        initial_adaptation = let adaptation=restart===nothing ? nothing :
                                                            restart.adaptation
                            restart=nothing
                            adaptation
                        end,
                        checkpoint_sink = intermediate_checkpoints ? checkpoint_sink : nothing,
                        history_observer,
                    )
                else
                    previous===nothing || throw(
                        ArgumentError(
                            "educational backend has no voltage warm-start port; select independent points",
                        ),
                    )
                    _solve_configured_reference(problem, config; history_observer)
                end
                observables=Dict{String,Any}(
                    "current_density_A_per_m2"=>Float64(
                        ustrip(u"A/m^2", solution.observables[:electron_flow_current]),
                    ),
                    "wall_seconds"=>(time_ns()-started)*1e-9,
                    "outer_iterations"=>length(solution.outer_history),
                    "scba_iterations"=>length(solution.scba.history),
                )
                merge!(observables, _scientific_charge_observables(solution))
                observables["representation_preflight"]=coverage
                observables["operating_point"]=_configured_point_passport(solution.problem, config, point)
                solution.observables[:operating_point]=observables["operating_point"]
                solution.observables[:representation_preflight]=coverage
                if config.domain_adaptation.mode !== :none
                    solution.observables[:adaptation_checkpoint] = solution.observables[:domain_adaptation]
                end
                assessment=solution_scientific_assessment(solution)
                observables["scientific_assessment"]=assessment
                final_scientific_status=_point_scientific_status(:completed; assessment)
                warnings=Dict{String,Any}[
                    deepcopy(w) for
                    w in get(solution.observables, :warnings, Dict{String,Any}[])
                ]
                previous!==nothing &&
                    !_strict_voltage_state(previous) &&
                    push!(
                        warnings,
                        Dict{String,Any}(
                            "code"=>"RESEARCH_VOLTAGE_SEED",
                            "scope"=>"point",
                            "message"=>"explicit research voltage continuation used non-strict predecessor",
                            "source_point_id"=>previous_id,
                        ),
                    )
                data=Dict{String,Any}(
                    "artifact_root"=>replace(relpath(directory, root), '\\'=>'/'),
                    "full_state"=>nothing,
                    "optical"=>nothing,
                    "progress_events"=>replace(
                        relpath(joinpath(directory, "progress", "events.jsonl"), root),
                        '\\'=>'/',
                    ),
                    "progress_latest"=>replace(
                        relpath(joinpath(directory, "progress", "progress.yaml"), root),
                        '\\'=>'/',
                    ),
                )
                derived=Dict{String,Any}(
                    "optical"=>Dict{String,Any}(
                        "status"=>execution.outputs.optical ? "pending" : "not_requested",
                        "error"=>nothing,
                    ),
                )
                observables["sheet_density_per_m2"]=real(
                    tr(_sheet_density_matrix_bar(solution.problem, solution.scba.green.Gˡ)),
                )/solution.problem.scales.L₀_m^2
                record=_point_result(
                    point,
                    attempt,
                    initialization,
                    :saving,
                    Symbol(solution_quality(solution)),
                    solution.converged;
                    warnings,
                    observables,
                    data,
                    postprocessing = derived,
                )
                index=findfirst(r->r.id==point.id, results)
                index===nothing ? push!(results, record) : (results[index]=record)
                publish()
                if execution.outputs.optical && !intermediate_checkpoints
                    _scientific_optical!(solution, config, observables, derived, warnings)
                end
                solution.observables[:model_capabilities]=model_capabilities(
                    solution.problem,
                    config.algorithms,
                )
                _admit_output_storage(directory, config)
                flush_scientific_history!(history_recorder)
                commit=commit_point_artifacts(
                    directory,
                    solution;
                    identity,
                    strict_build,
                    algorithms = config.algorithms,
                    configuration = _point_resolved_raw(config, point),
                    history_paths = history_paths(),
                    scientific_status = final_scientific_status,
                    checkpoint_metadata = intermediate_checkpoints ? checkpoint_policy(checkpoint_clock) :
                        Dict{String,Any}("boundary" => "terminal_state_only"),
                )
                checkpoint_completed!(checkpoint_clock)
                _bind_scientific_commit!(data, root, commit)
                data["analysis_physics"]=replace(
                    relpath(joinpath(dirname(commit), "analysis.h5"), root),
                    '\\'=>'/',
                )
                data["full_state"]=replace(
                    relpath(joinpath(dirname(commit), "physics.h5"), root),
                    '\\'=>'/',
                )
                record=_point_result(
                    point,
                    attempt,
                    initialization,
                    :completed,
                    Symbol(solution_quality(solution)),
                    solution.converged;
                    scientific_status = final_scientific_status,
                    warnings,
                    observables,
                    data,
                    postprocessing = derived,
                )
                results[end]=record
                _remember_attempt!(history, record)
                if execution.outputs.optical && intermediate_checkpoints
                    publish()
                    source=(commit, _load_yaml_mapping(commit))
                    _complete_scientific_optics!(root, record, solution, config, source)
                elseif derived["optical"]["status"] == "completed"
                    data["optical"] = data["analysis_physics"]
                end
                publish()
                terminal_status=:completed
                _scientific_progress(root, point, attempt, :completed, directory)
                previous=_usable_voltage_state(solution, execution.policies.voltage.mode, config.numerical) ?
                         solution : nothing
                previous_id=point_id
                if execution.policies.on_child_failure===:stop && !solution.converged
                    stop_campaign=true
                end
            catch error
                resource_pressure = error isa _NativePhasePressure
                pressure_message = resource_pressure ? sprint(showerror, error) : ""
                if resource_pressure
                    # Current G and mixed Σ may refer to different iterations.
                    # Only a previously committed accepted boundary is resumable.
                    error = _ScientificPause(latest_commit[], :paused)
                end
                if error isa _ScientificPause
                    terminal_status=error.reason
                    data = _scientific_pause_data(
                        root,
                        directory,
                        error.commit_path,
                        attempt;
                        resource_pressure,
                    )
                    record=_point_result(
                        point,
                        attempt,
                        initialization,
                        error.reason,
                        :unconverged,
                        nothing;
                        data,
                        warnings = resource_pressure ?
                                   [
                            Dict{String,Any}(
                                "code"=>"RESOURCE_PRESSURE",
                                "scope"=>"point",
                                "message"=>pressure_message,
                            ),
                        ] : Dict{String,Any}[],
                    )
                    index=findfirst(r->r.id==point.id, results)
                    index===nothing ? push!(results, record) : (results[index]=record)
                    _remember_attempt!(history, record)
                    publish(error.reason)
                    _scientific_progress(root, point, attempt, error.reason, directory)
                    return result_document(error.reason)
                end
                error isa InterruptException && (
                    terminal_status = :cancelled;
                    publish_cancelled();
                    _scientific_progress(root, point, attempt, :cancelled, directory);
                    rethrow()
                )
                # Preserve a computed current if the mandatory artifact sink failed.
                prior=!isempty(results) && last(results).id==point_id ? pop!(results) :
                      nothing
                warnings=prior===nothing ? Dict{String,Any}[] : prior.warnings
                push!(
                    warnings,
                    Dict{String,Any}(
                        "code"=>solution===nothing ? "POINT_FAILED" :
                                "MANDATORY_STORAGE_FAILED",
                        "scope"=>"point",
                        "message"=>sprint(showerror, error),
                    ),
                )
                record=_point_result(
                    point,
                    attempt,
                    initialization,
                    :failed,
                    solution===nothing ? :invalid : Symbol(solution_quality(solution)),
                    solution===nothing ? nothing : solution.converged;
                    warnings,
                    observables = prior===nothing ? Dict{String,Any}() : prior.observables,
                    data = prior===nothing ? Dict{String,Any}() : prior.data,
                    postprocessing = prior===nothing ? Dict{String,Any}() :
                                     prior.postprocessing,
                )
                push!(results, record)
                _remember_attempt!(history, record)
                publish()
                _scientific_progress(root, point, attempt, :failed, directory)
                previous=nothing
                previous_id=point_id
                execution.policies.on_child_failure===:stop && (stop_campaign=true)
            finally
                history_recorder===nothing || flush_scientific_history!(history_recorder)
                if reporter!==nothing
                    try
                        while !isempty(reporter.stack)
                            stage=last(reporter.stack).stage
                            if stage===:point && terminal_status===:completed
                                end_progress_stage!(
                                    reporter,
                                    stage;
                                    status = terminal_status,
                                    iteration = 1,
                                    total = 1,
                                )
                            else
                                end_progress_stage!(
                                    reporter,
                                    stage;
                                    status = terminal_status,
                                )
                            end
                        end
                    catch telemetry_error
                        @warn "terminal telemetry publication failed" exception=(
                            telemetry_error,
                            catch_backtrace(),
                        )
                    finally
                        close(reporter)
                    end
                end
            end
        end
        GC.gc()
    end
    final_status=stop_campaign ? :failed :
                 all(r->r.status===:completed, results) ?
                 (
        all(
            r->(r.converged === true || r.scientific_status["operator"] == "passed") &&
               all(get(op, "status", "") in ("completed", "not_requested") for op in values(r.postprocessing)),
            results,
        ) ? :completed : :completed_with_warnings
    ) : :failed
    publish(final_status)
    return result_document(final_status)
end
