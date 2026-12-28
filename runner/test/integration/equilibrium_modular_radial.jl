module EquilibriumModularRadialTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

function card(root,name,shift;options...)
    cfg = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml",
        "model"=>"M5","shift"=>shift,"radial_rule"=>"rational",
        "radial_order"=>4,"radial_nodes"=>32,"radial_rank"=>1,"save_free"=>true)
    for (k,v) in pairs(options)
        cfg[String(k)] = v
    end
    path = joinpath(root,name*".toml")
    open(io->TOML.print(io,cfg;sorted=true),path,"w")
    return path
end

function reseal(root,t)
    R._equilibrium_publish(root,R._modular_seal(t),"modular.toml")
    t["seal_sha256"] = bytes2hex(open(sha256,joinpath(root,"modular.toml")))
    R._equilibrium_publish(root,t)
end

@testset "Радиальная мера и обе прямые опоры в рестарте" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        unused = joinpath(root,"unused")
        check(c;restart=nothing,from=:fresh) = R.run_modular(c,unused;restart,from,check=true)
        for options in ((;radial_rule="other"),(;radial_rank=0),(;radial_nodes=3),
                (;radial_order=33),(;radial_nodes=true),(;offset=true),(;mass_order=2),
                (;accelerator="diagonal"),(;quadrature="adaptive"))
            @test_throws ArgumentError check(card(root,"bad",1;options...))
        end
        c = card(root,"rad0",0;prepare="thermal",steps=1)
        plan = check(c)
        @test plan["plan"]["radial"]["max_real"]==13
        @test !plan["plan"]["radial"]["use_poles"]
        @test plan["environment"]["required_memory_bytes"]==plan["plan"]["required_bytes"]
        @test !ispath(unused)
        z = joinpath(root,"Z")
        a = R.run_modular(c,z)
        @test "radial_fallback" in only(a["checks"])["failures"]
        counts = a["method_usage"]["radial"]
        @test counts["rank_scope"]=="poles" && !counts["primary_node_budget"]
        @test counts["preparation_fallback_rings"]==counts["free_fallback_rings"]==
            counts["saved_fallback_rings"]==a["axes"]["nk"]
        @test a["tail"]==0
        @test !only(a["preparation"])["radial"]["coverage_verified"]
        @test all(r->r["search"]["reason"]=="rank" && r["rule"]["mode"]=="direct",
            only(a["radial_files"])["rings"])
        for options in ((;radial_rank=2),(;radial_rule="gauss"),(;radial_order=6),(;radial_nodes=34))
            @test_throws ArgumentError check(card(root,"changed",1;options...);restart=z)
        end
        for flag in (false,true)
            f = card(root,"field",1;prepare="damped",steps=1,free=2,save_free=flag)
            path = joinpath(root,string(flag))
            t = R.run_modular(f,path;restart=z)
            @test t["physical_validation"]=="pending"
            @test length(t["radial_files"])==(flag ? 2 : 1)
            effort = t["method_usage"]["radial"]
            @test effort["saved_free_steps"]==(flag ? 2 : 1)
            @test effort["free_fallback_rings"]==2*t["axes"]["nk"]
            @test isdir(joinpath(path,"free_1","radial"))==flag
            for name in ("original","control")
                @test isdir(joinpath(path,"radial",name))
                @test t["mode_files"]["used_n"]==t["radial_files"][end][name]["mode_files"]["used_n"]
            end
            repeat = card(root,"replay",1)
            r = R.run_modular(repeat,joinpath(root,"rep"*string(flag));restart=path,from=:used)
            @test r["mode_files"]==t["mode_files"]
            @test r["checks"][1]["radial"]==t["checks"][end]["radial"]
            @test r["radial_files"][1]["rings"]==t["radial_files"][end]["rings"]
            for change in (:node,:weight,:count,:fallback,:claim,:face,:injection)
                u = deepcopy(t)
                record = u["radial_files"][1]
                ring = record["rings"][1]
                change===:node && (ring["rule"]["nodes"][1]*=.9)
                change===:weight && (ring["control"]["weights"][1]*=.9)
                change===:count && (ring["search"]["count"]=1)
                change===:fallback && (ring["rule"]["reason"]="ok")
                change===:claim && (u["checks"][1]["radial"]["coverage_verified"]=true)
                change===:face && (u["radial_faces"][2]*=1.1)
                change===:injection && (record["control"]["mode_files"]["used_n"]["sha256"]="0"^64)
                reseal(path,u)
                @test_throws ArgumentError check(repeat;restart=path)
            end
            reseal(path,t)
            @test check(repeat;restart=path)["process"]=="checked"
        end
        for rule in ("gauss","rational")
            key = "test_"*rule
            c = card(root,key,0;radial_rule=rule,radial_order=8,radial_nodes=64,radial_rank=256)
            path = joinpath(root,key)
            a = R.run_modular(c,path)
            @test a["operator"]["radial_rule"]==rule
            @test a["method_usage"]["radial"]["rank_scope"]==(rule=="gauss" ? "inactive" : "poles")
            @test check(c;restart=path,from=:used)["process"]=="checked"
            @test all(r->r["search"]["maximum_rank"]==a["plan"]["radial"]["rank"],
                only(a["radial_files"])["rings"])
        end
    end
end
end
