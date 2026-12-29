module ModularExecutionRouteTests
using Test, TOML
import QCLNEGFRunner as R
include("../support/modular_s.jl")
const S = EquilibriumModularSTests

@testset "Модульная модель, параметры подготовки и источник старта" begin
    mktempdir() do root
        S.fixture(root;wannier=true)
        out = joinpath(root,"unused")
        # Один базовый паспорт по-разному используется в E, M и S.
        for id in ("E0", ("M"*string(i) for i in 1:10)..., S.IDS...,
                   "S3IIAngle","S3IIArea","S3IIPairs")
            req = R._modular_request(S.card(root,"input",id;seed_factor=.4))
            t = Dict{String,Any}("shift"=>0)
            R._modular_route!(t,req,nothing)
            route = t["execution_route"]
            @test route["la"]==(id in ("E0","M1","M2","M3","M4") ? "elastic_cutoff" : "inelastic_paired")
            @test route["model"]==id && route["periods"]==req.input.cfg["bdd_periods"]
            @test route["start"]=="seed" && route["seed_meV"]==.2
            @test route["history"]==0 && route["free"]==1 && route["check_pairs"]
        end
        input = S.card(root,"elastic","M3";seed_factor=.4)
        plan = R.run_modular(input,out;check=true)
        @test plan["configuration"]["acoustic_model"]=="inelastic"
        @test plan["execution_route"]["la"]=="elastic_cutoff"
        @test plan["execution_route"]["seed_meV"]==.2
        req = R._modular_request(S.card(root,"next","M3";seed_factor=.7))
        child = Dict{String,Any}("restart_mode"=>"fresh","shift"=>0)
        @test_throws "seed_factor" R._modular_route!(child,req,plan)
        for mode in ("fresh","used","history")
            child["restart_mode"] = mode
            R._modular_route!(child,R._modular_request(S.card(root,"same","M3")),plan)
            @test child["execution_route"]["start"]==mode
            @test !haskey(child["execution_route"],"seed_meV")
            @test child["execution_route"]["origin_seed_factor"]==.4
        end
        nodes,weights = [-.25,.25],[.5,.5]
        rule = Dict{String,Any}("nodes"=>nodes,"weights"=>weights,"gamma_degree"=>7,
            "phase_la"=>"aligned","transfer"=>"mean","regularize"=>false,
            "reduce_la"=>false,"real_history"=>false,"grouped_free_la"=>true,"flux_steps"=>0)
        params = (;shift=1,prepare="transfer",steps=4,free=2,save_free=true,history=2)
        direct = S.card(root,"direct","S1";params...)
        explicit = S.card(root,"phase","S1";params...,schema="qcl-modular-phase-input/v1",phase_rule=rule)
        a = R.run_modular_phases(direct,out;nodes,weights,degree=7,transfer=:mean,grouped_free_la=true,check=true)
        b = R.run_modular_phase_card(explicit,out;check=true)
        @test a["execution_route"]==b["execution_route"]
        @test a["execution_route"]["free_transfer"]=="mean"
        @test a["execution_route"]["accelerator"]=="diagonal"
        @test a["execution_route"]["history"]==2
        @test a["execution_route"]["charge_method"]=="legacy"
        @test a["execution_route"]["steps"]==4 && a["execution_route"]["free"]==2
        @test_throws ArgumentError R._modular_cli([direct,out,"--from","history","--check","true"])
        @test_throws ArgumentError R._modular_phases_cli([explicit,out,"--restart","absent",
            "--sha256","0"^64,"--from","history","--check","true"])
        req = R._modular_request(explicit;phase_card=true)
        @test isnothing(R._modular_unchanged(req,b,nothing))
        open(io->println(io,"# changed"),explicit,"a")
        @test_throws "modular input changed" R._modular_unchanged(req,b,nothing)
        @test !ispath(out)
    end
end
end
