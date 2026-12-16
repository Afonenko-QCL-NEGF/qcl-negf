module ConfiguredGenerationRecoveryTests
include("../support/common.jl")
using SHA, YAML
const R = QCLNEGFRunner

@testset "Configured sweep restores the latest committed step after two interruptions" begin
    mktempdir() do directory
        raw = resolved_configuration_dict(load_run_configuration(
            joinpath(TEST_ROOT, "fixtures", "configurations", "naive_oracle.yaml"),
        ))
        raw["execution"]["solver_backend"] = "production"
        raw["execution"]["julia_threads"] = 0
        raw["algorithms"]["contraction"] = "dense_blas"
        raw["algorithms"]["energy_shift"] = "sparse_plan"
        raw["physical"]["lo_temperature"] = "90 K"
        raw["study"]["calculate_optical_response"] = false
        raw["solver"]["maximum_scba_iterations"] = 4
        raw["solver"]["maximum_poisson_iterations"] = 1
        raw["solver"]["convergence"]["required_consecutive_scba_passes"] = 99
        raw["solver"]["convergence"]["diagnostic_quality"]["enabled"] = false
        raw["production"]["checkpoint_every_scba"] = 1
        raw["output"]["save_full_state"] = true
        raw["output"]["resume"] = true
        raw["output"]["directory"] = directory
        raw["output"]["progress"]["terminal"] = false
        source = joinpath(directory, "input.yaml")
        YAML.write_file(source, raw)
        config = load_run_configuration(source)
        base = build_configured_problem(config).problem
        function interrupt_once()
            storage = R._configured_storage_observers(config, directory)
            function stop(state, analysis, it, iv)
                storage.checkpoint(state, analysis, it, iv)
                throw(InterruptException())
            end
            run_production_sweep(
                base, config.study.voltages_per_period, config.study.temperatures;
                output_directory = directory, options = config.solver,
                production_options = config.production, point_start = storage.start,
                checkpoint_observer = stop, checkpoint_request = storage.request,
                history_observer = storage.history, fail_fast = true,
            )
        end
        unit = joinpath(directory, "points", "T1-V1")
        for iteration in 1:2
            @test_throws InterruptException interrupt_once()
            current = R._current_point_commit(unit)
            commit = R.verify_point_artifacts(current.path)
            @test commit["identity"]["operating_point"]["lo_temperature_K"] == 90
            @test commit["restart_coordinates"]["last_inner"] == iteration
            @test commit["history_boundary"]["scba_sequence"] == iteration
            @test !isfile(joinpath(directory, "state_T1_V1.h5"))
        end
        pointer = joinpath(unit, "artifacts", "current.json")
        previous = read(pointer)
        physical = joinpath(dirname(R._current_point_commit(unit).path), "physics.h5")
        digest = open(sha256, physical)
        bad = YAML.load(String(copy(previous)))
        bad["sha256"] = repeat("0", 64)
        YAML.write_file(pointer, bad)
        @test_throws ArgumentError interrupt_once()
        @test open(sha256, physical) == digest
        write(pointer, previous)
        result = run_from_configuration(config)
        record = only(result.sweep.records)
        @test record.status !== :execution_failed
        @test !record.converged
        @test R._sweep_process_status(result.sweep.records) === :completed_with_warnings
        @test record.final_scba_iterations == 4
        final = R.verify_point_artifacts(R._current_point_commit(unit).path)
        @test final["history_boundary"]["scba_sequence"] == 4
        @test open(sha256, physical) == digest
    end
end
end
