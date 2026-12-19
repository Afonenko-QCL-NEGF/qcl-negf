_resource_limit_value(value::Int) = value == typemax(Int) ? "unlimited" : value
_resource_measurement_value(value::Float64) = isfinite(value) ? value : "not_measured"

"""Возвращает данные об обнаруженных ресурсах в словаре, пригодном для сериализации."""
function hardware_profile_dict(hardware::HardwareProfile)
    return Dict{String,Any}(
        "julia_threads" => hardware.julia_threads,
        "effective_logical_cpus" => hardware.logical_cpus,
        "cpu_affinity_count" => _resource_limit_value(hardware.cpu_affinity_count),
        "cpu_quota_cores" =>
            isfinite(hardware.cpu_quota_cores) ? hardware.cpu_quota_cores : "unlimited",
        "effective_memory_bytes" => hardware.total_memory_bytes,
        "available_memory_bytes" => hardware.available_memory_bytes,
        "physical_memory_bytes" => hardware.physical_memory_bytes,
        "cgroup_memory_current_bytes" => hardware.cgroup_memory_current_bytes,
        "cgroup_memory_high_bytes" =>
            _resource_limit_value(hardware.cgroup_memory_high_bytes),
        "cgroup_memory_max_bytes" =>
            _resource_limit_value(hardware.cgroup_memory_max_bytes),
        "cgroup_path" => hardware.cgroup_path,
        "blas_vendor" => hardware.blas_vendor,
        "cpu_source" => hardware.cpu_source,
        "memory_source" => hardware.memory_source,
        "available_commit_bytes" => hardware.available_commit_bytes,
        "slot" => hardware.slot === nothing ? nothing : Dict(
            "cpus" => hardware.slot.cpus,
            "memory_bytes" => hardware.slot.memory_bytes,
            "disk_bytes" => hardware.slot.disk_bytes,
            "source" => hardware.slot.source,
        ),
    )
end

"""Возвращает план исполнения E1 в словаре, пригодном для сериализации."""
function execution_plan_dict(plan::ExecutionPlan)
    return Dict{String,Any}(
        "requested_strategy" => String(plan.requested_strategy),
        "resolved" => Dict{String,Any}(
            "parallel_backend" => String(plan.parallel_backend),
            "worker_count" => plan.worker_count,
            "blas_threads" => plan.blas_threads,
            "energy_chunk" => plan.energy_chunk,
            "hilbert_columns" => plan.hilbert_columns,
            "residual_chunk" => plan.residual_chunk,
            "memory_budget_bytes" => _resource_limit_value(plan.memory_budget_bytes),
            "estimated_peak_bytes" => plan.estimated_peak_bytes,
            "contraction_jobs" => plan.contraction_jobs,
            "active_contraction_workers" => plan.active_contraction_workers,
        ),
        "hardware" => hardware_profile_dict(plan.hardware),
        "evidence_class" => "E1_physics_preserving_execution",
        "reasons" => plan.reasons,
    )
end

"""Возвращает результаты ограниченного калибровочного опыта в словаре, пригодном для сериализации."""
function execution_calibration_dict(report::ExecutionCalibrationReport)
    samples = Dict{String,Any}[]
    for sample in report.samples
        push!(
            samples,
            Dict{String,Any}(
                "parallel_backend" => String(sample.parallel_backend),
                "worker_count" => sample.worker_count,
                "blas_threads" => sample.blas_threads,
                "energy_chunk" => sample.energy_chunk,
                "sample_shape" => Dict(
                    "energy_nodes" => sample.sample_energy_nodes,
                    "momentum_nodes" => sample.sample_momentum_nodes,
                    "basis_states" => sample.sample_basis_states,
                ),
                "repetitions" => sample.repetitions,
                "median_seconds" => _resource_measurement_value(sample.median_seconds),
                "minimum_seconds" => _resource_measurement_value(sample.minimum_seconds),
                "maximum_seconds" => _resource_measurement_value(sample.maximum_seconds),
                "relative_spread" => _resource_measurement_value(sample.relative_spread),
                "output_norm" => _resource_measurement_value(sample.output_norm),
                "accepted" => sample.accepted,
                "note" => sample.note,
            ),
        )
    end
    return Dict{String,Any}(
        "mode" => String(report.mode),
        "maximum_seconds" => report.maximum_seconds,
        "elapsed_seconds" => report.elapsed_seconds,
        "selected" => Dict(
            "parallel_backend" => String(report.selected_backend),
            "worker_count" => report.selected_worker_count,
            "blas_threads" => report.selected_blas_threads,
        ),
        "samples" => samples,
        "reasons" => report.reasons,
        "evidence_class" => "E1_physics_preserving_execution",
    )
end

function _save_resource_yaml(path::AbstractString, value)
    destination = abspath(path)
    mkpath(dirname(destination))
    temporary, stream = mktemp(dirname(destination))
    close(stream)
    try
        YAML.write_file(temporary, value)
        _atomic_replace_file(temporary, destination)
    finally
        isfile(temporary) && rm(temporary; force = true)
    end
    return destination
end

"""Записывает выбранные аппаратные ресурсы и план исполнения в YAML для проверки."""
save_execution_plan(path::AbstractString, plan::ExecutionPlan) =
    _save_resource_yaml(path, execution_plan_dict(plan))

"""Записывает обнаруженные ограничения ресурсов процесса отдельно от плана."""
save_hardware_profile(path::AbstractString, hardware::HardwareProfile) =
    _save_resource_yaml(path, hardware_profile_dict(hardware))

"""Записывает измерения ограниченной калибровки E1 в YAML для проверки."""
save_execution_calibration(path::AbstractString, report::ExecutionCalibrationReport) =
    _save_resource_yaml(path, execution_calibration_dict(report))

"""Записывает единый отчёт об аппаратных ресурсах, плане и, при наличии, калибровке."""
function save_resource_diagnostics(
    path::AbstractString,
    plan::ExecutionPlan;
    calibration::Union{Nothing,ExecutionCalibrationReport} = nothing,
    campaign::Union{Nothing,AbstractDict} = nothing,
)
    value = Dict{String,Any}(
        "schema" => "qcl-negf-resource-diagnostics-v1",
        "plan" => execution_plan_dict(plan),
    )
    calibration === nothing ||
        (value["calibration"] = execution_calibration_dict(calibration))
    campaign === nothing || (value["campaign"] = campaign)
    return _save_resource_yaml(path, value)
end

# BLAS and FFTW thread limits are process-global. Keep nested runs reentrant,
# restore both on exceptions, and do not let simultaneous callers race.
const _EXECUTION_THREADS_LOCK = ReentrantLock()

function _with_execution_threads(f::Function)
    lock(_EXECUTION_THREADS_LOCK) do
        original_blas = BLAS.get_num_threads()
        original_fftw = FFTW.get_num_threads()
        try
            BLAS.set_num_threads(1)
            FFTW.set_num_threads(1)
            return f()
        finally
            try
                FFTW.set_num_threads(original_fftw)
            finally
                BLAS.set_num_threads(original_blas)
            end
        end
    end
end

function _available_disk_bytes(directory, slot; scratch = get(ENV, "_CONDOR_SCRATCH_DIR", nothing))
    available = Base.Filesystem.diskstat(directory).available
    slot === nothing && return available
    remaining = slot.disk_bytes
    if scratch !== nothing
        # The sandbox can already contain transferred inputs and prior outputs.
        isdir(scratch) || throw(ArgumentError("HTCondor scratch directory is unavailable"))
        for (root, _, files) in walkdir(scratch), file in files
            path = joinpath(root, file)
            islink(path) && continue
            remaining = max(0, remaining - filesize(path))
            iszero(remaining) && break
        end
    end
    return min(remaining, available)
end

_execution_memory_margin(bytes) = max(256 * 1024^2, bytes ÷ 20)

function _admit_execution_resources(;
    memory_bytes::Int = 0,
    disk_bytes::Int = 0,
    directory::AbstractString = pwd(),
    blas_threads::Int = 1,
    hardware::HardwareProfile = probe_hardware(),
)
    memory_bytes >= 0 && disk_bytes >= 0 || throw(ArgumentError("negative resource request"))
    pool = Threads.nthreads(:default)
    pool == hardware.julia_threads || throw(ArgumentError("stale Julia pool measurement"))
    pool <= hardware.logical_cpus || throw(ArgumentError(
        "Julia pool $pool exceeds $(hardware.logical_cpus) effective CPUs, restart Julia with --threads=$(hardware.logical_cpus)",
    ))
    blas = BLAS.get_num_threads()
    fftw = FFTW.get_num_threads()
    blas == blas_threads && blas <= hardware.logical_cpus || throw(ArgumentError(
        "BLAS threads=$blas, required=$blas_threads, effective CPUs=$(hardware.logical_cpus)",
    ))
    fftw == 1 || throw(ArgumentError("FFTW threads=$fftw, required=1"))
    # This gate also covers linked and operator routes without an automatic
    # solver plan. Subtract the margin once from freshly measured headroom,
    # never from a numerical allowance that already includes its own reserve.
    margin = _execution_memory_margin(hardware.total_memory_bytes)
    safe_memory = max(0, hardware.available_memory_bytes - margin)
    memory_bytes <= safe_memory || throw(ArgumentError(
        "refusing allocation of $memory_bytes bytes with $safe_memory bytes available after $margin bytes of headroom ($(hardware.memory_source))",
    ))
    available_disk = _available_disk_bytes(directory, hardware.slot)
    disk_bytes <= available_disk || throw(ArgumentError(
        "refusing output of $disk_bytes bytes with $available_disk bytes available in slot or filesystem",
    ))
    return merge(hardware_profile_dict(hardware), Dict{String,Any}(
        "julia_interactive_threads" => Threads.nthreads(:interactive),
        "julia_gc_threads" => Threads.ngcthreads(),
        "blas_threads" => blas,
        "fftw_threads" => fftw,
        "resident_bytes" => _process_resident_bytes(),
        "available_disk_bytes" => available_disk,
        "required_disk_bytes" => disk_bytes,
        "required_memory_bytes" => memory_bytes,
        "additional_safe_bytes" => safe_memory,
        "safety_margin_bytes" => margin,
    ))
end

function _admit_production_memory(config)
    hardware = probe_hardware()
    estimate = _configured_production_estimate(config, config.production)
    budget = min(hardware.available_memory_bytes, config.production.memory_budget_bytes)
    estimate.peak_bytes <= budget || throw(ArgumentError(
        "estimated production peak $(estimate.peak_bytes) bytes exceeds $budget bytes before model construction",
    ))
    if hardware.slot !== nothing
        _admit_execution_resources(;
            memory_bytes = estimate.peak_bytes,
            blas_threads = config.execution.blas_threads,
            hardware,
        )
    end
    return estimate
end

# Fixed analytic fixtures have bounded, small inputs independent of the study.
# This is a working allowance, not a measured high water mark or a JIT budget.
function _operator_memory_estimate(operation, config)
    allowance = 64 * 1024^2
    operation === :structure_spectrum || return allowance
    return Base.checked_add(allowance, QCLExecutionPolicy._basis_window_bytes(config.numerical))
end

# Reserve uncompressed physical payloads, with room for an additional atomic
# generation. Variable-size logs, history and downstream copies need separate
# supervision. This is a preflight estimate, not a filesystem reservation.
function _execution_disk_estimate(operation, config; points::Integer = 1)
    points > 0 || throw(ArgumentError("invalid point count for storage"))
    metadata = 1024^2
    if operation === :structure_spectrum
        n = config.numerical
        return Int(big(points) * (metadata + 64big(n.N_z) * (big(n.N_b) + 1)))
    end
    operation === :stationary || return Int(big(points) * metadata)
    return Int((big(points) + 1) * _checkpoint_bytes(config))
end

function _checkpoint_bytes(config)
    metadata = 1024^2
    n = config.numerical
    policy = config.domain_adaptation
    ne = policy.mode === :none || policy.maximum_expansions == 0 ? n.N_E :
        max(n.N_E, policy.maximum_energy_nodes)
    channels = count(name -> getfield(config.scattering, name), fieldnames(typeof(config.scattering)))
    channels += config.physical_models.electron_electron.mode === :none ? 0 : 1
    history = config.algorithms.mixing === :anderson ? config.algorithms.anderson_history_depth : 0
    # GR, GL, GG, A, three triples of embedding components, scattering triples,
    # and two mixer histories for all sources. Two real condition tables.
    arrays = 13 + 3channels + 6big(history) * (channels + 2)
    state = sizeof(ComplexF64) * big(ne) * n.N_k * (arrays * big(n.N_b)^2 + 1)
    kernels = sizeof(ComplexF64) * (
        channels * (n.N_k * big(n.N_b)^2)^2 + n.N_qz * big(n.N_b)^2
    )
    basis = sizeof(ComplexF64) * (
        2big(n.N_z) * n.N_b + (5 + n.N_k) * big(n.N_b)^2
    )
    return Int(state + kernels + basis + metadata)
end
