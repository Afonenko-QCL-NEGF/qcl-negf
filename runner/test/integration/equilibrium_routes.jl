module EquilibriumRoutesTests
using Test, TOML
import QCLNEGFRunner as R

@testset "Штатные карточки равновесия и наследование полевых параметров" begin
    directory = joinpath(@__DIR__,"../../../examples/v843-spectrum")
    for path in readdir(directory;join=true)
        endswith(path,".toml") || continue
        given = TOML.parsefile(path)
        get(given,"schema",nothing)=="qcl-negf-equilibrium/v1" || continue
        input = R._equilibrium_card(path)
        @test input.requested==given
        @test all(k->input.cfg[k]===given[k] || isequal(input.cfg[k],given[k]),keys(given))
        @test input.cfg["dump_sources"]===get(given,"dump_sources",input.cfg["dump_modes"])
        @test isfile(input.study)
        haskey(given,"field_steps") || continue
        @test input.cfg["field_kinetics"]==get(given,"field_kinetics","direct")
        @test input.cfg["field_audit_period"]===get(given,"field_audit_period",
            haskey(given,"matsubara_grid") ? 1 : 24)
    end
end

@testset "Входы повтора БДД в плане и при исполнении" begin
    mktempdir() do directory
        path = joinpath(directory,"profile.toml")
        write(path,"profile = [0.25, 0.75]\n")
        profile = R._bdd_replay_profile(path)
        p = R._bdd_replay_external(:poisson,2,profile,nothing)
        @test p.profile==profile
        profile[1] = 0.
        @test p.profile[1]==.25
        write(path,"profile = [0.25, 0.75]\nscale = 2\n")
        @test_throws ArgumentError R._bdd_replay_profile(path)
        @test_throws ArgumentError R._equilibrium_replay_cli(["in","source","out","--profile",path])
        for bad in ([true,false],[.2,NaN],[.2],nothing)
            @test_throws ArgumentError R._bdd_replay_external(:poisson,2,bad,nothing)
        end
    end
    @test isempty(R._bdd_replay_external(:step,2,nothing,nothing))
    for k in (:alloy,:interfaces,:probes,:covariance)
        replacement = [1.,2.]
        req = R._bdd_replay_external(:step,2,nothing,NamedTuple{(k,)}((replacement,)))
        @test req.operator===k
        @test req.replacement_sha256==R._field_digest(replacement)
        replacement[1] += .1
        @test req.replacement_sha256!=R._field_digest(replacement)
    end
    @test_throws ArgumentError R._bdd_replay_external(:step,2,nothing,(;alloy=[Inf]))
    for (name,value) in (("atol",true),("rtol",false))
        bad = Dict{String,Any}("j"=>1,"ring"=>1,name=>value)
        @test_throws ArgumentError R._bdd_probes([bad],(1,1,1,1))
    end
end

@testset "БДД · передача параметров и родителей во всех стадиях нуля" begin
    for (depth,steps) in ((0,0),(3,0),(3,4)), count in (1,5)
        for a in R._zero_route(depth,steps,count)
            o = a.options
            q = R._bdd_causal_budget_request(o)
            @test last(q)===get(o,:prepare_metric,:width)
            @test q[7:9]==(o.prepare_steps,o.prepare_history,o.packed_area)
            @test q[10]==(o.mode===:free)
            signatures = Dict("restart_sha256"=>"seed")
            isempty(a.prior) || (signatures["previous_sha256"]=a.prior)
            expected = (;seed="seed",prior=isempty(a.prior) ? nothing : a.prior)
            R._bdd_causal_origin(signatures,expected)
            for key in ("restart_sha256","previous_sha256")
                @test_throws ArgumentError R._bdd_causal_origin(merge(signatures,Dict(key=>"wrong")),expected)
            end
        end
    end
end
end
