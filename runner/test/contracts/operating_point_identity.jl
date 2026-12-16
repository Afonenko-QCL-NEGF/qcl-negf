module OperatingPointIdentityTests
include("../support/common.jl")
using YAML
const R = QCLNEGFRunner
const configs = joinpath(TEST_ROOT, "fixtures", "configurations")

@testset "Nested study identifies physical closures and adaptive domains" begin
    base = load_run_configuration(joinpath(configs, "exact_cpu.yaml"))
    id = configured_nested_run_definition(base).identity.run_id
    for (field, value) in (
        "physical_models" => Dict("dispersion"=>"kane_inplane", "nonparabolicity_per_eV"=>0.65),
        "physical_models" => Dict("lo_population"=>"fixed_occupation", "lo_fixed_occupation"=>0.1),
        "physical_models" => Dict("electron_electron"=>Dict(
            "mode"=>"sppa_single_q", "screening_dimension"=>2, "transfer_wavenumber_per_nm"=>0.2,
            "electron_temperature_K"=>90, "effective_mass_ratio"=>0.067, "carrier_density_per_m2"=>1e15,
        )),
        "domain_adaptation" => Dict("mode"=>"expand_energy_window"),
    )
        raw = resolved_configuration_dict(base)
        raw[field] = Dict{String,Any}(value)
        different = R._resolve_configuration(raw, base.provenance)
        @test configured_nested_run_definition(different).identity.run_id != id
        if field == "physical_models"
            @test R._physics_signature(different) != R._physics_signature(base)
        end
        # A stale author document with the new typed model cannot reuse a run.
        delete!(different.raw, field)
        @test_throws ArgumentError configured_nested_run_definition(different)
        @test_throws ArgumentError QCLProductionPointRunner(different)
    end
    @test !haskey(R._runtime_software_identity()["toolchain"], "blas_threads")
end

@testset "Production boundary and elastic operator compatibility" begin
    config = load_run_configuration(joinpath(configs, "exact_cpu.yaml"))
    raw = resolved_configuration_dict(config)
    raw["algorithms"]["occupation_normalization"] = "unconstrained"
    @test_throws ConfigurationError R.validate_configuration_schema(raw)
    @test_throws ConfigurationError R._resolve_configuration(raw, config.provenance)
    raw["run"]["classification"] = "controlled_numerical"
    R.validate_configuration_schema(raw)
    free_step = R._resolve_configuration(raw, config.provenance)
    @test free_step.production.algorithms.occupation_normalization === :unconstrained
    raw["algorithms"]["embedding"] = "periodic_surface"
    @test_throws ConfigurationError R.validate_configuration_schema(raw)
    raw["run"]["classification"] = "physics_changing"
    @test_throws ConfigurationError R._resolve_configuration(raw, config.provenance)
    raw["study"]["voltages_per_period"] = ["0 V"]
    R.validate_configuration_schema(raw)
    surface = R._resolve_configuration(raw, config.provenance)
    @test surface.algorithms.embedding === :periodic_surface
    @test surface.solver.tolerances.equilibrium_current_A_m2 == 0.0
    raw["solver"]["tolerances"]["equilibrium_current_A_m2"] = -0.5
    @test_throws ConfigurationError R.validate_configuration_schema(raw)
    @test_throws ConfigurationError R._resolve_configuration(raw, config.provenance)
    raw["solver"]["tolerances"]["equilibrium_current_A_m2"] = 0.5
    R.validate_configuration_schema(raw)
    bounded = R._resolve_configuration(raw, config.provenance)
    @test bounded.solver.tolerances.equilibrium_current_A_m2 == 0.5
    @test R.QCLScientificWorkflow._freeze_configuration(bounded)["solver"]["tolerances"]["equilibrium_current_A_m2"] == 0.5
    raw["algorithms"]["elastic_retarded"] = "direct_green"
    raw["algorithms"]["retarded_real_part"] = "drop"
    @test_throws ConfigurationError R._resolve_configuration(raw, config.provenance)
    @test_throws ConfigurationError R.validate_configuration_schema(raw)
end

@testset "Reference capabilities and explicit elastic closure" begin
    oracle = load_run_configuration(joinpath(configs, "naive_oracle.yaml"))
    @test oracle.algorithms.elastic_retarded === :hilbert
    @test R.QCLScientificWorkflow._freeze_configuration(oracle)["algorithms"]["elastic_retarded"] == "hilbert"
    for (field, value) in (
        "energy_shift"=>"sparse_plan", "hilbert"=>"fft", "contraction"=>"dense_blas",
        "mixing"=>"anderson", "embedding"=>"finite_chain", "embedding"=>"periodic_surface",
        "occupation_normalization"=>"scalar_lesser", "occupation_normalization"=>"unconstrained",
        "retarded_real_part"=>"drop",
        "self_energy_structure"=>"diagonal", "transverse_momentum"=>"averaged",
    )
        raw = resolved_configuration_dict(oracle)
        raw["run"]["classification"] = "physics_changing"
        raw["algorithms"][field] = value
        @test_throws ConfigurationError R.validate_configuration_schema(raw)
        @test_throws ConfigurationError R._resolve_configuration(raw, oracle.provenance)
    end
    incompatible = resolved_configuration_dict(oracle)
    incompatible["domain_adaptation"] = Dict{String,Any}("mode"=>"expand_energy_window")
    @test_throws ConfigurationError R._resolve_configuration(incompatible, oracle.provenance)
    @test_throws ConfigurationError R.validate_configuration_schema(incompatible)

    mktempdir() do directory
        source = joinpath(directory, "two-temperatures.yaml")
        raw = resolved_configuration_dict(oracle)
        raw["run"]["classification"] = "controlled_numerical"
        raw["algorithms"]["elastic_retarded"] = "direct_green"
        raw["physical"]["lo_temperature"] = "90 K"
        raw["solver"]["maximum_scba_iterations"] = 2
        raw["solver"]["maximum_poisson_iterations"] = 1
        YAML.write_file(source, raw)
        config = load_run_configuration(source)
        @test config.algorithms.elastic_retarded === :direct_green
        @test config.production.algorithms == config.algorithms
        @test R._sweep_axes(oracle.physical, 48u"mV", 80u"K").lo_temperature_K == 80
        point = R._sweep_axes(config.physical, 48u"mV", 70u"K")
        @test point.lo_temperature_K == 90
        @test R._sweep_axes(config.physical, 48u"mV", 100u"K").lo_temperature_K == 90
        base = build_configured_problem(config).problem
        problem = R._configured_operating_point(base, config, point)
        passport = R._configured_point_passport(problem, config, point)
        @test passport["temperature_K"] == 70
        @test passport["lo_temperature_K"] == 90
        @test passport["voltage_per_period_V"] ≈ 0.048
        @test passport["lo_quantum_eV"] ≈ 0.0367
        @test passport["lo_bath_occupation"] ≈ inv(expm1(0.0367/(8.617333262145e-5*90)))
        @test passport["algorithms"]["elastic_retarded"] == "direct_green"
        @test_throws ArgumentError R._configured_point_passport(base, config, point)
        tied = merge(point, (lo_temperature_K=70.0,))
        @test_throws ArgumentError R._configured_point_passport(problem, config, tied)
        other = R._configured_point_passport(R._configured_operating_point(base, config, tied), config, tied)
        @test other["model_id"] != passport["model_id"]
        @test other["discretization_id"] == passport["discretization_id"]
        @test other["method_id"] == passport["method_id"]
        solution = R._solve_configured_reference(problem, config)
        @test solution.observables[:elastic_retarded] == "direct_green"
        @test solution.scba.restart_contract["algorithms"]["elastic_retarded"] == "direct_green"
        @test solution.observables[:restart_contract] ==
            R._solver_restart_contract(solution.options, config.algorithms)
        @test solution.observables[:model_capabilities] ==
            R.model_capabilities(problem, config.algorithms)
    end
end
end
