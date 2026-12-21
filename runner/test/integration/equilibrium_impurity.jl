module EquilibriumImpurityTests
using Test, TOML, YAML
import QCLNEGFRunner as Runner

include("../support/equilibrium_pair.jl")

@testset "Периодические примеси и маркер фактического экрана" begin
    mktempdir() do directory
        card = small_card(directory;temperature=200)
        cfg = TOML.parsefile(card)
        function plan(changes...)
            open(io->TOML.print(io,merge(cfg,Dict(changes))),card,"w")
            return Runner.run_equilibrium(card,joinpath(directory,"unused");check=true)
        end
        choice = "impurity_model"=>"periodic_debye"
        @test_throws ArgumentError plan("impurity_model"=>true)
        @test_throws ArgumentError plan("impurity_model"=>"unknown")
        @test_throws ArgumentError plan("impurity_debye_nm_inv"=>1.)
        old = plan()
        @test !haskey(old["passport"],"impurity_model")
        @test !haskey(old["bdd_layout"]["axes"]["impurity"],"model")
        @test Runner._bdd_model_marker(old,(;)) == (;)
        @test_throws ArgumentError Runner._bdd_model_marker(old,(;impurity_debye_nm_inv=0.1))
        if Runner._bdd_debye_available()
            new = plan(choice)
            p = new["passport"]
            q = p["impurity_debye_nm_inv"]
            @test isapprox(q,0.0351699367813226;rtol=1e-12)
            @test new["bdd_layout"]["axes"]["impurity"]["debye_nm_inv"]===q
            @test new["identities"]["model"]!=old["identities"]["model"]
            @test new["identities"]["algorithm"]==old["identities"]["algorithm"]
            @test new["environment"]["required_memory_bytes"]==
                old["environment"]["required_memory_bytes"]+40sum(cfg["cells"])
            marker = (;impurity_model=:periodic_debye,impurity_debye_nm_inv=q)
            @test Runner._bdd_model_marker(new,marker)==marker
            @test_throws ArgumentError Runner._bdd_model_marker(new,(;))
            @test_throws ArgumentError Runner._bdd_model_marker(new,(;marker...,impurity_debye_nm_inv=nextfloat(q)))
            @test_throws ArgumentError Runner._bdd_model_marker(new,(;marker...,impurity_model=:single_2d))
            bad = deepcopy(new)
            bad["passport"]["impurity_debye_nm_inv"] = p["q_s_nm_inv"]
            @test_throws ArgumentError Runner._bdd_match_plan(new,bad)
            open(io->TOML.print(io,bad),joinpath(directory,"summary.toml"),"w")
            @test_throws ArgumentError Runner._bdd_checkpoint(directory,new)
            for mode in ("node","cell_pair")
                full = plan(choice,"impurity_radial"=>mode,"ifr_vertex"=>"local_product",
                    "donor_profile"=>"layer","bdd_quadrature"=>Dict{String,Any}())
                layout = full["bdd_layout"]
                @test layout["channels"]["impurity"]["model"]=="periodic_debye"
                @test layout["settings"]["impurity_model"]["applied"]=="periodic_debye"
                @test layout["quadrature"]["options"]["impurity_model"]=="periodic_debye"
                @test layout["quadrature"]["axes"]["impurity_debye_nm_inv"]===q
                @test layout["axes"]["impurity"]["method"]==mode
                joint = (;ifr_vertex=:local_product,marker...)
                @test Runner._bdd_model_marker(full,joint)==joint
            end
        else
            @test_throws ArgumentError plan(choice)
        end
    end
end
end
