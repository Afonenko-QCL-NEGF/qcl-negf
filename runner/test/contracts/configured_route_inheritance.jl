module ConfiguredRouteInheritance
using Test, QCLNEGFRunner
const R = QCLNEGFRunner
const fixtures = normpath(joinpath(@__DIR__, "../fixtures/configurations"))

@testset "Переопределения общего метода доходят до каждой сетки" begin
    study = load_run_configuration(joinpath(fixtures, "studies-smoke.yaml"))
    raw = deepcopy(study.raw)
    ref = raw["study"]["reference_profile"]
    entry = only(m for m in raw["study"]["methods"] if m["profile"] == ref)
    entry["overrides"] = Dict{String,Any}(
        "solver"=>Dict{String,Any}("maximum_scba_iterations"=>87),
        "numerical"=>Dict{String,Any}("momentum_nodes"=>9, "energy_nodes"=>53),
    )
    raw["study"]["convergence"]["energy_nodes"] = [53]
    c = R._resolve_configuration(raw, study.provenance)
    base = R._configured_reference_method(c, fixtures, c.output.directory)
    @test base.numerical.N_k == 9
    @test base.solver.max_scba == 87
    @test endswith(configuration_source(base, "solver.maximum_scba_iterations"), "#study.methods.overrides")
    # Общая опора z48/E53 встречается в двух независимых проходах.
    @test planned_solver_runs(c) == 4
    cases = R._configured_resource_cases(c, fixtures)
    @test sum(v.runs for v in cases) == 4
    grids = [v.configuration for v in cases if startswith(v.id,"convergence/")]
    @test length(grids) == 2
    for g in grids
        @test (g.numerical.N_k, g.numerical.N_E, g.solver.max_scba) == (9,53,87)
        @test R._assert_runtime_configuration_consistency(g).numerical.N_k == 9
    end
    @test last(filter(v -> startswith(v.id,"method/"), cases)).configuration.numerical.N_k == 5
    @test study.numerical.N_k == 5
    @test_throws ArgumentError R._configured_resume(base, false)
end

@testset "Выбор рестарта и запрет противоречивой карточки" begin
    source = load_run_configuration(joinpath(fixtures,"exact_cpu.yaml"))
    @test_throws R.ConfigurationError R._configured_resume(source,true)
    raw = deepcopy(source.raw)
    raw["output"]["save_full_state"] = true
    c = R._resolve_configuration(raw,source.provenance)
    value = !c.output.resume
    effective = R._configured_resume(c, value)
    @test effective.raw["output"]["resume"] === effective.output.resume === value
    @test c.raw["output"]["resume"] === c.output.resume === !value
    @test endswith(configuration_source(effective, "output.resume"), "#resume_from_checkpoint")
    @test R._configured_resume(c, nothing) === c
    @test R._assert_runtime_configuration_consistency(effective).output.resume === value
    planned, _ = R.resolve_execution_strategy(effective)
    @test R._assert_runtime_configuration_consistency(planned;admitted=true).output.resume === value
    broken = deepcopy(c)
    broken.raw["solver"]["maximum_scba_iterations"] = c.solver.max_scba + 1
    @test_throws "typed/raw configuration mismatch" R._assert_runtime_configuration_consistency(broken)
end

@testset "Холодная карточка не меняет чужую сетку и не теряет собственную" begin
    path = normpath(joinpath(@__DIR__, "../../examples/config/stationary-smoke.yaml"))
    source = R._load_yaml_mapping(path)
    settings = (;numerical=Dict("angular_nodes"=>16))
    selected = R._resolve_linked_cold_configuration(path,settings;definition=source)
    @test selected.configuration.numerical.N_φ == 16
    @test source["configuration"]["overrides"]["numerical"]["angular_nodes"] == 8
    source["variants"] = [Dict("id"=>"conflict","controlled_paths"=>["numerical.angular_nodes"],
        "overrides"=>Dict("numerical"=>Dict("angular_nodes"=>32)))]
    @test_throws "linked numerical override angular_nodes" R._resolve_linked_cold_configuration(
        path,settings;definition=source)
    cold = Dict("study"=>path,"causal_anchor"=>"zero","local_rank"=>3,"projection_tolerance"=>1e-8)
    card = Dict("schema"=>"qcl-negf-linked-study/v1","cold"=>cold,"layer_passport"=>"unused.toml",
        "cases"=>[Dict("id"=>"control")])
    @test_throws "layer_passport requires a saved input" R.resolve_linked_study(
        card;base_directory=fixtures, output_directory=fixtures)
    delete!(card,"layer_passport")
    first_case = only(R.resolve_linked_study(card;base_directory=fixtures, output_directory=fixtures))
    changed = merge(first_case,(;id="changed",cold=merge(first_case.cold,(;local_rank=4))))
    mixed = [first_case,changed]
    @test_throws "shared linked input" R.preflight_linked_study(mixed)
    @test_throws "shared linked input" R._run_linked_study(mixed,identity,Dict())
end
end
