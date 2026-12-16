module TutorialScripts
include("../support/common.jl")
using HDF5, SHA, YAML
include("../../examples/04_closed_tutorial.jl")
include("../../examples/05_visualization.jl")

@testset "Tutorial renders the committed HDF5 generation" begin
    mktempdir() do directory
        initial = BLAS.get_num_threads()
        commit = closed_tutorial(directory)
        @test BLAS.get_num_threads() == initial
        analysis = joinpath(dirname(commit), "analysis.h5")
        before = open(sha256, analysis)
        @test YAML.load_file(commit)["checkpoint_ready"]
        contract = h5open(analysis, "r") do file
            @test read_attribute(file["metadata"], "schema") == "qcl-negf-physics-analysis-v4"
            @test length(read(file["axes/z_nm"])) == tutorial_numerics().N_z
            @test haskey(file, "metadata/scientific_status_json")
            YAML.load(read(file["metadata/solver_contract_yaml"]))
        end
        @test contract["algorithms"]["solver_backend"] == "educational"
        h5open(joinpath(dirname(commit), "physics.h5"), "r") do file
            @test YAML.load(read(file["metadata/restart_contract_yaml"])) == contract
        end
        figures = render_tutorial(directory)
        @test length(figures) == 7
        @test all(path -> occursin("<svg", read(path, String)), figures)
        @test open(sha256, analysis) == before
        # A matching file size must not mask corrupted HDF5 bytes.
        open(analysis, "r+") do io
            byte = read(io, UInt8)
            seekstart(io)
            write(io, ~byte)
        end
        @test_throws ArgumentError render_tutorial(directory)
    end
end
end
