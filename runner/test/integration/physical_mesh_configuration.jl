module PhysicalMeshConfiguration
include("../support/common.jl")
using YAML

const Runner = QCLNEGFRunner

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
