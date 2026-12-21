module EquilibriumAuditTests
using Test, TOML, YAML
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

@testset "План и запись диагностического шага по площади" begin
    @test R._bdd_annular_limit((;))==256
    @test R._bdd_annular_limit(Dict("max_dimension"=>1512))==1512
    @test R._bdd_annular_limit((;max_dimension=32))==32
    for bad in (true,0,-1,2.0)
        @test_throws ArgumentError R._bdd_annular_limit((;max_dimension=bad))
    end
    @test_throws ArgumentError R._bdd_annular_limit((;max_dimension=64,fit=true))
    @test_throws ArgumentError R._bdd_annular_limit((;order=128))
    plan = (;method=:annular,max_dimension=256,required_bytes=400)
    n = 2*(3+2)
    report = Dict{String,Any}(
        "rule"=>Dict("length"=>3,"pad"=>1),"dimensions"=>Dict("rings"=>2),
        "replay"=>Dict{String,Any}("required_memory_bytes"=>300,"required_disk_bytes"=>200),
        "environment"=>Dict("additional_safe_bytes"=>700,"available_disk_bytes"=>200+32n),
        "mode_files"=>Dict{String,Any}())
    for key in ("additional_safe_bytes","available_disk_bytes")
        report["environment"][key] -= 1
        @test_throws ArgumentError R._bdd_annular_plan!(report,plan)
        report["environment"][key] += 1
        @test !haskey(report["replay"],"annular_plan")
    end
    R._bdd_annular_plan!(report,plan)
    @test report["replay"]["required_memory_bytes"]==700
    @test report["replay"]["required_disk_bytes"]==200+32n
    row = (;method=:contacts,order=12,reason=:tolerance,fallback=:none,closure=1.e-14)
    lower = fill(row,5,2)
    upper = [(;previous=32,order=64,passed=true)]
    x = (;changed=:annular,physical_validation=:pending,transfer=(;amount=0.),
        annular_plan=plan,annular=(;lower,upper,max_dimension=256),check=(;r_identity=0.))
    mktempdir() do root
        lower[3,1] = (;row...,method=:pending)
        @test_throws ErrorException R._bdd_annular_output!(report,root,x)
        lower[3,1] = (;row...,method=:positive,fallback=:kinetic_skew,order=32)
        @test_throws ErrorException R._bdd_annular_output!(report,root,(;x...,transfer=(;amount=1.,)))
        @test isempty(readdir(root))
        R._bdd_annular_output!(report,root,x)
        @test length(report["mode_files"])==4
        @test report["mode_files"]["annular_order"]["shape"]==[5,2]
        a = read!(joinpath(root,"annular_method.bin"),zeros(Int,5,2))
        @test report["annular"]["methods"][a[3,1]]=="positive"
        @test report["annular"]["methods"][a[1,2]]=="contacts"
    end
end

@testset "Границы повторных измерений на сохранённой опоре" begin
    plan = Dict("environment"=>Dict("additional_safe_bytes"=>120,"required_memory_bytes"=>20,
            "available_disk_bytes"=>140),"replay"=>Dict("required_disk_bytes"=>40),
        "dimensions"=>Dict("rings"=>2),"configuration"=>Dict("max_dress"=>210))
    parse_control(mode;kw...) = R._bdd_audit_options(mode,(;max_bytes=100,kw...),plan)
    @test parse_control(:basis;ring=2)==(;max_bytes=100,ring=2,frequency=1)
    @test parse_control(:joint).max_upper==72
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
