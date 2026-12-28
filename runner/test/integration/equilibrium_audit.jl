module EquilibriumAuditTests
using Test, TOML, YAML
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

@testset "События подготовки не повторяются из готового used" begin
    replay = Dict{String,Any}("mode"=>"replay","current"=>1.)
    for event in ("halving","occupied_transfer")
        primary = merge(replay,Dict("mode"=>"prepare",event=>Dict("fraction"=>.5)))
        errors = Dict("current_A_cm2"=>0.)
        R._bdd_compare_rows!(errors,primary,replay;entry=true)
        @test iszero(errors["current_A_cm2"])
        @test_throws ArgumentError R._bdd_compare_rows!(errors,primary,replay)
        @test_throws ArgumentError R._bdd_compare_rows!(errors,replay,primary;entry=true)
        @test_throws ArgumentError R._bdd_compare_rows!(errors,primary,Dict("mode"=>"replay");entry=true)
    end
end

@testset "Границы повторных измерений на сохранённой опоре" begin
    plan = Dict("environment"=>Dict("additional_safe_bytes"=>120,"required_memory_bytes"=>20,
            "available_disk_bytes"=>140),"replay"=>Dict("required_disk_bytes"=>40),
        "dimensions"=>Dict("rings"=>2),"configuration"=>Dict("max_dress"=>210))
    parse_control(mode;kw...) = R._bdd_audit_options(mode,(;max_bytes=100,kw...),plan)
    @test parse_control(:basis;ring=2)==(;max_bytes=100,ring=2,frequency=1)
    @test parse_control(:joint).max_upper==72
    @test plan["replay"]["energy_groups_version"]===1
    mktempdir() do root
        files = Dict{String,Any}()
        energy_groups = (;n=5,stride=3,shifts=[0,4],active=[false,true],offsets=[3,4],
            period=3,labels=[1,1,2],groups=2)
        packed = R._bdd_auxiliary_output!(files,root,"joint",(;axis=(;energy_groups)))
        @test packed["axis"]["energy_groups"]==R._equilibrium_plain(energy_groups)
        @test isempty(files)
    end
    @test parse_control(:joint;max_steps=0).max_steps==0
    @test parse_control(:tails;max_nodes=1024,lower=[[-10,2]]).lower==[(-10.,2)]
    @test parse_control(:tails;max_nodes=32,k_prime_subdivisions=1)==parse_control(:tails;max_nodes=32)
    for bad in (true,0,-1,2.0)
        @test_throws ArgumentError parse_control(:tails;max_nodes=32,k_prime_subdivisions=bad)
    end
    @test_throws ArgumentError parse_control(:basis;ring=3)
    @test_throws ArgumentError parse_control(:basis;frequency=0)
    @test_throws ArgumentError parse_control(:joint;max_upper=0)
    @test_throws ArgumentError parse_control(:joint;max_nodes=32)
    @test_throws ArgumentError parse_control(:step)
    @test_throws ArgumentError parse_control(:tails;max_nodes=32,frequencies=[1,1])
    @test_throws ArgumentError parse_control(:tails;max_nodes=32,lower=[-10,2])
    # Литерал [true,2] в Julia становится Int[1,2] ещё до разбора.
    @test_throws ArgumentError parse_control(:tails;max_nodes=32,upper=[Any[true,2]])
    @test_throws ArgumentError parse_control(:tails;max_nodes=32,frequencies=2)
    plan["environment"]["additional_safe_bytes"] -= 1
    @test_throws ArgumentError parse_control(:basis)
    plan["environment"]["additional_safe_bytes"] += 1
    plan["environment"]["available_disk_bytes"] -= 1
    @test_throws ArgumentError parse_control(:joint)
end

@testset "Вложенное сгущение k′ с тем же порогом и исходными k" begin
    mktempdir() do directory
        card = small_card(directory;settings=Dict("rings"=>4))
        input = R._equilibrium_card(card)
        point = R._equilibrium_point(input)
        window = Dict("nodes"=>[-0.5,0.5],"edges"=>[-1.,0.,1.],"weights"=>[1.,1.])
        report = Dict{String,Any}(
            "configuration"=>input.cfg, "dimensions"=>R._bdd_dimensions(input,point),
            "passport"=>point.witness, "bdd_applied"=>Dict("window"=>Dict("working"=>window)),
            "environment"=>Dict("additional_safe_bytes"=>2^23,"required_memory_bytes"=>100,
                "available_disk_bytes"=>2^23),"replay"=>Dict{String,Any}("required_disk_bytes"=>100))
        function parse(;max_bytes=2^20,max_nodes=12,k_prime_subdivisions=3,k_prime=[])
            request = (;max_bytes,max_nodes,k_prime_subdivisions,k_prime)
            return R._bdd_audit_options(:tails,request,report)
        end
        original = R._bdd_tail_panels(point,report,parse(;k_prime_subdivisions=1))
        @test !haskey(report["replay"],"k_prime_grid")
        dense = R._bdd_tail_panels(point,report,parse())
        recipe = report["replay"]["k_prime_grid"]
        @test recipe["inner_nodes"]==10 && recipe["method"]=="annular"
        @test dense.k==original.k && dense.energy==original.energy
        @test collect(dense.k_prime.limits)≈collect(original.k.limits)
        @test dense.indices==[1,4,7,10]
        @test dense.k_prime.nodes[dense.indices]≈original.k.nodes
        @test sum(dense.k_prime.weights)≈sum(original.k.weights)
        @test dense.k_prime.weights[dense.indices]!=original.k.weights
        extension = [(2last(point.g.κ),2)]
        trial = R._bdd_tail_panels(point,report,parse(;k_prime=extension))
        @test trial.k==dense.k && trial.source_grids.κ==trial.k_prime.nodes
        @test trial.source_grids.wᵏ==trial.k_prime.weights
        @test trial.k_prime.nodes[trial.k_prime.inner]==dense.k_prime.nodes
        @test trial.k_prime.weights[trial.k_prime.inner]==dense.k_prime.weights
        @test_throws ArgumentError parse(;max_nodes=11,k_prime=extension)
        @test_throws ArgumentError parse(;max_nodes=typemax(Int),k_prime_subdivisions=typemax(Int))
        @test_throws ArgumentError parse(;max_bytes=recipe["reserved_bytes"]-1)
        @test_throws ArgumentError parse(;k_prime=[(1.0,-2)])
        # Один прямой контроль на семи ячейках с синтетическими U и μ.
        # Не строим свободный участок и не меняем опорную сетку.
        plan = R.run_equilibrium(card,joinpath(directory,"unused");check=true)
        (;geo,chain,thermal) = R._equilibrium_operators!(plan,point)
        for interface in ("local_product","amplitude")
            model = merge(plan["configuration"],Dict("bdd_interface"=>interface))
            changed = merge(plan,Dict("configuration"=>model))
            rebuilt = R._bdd_tail_operator(point,geo,thermal.problem,trial,changed,2^27)
            @test rebuilt.kernel.interface===Symbol(interface)
            @test iszero(size(rebuilt.kernel.interface_probes,1)) == (interface=="local_product")
        end
        plan["replay"] = Dict{String,Any}("required_disk_bytes"=>0)
        options = (;max_bytes=2^27,max_nodes=12,k_prime_subdivisions=3,k_prime=extension)
        control = R._bdd_audit_options(:tails,options,plan)
        probe = (;omega=[π*thermal.thermal_energy],mu=0.,potential=zeros(point.n.N_z))
        tails = R._bdd_auxiliary(:tails,control,plan,point,geo,chain,thermal,probe,nothing,
            nothing,identity,trial)
        @test tails.status===:conditional && tails.physical_validation===:pending
        @test length(tails.target)==4 && length(tails.source)==12
        @test tails.source[trial.indices]==tails.target
        @test size(tails.terms,4)==4 && maximum(abs,tails.terms)>0
        @test tails.operator_bytes+tails.budget.max_bytes+
            plan["replay"]["k_prime_grid"]["reserved_bytes"]==options.max_bytes
        report["passport"]["radial_method"] = "gauss_k_squared"
        @test_throws ArgumentError parse()
    end
end
end
