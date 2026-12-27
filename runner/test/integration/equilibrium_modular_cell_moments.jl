module EquilibriumModularCellMomentsTests
using Test, TOML, YAML
using SHA: sha256
using LinearAlgebra: norm
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

const MOMENTS = ("low_m1","low_m2","high_m1","high_m2","low_edge","high_edge",
    "real_L1","real_L2","real_P1","real_P2")
digest(path) = bytes2hex(open(sha256,path))

function card(root,name,shift;moments=true,quadrature="adaptive",options...)
    cfg = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml",
        "model"=>"M5","shift"=>shift,"check_pairs"=>true)
    isnothing(moments) || (cfg["cell_moments"]=moments)
    isnothing(quadrature) || (cfg["quadrature"]=quadrature)
    if quadrature=="adaptive"
        cfg["cell_level"] = 2
        cfg["guard_order"] = 2
    end
    for (k,v) in pairs(options)
        cfg[String(k)] = v
    end
    path = joinpath(root,name*".toml")
    open(io->TOML.print(io,cfg;sorted=true),path,"w")
    return path
end

function check_option(t,on)
    for record in (t["request"],t["operator"],t["iteration"],t["plan"]["cell"])
        @test haskey(record,"cell_moments")==on
        on && @test record["cell_moments"]===true
    end
    @test t["environment"]["required_memory_bytes"]==t["plan"]["required_bytes"]
end

function check_history(row,ne,nk)
    cell = row["cell"]
    @test length(cell["history"])==cell["level"]-1
    for h in cell["history"]
        m = h["moments"]
        @test keys(m)==Set(("m1","m2","edge","nested","shifted"))
        failed = h["failures"]
        for j in 1:2
            x = m["m$j"]
            @test length(x["guard_rings"])==nk
            @test x["kinetic"]==maximum(x["rings"])
            @test x["contour"]==maximum(x["guard_rings"])
            @test ("contour_m$j" in failed)==(x["contour"]>1.e-5)
            @test ("moment_$j" in failed)==(x["kinetic"]+x["contour"]>1.e-3)
        end
        edge = m["edge"]
        @test edge["low_height"]>edge["high_height"]>0
        @test edge["risk"]==maximum(edge["rings"])
        @test ("edge_risk" in failed)==(edge["risk"]>1.e-3)
        for key in ("m1","m2","edge")
            r,p = m[key]["rings"],m[key]["peak"]
            @test length(r)==nk && all(x->0<=x<Inf,r)
            @test 1<=p["e"]<=ne && 1<=p["k"]<=nk && 0<=p["value"]<=r[p["k"]]
        end
        for name in ("nested","shifted")
            @test keys(m[name])==Set(("L1","P1","L2","P2"))
            @test all(x->0<=x<Inf,values(m[name]))
            @test ("kinetic_"*name in failed)==(maximum(values(m[name]))>1.e-3)
        end
    end
end

function read_block(area,name,meta,T,dims)
    file = joinpath(area,name*".bin")
    @test meta["shape"]==collect(dims) && meta["element"]==string(T)
    @test digest(file)==meta["sha256"] && filesize(file)==sizeof(T)*prod(dims)
    data = read!(file,Array{T}(undef,dims))
    @test all(isfinite,data)
    return data
end

# Прямой пересчёт из файлов в порядке (E,k). Норма берётся отдельно
# на каждом центре, поэтому знаки соседних ошибок не компенсируются.
function check_table(table,err)
    @test vec(sum(err;dims=1))≈table["rings"] rtol=2.e-12 atol=1.e-14
    p = table["peak"]
    @test err[p["e"],p["k"]]≈p["value"] rtol=2.e-12 atol=1.e-14
    @test maximum(err)≈p["value"] rtol=2.e-12 atol=1.e-14
end

function check_arrays(base,record,main,cell,a)
    area = joinpath(base,"cell")
    nz,ne,nk = a["nz"],a["ne"],a["nk"]
    dims = (nz,nz,ne,nk)
    files = record["moments"]
    @test keys(files)==Set(MOMENTS)
    read_moment(name) = endswith(name,"edge") ?
        read_block(area,name,files[name],Float64,(ne,nk)) :
        read_block(area,name,files[name],ComplexF64,dims)
    data = Dict(k=>read_moment(k) for k in MOMENTS)
    m = last(cell["history"])["moments"]
    scale = cell["guard"]["scale"]
    @test all(>=(0),data["low_edge"]) && all(>=(0),data["high_edge"])
    check_table(m["edge"],2 .* data["high_edge"] ./ scale)
    errors(X) = [norm(view(X,:,:,e,k))/scale for e in 1:ne,k in 1:nk]
    for j in 1:2
        lo,hi = data["low_m$j"],data["high_m$j"]
        L,P = data["real_L$j"],data["real_P$j"]
        check_table(m["m$j"],errors(L+P-hi))
        @test vec(sum(errors(hi-lo);dims=1))≈m["m$j"]["guard_rings"] rtol=2.e-12 atol=1.e-14

        # Множитель ΔE/(2π) уже входит в матрицы. Профили фаз используют
        # ту же меру спина и колец с нормировкой на донорный лист.
        profile = zeros(nz)
        for k in 1:nk,e in 1:ne,z in 1:nz
            profile[z] += a["wk"][k]*real(L[z,z,e,k])
        end
        profile .*= a["spin"]/a["target_dimless"]
        direct = sum(r["weight"]*(2*r["phase"])^j .* r["profile"] for r in cell["rows"])
        @test profile≈direct rtol=2.e-11 atol=2.e-12
    end

    # При трёх узлах ±φ и 0 предыдущий уровень имеет нулевые моменты.
    # M₂ обеих кинетик также восстанавливается из среднего и центра.
    if cell["level"]==2
        h = a["step"]/(2π)
        @test length(cell["nodes"])==3 && iszero(cell["nodes"][2])
        for name in ("L","P")
            mean = read_block(base,name,main[name],ComplexF64,dims)
            zero_phase = read_block(joinpath(area,"centres"),name,record["mode_files"][name],
                ComplexF64,dims)
            expected = h*(2*cell["nodes"][3])^2 .* (mean.-cell["weights"][2].*zero_phase)
            @test data["real_"*name*"2"]≈expected rtol=2.e-11 atol=2.e-13
            for j in 1:2
                key = name*string(j)
                nested = maximum(sum(errors(data["real_"*key]);dims=1))
                @test m["nested"][key]≈nested rtol=2.e-12 atol=1.e-14
            end
        end
    end
end

function verify(root,t)
    check_option(t,true)
    @test t["process"]=="completed" && t["physical_validation"]=="pending"
    @test t["seal_sha256"]==digest(joinpath(root,"modular.toml"))
    @test t["cell_files"]==TOML.parsefile(joinpath(root,"summary.toml"))["cell_files"]
    a = t["axes"]
    @test all(x->minimum(abs,a["faces_nm"].-x)<=t["passport"]["tolerance_nm"],
        t["passport"]["required_faces_nm"])
    for series in ("preparation","checks"),row in t[series]
        check_history(row,a["ne"],a["nk"])
    end
    free = t["iteration"]["free"]
    saved = get(t["request"],"save_free",false)
    @test length(t["cell_files"])==(saved ? free : 1)
    for (i,rec) in zip(saved ? (1:free) : (free:free),t["cell_files"])
        @test rec["step"]==i
        path = i==free ? root : joinpath(root,"free_"*string(i))
        main = i==free ? t["mode_files"] : t["free_files"][i]
        check_arrays(path,rec,main,t["checks"][i]["cell"],a)
    end
end

function tamper(check,c,d,t)
    for (i,key) in enumerate(MOMENTS)
        base = isodd(i) ? joinpath(d,"free_1") : d
        file = joinpath(base,"cell",key*".bin")
        original = read(file)
        try
            changed = copy(original)
            changed[end] ⊻= 0x01
            write(file,changed)
            @test_throws ArgumentError check(c;restart=d,from=:used)
        finally
            write(file,original)
        end
    end
    # При новой подписи остаётся проверка содержания описи и истории.
    summary,seal = joinpath(d,"summary.toml"),joinpath(d,"modular.toml")
    original = read(summary),read(seal)
    try
        for change in (:sum,:edge,:prep,:option,:plan,:count,:shape)
            u = deepcopy(t)
            info = last(u["checks"])["cell"]["history"][end]["moments"]
            files = first(u["cell_files"])["moments"]
            change===:sum && (info["m1"]["rings"][1]=info["m1"]["kinetic"]+1.)
            change===:edge && (info["edge"]["risk"]+=1.)
            change===:prep && pop!(first(u["preparation"])["cell"]["history"][1],"moments")
            change===:option && (u["iteration"]["cell_moments"]=false)
            change===:plan && pop!(u["plan"]["cell"],"cell_moments")
            change===:count && pop!(files,"real_P1")
            change===:shape && reverse!(files["low_edge"]["shape"])
            R._equilibrium_publish(d,R._modular_seal(u),"modular.toml")
            u["seal_sha256"] = digest(seal)
            R._equilibrium_publish(d,u)
            @test_throws ArgumentError check(c;restart=d)
        end
    finally
        write(summary,original[1])
        write(seal,original[2])
    end
    @test check(c;restart=d)["process"]=="checked"
end

@testset "Первые два момента, обе кинетики и края в адаптивном рестарте" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        unused = joinpath(root,"unused")
        check(c;restart=nothing,from=:fresh) = R.run_modular(c,unused;restart,from,check=true)
        for options in ((;moments=false),(;moments=1),(;moments="true"),
                (;quadrature=nothing),(;quadrature="centres"),(;dispersion="truncated"),
                (;offgrid=3),(;radial_rule="gauss"),(;mass_order=2),(;offset=true))
            @test_throws ArgumentError check(card(root,"bad",1;options...))
        end
        thermal = (;prepare="thermal",steps=1,accelerator="diagonal")
        old_card = card(root,"plain",0;moments=nothing,thermal...)
        cold = card(root,"zero",0;thermal...)
        old_plan,plan = check(old_card),check(cold)
        check_option(old_plan,false)
        check_option(plan,true)
        for key in ("required_memory_bytes","required_disk_bytes")
            @test plan["environment"][key]>old_plan["environment"][key]
        end
        @test !ispath(unused)
        plain,z = joinpath(root,"old"),joinpath(root,"Z")
        old = R.run_modular(old_card,plain)
        check_option(old,false)
        @test !haskey(only(old["cell_files"]),"moments")
        @test !haskey(only(old["checks"])["cell"]["history"][1],"moments")
        @test Set(readdir(joinpath(plain,"cell")))==Set(("centres","low.bin","high.bin"))
        a = R.run_modular(cold,z)
        verify(z,a)
        @test only(a["preparation"])["cell"]["compact"]
        @test a["mode_files"]==old["mode_files"]
        @test_throws ArgumentError check(cold;restart=plain)
        @test_throws ArgumentError check(old_card;restart=z)

        field = card(root,"field",1;prepare="damped",steps=1,free=2,save_free=true)
        d = joinpath(root,"F")
        t = R.run_modular(field,d;restart=z,from=:fresh)
        verify(d,t)
        @test !only(t["preparation"])["cell"]["compact"]
        replay = card(root,"replay",1)
        r = R.run_modular(replay,joinpath(root,"R");restart=d,from=:used)
        @test r["mode_files"]==t["mode_files"]
        @test only(r["checks"])["cell"]==last(t["checks"])["cell"]
        @test only(r["cell_files"])["moments"]==last(t["cell_files"])["moments"]
        tamper(check,replay,d,t)
        edge = card(root,"edge",-2;cell_rule="edge_cubic",cell_level=3,free=2)
        e = joinpath(root,"E")
        verify(e,R.run_modular(edge,e))
        @test !ispath(joinpath(e,"free_1"))
        @test check(edge;restart=e,from=:used)["process"]=="checked"
        @test !ispath(unused)
    end
end
end
