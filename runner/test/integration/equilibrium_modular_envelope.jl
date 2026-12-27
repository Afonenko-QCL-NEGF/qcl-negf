module EquilibriumModularEnvelopeTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

const LT = R.LinkedCore
const EXTREMA = ("high_min","high_max","union_min","union_max")
const SIGNALS = ("support_invalid","support_gap","support_mass")
digest(file) = bytes2hex(open(sha256,file))
without(d,key) = filter(p->first(p)!=key,d)

function card(root,name,shift;options...)
    r = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml","model"=>"M5",
        "shift"=>shift,"check_pairs"=>true,"quadrature"=>"adaptive","cell_rule"=>"resonance",
        "cell_level"=>5,"guard_order"=>4,"cell_moments"=>true,"cell_support"=>"audit")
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

function check_plan(t,old)
    for k in ("request","iteration","operator")
        @test t[k]["cell_support"]=="audit" && without(t[k],"cell_support")==old[k]
    end
    p,it = t["plan"],t["iteration"]
    a,b = p["cell"],old["plan"]["cell"]
    components = (p["nz"]+1)*p["ne"]*p["nk"]
    steps = it["steps"]+it["free"]
    copies = get(t["request"],"save_free",false) ? it["free"] : 1
    support = 64components+2^20
    disk = copies*(32components+2^14)+steps*2^15
    @test a["cell_support"]=="audit" && a["support_bytes"]==support
    @test a["extra_bytes"]==b["extra_bytes"]+support
    @test !haskey(b,"cell_support") && !haskey(b,"support_bytes")
    @test all(k->k=="extra_bytes" || a[k]==b[k],keys(b))
    @test p["required_bytes"]==old["plan"]["required_bytes"]+support+3steps*2^14
    @test t["environment"]["required_memory_bytes"]==p["required_bytes"]
    @test t["environment"]["required_disk_bytes"]==old["environment"]["required_disk_bytes"]+disk
end

# Разметка и число обращений заданы прежним правилом. Аудит может
# добавить только причины отказа. Поле coverage_verified всегда ложно.
function check_row(row,p,free)
    c = row["cell"]
    panels,h,s = c["panels"],only(c["history"]),c["support"]
    split = LT._modular_cell_panels(panels["bounds"],panels["orders"];max_nodes=p["cell"]["max_nodes"])
    nodes = sort!(unique([iszero(v) ? 0. : v for v in [0.;split.high.nodes;split.shifted.nodes]]))
    combined = (;nodes,weights=fill(1/length(nodes),length(nodes)))
    @test c["coverage_verified"]===false && !haskey(h,"support")
    @test h["count"]==c["count"]==split.max_real<=p["cell"]["max_real"]
    @test keys(s)==Set(("high","combined"))
    @test s["high"]["nodes"]==length(split.high.nodes)
    @test s["combined"]["nodes"]==length(nodes)==split.count==panels["distinct"]
    @test c["count"]==length(nodes)+count(!iszero,split.low.nodes)
    n = (p["nz"]+1)*p["ne"]*p["nk"]
    for part in values(s)
        @test part["components"]==n && part["coverage_verified"]===false
        for key in ("invalid_low","invalid_high","invalid_values","gaps","unreachable")
            @test part[key] isa Int && 0<=part[key]<=n
        end
        for (name,count) in (("gap","gaps"),("mass","unreachable"))
            point = part[name]
            @test 1<=point["e"]<=p["ne"] && 1<=point["k"]<=p["nk"] && 0<=point["component"]<=p["nz"]
            @test point["flag"]===(part[count]>0) && point["uncertainty"]>=0.
            if point["flag"]
                @test point["value"]>point["uncertainty"] && point["lower"]>0
            else
                @test point["e"]==point["k"]==point["component"]==1 && iszero(point["lower"])
            end
        end
    end
    expected = String[]
    if !iszero(panels["summary"]["status"]) || panels["reason"]!="planned"
        push!(expected,"panel_resolution")
    end
    any(r->r["invalid_low"]+r["invalid_high"]+r["invalid_values"]>0,values(s)) && push!(expected,SIGNALS[1])
    any(r->r["gaps"]>0,values(s)) && push!(expected,SIGNALS[2])
    any(r->r["unreachable"]>0,values(s)) && push!(expected,SIGNALS[3])
    @test filter(in(("panel_resolution",SIGNALS...)),h["failures"])==expected
    @test h["failures"][end-length(expected)+1:end]==expected
    @test c["reason"]==(isempty(h["failures"]) ? "consistent" : "level_limit")
    if free
        @test c["compact"]===false && c["nodes"]==split.high.nodes && c["weights"]==split.high.weights
        @test ("quadrature" in c["gates"])==("quadrature" in row["failures"])==(!isempty(h["failures"]))
    else
        @test !haskey(c,"rows") && !haskey(c,"nodes") && !haskey(c,"weights")
    end
    return (;high=split.high,combined)
end

function read_block(base,key,item,T,dims)
    path = joinpath(base,key*".bin")
    @test item==Dict("shape"=>collect(dims),"element"=>string(T),"sha256"=>digest(path))
    @test filesize(path)==sizeof(T)*prod(dims)
    A = read!(path,Array{T}(undef,dims))
    @test all(isfinite,A)
    return A
end

# Применяем скалярную проверку к каждой тройке прямо из файлов.
# Сводную операцию восстановления Runner здесь не вызываем.
function scalar(arc,z,e,k)
    pick(A) = z==0 ? foldl(+, (real(A[j,j,e,k]) for j in axes(A,1));init=0.) : real(A[z,z,e,k])
    return (;mass=pick(arc.mass),m1=pick(arc.m1),m2=pick(arc.m2))
end

function summary_from_files(low,high,scale,rule,lo,hi)
    plan = LT.linked_modular_cell_support_plan(rule)
    invalid_low = invalid_high = invalid_values = gaps = unreachable = 0
    gap = mass = nothing
    nc,ne,nk = size(lo)
    for k in 1:nk, e in 1:ne, i in 1:nc
        z = i==nc ? 0 : i
        limits = (;minimum=lo[i,e,k],maximum=hi[i,e,k])
        a = LT.linked_modular_cell_support(scalar(low,z,e,k),scalar(high,z,e,k),plan,limits;scale,component=z)
        invalid_low += a.invalid_low
        invalid_high += a.invalid_high
        invalid_values += a.invalid_values
        gaps += a.gap.flag
        unreachable += a.mass.flag
        if isnothing(gap) || a.gap.flag && (!gap.flag || a.gap.lower>gap.lower)
            gap = (;e,k,a.gap...)
        end
        if isnothing(mass) || a.mass.flag && (!mass.flag || a.mass.lower>mass.lower)
            mass = (;e,k,a.mass...)
        end
    end
    return R._equilibrium_plain((;nodes=length(rule.nodes),components=length(lo),invalid_low,
        invalid_high,invalid_values,gaps,unreachable,gap,mass,coverage_verified=false))
end

function spectrum(base,files,dims,step)
    L = read_block(base,"L",files["L"],ComplexF64,dims)
    P = read_block(base,"P",files["P"],ComplexF64,dims)
    nz,_,ne,nk = dims
    y = zeros(nz+1,ne,nk)
    for k in 1:nk,e in 1:ne,z in 1:nz
        y[z,e,k] = real(L[z,z,e,k]+P[z,z,e,k])*step/(2π)
        y[end,e,k] += y[z,e,k]
    end
    return y
end

function check_saved(base,entry,main,c,a,rules)
    area = joinpath(base,"cell")
    centre = joinpath(area,"centres")
    nz,ne,nk = a["nz"],a["ne"],a["nk"]
    dims = (nz,nz,ne,nk)
    @test all(key->main[key]==entry["mode_files"][key],("used_n","used_p","used_U"))
    @test keys(entry["support"])==Set(EXTREMA)
    @test length(entry["moments"])==10 && length(entry["mode_files"])==length(main)==12
    for (folder,files) in ((base,main),(centre,entry["mode_files"]),(area,entry["moments"]))
        for (name,item) in files
            @test digest(joinpath(folder,name*".bin"))==item["sha256"]
        end
    end
    arrays = Dict(key=>read_block(area,key,entry["support"][key],Float64,(nz+1,ne,nk)) for key in EXTREMA)
    read_moment(key) = read_block(area,key,entry["moments"][key],ComplexF64,dims)
    arc(key) = (;mass=read_block(area,key,entry[key],ComplexF64,dims),
        m1=read_moment(key*"_m1"),m2=read_moment(key*"_m2"))
    low,high = arc("low"),arc("high")
    scale = c["guard"]["scale"]
    @test all(arrays["union_min"].<=arrays["high_min"])
    @test all(arrays["high_max"].<=arrays["union_max"])
    # У среднего по основной мере и у центра одна нормировка ΔE/(2π).
    # Центр может отсутствовать среди узлов основной меры.
    average = spectrum(base,main,dims,a["step"])
    direct = spectrum(centre,entry["mode_files"],dims,a["step"])
    for (name,prefix,rule,target) in (("high","high",rules.high,average),
            ("combined","union",rules.combined,direct))
        lo,hi = arrays[prefix*"_min"],arrays[prefix*"_max"]
        tol = 512eps()*max(1.,maximum(abs,lo),maximum(abs,hi))
        @test all(lo.<=hi) && all(lo.<=target.+tol) && all(target.<=hi.+tol)
        # У следа экстремум берётся после суммы при фиксированной фазе.
        @test all(sum(lo[1:nz,:,:];dims=1).<=lo[end:end,:,:].+tol)
        @test all(hi[end:end,:,:].<=sum(hi[1:nz,:,:];dims=1).+tol)
        @test c["support"][name]==summary_from_files(low,high,scale,rule,lo,hi)
    end
end

function verify(root,t)
    @test t["process"]=="completed" && t["diagnostic_only"] && t["physical_validation"]=="pending"
    @test t["seal_sha256"]==digest(joinpath(root,"modular.toml"))
    saved = TOML.parsefile(joinpath(root,"summary.toml"))
    for key in ("cell_files","preparation","checks","iteration","operator","plan")
        @test t[key]==saved[key]
    end
    for row in t["preparation"]
        @test row["cell"]["compact"]==(t["iteration"]["accelerator"]=="diagonal")
        check_row(row,t["plan"],false)
    end
    free = t["iteration"]["free"]
    keep = get(t["request"],"save_free",false)
    @test length(t["checks"])==free && haskey(t,"free_files")==keep
    @test length(t["cell_files"])==(keep ? free : 1)
    for (i,row) in enumerate(t["checks"])
        rules = check_row(row,t["plan"],true)
        if !keep && i<free
            @test !ispath(joinpath(root,"free_"*string(i)))
            continue
        end
        entry = t["cell_files"][keep ? i : 1]
        @test entry["step"]==i
        base = i==free ? root : joinpath(root,"free_"*string(i))
        main = i==free ? t["mode_files"] : t["free_files"][i]
        check_saved(base,entry,main,row["cell"],t["axes"],rules)
    end
end

function compare_plain(plain,old,t)
    check_plan(t,old)
    for name in ("axes","mode_files","free_files","metrics","channels","groups","kernel_witness")
        @test t[name]==old[name]
    end
    for (a,b) in zip(t["cell_files"],old["cell_files"])
        @test without(a,"support")==b
    end
    for d in (plain,joinpath(plain,"free_1")), name in EXTREMA
        @test !ispath(joinpath(d,"cell",name*".bin"))
    end
    for group in ("preparation","checks")
        @test length(t[group])==length(old[group])
        for (r,ref) in zip(t[group],old[group])
            @test r["metrics"]==ref["metrics"]
            x,y = r["cell"],ref["cell"]
            @test !haskey(y,"support") && x["count"]==y["count"] && x["panels"]==y["panels"]
            h,k = only(x["history"]),only(y["history"])
            @test without(h,"failures")==without(k,"failures")
            @test filter(f->!(f in SIGNALS),h["failures"])==k["failures"]
            if group=="checks"
                @test all(key->x[key]==y[key],("nodes","weights","rows","energy"))
            end
        end
    end
end

function reject_signed(check,c,d,u)
    R._equilibrium_publish(d,R._modular_seal(u),"modular.toml")
    u["seal_sha256"] = digest(joinpath(d,"modular.toml"))
    R._equilibrium_publish(d,u)
    @test_throws ArgumentError check(c;restart=d)
end

function tamper(check,c,d,t)
    summary,seal = joinpath(d,"summary.toml"),joinpath(d,"modular.toml")
    saved = read(summary),read(seal)
    try
        for kind in (:option,:selection,:bytes,:disk,:compact,:components,:count,:calls,
                :coverage,:signal,:maximum,:shape,:panels)
            u = deepcopy(t)
            prep = only(u["preparation"])["cell"]
            cell = first(u["checks"])["cell"]
            s = cell["support"]
            kind===:option && delete!(u["request"],"cell_support")
            kind===:selection && (u["iteration"]["cell_support"]="none")
            kind===:bytes && (u["plan"]["cell"]["support_bytes"]+=1)
            kind===:disk && (u["environment"]["required_disk_bytes"]-=1)
            kind===:compact && delete!(prep,"support")
            kind===:components && (prep["support"]["high"]["components"]+=1)
            kind===:count && (s["combined"]["nodes"]+=1)
            if kind===:calls
                @test cell["count"]>cell["panels"]["distinct"]
                cell["count"] = only(cell["history"])["count"] = cell["panels"]["distinct"]
            end
            kind===:coverage && (s["high"]["coverage_verified"]=true)
            kind===:maximum && (s["combined"]["mass"]["maximum"]+=1.)
            kind===:panels && (cell["panels"]["bounds"][2]+=1.e-5)
            kind===:shape && (first(u["cell_files"])["support"]["high_min"]["shape"][1]-=1)
            if kind===:signal
                h = only(cell["history"])
                v = h["failures"]
                h["failures"] = "support_mass" in v ? filter(!=("support_mass"),v) : vcat(v,["support_mass"])
            end
            reject_signed(check,c,d,u)
        end
        # Меняем и массив, и обе подписи. Нарушаем вложенность или
        # достижимость у записанной точки, в том числе при component=0.
        for (i,key) in ((1,"high_max"),(2,"union_min"),(1,"high_m2"))
            u = deepcopy(t)
            rec = u["cell_files"][i]
            cell = u["checks"][i]["cell"]
            area = i==1 ? joinpath(d,"free_1","cell") : joinpath(d,"cell")
            path = joinpath(area,key*".bin")
            bytes = read(path)
            try
                if key=="high_m2"
                    item = rec["moments"][key]
                    g = cell["support"]["high"]["gap"]
                    z,e,k = max(1,g["component"]),g["e"],g["k"]
                    data = read!(path,Array{ComplexF64}(undef,Tuple(item["shape"])))
                    data[z,z,e,k] = -sum(abs,data[:,:,e,k])-1.e4*cell["guard"]["scale"]
                else
                    item = rec["support"][key]
                    dims = Tuple(item["shape"])
                    data = read!(path,Array{Float64}(undef,dims))
                    lo = read!(joinpath(area,"high_min.bin"),similar(data))
                    data[end,1,1] = lo[end,1,1]+(i==1 ? -1. : 1.)
                end
                write(path,data)
                item["sha256"] = digest(path)
                reject_signed(check,c,d,u)
            finally
                write(path,bytes)
            end
        end
    finally
        write(summary,saved[1])
        write(seal,saved[2])
    end
    @test check(c;restart=d)["process"]=="checked"
end

@testset "Достижимость спектральной массы, смена входа и подписанные экстремумы" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        unused = joinpath(root,"unused")
        check(c;restart=nothing,from=:fresh) = R.run_modular(c,unused;restart,from,check=true)
        for bad in ((;cell_support=false),(;cell_support="none"),(;cell_support="Audit"),
                (;cell_rule=nothing),(;cell_rule="fejer2"),(;cell_rule="edge_cubic"),(;cell_level=4),
                (;cell_moments=nothing),(;cell_moments=false),(;quadrature="centres"),
                (;offgrid=3),(;radial_rule="gauss"),(;dispersion="truncated"))
            @test_throws ArgumentError check(card(root,"bad",1;bad...))
        end
        opts = (;prepare="damped",steps=1,accelerator="diagonal",free=2,save_free=true)
        on = card(root,"audit",1;opts...)
        off = card(root,"regular",1;opts...,cell_support=nothing)
        check_plan(check(on),check(off))
        plain,d = joinpath(root,"plain"),joinpath(root,"result")
        old,t = R.run_modular(off,plain),R.run_modular(on,d)
        compare_plain(plain,old,t)
        verify(d,t)
        @test only(t["preparation"])["cell"]["compact"]
        @test_throws ArgumentError check(on;restart=plain)
        @test_throws ArgumentError check(off;restart=d)
        @test_throws ArgumentError check(card(root,"changed",1;guard_order=6);restart=d)
        firststep = only(t["free_files"])
        for key in ("n","p","U")
            @test firststep["fresh_"*key]==t["mode_files"]["used_"*key]
            @test firststep["used_"*key]!=t["mode_files"]["used_"*key]
        end
        a,b = t["cell_files"]
        @test a["high"]!=b["high"] && all(k->a["support"][k]!=b["support"][k],EXTREMA)
        for name in EXTREMA
            dims = Tuple(a["support"][name]["shape"])
            x = read!(joinpath(d,"free_1","cell",name*".bin"),Array{Float64}(undef,dims))
            y = read!(joinpath(d,"cell",name*".bin"),similar(x))
            @test x!=y
        end

        # Повтор того же входа воспроизводит меру, моменты и все четыре массива.
        replay = card(root,"used",1;accelerator="diagonal")
        tamper(check,replay,d,t)
        path = joinpath(root,"repeat")
        r = R.run_modular(replay,path;restart=d,from=:used)
        verify(path,r)
        @test r["restart_mode"]=="used" && r["previous_sha256"]==digest(joinpath(d,"summary.toml"))
        @test r["mode_files"]==t["mode_files"] && only(r["checks"])["cell"]==last(t["checks"])["cell"]
        @test without(only(r["cell_files"]),"step")==without(last(t["cell_files"]),"step")

        # Смена знака поля допускает полную подготовку и запись только последнего шага.
        full = (;accelerator="none",prepare="damped",steps=1,free=2,save_free=false)
        reverse = card(root,"reverse",-1;full...)
        check_plan(check(reverse;restart=d),check(card(root,"reverse_old",-1;full...,cell_support=nothing)))
        e = joinpath(root,"opposite")
        f = R.run_modular(reverse,e;restart=d,from=:fresh)
        verify(e,f)
        @test f["shift"]==-t["shift"] && !only(f["preparation"])["cell"]["compact"]
        @test check(on;restart=e)["process"]=="checked"
        @test !ispath(unused)
    end
end
end
