module BatchSlotResources
include("../support/common.jl")
using FFTW

const R = QCLNEGFRunner
const GiB = 1024^3
const config_dir = joinpath(TEST_ROOT, "fixtures", "configurations")

@testset "HTCondor slot caps OS resources before scheduling" begin
    base = load_run_configuration(joinpath(config_dir, "studies-smoke.yaml"))
    mktempdir() do directory
        machine = joinpath(directory, ".machine.ad")
        job = joinpath(directory, ".job.ad")
        write(machine, "Cpus = 2\nMemory = 4096\nDisk = 524288\n")
        write(job, "RequestCPUs = 8\nRequestMemory = 8192\nRequestDisk = 131072\n")
        env = Dict("_CONDOR_MACHINE_AD" => machine, "_CONDOR_JOB_AD" => job)
        slot = R._execution_slot(env)
        @test slot.cpus == 2
        @test slot.memory_bytes == 4GiB
        @test slot.disk_bytes == 128 * 1024^2
        @test isnothing(R._admit_output_storage(directory, base; slot))
        tiny = R.QCLExecutionPolicy.ExecutionSlot(2, 4GiB, 1024, "test")
        @test_throws R._NativePhasePressure R._admit_output_storage(directory, base; slot = tiny)
        @test R._available_disk_bytes(directory, slot; scratch = directory) ==
            slot.disk_bytes - filesize(machine) - filesize(job)
        requested = Dict(
            "QCL_SLOT_CPUS"=>"1", "QCL_SLOT_MEMORY_BYTES"=>string(3GiB),
            "QCL_SLOT_DISK_BYTES"=>string(256 * 1024^2),
        )
        restricted = R._execution_slot(merge(env, requested))
        @test restricted.cpus == 1
        @test restricted.memory_bytes == 3GiB
        @test restricted.disk_bytes == slot.disk_bytes
        @test_throws ArgumentError R._execution_slot(Dict("QCL_SLOT_CPUS"=>"2"))
        @test_throws ArgumentError R._execution_slot(Dict("_CONDOR_SCRATCH_DIR"=>directory))
        @test_throws ArgumentError R._execution_slot(Dict("_CONDOR_MACHINE_AD"=>"$machine.missing"))
        @test_throws ArgumentError R._execution_slot(Dict("_CONDOR_JOB_AD"=>job))
        function synthetic(; pool = 2, commit = nothing)
            probe_hardware(;
                proc_root = directory, cgroup_root = directory, slot,
                physical_memory_override = 64GiB, available_memory_override = 32GiB,
                resident_bytes_override = 256 * 1024^2, host_logical_cpus = 64,
                julia_threads = pool, available_commit_bytes = commit,
            )
        end
        hardware = synthetic()
        @test hardware.logical_cpus == 2
        @test hardware.total_memory_bytes == 4GiB
        @test hardware.available_memory_bytes == 4GiB - 256 * 1024^2
        @test hardware_profile_dict(hardware)["slot"]["cpus"] == 2
        plan = select_execution_plan(base; hardware)
        @test plan.parallel_backend === :threads && plan.worker_count == 2
        @test plan.blas_threads == 1
        @test plan.memory_budget_bytes == hardware.available_memory_bytes - 2GiB
        @test_throws ArgumentError select_execution_plan(base; hardware = synthetic(pool = 64))
        pressure = synthetic(commit = GiB)
        @test pressure.available_memory_bytes == GiB
        @test_throws ArgumentError select_execution_plan(base; hardware = pressure)
        @test R._execution_slot(Dict{String,String}()) === nothing
        # A caller cannot hide a request larger than the grant in a job expression.
        write(job, "RequestCPUs = target.Cpus\nRequestMemory = 8192\nRequestDisk = 131072\n")
        @test R._execution_slot(env).cpus == 2
        write(machine, "Cpus = 2\nMemory = unknown\nDisk = 524288\n")
        @test_throws ArgumentError R._execution_slot(env)
    end
end

@testset "Resource gates are independent of progress and cgroup recording" begin
    mktempdir() do root
        request = (; name = :build, task_width = 1, memory_burst_bytes = 201)
        write(joinpath(root, "memory.high"), "1000")
        write(joinpath(root, "memory.current"), "800")
        @test_throws R._NativePhasePressure R._native_phase_memory_permit!(nothing, [root], request)
        @test_throws R._NativePhasePressure R._native_phase_memory_permit!(
            nothing, String[], request; commit_probe = () -> 100,
        )
        @test !isfile(joinpath(root, "resource-pressure.json"))
        @test_throws ArgumentError R._native_phase_memory_permit!(
            nothing, String[], (; memory_burst_bytes = -1),
        )
        original = (BLAS.get_num_threads(), FFTW.get_num_threads())
        @test_throws ErrorException R._with_execution_threads() do
            observed = R._admit_execution_resources(; directory = root)
            @test observed["blas_threads"] == observed["fftw_threads"] == 1
            @test observed["julia_threads"] == Threads.nthreads(:default)
            @test observed["available_disk_bytes"] > 0
            @test_throws ArgumentError R._admit_execution_resources(; disk_bytes = typemax(Int))
            @test_throws ArgumentError R._admit_execution_resources(; memory_bytes = typemax(Int))
            @test_throws ArgumentError R._admit_execution_resources(; blas_threads = 2)
            error("simulated failure")
        end
        @test original == (BLAS.get_num_threads(), FFTW.get_num_threads())
    end
end

@testset "Actual energy geometry, extra channel, and identical benchmark work" begin
    base = load_run_configuration(joinpath(config_dir, "exact_cpu.yaml"))
    raw = resolved_configuration_dict(base)
    raw["run"]["classification"] = "controlled_numerical"
    raw["algorithms"]["hilbert"] = "product_integration"
    pi = R._resolve_configuration(raw, base.provenance)
    estimate = R._configured_production_estimate(pi, pi.production)
    @test estimate.breakdown[:product_hilbert_operator] == 0
    @test estimate.breakdown[:fft_workspace] > 0
    raw["run"]["classification"] = "physics_changing"
    raw["physical_models"] = Dict{String,Any}("electron_electron"=>Dict{String,Any}(
        "mode"=>"sppa_single_q", "screening_dimension"=>2, "transfer_wavenumber_per_nm"=>0.2,
        "electron_temperature_K"=>90, "effective_mass_ratio"=>0.067, "carrier_density_per_m2"=>1e15,
    ))
    sppa = R._resolve_configuration(raw, base.provenance)
    extra = R._configured_production_estimate(sppa, sppa.production)
    @test extra.breakdown[:stored_scattering] > estimate.breakdown[:stored_scattering]
    @test extra.breakdown[:raw_six_axis_kernels] > estimate.breakdown[:raw_six_axis_kernels]
    @test R._execution_disk_estimate(:stationary, sppa) > R._execution_disk_estimate(:stationary, pi)
    @test R._operator_memory_estimate(:structure_spectrum, pi) >
        R._operator_memory_estimate(:operator_algebra, nothing) > 0
    hardware = probe_hardware(;
        proc_root = tempdir(), cgroup_root = tempdir(), host_logical_cpus = 16,
        julia_threads = 16, physical_memory_override = 64GiB,
        available_memory_override = 48GiB, slot = nothing, available_commit_bytes = nothing,
    )
    candidates = execution_plan_candidates(base; hardware)
    @test length(candidates) >= 3
    shapes = [R._calibration_problem_shape(base, plan)[1:3] for plan in candidates]
    @test all(==(first(shapes)), shapes)
end
end
