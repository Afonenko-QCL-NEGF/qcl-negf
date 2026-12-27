module EquilibriumModularAndersonTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

function card(root,name,shift;options...)
    cfg = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml",
        "model"=>"M5","shift"=>shift,"check_pairs"=>true,"accelerator"=>"diagonal")
    for (k,v) in pairs(options)
        cfg[String(k)] = v
    end
    path = joinpath(root,name*".toml")
    open(io->TOML.print(io,cfg;sorted=true),path,"w")
    return path
end

function tamper(check,c,d,t)
    summary,seal = joinpath(d,"summary.toml"),joinpath(d,"modular.toml")
    original = read(summary),read(seal)
    try
        for change in (:iter,:method,:plan,:limit,:dU,:norm,:coeff,:ridge,:size,:nan,:number,:remove)
            u = deepcopy(t)
            entry = last(u["preparation"])
            mix = entry["mixing"]
            j = mix["joint"]
            change===:iter && (u["iteration"]["anderson"]="joint")
            change===:method && delete!(u["request"],"anderson")
            change===:plan && (u["plan"]["anderson"]["log_bytes"]+=1)
            change===:limit && (j["limited"][1]=!j["limited"][1])
            change===:dU && (j["dU"][1]+=1.)
            change===:norm && (j["denominators"][3]+=1.)
            change===:coeff && (mix["coeff"][1]+=.01)
            change===:ridge && (j["ridge"]*=2.)
            change===:size && pop!(j["width"])
            change===:nan && (j["profile"][1]=NaN)
            change===:number && (j["number"]+=.01)
            change===:remove && delete!(first(u["preparation"])["mixing"],"joint")
            R._equilibrium_publish(d,R._modular_seal(u),"modular.toml")
            u["seal_sha256"] = bytes2hex(open(sha256,seal))
            R._equilibrium_publish(d,u)
            @test_throws ArgumentError check(c;restart=d)
        end
    finally
        write(summary,original[1])
        write(seal,original[2])
    end
    @test check(c;restart=d)["process"]=="checked"
end

@testset "План истории, независимый повтор и проверка описи до старта" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        unused = joinpath(root,"unused")
        check(c;restart=nothing) = R.run_modular(c,unused;restart,check=true)
        for (h,a) in ((0,"joint"),(1,"joint_floor"),(3,true),(3,"other"),(3,"fixed"),(25,"joint"))
            @test_throws ArgumentError check(card(root,"bad",0;history=h,anderson=a))
        end
        args = (;prepare="thermal",history=3,steps=5,free=2,save_free=true)
        old = card(root,"old",0;args...)
        ordinary = check(old)
        @test !haskey(ordinary["plan"],"anderson")
        z = joinpath(root,"Z")
        c = card(root,"zero",0;args...,anderson="joint_floor")
        p = check(c)
        @test p["plan"]["anderson"]["method"]=="joint_floor"
        for key in ("required_memory_bytes","required_disk_bytes")
            @test p["environment"][key]>ordinary["environment"][key]
        end
        x = R.run_modular(c,z)
        @test x["plan"]==p["plan"]
        @test 3<=length(x["preparation"])<=5
        for (i,row) in enumerate(x["preparation"])
            j = row["mixing"]["joint"]
            @test j["number"]==row["metrics"]["before"]-1
            @test length(j["width"])==length(row["mixing"]["coeff"])==min(i,3)
            @test length(j["denominators"])==6 && length(j["limited"])==3
            @test length(j["profile"])==length(j["dU"])==x["axes"]["nz"]
        end
        @test !ispath(unused)
        # Состояние общее. Смена подготовки допустима после сброса всей истории.
        f = card(root,"field",1;anderson="joint",prepare="transfer",history=3,steps=4,free=2,save_free=true)
        d = joinpath(root,"F")
        t = R.run_modular(f,d;restart=z)
        @test !any(r->any(r["mixing"]["joint"]["limited"]),t["preparation"])
        @test length(first(t["preparation"])["mixing"]["coeff"])==1
        replay = card(root,"repeat",1)
        b = R.run_modular(replay,joinpath(root,"B");restart=d,from=:used)
        @test b["mode_files"]==t["mode_files"]
        next = R.run_modular(replay,joinpath(root,"C");restart=d,from=:fresh)
        for name in ("n","p","U")
            @test next["mode_files"]["used_"*name]==t["mode_files"]["fresh_"*name]
        end
        @test check(f;restart=z)["process"]=="checked"
        tamper(check,f,z,x)
    end
end
end
