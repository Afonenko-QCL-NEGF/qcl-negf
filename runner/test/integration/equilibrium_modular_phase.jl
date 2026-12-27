module EquilibriumModularPhaseTests
using Test, TOML, YAML
using LinearAlgebra: dot
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

digest(f) = bytes2hex(open(sha256,f))

function card(root,name;model="M8",shift=1,offgrid=3,phase_power=true,options...)
    r = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml",
        "model"=>model,"shift"=>shift,"check_pairs"=>true)
    isnothing(offgrid) || (r["offgrid"]=offgrid)
    isnothing(phase_power) || (r["phase_power"]=phase_power)
    for (key,value) in pairs(options)
        r[String(key)] = value
    end
    file = joinpath(root,name*".toml")
    open(io->TOML.print(io,r;sorted=true),file,"w")
    return file
end

function invalid_inputs(root)
    group = Dict("a"=>1,"b"=>2,"sign"=>1,"fraction"=>.01)
    for opt in ((;model="M2"),(;model="M9"),(;shift=0),(;offgrid=nothing),
            (;backend="direct"),(;dispersion="truncated"),(;check_pairs=false),
            (;offset=true),(;mass_order=2),(;quadrature="adaptive"),(;radial_rule="gauss"),
            (;start_fraction=.5),(;group_start=group),(;prepare="damped",steps=1),
            (;prepare="transfer",steps=1,history=2,save_history=true),
            (;free=2),(;phase_power=false),(;phase_power=1),(;phase_start=true),
            (;phase_start="Mean"),(;phase_start="mean",phase_power=nothing))
        @test_throws ArgumentError R._modular_request(card(root,"bad";opt...))
    end
end

function check_plan(t,plain)
    p = t["plan"]
    nz,ne,nk = p["nz"],p["ne"],p["nk"]
    @test t["diagnostic_only"] && t["physical_validation"]=="pending"
    @test t["operator"]==plain["operator"] && p["required_bytes"]==plain["plan"]["required_bytes"]
    @test p["shift"]==t["shift"]==3 && p["offgrid"]["factor"]==3
    @test ne==3*p["offgrid"]["ne"]==147 && p["matrix"]==16nz^2*ne*nk
    @test t["request"]["phase_power"]===true
    @test all(k->!haskey(t["operator"],k) && !haskey(t["iteration"],k),("phase_start","phase_power"))
    @test !haskey(p,"phase_start") && !haskey(plain["plan"],"phase_power")
    mem = 32nz^2*ne*nk+8nz+256nz*ne*nk+1024ne+4096
    @test p["phase_power"]==Dict("extra_bytes"=>mem,"disk_bytes"=>0)
    @test t["environment"]["required_memory_bytes"]==plain["environment"]["required_memory_bytes"]+mem
    @test t["environment"]["required_disk_bytes"]==plain["environment"]["required_disk_bytes"]
end

function read_array(d,files,name,a)
    nz,ne,nk = a["nz"],a["ne"],a["nk"]
    shape = endswith(name,"U") ? (nz,) : (nz,nz,ne,nk)
    T = endswith(name,"U") ? Float64 : ComplexF64
    path = joinpath(d,name*".bin")
    @test filesize(path)==prod(shape)*sizeof(T)
    @test files[name]==Dict("shape"=>collect(shape),"element"=>string(T),"sha256"=>digest(path))
    x = read!(path,Array{T}(undef,shape))
    @test all(isfinite,x)
    return x
end

# Разбиваем массив на тройки вдоль E и сохраняем каждую матричную
# компоненту и каждое кольцо отдельно, включая крайние ячейки.
function totals(x,s)
    m,n,ne,nk = size(x)
    return sum(reshape(x,m,n,s,ne÷s,nk);dims=3)
end

flat(x,s) = reshape(repeat(totals(x,s)./s;inner=(1,1,s,1,1)),size(x))

function change(x,y,wk)
    squared(A) = sum(wk[k]*sum(abs2,selectdim(A,4,k)) for k in eachindex(wk))
    return sqrt(squared(x-y)/max(squared(x),squared(y),floatmin(Float64)))
end

function check_start(d,t,origin,parent,x,mode)
    a = parent["axes"]
    s = t["operator"]["offgrid"]
    @test t["process"]=="completed" && t["restart_mode"]=="fresh"
    @test t["previous_sha256"]==digest(joinpath(origin,"summary.toml"))
    @test t["mu"]==parent["mu"] && t["axes"]==a && t["kernel_witness"]==parent["kernel_witness"]
    @test isempty(t["preparation"]) && t["iteration"]["prepare"]=="none"
    @test all(r->r["mode"]=="free",t["checks"])
    rec = t["phase_start"]
    @test keys(rec)==Set(("mode","factor","ne","shift","source","files","changes"))
    @test rec["mode"]==mode==t["request"]["phase_start"] && rec["factor"]==s
    @test rec["ne"]==a["ne"] && rec["shift"]==parent["shift"]==t["shift"]
    @test !ispath(joinpath(d,"phase_start"))
    first_step,files = if t["iteration"]["free"]==1
        d,t["mode_files"]
    else
        f = only(t["free_files"])
        for key in ("n","p","U")
            @test t["mode_files"]["used_"*key]==f["fresh_"*key]
        end
        joinpath(d,"free_1"),f
    end
    @test rec["source"]==Dict(k=>parent["mode_files"][k] for k in ("fresh_n","fresh_p","fresh_U"))
    @test rec["files"]==Dict(k=>files[k] for k in ("used_n","used_p","used_U"))
    @test rec["files"]["used_U"]==rec["source"]["fresh_U"]
    @test read_array(first_step,files,"used_U",a)==x["U"]
    y = Dict(k=>read_array(first_step,files,"used_"*k,a) for k in ("n","p"))
    metrics = rec["changes"]
    @test keys(metrics)==Set(("n","p","width"))
    for k in ("n","p")
        averaged = mode=="mean" || mode=="mean_"*k
        if averaged
            @test all(isapprox.(y[k],flat(x[k],s);rtol=8eps(Float64)))
            @test metrics[k]>0
        else
            @test rec["files"]["used_"*k]==rec["source"]["fresh_"*k]
            @test y[k]==x[k] && iszero(metrics[k])
        end
        @test all(isapprox.(totals(y[k],s),totals(x[k],s);rtol=8eps(Float64)))
        @test metrics[k]≈change(x[k],y[k],a["wk"]) rtol=2.e-12
    end
    width = y["n"]+y["p"]
    @test metrics["width"]≈change(x["n"]+x["p"],width,a["wk"]) rtol=2.e-12
    return width
end

# По файлам последней пробы пересчитываем два порядка операций.
# Центр каждой тройки получаем из оси и не заменяем им энергию
# подузла в первом произведении.
function check_products(t,key,n,p,L,P)
    a,z = t["axes"],t["phase_power"]
    s = z["factor"]
    n0,p0,L0,P0 = map(x->flat(x,s),(n,p,L,P))
    dn,dp,dL,dP = n-n0,p-p0,L-L0,P-P0
    resolved = mean = coordinate = cn = cp = gross = 0.
    for k in 1:a["nk"],e in 1:a["ne"]
        pair(x,y) = real(dot(view(x,:,:,e,k),view(y,:,:,e,k)))
        w = a["wk"][k]*a["step"]*a["current_scale"]*a["spin"]/(2π)
        i = e-mod1(e,s)+(s+1)÷2
        E = a["energy_scale_eV"]*(a["en"][e]-t["voltage"]/2)
        E0 = a["energy_scale_eV"]*(a["en"][i]-t["voltage"]/2)
        gain,loss = pair(n,P),pair(p,L)
        g0,l0 = pair(n0,P0),pair(p0,L0)
        resolved += w*E*(gain-loss)
        mean += w*E0*(g0-l0)
        coordinate += w*(E-E0)*(gain-loss)
        cn += w*E0*pair(dn,dP)
        cp -= w*E0*pair(dp,dL)
        gross += w*(abs(E)*(abs(gain)+abs(loss))+abs(E0)*(abs(g0)+abs(l0)))
    end
    # При компенсации токов масштаб задаёт сумма модулей до вычитания.
    tol = 4096eps(Float64)*max(1.,gross)
    @test abs(z["resolved"][key]-resolved)<=tol
    @test abs(z["mean"][key]-mean)<=tol
    r = z[key]
    @test abs(r["delta"]-(resolved-mean))<=tol
    @test abs(r["coordinate"]-coordinate)<=tol
    @test abs(r["covariance_n"]-cn)<=tol && abs(r["covariance_p"]-cp)<=tol
    @test abs(r["remainder"])<=tol
end

function check_power(d,t)
    z,a,m = t["phase_power"],t["axes"],t["metrics"]
    @test z["factor"]==3 && z["ne"]==a["ne"] && z["shift"]==t["shift"]==3*t["request"]["shift"]
    @test z["left_current"]≈first(last(t["checks"])["current"]) rtol=2.e-12
    @test z["field"]≈m["field"] rtol=2.e-12
    @test z["field"]≈z["left_current"]*t["voltage"]*a["energy_scale_eV"] rtol=2.e-12
    @test t["seal_sha256"]==digest(joinpath(d,"modular.toml"))
    @test TOML.parsefile(joinpath(d,"summary.toml"))["phase_power"]==z
    @test !ispath(joinpath(d,"phase_power"))
    @test keys(t["offgrid_files"])==keys(t["offgrid_controls"])==Set(("centres","transfer"))
    @test t["kernel_witness"]["LO"]["shifts"]==[3*t["passport"]["lo_steps"]]
    @test t["kernel_witness"]["acoustic"]["shifts"]==3 .* collect(0:t["passport"]["acoustic"]["shifts"])
    load(name) = read_array(d,t["mode_files"],name,a)
    L,P = load("L"),load("P")
    for key in ("used","fresh")
        for field in (key,"collision_"*key,"field_plus_"*key)
            tol = startswith(field,"collision_") ? 1.e-6 : 1.e-9
            @test z["resolved"][field]≈m[field] rtol=1.e-10 atol=tol
        end
        check_products(t,key,load(key*"_n"),load(key*"_p"),L,P)
    end
    @test keys(z["channels"])==keys(t["channels"])==Set(("acoustic","LO","IFR","impurity","alloy"))
    @test keys(z["commute"])==Set(("n","p","width"))
    @test all(v->0<=v<=1.e-10,values(z["commute"]))
    for (name,channel) in z["channels"]
        ordinary = t["channels"][name]
        @test keys(channel["commute"])==keys(z["commute"])
        @test all(v->0<=v<=1.e-10,values(channel["commute"]))
        for k in ("gain","loss","elastic","absorption","emission","absorption_power","emission_power")
            ref = k in ("gain","loss") ? ordinary[k] : ordinary["pairs"][k]
            @test channel["resolved"][k]≈ref rtol=2.e-12 atol=1.e-10
        end
        for kind in ("resolved","mean")
            v = channel[kind]
            @test v["pair_power"]≈v["absorption_power"]-v["emission_power"] rtol=2.e-12 atol=1.e-9
            if name in ("impurity","IFR","alloy")
                @test iszero(v["pair_power"])
            end
        end
    end
end

# При подменах заново подписываем обе описи. После каждого отказа
# восстанавливаем байты до следующего независимого контроля.
function reject(change,d,check,c)
    summary,seal = joinpath(d,"summary.toml"),joinpath(d,"modular.toml")
    saved = (read(summary),read(seal))
    try
        t = TOML.parsefile(summary)
        change(t)
        R._equilibrium_publish(d,R._modular_seal(t),"modular.toml")
        t["seal_sha256"] = digest(seal)
        R._equilibrium_publish(d,t)
        @test_throws ArgumentError check(c;restart=d)
    finally
        write(summary,saved[1])
        write(seal,saved[2])
    end
end

function tamper(d,check,c)
    for key in (:mode,:shift,:source,:files,:changes,:shape,:plan,:power,:delta,:bias,:channel,
            :emission,:mean)
        reject(d,check,c) do t
            start,power = t["phase_start"],t["phase_power"]
            if key===:mode
                start["mode"] = "mean_p"
            elseif key===:shift
                start["shift"] *= -1
            elseif key===:source
                start["source"]["fresh_p"]["sha256"] = repeat("0",64)
            elseif key===:files
                start["files"]["used_n"]["sha256"] = repeat("0",64)
            elseif key===:changes
                start["changes"]["p"] = .1
            elseif key===:shape
                start["source"]["fresh_n"]["shape"][3] ÷= 3
            elseif key===:plan
                t["plan"]["phase_power"]["extra_bytes"] -= 8
            elseif key===:power
                power["resolved"]["field_plus_fresh"] += max(1.,abs(power["resolved"]["field_plus_fresh"]))
            elseif key===:delta
                power["used"]["delta"] += max(1.,abs(power["used"]["delta"]))
            elseif key===:bias
                power["shift"] *= -1
            elseif key===:emission
                v = power["channels"]["LO"]["resolved"]
                v["emission_power"] += max(1.,abs(v["emission_power"]))
            elseif key===:mean
                v = power["channels"]["LO"]["mean"]
                v["power"] += max(1.,abs(v["power"]))
            else
                delete!(power["channels"],"LO")
            end
        end
    end
    # У mean_n должны совпадать диагонали всех фаз. Сдвигаем
    # единственный элемент, сохраняя положительность и обе описи.
    path = joinpath(d,"free_1","used_n.bin")
    bytes = read(path)
    try
        bad = copy(bytes)
        reinterpret(ComplexF64,bad)[1] += .1
        write(path,bad)
        reject(d,check,c) do t
            only(t["free_files"])["used_n"]["sha256"] = digest(path)
            t["phase_start"]["files"]["used_n"]["sha256"] = digest(path)
        end
    finally
        write(path,bytes)
    end
    @test check(c;restart=d)["process"]=="checked"
end

function same_step(a,b)
    for key in ("mode_files","offgrid_files","offgrid_controls","offgrid","metrics","channels")
        @test a[key]==b[key]
    end
end

@testset "Передача фаз обеих инжекций и порядок усреднения мощности" begin
    # Взаимная компенсация больших событий влияет только на точность
    # сверки способов суммирования, не на физический допуск.
    @test R._modular_phase_close(0.,2.e-9,1.e-9,20.)
    @test_throws ArgumentError R._modular_phase_close(0.,2.e-9)
    @test_throws ArgumentError R._modular_phase_close(0.,2.e-9,1.e-9,Inf)
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        invalid_inputs(root)
        unused = joinpath(root,"unused")
        check(c;restart=nothing,from=:fresh) = R.run_modular(c,unused;restart,from,check=true)
        basic = check(card(root,"basic";phase_power=nothing))
        origin = joinpath(root,"parent")
        power = card(root,"power")
        parent = R.run_modular(power,origin)
        @test !haskey(parent,"phase_start")
        check_plan(parent,basic)
        check_power(origin,parent)
        x = Dict(k=>read_array(origin,parent["mode_files"],"fresh_"*k,parent["axes"])
            for k in ("n","p","U"))

        mean_card = card(root,"one";phase_start="mean")
        @test_throws ArgumentError check(mean_card)
        @test_throws ArgumentError check(mean_card;restart=origin,from=:used)
        for opt in ((;shift=-1),(;offgrid=5),(;model="M7"))
            @test_throws ArgumentError check(card(root,"bad";phase_start="mean",opt...);restart=origin)
        end
        plain = card(root,"plain";phase_power=nothing,free=2,save_free=true)
        direct = R.run_modular(plain,joinpath(root,"ordinary");restart=origin)
        @test !haskey(direct,"phase_start") && !haskey(direct,"phase_power")
        modes = ("resolved","mean","mean_n","mean_p")
        results = map(modes) do mode
            accelerator = mode=="mean_p" ? "diagonal" : "none"
            c = card(root,mode;phase_start=mode,free=2,save_free=true,accelerator)
            check_plan(check(c;restart=origin),direct)
            d = joinpath(root,"out-"*mode)
            t = R.run_modular(c,d;restart=origin)
            check_plan(t,direct)
            width = check_start(d,t,origin,parent,x,mode)
            check_power(d,t)
            (;t,d,width)
        end
        resolved,mean,mean_n,mean_p = results
        @test resolved.t["free_files"]==direct["free_files"]
        same_step(resolved.t,direct)
        for j in 2:4,i in 1:j-1
            @test results[i].width!=results[j].width
            @test only(results[i].t["free_files"])["G"]!=only(results[j].t["free_files"])["G"]
        end
        @test mean_n.width+mean_p.width≈mean.width+resolved.width rtol=8eps(Float64)

        # При одном шаге старт лежит в корне. Повтор его used и
        # продолжение из fresh совпадают с двумя сохранёнными шагами.
        d = joinpath(root,"single")
        single = R.run_modular(mean_card,d;restart=origin)
        check_plan(single,basic)
        check_start(d,single,origin,parent,x,"mean")
        check_power(d,single)
        @test single["mode_files"]==only(mean.t["free_files"])
        @test single["phase_start"]==mean.t["phase_start"]
        for (from,expected) in ((:used,single),(:fresh,mean.t))
            r = R.run_modular(power,joinpath(root,String(from));restart=d,from)
            @test r["restart_mode"]==String(from) && !haskey(r,"phase_start")
            @test r["phase_power"]==expected["phase_power"]
            same_step(r,expected)
        end
        changed = card(root,"changed";shift=-1)
        shifted = check(changed;restart=d)
        @test shifted["process"]=="checked" && shifted["operator"]==single["operator"]
        @test shifted["plan"]["offgrid"]["shift"] == -1 && shifted["shift"] == -single["shift"] == -3
        @test shifted["voltage"] == -single["voltage"] && shifted["plan"]["shift"] == -3
        @test_throws ArgumentError check(card(root,"opposite";shift=-1,phase_start="resolved");restart=d)
        tamper(mean_n.d,check,power)
        reject(joinpath(root,"ordinary"),check,power) do t
            t["phase_power"] = parent["phase_power"]
        end
        @test !ispath(unused)
    end
end
end
