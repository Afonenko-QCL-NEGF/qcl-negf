using LinearAlgebra, Test, TOML
include("scan.jl")

@testset "Каждая грань источников присутствует на обеих тонких сетках" begin
    M = MS30Spectrum
    ref = TOML.parsefile(M.REFERENCE)
    layers = [0.; cumsum(ref["layers_nm"])]
    faces(cells) = [0.; reduce(vcat, [collect(range(layers[i],layers[i+1];length=n+1))[2:end]
                                      for (i,n) in enumerate(cells)])]
    coarse = ref["v1_cells"]
    for factor in (4,8)
        fine = factor .* ref["fine_cells"]
        @test all(iszero, fine .% coarse)
        grid = M.Linked.linked_source_grid(faces(coarse),faces(fine);
            layer_faces_nm=layers, interfaces_nm=layers[1:end-1])
        @test length(grid.parent) == 144factor
        @test unique(grid.parent) == collect(1:11)
    end
end

@testset "Проба LO на двух ячейках в каждом из девяти периодов" begin
    M = MS30Spectrum
    grid = M.Linked.linked_source_grid([0.,1.,2.],[0.,1.,2.];
        layer_faces_nm=[0.,2.], interfaces_nm=[0.])
    eig = eigen(SymTridiagonal(collect(1.:18), fill(.1,17)))
    P = zeros(18,2)
    P[1,1] = P[2,2] = 1.
    src = (grid,[1. .75; .75 1.])
    full = M.sample_eigenstate(eig,P,100.,src)
    projected = M.sample_eigenstate(eig,P,100.,src,(;W=Matrix{ComplexF64}(I,18,18)))
    @test full["vertex"]["levels"] == [1,2]
    @test full["vertex"]["diagonal"] > full["vertex"]["full"] > 0
    @test full["vertex"]["full"] ≈ projected["vertex"]["full"]
    @test !haskey(M.sample_eigenstate(eig,P,100.,nothing),"vertex")
    @test TOML.parse(sprint(io -> TOML.print(io,full))) == full
end
