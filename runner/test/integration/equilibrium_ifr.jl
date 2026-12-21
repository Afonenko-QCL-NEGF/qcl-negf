module EquilibriumIFRTests
using Test, TOML, YAML
import QCLNEGFRunner as Runner

include("../support/equilibrium_pair.jl")

@testset "Явная модель вершины IFR и старые карточки БДД" begin
    mktempdir() do directory
        card = small_card(directory)
        cfg = TOML.parsefile(card)
        function plan(changes...)
            open(io->TOML.print(io,merge(cfg,Dict(changes))),card,"w")
            return Runner.run_equilibrium(card,joinpath(directory,"unused");check=true)
        end
        vertex = "ifr_vertex"=>"local_product"
        marker = (;ifr_vertex=:local_product)
        @test Runner._bdd_ifr_marker(cfg,(;)) == (;)
        @test Runner._bdd_ifr_marker(Dict(vertex),marker) == marker
        @test_throws ArgumentError Runner._bdd_ifr_marker(cfg,marker)
        @test_throws ArgumentError Runner._bdd_ifr_marker(Dict(vertex),(;))
        if Runner._bdd_product_available()
            simple = plan(vertex)
            @test simple["bdd_layout"]["channels"]["IFR"]["vertex"]=="local_product"
        else
            @test_throws ArgumentError plan(vertex)
        end
        cfg["bdd_quadrature"] = Dict{String,Any}()
        old = plan()
        @test !haskey(old["passport"],"ifr_vertex")
        @test !haskey(old["bdd_layout"]["quadrature"]["options"],"ifr_vertex")
        @test_throws ArgumentError plan("ifr_vertex"=>"wrong")
        @test_throws ArgumentError plan("ifr_vertex"=>true)
        if Runner._bdd_product_available()
            new = plan(vertex)
            layout = new["bdd_layout"]
            @test new["passport"]["ifr_vertex"]==layout["channels"]["IFR"]["vertex"]=="local_product"
            @test layout["quadrature"]["options"]["ifr_vertex"]=="local_product"
            @test layout["settings"]["ifr_vertex"]["applied"]=="local_product"
            @test new["identities"]["model"]!=old["identities"]["model"]
            @test new["identities"]["algorithm"]==old["identities"]["algorithm"]
            @test_throws ArgumentError Runner._bdd_match_plan(old,new)
            bad = deepcopy(new)
            delete!(bad["passport"],"ifr_vertex")
            @test_throws ArgumentError Runner._bdd_match_plan(new,bad)
            open(io->TOML.print(io,bad),joinpath(directory,"summary.toml"),"w")
            @test_throws ArgumentError Runner._bdd_checkpoint(directory,new)
        else
            @test_throws ArgumentError plan(vertex)
        end
    end
end
end
