module EquilibriumModularResonanceTests
using Test, TOML, YAML
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

function card(root,name,shift;rule="resonance",level=5,moments=true,options...)
    r = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml","model"=>"M5",
        "shift"=>shift,"check_pairs"=>true,"quadrature"=>"adaptive","cell_rule"=>rule,
        "cell_level"=>level,"guard_order"=>3)
    isnothing(moments) || (r["cell_moments"]=moments)
    for (k,v) in pairs(options)
        r[String(k)] = v
    end
    path = joinpath(root,name*".toml")
    open(io->TOML.print(io,r;sorted=true),path,"w")
    return path
end

function check_record(row,t,free)
    info = row["cell"]
    h = only(info["history"])
    p = info["panels"]
    plan = t["plan"]["cell"]
    @test info["level"]==h["level"]==plan["level"]
    @test p["distinct"]<=info["count"]==h["count"]<=plan["max_real"]
    @test !info["coverage_verified"]
    @test sum(p["orders"])+length(p["orders"])==plan["max_nodes"]+1
    @test length(p["bounds"])==length(p["orders"])+1
    @test all(>(0),diff(p["bounds"]))
    s = p["summary"]
    @test s["cells"]==t["axes"]["ne"]*t["axes"]["nk"]
    @test s["count"]==s["retained"]+s["dropped"]
    @test s["retained"]<=plan["candidate_capacity"]
    @test ("panel_resolution" in h["failures"])==(s["status"]!=0 || p["reason"]!="planned")
    if free
        @test length(info["nodes"])==length(info["weights"])==sum(p["orders"])
        @test all(>(0.),info["weights"]) && sum(info["weights"])≈1.
        @test [r["phase"] for r in info["rows"]]==info["nodes"]
        @test [r["weight"] for r in info["rows"]]==info["weights"]
        @test ("quadrature" in row["failures"])==!isempty(h["failures"])
    else
        @test !haskey(info,"rows") && !haskey(info,"weights")
    end
end

@testset "Панели по моментам в рабочем цикле и при рестарте" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        dry = joinpath(root,"unused")
        check(c;restart=nothing) = R.run_modular(c,dry;restart,check=true)
        for args in ((;level=4),(;level=9),(;moments=nothing),(;moments=false),
                (;quadrature="centres"),(;accelerator="block"),(;offset=true),(;offgrid=7))
            @test_throws ArgumentError check(card(root,"bad",0;args...))
        end
        init = (;prepare="thermal",steps=1,accelerator="diagonal")
        zero = card(root,"zero",0;init...)
        plain = card(root,"plain",0;rule="fejer2",init...)
        old,plan = check(plain),check(zero)
        for k in ("iteration","operator","request")
            @test plan[k]["cell_rule"]=="resonance" && plan[k]["cell_moments"]
        end
        cell = plan["plan"]["cell"]
        @test cell["rule"]=="resonance" && cell["max_nodes"]==31 && cell["max_real"]==81
        a,b = plan["environment"],old["environment"]
        @test a["required_memory_bytes"]-b["required_memory_bytes"]==cell["candidate_bytes"]+6*32768
        @test a["required_disk_bytes"]-b["required_disk_bytes"]==4*32768
        @test !ispath(dry)
        z = joinpath(root,"Z")
        a0 = R.run_modular(zero,z)
        check_record(only(a0["preparation"]),a0,false)
        check_record(only(a0["checks"]),a0,true)
        @test only(a0["preparation"])["cell"]["compact"]
        @test check(zero;restart=z)["process"]=="checked"
        @test_throws ArgumentError check(plain;restart=z)
        @test_throws ArgumentError check(card(root,"other",1;level=6);restart=z)

        field = card(root,"field",1;prepare="damped",steps=1,save_free=true,free=2)
        d = joinpath(root,"F")
        t = R.run_modular(field,d;restart=z,from=:fresh)
        check_record(only(t["preparation"]),t,false)
        for r in t["checks"]
            check_record(r,t,true)
        end
        @test length(t["cell_files"])==2
        @test check(field;restart=d)["process"]=="checked"
        repeat = card(root,"repeat",1)
        replay = R.run_modular(repeat,joinpath(root,"P");restart=d,from=:used)
        @test replay["mode_files"]==t["mode_files"]
        @test only(replay["checks"])["cell"]==last(t["checks"])["cell"]
        @test only(replay["cell_files"])["moments"]==last(t["cell_files"])["moments"]
        for key in ("panels","nodes","weights","history","count")
            changed = deepcopy(t)
            c = last(changed["checks"])["cell"]
            key=="panels" && pop!(c,key)
            key=="nodes" && (c[key][1]=nextfloat(c[key][1]))
            key=="weights" && (c[key][1]=nextfloat(c[key][1]))
            key=="history" && push!(c[key],first(c[key]))
            key=="count" && (c[key]+=1)
            @test_throws ArgumentError R._modular_check_cells(d,changed)
        end
        @test !ispath(dry)
    end
end
end
