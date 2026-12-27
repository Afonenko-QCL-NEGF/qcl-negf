module EquilibriumModularRefinementTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

const LT = R.LinkedCore
digest(file) = bytes2hex(open(sha256,file))

function card(root,name,shift;options...)
    r = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml","model"=>"M5",
        "shift"=>shift,"check_pairs"=>true,"quadrature"=>"adaptive","cell_rule"=>"resonance",
        "cell_level"=>5,"guard_order"=>4,"cell_moments"=>true,"cell_support"=>"refine")
    for (key,value) in pairs(options)
        if isnothing(value)
            delete!(r,String(key))
        else
            r[String(key)] = value
        end
    end
    file = joinpath(root,name*".toml")
    open(io->TOML.print(io,r;sorted=true),file,"w")
    return file
end

# Проверяем все изменения отдельно от печати. Для обмана подписи
# заново записываем оба журнала и контрольные суммы файла и таблицы.
function altered(f,check,dir,t;name="")
    summary,seal = joinpath(dir,"summary.toml"),joinpath(dir,"modular.toml")
    backups = [summary,seal]
    file = isempty(name) ? "" : joinpath(dir,"free_1","cell","pilot_"*name*".bin")
    isempty(name) || push!(backups,file)
    saved = read.(backups)
    u = deepcopy(t)
    try
        f(u,file)
        R._equilibrium_publish(dir,R._modular_seal(u),"modular.toml")
        u["seal_sha256"] = digest(seal)
        R._equilibrium_publish(dir,u)
        @test_throws ArgumentError check(dir)
    finally
        foreach(write,backups,saved)
    end
end

function check_plan(t,ref)
    a,b = t["plan"]["cell"],ref["plan"]["cell"]
    for k in ("request","iteration","operator")
        @test t[k]["cell_support"]=="refine"
    end
    @test a["cell_support"]=="refine"
    @test a["pilot_nodes"]==15 && a["max_real"]==b["max_real"]==81
    z,e,k = map(x->t["plan"][x],("nz","ne","nk"))
    n = 8*(z+1)*e*k*a["pilot_nodes"]
    c = a["candidate_capacity"]
    @test a["pilot_bytes"]==2n+256c+2^21
    @test a["extra_bytes"]==b["extra_bytes"]+a["pilot_bytes"]
    steps = t["iteration"]["steps"]+t["iteration"]["free"]
    logs = steps*(2^14+512a["pilot_nodes"])
    count = get(t["request"],"save_free",false) ? t["iteration"]["free"] : 1
    @test t["plan"]["required_bytes"]-ref["plan"]["required_bytes"]==a["pilot_bytes"]+3logs
    @test t["environment"]["required_disk_bytes"]-ref["environment"]["required_disk_bytes"]==
        count*(n+48c+2^14)+2logs
end

function controls(t)
    z,e,k = map(x->t["plan"][x],("nz","ne","nk"))
    for entry in [t["preparation"];t["checks"]]
        info = entry["cell"]
        data = info["refinement"]
        p = info["panels"]
        r = data["decision"]
        p0 = LT._modular_cell_panels(p["bounds"],p["orders"];max_nodes=31)
        p1 = LT._modular_cell_panels(r["bounds"],r["orders"];max_nodes=31)
        @test !r["coverage_verified"]
        @test info["count"]==r["count"]==p0.max_real==p1.count+count(!iszero,p0.low.nodes)
        @test r["distinct"]==p1.count==info["support"]["combined"]["nodes"]
        @test length(data["limits"])==length(p0.low.nodes)
        @test 0<=data["invalid"]<=(z+1)*e*k
        @test r["changed"]==(r["action"] in ("shrink","redistribute"))
        @test (r["action"]=="invalid")==(data["invalid"]>0)
        @test ("pilot_resolution" in only(info["history"])["failures"])==
            (r["action"] in ("invalid","blocked"))
        if haskey(info,"nodes")
            @test info["nodes"]==p1.high.nodes && info["weights"]==p1.high.weights
        end
    end
    for item in t["cell_files"]
        p = item["pilot"]
        info = t["checks"][item["step"]]["cell"]
        @test p["values"]["shape"]==[z+1,e,k,length(info["refinement"]["limits"])]
        @test p["candidates"]["shape"]==[6,info["panels"]["summary"]["retained"]]
    end
end

@testset "Пробные фазы в основном шаге и возврат из сохранённого состояния" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        opts = (;prepare="damped",steps=1,accelerator="diagonal",free=2,save_free=true)
        a,b = card(root,"new",1;opts...),card(root,"old",1;opts...,cell_support="audit")
        replay = card(root,"used",1;accelerator="diagonal")
        d = joinpath(root,"result")
        check(c,dir=nothing) = R.run_modular(c,joinpath(root,"unused");check=true,restart=dir)
        confirm(dir) = check(replay,dir)
        check_plan(check(a),check(b))
        t = R.run_modular(a,d)
        controls(t)
        @test confirm(d)["process"]=="checked"
        @test_throws ArgumentError check(b,d)
        @test_throws ArgumentError check(card(root,"bad",1;guard_order=10),d)
        @test all(c->c["cell"]["refinement"]["invalid"]>0,t["checks"])
        @test only(t["preparation"])["cell"]["compact"]
        @test t["cell_files"][1]["pilot"]!=t["cell_files"][2]["pilot"]
        again = R.run_modular(replay,joinpath(root,"again");restart=d,from=:used)
        @test again["mode_files"]==t["mode_files"]
        @test only(again["cell_files"])["pilot"]==last(t["cell_files"])["pilot"]
        @test only(again["checks"])["cell"]==last(t["checks"])["cell"]
        for target in ("request","iteration","operator")
            altered(confirm,d,t) do u,file
                u[target]["cell_support"]="audit"
            end
        end
        for key in ("pilot_bytes","pilot_nodes")
            altered(confirm,d,t) do u,file
                u["plan"]["cell"][key]-=1
            end
        end
        for key in ("required_disk_bytes","required_memory_bytes")
            altered(confirm,d,t) do u,file
                u["environment"][key]+=1
            end
        end
        for which in (:gap,:count,:index,:id,:cap,:phase,:missing,:shape,:flag)
            altered(confirm,d,t) do u,file
                info = u["checks"][1]["cell"]
                record = u["cell_files"][1]
                probe = info["refinement"]
                c = first(probe["limits"])
                decision = probe["decision"]
                which===:gap && (probe["gap"]["right"]+=.01)
                which===:count && (decision["count"]-=1)
                which===:index && (decision["index"]=1)
                which===:id && (c["component"]=u["axes"]["nz"]+1)
                which===:cap && (c["cap"]+=.01)
                which===:phase && (decision["bounds"][2]+=.00001)
                which===:missing && delete!(only(u["preparation"])["cell"],"refinement")
                which===:shape && (record["pilot"]["values"]["shape"][4]+=1)
                which===:flag && (decision["coverage_verified"]=true)
            end
        end
        for name in ("values","candidates")
            altered(confirm,d,t;name) do u,file
                meta = u["cell_files"][1]["pilot"][name]
                values = read!(file,Array{Float64}(undef,Tuple(meta["shape"])))
                values[1] = -1.e3
                write(file,values)
                meta["sha256"]=digest(file)
            end
        end
        @test confirm(d)["process"]=="checked"
        reverse = card(root,"reverse",-1;prepare="damped",steps=1,free=2)
        r = R.run_modular(reverse,joinpath(root,"negative");restart=d)
        @test length(r["cell_files"])==1
        controls(r)
    end
end
end
