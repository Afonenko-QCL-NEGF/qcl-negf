module EquilibriumDonorTests
using Test, TOML, YAML
import QCLNEGFRunner as Runner

include("../support/equilibrium_pair.jl")

@testset "БДД различает слой и лист Si при одинаковой дозе и центре" begin
    mktempdir() do directory
        card = small_card(directory;settings=Dict("cells"=>[1,1,1,1,4,1]))
        cfg = TOML.parsefile(card)
        function plan(changes...)
            open(io->TOML.print(io,merge(cfg,Dict(changes))),card,"w")
            return Runner.run_equilibrium(card,joinpath(directory,"unused");check=true)
        end
        old = plan()
        sheet = plan("donor_profile"=>"sheet")
        layer = plan("donor_profile"=>"layer")
        @test !haskey(old["passport"],"donor_profile")
        @test old["identities"]["model"]==sheet["identities"]["model"]!=layer["identities"]["model"]
        @test old["identities"]["algorithm"]==layer["identities"]["algorithm"]
        @test old["passport"]["donor_cells_cm2"]==sheet["passport"]["donor_cells_cm2"]
        @test count(>(0),old["passport"]["donor_cells_cm2"])==2
        @test layer["bdd_layout"]["settings"]["donor_profile"]["applied"]=="layer"
        function check(plan)
            p = plan["passport"]
            f = p["faces_nm"]
            weights = max.(0.,min.(f[2:end],24.45) .- max.(f[1:end-1],21.55)) ./ 2.90
            @test p["donor_cells_cm2"]./p["sheet_cm2"] ≈ weights atol=64eps(Float64)
            @test abs(p["donor_centroid_nm"]-23.) <= p["tolerance_nm"]
        end
        check(layer)
        @test_throws ArgumentError plan("donor_profile"=>"bad")
        @test_throws ArgumentError plan("donor_profile"=>"layer","donor_center_nm"=>23.001)
        bad = deepcopy(layer)
        bad["passport"]["donor_profile"] = "sheet"
        @test_throws ArgumentError Runner._bdd_match_plan(layer,bad)
        open(io->TOML.print(io,bad),joinpath(directory,"summary.toml"),"w")
        @test_throws ArgumentError Runner._bdd_checkpoint(directory,layer)
        cfg["bdd_refinement"] = Dict("max_cells"=>16,"donor_levels"=>1)
        if hasmethod(Runner.LinkedCore.linked_bdd_refinement,Tuple{Any,Any,Any},(:donor_profile,))
            refined = plan("donor_profile"=>"layer")
            @test refined["passport"]["refinement"]["donor_profile"]=="layer"
            @test count(>(0),refined["passport"]["donor_cells_cm2"])==6
            check(refined)
        else
            @test_throws ArgumentError plan("donor_profile"=>"layer")
        end
    end
end
end
