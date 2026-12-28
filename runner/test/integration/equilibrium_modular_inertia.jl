module EquilibriumModularInertiaTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

function card(root,name,shift;rule="gauss",inertia=true,options...)
    cfg = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml",
        "model"=>"M5","shift"=>shift,"check_pairs"=>true)
    if !isnothing(rule)
        cfg["radial_rule"] = rule
        cfg["radial_order"] = 2
        cfg["radial_nodes"] = 16
        cfg["radial_rank"] = 1
    end
    isnothing(inertia) || (cfg["radial_inertia"]=inertia)
    for (k,v) in pairs(options)
        cfg[String(k)] = v
    end
    path = joinpath(root,name*".toml")
    open(io->TOML.print(io,cfg;sorted=true),path,"w")
    return path
end

digest(path) = bytes2hex(open(sha256,path))

function verify_plan(t)
    p = t["plan"]
    plan = p["radial"]
    @test all(k->t[k]["radial_inertia"]===true,("request","operator","iteration"))
    @test plan["radial_inertia"]===true && plan["inertia_bytes"]>0
    @test plan["classes"]==p["classes"]==(iszero(t["shift"]) ? p["ne"] : abs(t["shift"]))
    @test plan["subdivided_order"]==4*plan["radial_order"]
    @test plan["control_order"]==2*plan["radial_order"]
    @test plan["extra_bytes"]>=plan["inertia_bytes"]
    @test p["required_bytes"]==t["environment"]["required_memory_bytes"]
    # Для БДД ранг выше единицы ограничивает поиск комплексных полюсов.
    # Блочная диагностика инерции доступна и при таком бюджете.
    @test plan["radial_rank"]==1 && !plan["use_poles"]
    @test plan["max_real"]==1+plan["radial_order"]+plan["control_order"]+plan["subdivided_order"]
end

# Проверяем каждую половину в её собственной координате по t=(k L₀)².
# Совпадения полной массы или порядка для целого кольца недостаточно.
function check_halves(rule,lo,hi,n)
    x,w = rule["nodes"],rule["weights"]
    @test length(x)==length(w)==4n
    @test all(>(0),diff(x)) && all(>(0),w)
    for j in 0:1
        rows = (1:2n) .+ j*2n
        y = 2 .* (x[rows].-lo)./(hi-lo) .- j
        @test 0<first(y)<last(y)<1
        @test all(m->abs(sum(w[rows].*y.^m)-.5/(m+1))<=2.e-13,0:4n-1)
    end
end

function check_counts(t,record,summary)
    p = t["plan"]
    faces = t["radial_faces"]
    d = p["classes"]
    @test length(record["rings"])==p["nk"]
    @test summary["classes"]==p["nk"]*d
    ambiguous = finite = hits = poles = 0
    for (k,ring) in enumerate(record["rings"])
        check_halves(ring["subdivided"],faces[k],faces[k+1],p["radial"]["radial_order"])
        @test length(ring["inertia"])==d
        for (r,v) in enumerate(ring["inertia"])
            @test v["zero"] isa Bool && v["reason"]!="rank"
            finite += !v["zero"]
            if v["reason"]=="ok"
                periods = p["periods"]+fld(p["ne"]-r,d)
                @test 0<=v["high"]<=v["low"]<=p["nz"]*periods
                @test v["count"]==v["low"]-v["high"]
                hits += v["count"]>0
                poles += v["count"]
            else
                ambiguous += 1
                @test v["low"]==v["high"]==v["count"]== -1
            end
        end
    end
    @test summary["ambiguous"]==ambiguous
    @test summary["finite_width"]==finite>0
    @test summary["hits"]==hits && summary["poles"]==poles
end

function read_block(root,name,meta)
    path = joinpath(root,name*".bin")
    T = meta["element"]=="ComplexF64" ? ComplexF64 : Float64
    @test meta["element"]==string(T) && digest(path)==meta["sha256"]
    @test filesize(path)==prod(meta["shape"])*sizeof(T)
    v = read!(path,Array{T}(undef,Tuple(meta["shape"])))
    @test all(isfinite,v)
    return v
end

# Независимо читаем вклад составного правила. Разность измеряется по
# модулю до сложения по энергии и кольцам, для тока на каждой грани.
function check_comparison(root,a,main,row,ref)
    area = joinpath(root,"radial","subdivided")
    files = ref["mode_files"]
    @test length(files)==12 && keys(files)==keys(main)
    @test all(k->files[k]==main[k],("used_n","used_p","used_U"))
    @test Set(readdir(area))==Set(k*".bin" for k in keys(files))
    data = Dict(k=>read_block(area,k,v) for (k,v) in files)
    L = read_block(root,"L",main["L"])
    J = read_block(root,"face_current",main["face_current"])
    n = a["nz"]
    profile,current = zeros(n),zeros(n+1)
    gap,flow = 0.,zeros(n+1)
    for k in 1:a["nk"],e in 1:a["ne"]
        w = a["spin"]*a["wk"][k]*a["step"]/(2π)
        for z in 1:n
            v = real(data["L"][z,z,e,k])
            profile[z] += w*v/a["target_dimless"]
            gap += w*abs(v-real(L[z,z,e,k]))/a["target_dimless"]
        end
        face = view(data["face_current"],:,e,k)
        current .+= (w*a["current_scale"]).*face
        flow .+= (w*a["current_scale"]).*abs.(face.-view(J,:,e,k))
    end
    @test profile≈data["profile"] rtol=2.e-12
    @test current≈data["current"] rtol=2.e-12 atol=1.e-6
    @test ref["metrics"]["I"]≈sum(profile) rtol=2.e-12
    r = row["radial"]
    change = r["inertia"]["change"]
    @test keys(change)==keys(r["change"])
    @test change["profile"]≈gap rtol=2.e-12 atol=2.e-14
    @test change["current"]≈maximum(flow) rtol=2.e-12 atol=1.e-8
    powers = ("used","fresh","field_plus_used","field_plus_fresh","energy_continuity","seam_power")
    @test change["power"]==maximum(abs(ref["metrics"][k]-row["metrics"][k]) for k in powers)
end

function verify(root,t)
    verify_plan(t)
    @test t["process"]=="completed" && t["physical_validation"]=="pending"
    @test t["seal_sha256"]==digest(joinpath(root,"modular.toml"))
    @test t["radial_files"]==TOML.parsefile(joinpath(root,"summary.toml"))["radial_files"]
    a,p = t["axes"],t["plan"]
    @test diff(t["radial_faces"])≈4π.*a["wk"] rtol=32eps()
    @test all(x->minimum(abs,a["faces_nm"].-x)<=t["passport"]["tolerance_nm"],
        t["passport"]["required_faces_nm"])
    for row in t["preparation"]
        r = row["radial"]
        @test r["inertia"]["classes"]==a["nk"]*p["classes"]
        @test keys(r["inertia"]["change"])==keys(r["change"])
        @test r["evaluations"]==p["radial"]["max_real"]-1
    end
    free = t["iteration"]["free"]
    saved = get(t["request"],"save_free",false)
    @test length(t["radial_files"])==(saved ? free : 1)
    @test all(r->haskey(r["radial"],"inertia"),t["checks"])
    for (i,record) in zip(saved ? (1:free) : (free:free),t["radial_files"])
        step = i==free ? root : joinpath(root,"free_"*string(i))
        main = i==free ? t["mode_files"] : t["free_files"][i]
        row = t["checks"][i]
        r = row["radial"]
        @test record["step"]==i && r["evaluations"]==p["radial"]["max_real"]
        @test r["coverage_verified"]===false
        @test all(k->haskey(record,k),("original","control","subdivided"))
        check_counts(t,record,r["inertia"])
        check_comparison(step,a,main,row,record["subdivided"])
    end
end

# Подмены метаданных сохраняют внешнюю подпись согласованной с TOML.
# Веса меняем с сохранением положительности и полной массы полукольца.
function tamper(check,c,d,t)
    summary,seal = joinpath(d,"summary.toml"),joinpath(d,"modular.toml")
    original = read(summary),read(seal)
    try
        for change in (:count,:hits,:length,:node,:weights,:order,:plan)
            u = deepcopy(t)
            record = first(u["radial_files"])
            ring = first(record["rings"])
            row = u["checks"][record["step"]]["radial"]["inertia"]
            x,w = ring["subdivided"]["nodes"],ring["subdivided"]["weights"]
            change===:count && (ring["inertia"][1]["count"]+=1)
            change===:hits && (row["hits"]+=1)
            change===:length && pop!(ring["inertia"])
            change===:node && (x[1]=(x[1]+x[2])/2)
            if change===:weights
                delta = w[1]/4
                w[1] -= delta
                w[2] += delta
            end
            change===:order && pop!(x)
            change===:plan && (u["plan"]["radial"]["classes"]+=1)
            R._equilibrium_publish(d,R._modular_seal(u),"modular.toml")
            u["seal_sha256"] = digest(seal)
            R._equilibrium_publish(d,u)
            @test_throws ArgumentError check(c;restart=d)
        end
    finally
        write(summary,original[1])
        write(seal,original[2])
    end
    for (base,key) in ((joinpath(d,"free_1"),"G"),(d,"fresh_p"))
        path = joinpath(base,"radial","subdivided",key*".bin")
        bytes = read(path)
        try
            bad = copy(bytes)
            bad[1] ⊻= 0x01
            write(path,bad)
            @test_throws ArgumentError check(c;restart=d,from=:used)
        finally
            write(path,bytes)
        end
    end
    @test check(c;restart=d)["process"]=="checked"
end

@testset "Инерция по классам энергии и составная проверка в рестарте" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        unused = joinpath(root,"unused")
        check(c;restart=nothing,from=:fresh) = R.run_modular(c,unused;restart,from,check=true)
        for options in ((;rule=nothing),(;rule="original"),(;inertia=1),(;inertia="true"),
                (;quadrature="adaptive"),(;offgrid=3),(;mass_order=2),(;offset=true),
                (;accelerator="diagonal"))
            @test_throws ArgumentError check(card(root,"bad",1;options...))
        end
        plain = card(root,"plain",0;inertia=nothing)
        enabled = card(root,"zero",0)
        old_plan,plan = check(plain),check(enabled)
        verify_plan(plan)
        @test plan["plan"]["required_bytes"]>old_plan["plan"]["required_bytes"]
        @test !ispath(unused)
        old_path,z = joinpath(root,"regular"),joinpath(root,"Z")
        old = R.run_modular(plain,old_path)
        a = R.run_modular(enabled,z)
        verify(z,a)
        @test a["method_usage"]["radial"]["rank_scope"]=="inactive"
        @test old["mode_files"]==a["mode_files"]
        @test all(k->!haskey(old[k],"radial_inertia"),("request","operator","iteration"))
        @test !haskey(old["plan"]["radial"],"radial_inertia")
        @test !haskey(only(old["checks"])["radial"],"inertia")
        @test !haskey(only(old["radial_files"]),"subdivided")
        @test all(r->!haskey(r,"inertia") && !haskey(r,"subdivided"),only(old["radial_files"])["rings"])
        @test !ispath(joinpath(old_path,"radial","subdivided"))
        @test_throws ArgumentError check(enabled;restart=old_path)
        @test_throws ArgumentError check(plain;restart=z)

        for (rule,shift,save) in (("gauss",2,true),("rational",-3,false))
            c = card(root,"field",shift;rule,free=2,save_free=save,
                prepare=save ? "damped" : "none",steps=Int(save))
            path = joinpath(root,rule)
            t = R.run_modular(c,path;restart=save ? z : nothing)
            verify(path,t)
            @test t["method_usage"]["radial"]["rank_scope"]==(rule=="gauss" ? "inactive" : "poles")
            @test isdir(joinpath(path,"free_1","radial","subdivided"))==save
            @test length(t["preparation"])==Int(save)
            replay = card(root,"repeat",shift;rule)
            r = R.run_modular(replay,joinpath(root,"repeat_"*rule);restart=path,from=:used)
            @test t["mode_files"]==r["mode_files"]
            @test t["checks"][end]["radial"]==only(r["checks"])["radial"]
            for key in ("rings","original","control","subdivided")
                @test t["radial_files"][end][key]==only(r["radial_files"])[key]
            end
            save && tamper(check,replay,path,t)
        end
        @test !ispath(unused)
    end
end
end
