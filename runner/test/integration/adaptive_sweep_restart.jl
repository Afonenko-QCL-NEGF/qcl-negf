module AdaptiveSweepRestart
include("../support/common.jl")
using YAML, SHA
const R = QCLNEGFRunner

function adaptive_configuration(directory)
    raw = resolved_configuration_dict(load_run_configuration(
        joinpath(TEST_ROOT, "fixtures", "configurations", "naive_oracle.yaml"),
    ))
    raw["execution"]["solver_backend"] = "production"
    raw["execution"]["julia_threads"] = 0
    raw["algorithms"]["contraction"] = "dense_blas"
    raw["algorithms"]["energy_shift"] = "sparse_plan"
    raw["physical"]["voltage_per_period"] = "0 mV"
    raw["study"]["voltages_per_period"] = ["0 mV"]
    raw["study"]["calculate_optical_response"] = false
    for channel in ("acoustic_phonon", "ionized_impurity", "interface_roughness")
        raw["scattering"][channel] = false
    end
    raw["numerical"]["energy_max"] = "0.05 eV"
    raw["numerical"]["energy_nodes"] = 17
    raw["solver"]["maximum_scba_iterations"] = 2
    raw["solver"]["maximum_poisson_iterations"] = 1
    raw["solver"]["convergence"]["required_consecutive_scba_passes"] = 99
    raw["solver"]["convergence"]["diagnostic_quality"]["enabled"] = false
    raw["output"]["directory"] = directory
    raw["output"]["save_full_state"] = true
    raw["output"]["resume"] = true
    raw["output"]["progress"]["terminal"] = false
    raw["domain_adaptation"] = Dict{String,Any}(
        "mode"=>"expand_energy_window", "maximum_expansions"=>1,
        "maximum_energy_nodes"=>1025, "tail_threshold"=>1e-16,
    )
    source = joinpath(directory, "input.yaml")
    YAML.write_file(source, raw)
    return load_run_configuration(source)
end

@testset "Only measured final domains are reusable sweep results" begin
    mktempdir() do directory
        config = adaptive_configuration(directory)
        base = build_configured_problem(config).problem
        @test !representation_coverage(base).covered
        voltages, temperatures = config.study.voltages_per_period, config.study.temperatures
        controls = (;
            output_directory = directory, options = config.solver,
            production_options = config.production, domain_adaptation = config.domain_adaptation,
            kernel_options = config.kernels, save_csv = false,
        )
        stages = Symbol[]
        final_problem = Ref{Any}()
        function configured_sweep(; interrupt = false)
            storage = R._configured_storage_observers(config, directory)
            function checkpoint(state, analysis, it, iv)
                storage.checkpoint(state, analysis, it, iv)
                if interrupt
                    @test state.status === :running_scba
                    throw(InterruptException())
                end
                if !(state.status in (:running_scba, :running))
                    final_problem[] = state.problem
                    @test state.observables[:adaptation_checkpoint]["expansions"] == 1
                    @test !state.observables[:adaptation_checkpoint]["energy_coverage_met"]
                end
            end
            run_production_sweep(
                base, voltages, temperatures; controls...,
                point_start = storage.start, checkpoint_observer = checkpoint,
                checkpoint_request = (context, it, iv) -> context.stage === :scba ? :state_only : :none,
                history_observer = storage.history,
                observation_sink = (measurement, it, iv) -> push!(stages, measurement.stage),
            )
        end
        @test_throws InterruptException configured_sweep(; interrupt = true)
        unit = joinpath(directory, "points", "T1-V1")
        partial = R.verify_point_artifacts(R._current_point_commit(unit).path)
        @test partial["restart_coordinates"]["domain_revision"] == 1
        @test partial["restart_coordinates"]["last_inner"] == 1
        @test :terminal ∉ stages
        @test !isfile(joinpath(directory, "state_T1_V1.h5"))

        finished = only(configured_sweep().records)
        @test finished.status !== :execution_failed
        @test count(==(:terminal), stages) == 1
        @test final_problem[].numerical.N_E > base.numerical.N_E
        @test finished.estimated_peak_bytes ==
              estimate_production_memory(final_problem[]; options = config.production).peak_bytes
        @test any(w -> w["code"] == "DOMAIN_ADAPTATION_BOUNDED", finished.warnings)
        current = R._current_point_commit(unit)
        final = R.verify_point_artifacts(current.path)
        @test final["restart_coordinates"]["domain_revision"] == 1
        @test final["history_boundary"]["scba_sequence"] == 2
        digest = open(sha256, finished.checkpoint)
        for repeated in (
            only(configured_sweep().records),
            only(run_production_sweep(base, voltages, temperatures; controls...).records),
        )
            @test repeated.status === finished.status
            @test isequal(repeated.metrics, finished.metrics)
            @test repeated.estimated_peak_bytes == finished.estimated_peak_bytes
            @test any(w -> w["code"] == "COMPLETED_CHECKPOINT_REUSED", repeated.warnings)
            @test any(w -> w["code"] == "DOMAIN_ADAPTATION_BOUNDED", repeated.warnings)
        end
        @test R._current_point_commit(unit).sha256 == current.sha256
        @test open(sha256, finished.checkpoint) == digest

        # A direct sweep has no configured plan fingerprint to catch these changes.
        changed = R.with_production_options(config.production;
            verify_fft_roundoff = !config.production.verify_fft_roundoff)
        for change in (
            (; production_options = changed),
            (; domain_adaptation = DomainAdaptationPolicy()),
            (; domain_adaptation = DomainAdaptationPolicy(mode = :expand_energy_window)),
        )
            @test_throws ArgumentError run_production_sweep(
                base, voltages, temperatures; merge(controls, change)..., fail_fast = true,
            )
            @test open(sha256, finished.checkpoint) == digest
        end

        # Widen the initial domain enough to pass preflight, then deny the
        # expansion triggered by a measured tail. Neither attempt may publish
        # the inner returned_solution or reuse it on the next attempt.
        n = final_problem[].numerical
        wide = NumericalParameters(; (
            name => (name === :E_min ? n.E_min - 0.05u"eV" :
                     name === :E_max ? n.E_max + 0.05u"eV" : getfield(n, name))
            for name in fieldnames(NumericalParameters)
        )...)
        source = R.build_configured_scattering_problem(;
            numerical = wide, physical = base.physical, scattering = base.scattering,
            scales = base.scales, physical_models = base.models,
            algorithms = config.algorithms, kernel_options = config.kernels,
        ).problem
        @test representation_coverage(source).covered
        denied = joinpath(directory, "denied")
        policy = DomainAdaptationPolicy(
            mode = :expand_energy_window, maximum_expansions = 1,
            maximum_energy_nodes = wide.N_E + 2, tail_threshold = 1e-16,
        )
        for _ in 1:2
            empty!(stages)
            checkpoints = Symbol[]
            failure = only(run_production_sweep(
                source, voltages, temperatures; controls..., output_directory = denied,
                domain_adaptation = policy, checkpoint_request = (_, _, _) -> :none,
                checkpoint_observer = (state, _, _, _) -> push!(checkpoints, state.status),
                observation_sink = (measurement, _, _) -> push!(stages, measurement.stage),
            ).records)
            @test failure.status === :execution_failed
            @test occursin("energy nodes", only(failure.warnings)["message"])
            @test :terminal ∉ stages
            @test isempty(checkpoints)
            @test !isfile(joinpath(denied, "state_T1_V1.h5"))
        end
    end
end
end
