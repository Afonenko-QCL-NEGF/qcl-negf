module PhysicalMeshConfiguration
include("../support/common.jl")
using YAML

const Runner = QCLNEGFRunner

@testset "Every new frozen point fits all physical interfaces" begin
    @test Runner._required_spatial_interfaces([1.,2.], [1.,nextfloat(1.),1.5,nextfloat(1.5)]) == [0.,1.,1.5,3.]
    @test_throws ArgumentError Runner._check_spatial_interfaces([0.,1.,3.], [0.,1.,nextfloat(1.),3.])
    @test_throws ArgumentError Runner._check_spatial_interfaces([0.,1.,3.], [0.,2.,3.])
    examples = joinpath(TEST_ROOT,"..","examples","config")
    definition = YAML.load_file(joinpath(examples,"stationary-smoke.yaml"))
    definition["configuration"]["sources"] = [abspath(joinpath(examples,"reference-2019-70k.yaml"))]
    workflow = Runner.QCLScientificWorkflow
    function reseal!(data)
        data["scientific_fingerprint"] = workflow._scientific_fingerprint(data)
        data["fingerprint"] = workflow._plan_fingerprint(data)
        return data
    end
    mktempdir() do directory
        path = joinpath(directory,"study.yaml")
        YAML.write_file(path,definition)
        plan = resolve_scientific_plan(path)
        frozen = scientific_plan_dict(plan)
        from_julia = resolve_scientific_plan(definition;base_directory=directory)
        @test scientific_plan_dict(from_julia)["scientific_fingerprint"] == frozen["scientific_fingerprint"]
        execution = only(frozen["executions"])
        mesh = execution["effective_inputs"]["spatial_mesh"]
        @test mesh["required_interfaces_nm"] ≈ [0,3.26,11.25,13.15,21.55,24.45,29.61]
        expected = [0,3.26,11.25,13.15,21.55,24.45,29.61]
        faces = mesh["faces_nm"]
        @test length(faces) == 49
        @test all(z -> count(x -> abs(x-z)<1e-12, faces)==1, expected)
        @test !haskey(execution["resolved_configuration"]["numerical"], "spatial_layer_cells")
        config = only(plan.executions).configuration
        @test config.classification === :reference
        problem = build_configured_problem(config).problem
        @test Runner._spatial_grid_faces_nm(problem.grids, problem.scales) == faces
        @test scientific_plan_dict(load_scientific_plan(frozen)) == frozen

        # A rehashed but substituted mesh still fails the independent input check.
        bad = deepcopy(frozen)
        only(bad["executions"])["effective_inputs"]["spatial_mesh"]["faces_nm"][2] += 0.1
        @test_throws ArgumentError load_scientific_plan(reseal!(bad))
        old = deepcopy(frozen)
        delete!(only(old["executions"])["effective_inputs"],"spatial_mesh")
        @test_throws ArgumentError load_scientific_plan(reseal!(old))
        existing = mkpath(joinpath(directory,"existing"))
        YAML.write_file(joinpath(existing,"scientific_plan.json"),old)
        history = joinpath(existing,"series_result.json")
        YAML.write_file(history, Dict("plan_fingerprint"=>old["fingerprint"],
            "points"=>[Dict("id"=>only(plan.points).id,"status"=>"completed")]))
        before = read(history)
        @test_throws ArgumentError execute_scientific_plan(plan, existing; resume=true)
        @test read(history) == before

        # A historical, explicitly fitted plan keeps its original identity.
        counts = [count(x -> lo < x < hi, (faces[1:end-1]+faces[2:end])/2)
                  for (lo,hi) in zip(expected[1:end-1],expected[2:end])]
        overrides = definition["configuration"]["overrides"]
        overrides["run"] = Dict("classification"=>"controlled_numerical")
        overrides["numerical"]["spatial_layer_cells"] = counts
        exact = scientific_plan_dict(resolve_scientific_plan(definition;base_directory=directory))
        delete!(only(exact["executions"])["effective_inputs"],"spatial_mesh")
        reseal!(exact)
        @test scientific_plan_dict(load_scientific_plan(exact)) == exact
        delete!(overrides["numerical"],"spatial_layer_cells")
        delete!(overrides,"run")
        overrides["numerical"]["spatial_nodes"] = 5
        @test_throws ConfigurationError resolve_scientific_plan(definition;base_directory=directory)

        # A uniform mesh which already fits every authored layer keeps its
        # arithmetic, even across adjacent layers of the same material.
        original_physics = YAML.load_file(only(definition["configuration"]["sources"]))["physical"]
        layers = deepcopy(original_physics["layers"])
        foreach(layer -> layer["thickness"] = "2 nm", layers)
        overrides["physical"] = Dict("layers"=>layers, "interfaces"=>["0 nm","2 nm","4 nm","6 nm"])
        overrides["numerical"]["spatial_nodes"] = 12
        uniform = only(resolve_scientific_plan(definition;base_directory=directory).executions).configuration
        @test isnothing(uniform.numerical.spatial_layer_cells)
        @test Runner._effective_spatial_mesh(uniform)["faces_nm"] ≈ collect(0.:12.)
        # Layer boundaries at 8 and 10 nm separate identical materials.
        # Each actual conduction-band jump must be represented exactly once.
        for invalid in (["0 nm","2 nm","7.123 nm"],
                        ["0 nm","2 nm","4 nm","6 nm","6 nm"],
                        ["0 nm","2 nm","4 nm","6 nm","12 nm"],
                        ["2 nm","4 nm","6 nm"],
                        ["0 nm","2 nm","4 nm","6 nm","8 nm"])
            overrides["physical"]["interfaces"] = invalid
            @test_throws ConfigurationError resolve_scientific_plan(definition;base_directory=directory)
        end
    end
end

@testset "Physical mesh controls survive the public YAML path" begin
    source = load_run_configuration(joinpath(TEST_ROOT,"fixtures","configurations","base.yaml"))
    values = resolved_configuration_dict(source)
    values["run"]["classification"] = "controlled_numerical"
    values["algorithms"]["kernel_build"] = "adaptive_all_angles"
    values["algorithms"]["localization"] = "none"
    cells = [4+mod(i,3) for i in eachindex(source.physical.layers)]
    merge!(values["numerical"],Dict("spatial_nodes"=>sum(cells),"spatial_layer_cells"=>cells,
        "basis_states"=>2,"basis_periods"=>1,"energy_nodes"=>31,
        "momentum_nodes"=>4,"radial_fractions"=>[0.,0.07,0.45,1.],
        "angular_nodes"=>8,"longitudinal_momentum_nodes"=>129))
    values["kernel_construction"]["longitudinal_relative_tolerance"] = 0.06
    mktempdir() do directory
        file = joinpath(directory,"run.yaml")
        YAML.write_file(file,values)
        insufficient = load_run_configuration(file)
        @test_throws ErrorException build_configured_problem(insufficient)
        values["numerical"]["longitudinal_momentum_nodes"] = 513
        YAML.write_file(file,values)
        configuration = load_run_configuration(file)
        rebuilt = build_configured_problem(configuration)
        grids = rebuilt.problem.grids
        @test configuration.numerical.spatial_layer_cells == cells
        @test grids.κ ./ last(grids.κ) ≈ values["numerical"]["radial_fractions"]
        @test length(unique(round.(grids.wˣ;digits=10))) > 1
        @test length(unique(round.(diff(grids.qᶻ);digits=10))) > 1
        @test rebuilt.kernel_diagnostics.longitudinal.nodes == 513
        @test rebuilt.kernel_diagnostics.mechanisms[:LO].angular_quadrature_checked
        # A constant packed occupation at every (E,k) has analytic radial and
        # energy integrals. Its complex coherence gives a nonzero face test.
        core = Runner.QCLNEGF
        problem = rebuilt.problem
        v = ComplexF64[1,im]/sqrt(2)
        green = zeros(ComplexF64,length(grids.ε),length(grids.κ),2,2)
        for e in axes(green,1), k in axes(green,2)
            green[e,k,:,:] .= im.*(v*v')
        end
        wave = problem.basis.Φ*v ./ sqrt.(grids.wˣ)
        phase_measure = (last(grids.ε)-first(grids.ε)) * last(grids.κ)^2/(4π)
        scale = ustrip(u"A/m^2",problem.scales.J₀)*problem.physical.g_s/(2π)
        masses = problem.profiles.mᶻᵣ
        expected = [
            -2 * core._C̄(problem.scales) /
                ((masses[i]*grids.wˣ[i]+masses[i+1]*grids.wˣ[i+1])/2) *
                real(im*wave[i+1]*conj(wave[i]))*phase_measure*scale
            for i in 1:length(wave)-1
        ]
        observed = ustrip.(u"A/m^2",core.bond_current(problem,green))
        @test norm(expected) > 0
        @test norm(observed-expected) <= 2e-13norm(expected)
        report = joinpath(directory,"kernels.csv")
        Runner.save_kernel_diagnostics(report,rebuilt.kernel_diagnostics)
        @test occursin("symmetric_local_trapezoids",
            read(joinpath(directory,"lo_longitudinal_quadrature.json"),String))
        @test_throws ArgumentError Runner._numerical_with_axis(configuration.numerical,:momentum_nodes,5)
        @test Runner._numerical_with_axis(configuration.numerical,:energy_nodes,51).radial_fractions ==
            configuration.numerical.radial_fractions
        values["numerical"]["radial_fractions"] = [0.,0.1,0.1,1.]
        YAML.write_file(file,values)
        @test_throws ConfigurationError load_run_configuration(file)
    end
end
end
