module Suite_T040
include("../support/common.jl")
using HDF5
include("../support/configured_study.jl")

@testset "Effective method catalog provenance" begin
    BN = QCLNEGFRunner
    configuration_root = normpath(joinpath(TEST_ROOT, "fixtures", "configurations"))
    study_directory = joinpath(configuration_root, "studies-smoke.yaml")
    root = BN._find_profile_root(study_directory)
    study = load_run_configuration(study_directory)
    profiles = Dict(
        profile => load_run_configuration(BN._profile_directory(root, profile)) for
        profile in study.study.comparison_profiles
    )

    mktempdir() do temporary
        summaries = Dict{String,String}()
        effective = Dict{String,ResolvedRunConfiguration}()
        for (index, metadata) in pairs(study.study.methods)
            method_output = joinpath(temporary, "method_$(index)")
            configuration =
                BN._method_configuration(study, profiles[metadata.profile], method_output)
            effective[metadata.profile] = configuration
            sweep = ProductionSweepResult(
                [
                    ProductionSweepRecord(
                        70.0,
                        0.056,
                        1.891e6,
                        10.0,
                        true,
                        :converged,
                        :strictly_converged,
                        2,
                        5,
                        2048,
                        Float64(index),
                        Dict{Symbol,Float64}(:current_continuity => 1e-8, :fft_roundoff => 1e-13),
                        "state.h5",
                    ),
                ],
                joinpath(method_output, "sweep_summary.csv"),
            )
            mkpath(method_output)
            save_production_summary(sweep.summary_path, sweep)
            summaries[metadata.profile] = sweep.summary_path
        end
        catalog = BN._method_catalog(
            joinpath(temporary, "method_catalog.csv"),
            study,
            summaries,
            effective,
        )
        runs = load_method_catalog(catalog)
        @test getfield.(getfield.(runs, :descriptor), :id) == [:naive_oracle, :exact_cpu]
        @test length(unique(run.descriptor.physics_signature for run in runs)) == 1
        comparison = compare_method_runs(runs; reference_id = :naive_oracle)
        @test !isempty(comparison.rows)
        @test all(!row.modifies_physics for row in comparison.rows)
        @test all(row -> row.metric !== :fft_roundoff, comparison.rows)
        @test all(run -> haskey(only(run.points).metrics, :fft_roundoff), runs)
        # The default production clock includes intermediate checkpoints.
        @test all(row -> row.speedup_status === :different_or_unknown_timing &&
                         ismissing(row.speedup), comparison.rows)

        raw = deepcopy(study.raw)
        raw["output"]["intermediate_checkpoints"] = false
        input = BN._resolve_configuration(raw, study.provenance)
        function compare_inputs(; overrides = Dict{String,Any}(), voltages = ["56 mV"],
                                full = false, resume = false)
            # Only the production backend can resume, continue in voltage or
            # include the extra full checkpoint inside the timed interval.
            settings = deepcopy(input)
            settings.raw["output"]["save_full_state"] = full
            settings.raw["output"]["resume"] = resume
            settings.raw["study"]["voltages_per_period"] = voltages
            configuration = BN._method_configuration(
                settings, profiles["exact_cpu.yaml"], temporary; overrides,
            )
            descriptor = MethodDescriptor(;
                id = :exact_cpu,
                label = "exact",
                structure_id = BN._structure_signature(configuration),
                physics_signature = BN._physics_signature(configuration),
                modifies_physics = false,
                algorithm_family = BN._expected_method_family(configuration),
                BN._study_comparison_conditions(configuration)...,
            )
            candidate = BN.MethodRun(descriptor, runs[2].points, runs[2].summary_path)
            return compare_method_runs([runs[1], candidate]; reference_id = :naive_oracle)
        end
        matching = compare_inputs()
        @test all(row -> row.speedup_status === :eligible && row.speedup == 0.5, matching.rows)
        @test occursin("matched computational",
                       read(save_expert_report(joinpath(temporary, "matched"), matching).markdown, String))
        for (patch, expected) in (
            ("numerical" => Dict("energy_nodes" => 73), :different_discretization),
            ("numerical" => Dict("seed_broadening" => "2.5 meV"), :different_discretization),
            ("solver" => Dict("maximum_scba_iterations" => 81), :different_solver),
            ("solver" => Dict("tolerances" => Dict("keldysh" => 1e-5)), :different_solver),
        )
            changed = compare_inputs(overrides = Dict{String,Any}(patch))
            @test all(row -> row.speedup_status === expected && ismissing(row.speedup), changed.rows)
            @test only(filter(row -> row.metric === :current_A_per_m2, changed.rows)).absolute_error == 0
        end
        for (changed, reason) in (
            (compare_inputs(voltages = ["54 mV", "56 mV"]), :unverified_start),
            (compare_inputs(full = true, resume = true), :unverified_start),
            (compare_inputs(full = true), :different_or_unknown_timing),
        )
            @test all(row -> row.speedup_status === reason && ismissing(row.speedup), changed.rows)
        end
        # The first voltage for each temperature is cold even in a continuation sweep.
        cold = compare_inputs(voltages = ["56 mV", "58 mV"])
        @test all(row -> row.speedup_status === :eligible, cold.rows)
        legacy = _study_replace_field(effective["exact_cpu.yaml"].algorithms,
                                      :occupation_normalization, :scalar_lesser)
        scalar = _study_replace_configuration(effective["exact_cpu.yaml"]; algorithms = legacy)
        @test BN._expected_method_family(scalar) === :controlled_approximation
        @test BN._study_comparison_conditions(scalar).solver_signature !=
              runs[2].descriptor.solver_signature

        # The catalog must derive structure_id from each effective method,
        # not stamp every row with the study profile's structure.
        different_structure = copy(effective)
        exact_configuration = effective["exact_cpu.yaml"]
        reordered_physical = _study_replace_field(
            exact_configuration.physical,
            :layers,
            reverse(copy(exact_configuration.physical.layers)),
        )
        different_structure["exact_cpu.yaml"] =
            _study_replace_configuration(exact_configuration; physical = reordered_physical)
        structure_catalog = BN._method_catalog(
            joinpath(temporary, "method_catalog_different_structure.csv"),
            study,
            summaries,
            different_structure,
        )
        structure_runs = load_method_catalog(structure_catalog)
        @test length(unique(run.descriptor.structure_id for run in structure_runs)) == 2
        @test_throws ArgumentError compare_method_runs(
            structure_runs;
            reference_id = :naive_oracle,
        )

        # A non-structural physical parameter keeps structure_id but changes
        # physics_signature, so an allegedly computational method is rejected.
        different_physics = copy(effective)
        temperature_changed = _study_replace_field(
            exact_configuration.physical,
            :Tᴸ,
            _study_changed_quantity(exact_configuration.physical.Tᴸ),
        )
        different_physics["exact_cpu.yaml"] = _study_replace_configuration(
            exact_configuration;
            physical = temperature_changed,
        )
        physics_catalog = BN._method_catalog(
            joinpath(temporary, "method_catalog_different_physics.csv"),
            study,
            summaries,
            different_physics,
        )
        physics_runs = load_method_catalog(physics_catalog)
        @test length(unique(run.descriptor.structure_id for run in physics_runs)) == 1
        @test length(unique(run.descriptor.physics_signature for run in physics_runs)) == 2
        @test_throws ArgumentError compare_method_runs(
            physics_runs;
            reference_id = :naive_oracle,
        )
    end
end

end # independent suite
