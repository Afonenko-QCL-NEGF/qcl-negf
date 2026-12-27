module EquilibriumModularResolvedLATests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

digest(f) = bytes2hex(open(sha256,f))

function card(root,name;model="M5",shift=1,offgrid=3,la_sampling="resolved",options...)
    r = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml",
        "model"=>model,"shift"=>shift,"check_pairs"=>true)
    isnothing(offgrid) || (r["offgrid"]=offgrid)
    isnothing(la_sampling) || (r["la_sampling"]=la_sampling)
    for (key,value) in pairs(options)
        r[String(key)] = value
    end
    file = joinpath(root,name*".toml")
    open(io->TOML.print(io,r;sorted=true),file,"w")
    return file
end

function check_options(root)
    group = Dict("a"=>1,"b"=>2,"sign"=>1,"fraction"=>.01)
    for opt in ((;model="M4"),(;model="M9"),
            (;offgrid=nothing),(;offgrid=7),(;la_sampling="inherited"),(;la_sampling=true),
            (;backend="direct"),(;dispersion="truncated"),(;check_pairs=false),
            (;accelerator="block"),(;offset=true),(;mass_order=2),(;mass_near=false),
            (;quadrature="adaptive",offgrid=7),(;radial_rule="gauss"),(;group_start=group),
            (;start_fraction=.5),(;phase_start="mean"),(;phase_power=true),
            (;history=2,anderson="joint_floor"),(;prepare="damped",steps=1,history=2,save_history=true),
            (;prepare="transfer_newton",steps=1,accelerator="diagonal"))
        @test_throws ArgumentError R._modular_request(card(root,"bad";opt...))
    end
    for model in ("M6","M7")
        request = R._modular_request(card(root,"ok";model))
        @test request.model.id===Symbol(model) && request.r["la_sampling"]=="resolved"
    end
    for prepare in ("thermal","damped","charge","transfer")
        path = card(root,"ok";prepare,shift=prepare=="thermal" ? 0 : 1,steps=1,
            accelerator="diagonal",offset=false,mass_order=0)
        @test R._modular_request(path).iteration.prepare===Symbol(prepare)
    end
end

function check_plan(t,old,s,h)
    p,a = t["plan"],t["passport"]["acoustic"]
    @test t["request"]["la_sampling"]==t["operator"]["la_sampling"]=="resolved"
    @test !haskey(t["iteration"],"la_sampling") && t["iteration"]["check_pairs"]
    @test all(k->!haskey(old[k],"la_sampling"),("request","operator","iteration","plan"))
    @test all(k->t[k]==old[k],("model","passport","configuration","base_sha256","versions"))
    for key in ("plan","operator")
        @test filter(x->first(x)!="la_sampling",t[key])==old[key]
    end
    @test t["request"]["shift"]==p["offgrid"]["shift"]==h
    @test p["shift"]==t["shift"]==s*h && p["ne"]==49s && p["offgrid"]["factor"]==s
    @test p["step"]==a["step"]/s && p["offgrid"]["step"]==a["step"]
    @test a["shifts"]==ceil(Int,a["cutoff"]/a["step"])==2
    fine = ceil(Int,a["cutoff"]/p["step"])
    @test fine==(s==3 ? 4 : 6)
    z,e,k,f = p["nz"],p["ne"],p["nk"],fine+1
    b = k*(k+1)÷2
    shells = a["shifts"]+fine+2
    pairs = 8z*b*shells+(4096+512b)*shells+2^20
    extra = 24*p["matrix"]+8z*(z+256+8*f*(b+1))+(8192+512b)*f+128*e+2^21+2pairs
    disk = 8z*(f+6)+4096*f+2^20+pairs
    record = 7*p["matrix"]+8*(z+1)*e*k+32z+2^16
    @test p["la_sampling"]["pair_version"]===1
    @test p["la_sampling"]==Dict("pair_version"=>1,"coarse_shifts"=>2,"fine_shifts"=>fine,
        "step"=>p["step"],"extra_bytes"=>extra,"disk_bytes"=>disk)
    @test t["environment"]["required_memory_bytes"]==p["required_bytes"]+extra
    @test t["environment"]["required_disk_bytes"]==old["environment"]["required_disk_bytes"]+2record+disk
end

function read_array(d,name,meta,T,shape)
    file = joinpath(d,name*".bin")
    @test meta==Dict("shape"=>collect(shape),"element"=>string(T),"sha256"=>digest(file))
    @test filesize(file)==sizeof(T)*prod(shape)
    x = read!(file,Array{T}(undef,shape))
    @test all(isfinite,x)
    return x
end

function check_pairs(d,t,which,grouped,C,step)
    a,p,q = t["axes"],t["passport"],t["la_pairs"]
    name = which*"_rings"
    term,support = q[name],q[which*"_support"]
    nk,nz = a["nk"],a["nz"]
    count = length(grouped["shifts"])
    @test keys(term)==keys(grouped) && term["group"]==collect(1:nk)
    for key in ("shifts","emission","absorption")
        @test term[key]==grouped[key]
    end
    root = joinpath(d,"la_pairs",name,"kernels")
    raw = read_array(root,"acoustic_covariance",term["covariance"],Float64,(nz,1,count,nk*(nk+1)÷2))
    @test all(>=(0.),raw) && keys(support)==Set(("pairs","rows"))
    pairs,rows = support["pairs"],support["rows"]
    @test length(pairs)==size(raw,4) && length(rows)==count
    # В small_card скорость из reference-2019-70k.yaml равна 5240 м/с.
    hv = 1.054571817e-34*5240/(1.602176634e-19*p["E0_eV"]*p["L0_m"])
    @test q["hv"]≈hv rtol=128eps()
    k = p["k_nm_inv"].*(p["L0_m"]*1.e9)
    w = a["wk"]./sum(a["wk"])
    sine = sinpi(1/(4*p["acoustic"]["nangle"]))
    weights,threshold,sampled = Float64[],Float64[],Float64[]
    for j in 1:nk, i in 1:j
        id = i+j*(j-1)÷2
        pair = pairs[id]
        push!(weights,(i==j ? 1 : 2)*w[i]*w[j])
        push!(threshold,hv*abs(k[i]-k[j]))
        push!(sampled,hv*hypot(k[i]-k[j],2sqrt(k[i]*k[j])*sine))
        @test (pair["id"],pair["i"],pair["j"])==(id,i,j)
        @test pair["weight"]≈weights[id] rtol=64eps()
        @test pair["min_energy"]≈threshold[id] rtol=128eps()
    end
    @test sum(weights)≈1. rtol=64eps()
    # До усреднения различаем физический запрет и пропуск всеми углами.
    for (r,row) in enumerate(rows)
        upper = min(r*step,p["acoustic"]["cutoff"])
        @test row["upper"]==upper && row["native_shift"]==r-1 && row["shift"]==term["shifts"][r]
        forbidden = findall(>=(upper),threshold)
        missed = [i for i in eachindex(sampled) if threshold[i]<upper<=sampled[i]]
        absent = [i for i in eachindex(weights) if iszero(raw[:,1,r,i])]
        @test sort(vcat(forbidden,missed))==absent
        @test row["kinematic"]==forbidden && row["other_zeros"]==missed
        avg = raw[:,1,r,:]*weights
        @test avg≈C[:,1,r,1] rtol=128eps()
        opened = iszero(avg) ? Int[] : absent
        @test row["opened_ids"]==opened && row["opened_count"]==length(opened)
        @test row["kinematic_weight"]≈sum(weights[forbidden]) rtol=128eps()
        @test row["opened_weight"]≈sum(weights[opened]) rtol=128eps()
        @test row["zero_weight"]≈sum(weights[absent]) rtol=128eps()
    end
    return raw
end

function check_kernels(d,t,s)
    a,p = t["axes"],t["passport"]
    old,new = t["inherited_kernels"],t["kernel_witness"]
    @test keys(old)==keys(new)==keys(t["channels"])
    @test a["step"]==t["plan"]["step"] && a["kT"]==p["acoustic"]["kT"]
    @test keys(t["la_pairs"])==Set(("original_rings","fine_rings","original_support","fine_support","hv"))
    raw = Dict{String,Array{Float64,4}}()
    @test new["LO"]["shifts"]==[s*p["lo_steps"]]
    @test all(k->k=="acoustic" || old[k]==new[k],keys(new))
    for (dir,kernels,stride,count) in ((joinpath(d,"inherited"),old,s,p["acoustic"]["shifts"]),
            (d,new,1,t["plan"]["la_sampling"]["fine_shifts"]))
        for (name,kernel) in kernels
            nr = name=="LO" ? 2 : 1
            shape = (a["nz"],1,length(kernel["shifts"]),nr*(nr+1)÷2)
            C = read_array(joinpath(dir,"kernels"),name*"_covariance",kernel["covariance"],Float64,shape)
            name=="acoustic" || continue
            which = stride==1 ? "fine" : "original"
            step = stride==1 ? a["step"] : p["acoustic"]["step"]
            raw[which] = check_pairs(d,t,which,kernel,C,step)
            @test all(>=(0.),C) && any(>(0.),C[:,:,2,:])
            @test kernel["group"]==ones(Int,a["nk"]) && kernel["shifts"]==stride.*collect(0:count)
            @test length(kernel["absorption"])==length(kernel["emission"])==count+1
            for (i,m) in enumerate(kernel["shifts"])
                x = m*a["step"]/a["kT"]
                up,down = kernel["absorption"][i],kernel["emission"][i]
                @test up≈(iszero(m) ? .5 : x/(2expm1(x))) rtol=128eps()
                @test down≈up+x/2 rtol=128eps()
            end
        end
    end
    # Проекция по треугольным весам до умножения на факторы Бозе.
    # В последней оболочке используются лишь существующие тонкие узлы.
    projected = zero(raw["original"])
    for r in axes(raw["fine"],3)
        m,j = divrem(r-1,s)
        projected[:,:,m+1,:] .+= (1-j/s).*raw["fine"][:,:,r,:]
        if j>0
            projected[:,:,m+2,:] .+= (j/s).*raw["fine"][:,:,r,:]
        end
    end
    @test projected≈raw["original"] rtol=1.e-10
    g = t["groups"]
    @test g["plan_matches"] && g["groups"]==g["rings"]["groups"]==g["gcd_offset"]==1
    rows = filter(r->r["channel"]=="acoustic",g["transfers"])
    @test [r["shift"] for r in rows]==new["acoustic"]["shifts"]
    @test rows[2]["active"] && rows[2]["mutual"] && rows[2]["edges"]==a["ne"]-1
end

const MATRICES = ("G","L","P","used_n","used_p","fresh_n","fresh_p")

function read_step(d,files,report,a,ne)
    z,k = a["nz"],a["nk"]
    data = Dict{String,Any}()
    @test length(files)==12 && all(c->haskey(c,"pairs"),values(report["channels"]))
    for key in (MATRICES...,"profile","current","face_current","used_U","fresh_U")
        shape = key in MATRICES ? (z,z,ne,k) : key=="face_current" ? (z+1,ne,k) :
            key=="current" ? (z+1,) : (z,)
        T = key in MATRICES ? ComplexF64 : Float64
        data[key] = read_array(d,key,files[key],T,shape)
    end
    @test sum(data["profile"])≈report["metrics"]["I"] rtol=2.e-12
    return data
end

# Приводим два решения к общей сетке только после их чтения. Для профиля
# абсолютная разность нужна внутри суммы по энергии, кольцу и узлу БДД.
function check_gap(g,x,y,left,right,a,stride)
    @test all(isfinite,values(g))
    @test g["number"]==right["metrics"]["I"]-left["metrics"]["I"]
    @test g["current"]==maximum(abs,y["current"]-x["current"])
    @test g["potential"]==maximum(abs,y["fresh_U"]-x["fresh_U"])
    @test g["power"]==abs(right["metrics"]["fresh"]-left["metrics"]["fresh"])
    wk = a["wk"]
    squared(A) = sum(wk[k]*sum(abs2,selectdim(A,4,k)) for k in eachindex(wk))
    for key in MATRICES
        X = stride==1 ? x[key] : repeat(x[key];inner=(1,1,stride,1))
        Y = y[key]
        change = sqrt(squared(Y-X)/max(squared(X),squared(Y),floatmin(Float64)))
        @test g[key]≈change rtol=2.e-12
        if key=="L"
            diff = sum(wk[k]*abs(real(Y[i,i,e,k]-X[i,i,e,k]))
                for k in eachindex(wk), e in axes(Y,3), i in axes(Y,1))
            @test g["profile"]≈diff*a["step"]*a["spin"]/(2π*a["target_dimless"]) rtol=2.e-12
        end
    end
end

function check_exchange(left,right,left_files,right_files,x,y,t)
    for key in keys(x)
        changed = key in ("fresh_n","fresh_p")
        @test (x[key]!=y[key])==changed
        @test (left_files[key]!=right_files[key])==changed
    end
    @test left["window"]==right["window"]
    for key in keys(t["channels"])
        @test (left["channels"][key]!=right["channels"][key])==(key=="acoustic")
    end
    # Знак берём из исходных балансов. В gap хранится лишь модуль.
    # В нуле у двух различных свежих пар мощность может совпасть.
    a = t["axes"]
    energy = a["energy_scale_eV"]*(maximum(abs,a["en"])+abs(t["voltage"])/2)
    activity(v) = sum(max(c["gain"],c["loss"]) for c in values(v["channels"]))
    la(v) = v["channels"]["acoustic"]["power"]
    change = right["metrics"]["fresh"]-left["metrics"]["fresh"]
    bound = 1.e-9+1.e-10*energy*max(activity(left),activity(right))
    @test abs(change-(la(right)-la(left)))<=bound
end

function check_step(d,t,old,s,h)
    check_plan(t,old,s,h)
    check_kernels(d,t,s)
    @test t["process"]=="completed" && t["diagnostic_only"] && t["physical_validation"]=="pending"
    @test t["seal_sha256"]==digest(joinpath(d,"modular.toml"))
    @test t["axes"]==old["axes"] && t["inherited_kernels"]==old["kernel_witness"]
    @test old["groups"]["groups"]==s && !haskey(old,"inherited_kernels")
    @test !haskey(old,"la_pairs") && !haskey(old["offgrid"],"exchange")
    @test keys(old["offgrid_files"])==Set(("centres","transfer"))
    saved = TOML.parsefile(joinpath(d,"summary.toml"))
    for key in ("mode_files","offgrid","offgrid_files","offgrid_controls","inherited_kernels","kernel_witness","la_pairs")
        @test saved[key]==t[key]
    end
    a,files,refs,info = t["axes"],t["offgrid_files"],t["offgrid_controls"],t["offgrid"]
    @test keys(refs)==keys(files)==Set(("centres","transfer","rebuilt","retained"))
    @test keys(info)==Set(("dispersion","integral","exchange","sources","exchange_actual","sources_inherited"))
    @test 0<=info["dispersion"]<Inf
    states = Dict(k=>read_step(joinpath(d,"offgrid",k),files[k],refs[k],a,
        k=="centres" ? a["ne"]÷s : a["ne"]) for k in keys(refs))
    full = read_step(d,t["mode_files"],t,a,a["ne"])
    c,x,y,retained = states["centres"],states["transfer"],states["rebuilt"],states["retained"]
    @test c["used_U"]==x["used_U"]==y["used_U"]==retained["used_U"]==full["used_U"]
    for key in ("used_n","used_p")
        @test c[key]==full[key][:,:,s÷2+1:s:end,:]
        if iszero(h)
            sign = key=="used_n" ? 1 : -1
            f = inv.(1 .+ exp.(sign.*(a["en"].-t["mu"])./a["kT"]))
            width = repeat(c["used_n"]+c["used_p"];inner=(1,1,s,1))
            @test x[key]≈reshape(f,1,1,:,1).*width rtol=2.e-14
        else
            @test x[key]==repeat(c[key];inner=(1,1,s,1))
            @test x[key]!=retained[key]
        end
    end
    check_gap(info["integral"],c,x,refs["centres"],refs["transfer"],a,s)
    check_gap(info["exchange"],x,y,refs["transfer"],refs["rebuilt"],a,1)
    check_gap(info["sources"],y,full,refs["rebuilt"],t,a,1)
    check_gap(info["exchange_actual"],retained,full,refs["retained"],t,a,1)
    check_gap(info["sources_inherited"],x,retained,refs["transfer"],refs["retained"],a,1)
    check_exchange(refs["transfer"],refs["rebuilt"],files["transfer"],files["rebuilt"],x,y,t)
    check_exchange(refs["retained"],t,files["retained"],t["mode_files"],retained,full,t)
    for key in ("number","profile","current","potential","G","L","P","used_n","used_p")
        @test info["exchange"][key]==info["exchange_actual"][key]==0.
        @test info["sources_inherited"][key]==info["sources"][key]
    end
    if iszero(h)
        # У теплового старта оба штатных расчёта используют один X.
        @test files["retained"]==old["mode_files"]
        @test all(k->refs["retained"][k]==old[k],("metrics","channels","window"))
    end
end

function reject_operator(check,c,d)
    err = try
        check(c;restart=d)
    catch e
        e
    end
    @test err isa ArgumentError && err.msg=="changed modular operator"
end

function reject_signed(check,c,d,u)
    R._equilibrium_publish(d,R._modular_seal(u),"modular.toml")
    u["seal_sha256"] = digest(joinpath(d,"modular.toml"))
    R._equilibrium_publish(d,u)
    @test_throws ArgumentError check(c;restart=d)
end

# Переподписываем обе сводки. Даже одновременное изменение двух весов
# с сохранением их теплового отношения должно быть замечено при чтении.
function check_tampering(check,c,d,t)
    summary,seal = joinpath(d,"summary.toml"),joinpath(d,"modular.toml")
    saved = read(summary),read(seal)
    try
        for key in ("inherited_kernels","kernel_witness")
            for kind in (:shift,:absorption,:emission,:both,:LO,:group)
                u = deepcopy(t)
                k = u[key]["acoustic"]
                kind===:shift && (k["shifts"][2]+=1)
                kind in (:absorption,:both) && (k["absorption"][2]*=1.5)
                kind in (:emission,:both) && (k["emission"][2]*=1.5)
                kind===:LO && (u[key]["LO"]["emission"][1]*=1.5)
                kind===:group && (k["group"][1]+=1)
                reject_signed(check,c,d,u)
            end
        end
        for kind in (:version,:budget,:support,:weight,:shift,:exchange,:source)
            u = deepcopy(t)
            q = u["la_pairs"]
            kind===:version && delete!(u["plan"]["la_sampling"],"pair_version")
            kind===:budget && (u["environment"]["required_disk_bytes"]-=1)
            kind===:support && delete!(q,"fine_support")
            kind===:weight && (q["original_support"]["pairs"][2]["weight"]*=.5)
            kind===:shift && (q["fine_rings"]["shifts"][2]+=1)
            kind===:exchange && (u["offgrid"]["exchange_actual"]["L"]=.1)
            kind===:source && delete!(u["offgrid"],"sources_inherited")
            reject_signed(check,c,d,u)
        end
        # У подставленной колонки переноса сохраняем верную SHA-256.
        # На X у retained обязаны остаться used_n и L рабочего решения.
        for key in ("used_n","L")
            u = deepcopy(t)
            files = u["offgrid_files"]
            @test files["retained"][key]!=files["transfer"][key]
            dst = joinpath(d,"offgrid","retained",key*".bin")
            bytes = read(dst)
            try
                write(dst,read(joinpath(d,"offgrid","transfer",key*".bin")))
                files["retained"][key] = files["transfer"][key]
                reject_signed(check,c,d,u)
            finally
                write(dst,bytes)
            end
        end
    finally
        write(summary,saved[1])
        write(seal,saved[2])
    end
    for path in (joinpath(d,"inherited","kernels","acoustic_covariance.bin"),
            joinpath(d,"la_pairs","original_rings","kernels","acoustic_covariance.bin"),
            joinpath(d,"la_pairs","fine_rings","kernels","acoustic_covariance.bin"),
            joinpath(d,"offgrid","retained","fresh_n.bin"),
            joinpath(d,"kernels","acoustic_covariance.bin"),joinpath(d,"offgrid","rebuilt","fresh_p.bin"))
        bytes = read(path)
        try
            bad = copy(bytes)
            bad[end] ⊻= 0x01
            write(path,bad)
            @test_throws ArgumentError check(c;restart=d,from=:used)
        finally
            write(path,bytes)
        end
    end
    @test check(c;restart=d)["process"]=="checked"
end

# Различающий контроль на отдельной малой геометрии. При m=0 первая
# граница тонкой шляпки 0,875 мэВ. У пары 12 нижняя граница 1,38 мэВ.
# У пары 22 непрерывная опора есть, но первый из двух углов даёт 1,06 мэВ.
function check_zeros(root,cfg,check)
    dir = mkdir(joinpath(root,"wide"))
    settings = merge(cfg,Dict{String,Any}("kmax_nm_inv"=>.4,"la_nangle"=>2,"la_order"=>16))
    mv(small_card(dir;settings),joinpath(dir,"base.toml"))
    c = card(dir,"masked";model="M8",offgrid=5,shift=0)
    d = joinpath(dir,"result")
    t = R.run_modular(c,d)
    check_kernels(d,t,5)
    q = t["la_pairs"]
    row = first(q["fine_support"]["rows"])
    @test row["kinematic"]==[2] && row["other_zeros"]==[3]
    @test row["opened_ids"]==[2,3] && row["opened_count"]==2
    @test isempty(first(q["original_support"]["rows"])["opened_ids"])
    @test check(c;restart=d)["process"]=="checked"
    summary,seal = joinpath(d,"summary.toml"),joinpath(d,"modular.toml")
    path = joinpath(d,"la_pairs","fine_rings","kernels","acoustic_covariance.bin")
    saved = read(summary),read(seal),read(path)
    shape = Tuple(q["fine_rings"]["covariance"]["shape"])
    C = read!(path,Array{Float64}(undef,shape))
    w = [p["weight"] for p in q["fine_support"]["pairs"]]
    try
        u = deepcopy(t)
        mask = first(u["la_pairs"]["fine_support"]["rows"])
        mask["kinematic"],mask["other_zeros"] = [3],[2]
        mask["kinematic_weight"] = w[3]
        reject_signed(check,c,d,u)
        for kind in (:positive,:forbidden,:angular)
            u = deepcopy(t)
            bad = copy(C)
            if kind===:positive
                bad[:,1,1,1] .*= 2
            else
                # Сохраняем сгруппированное среднее, но добавляем
                # ненулевой вклад в исходную нулевую пару до группировки.
                id = kind===:forbidden ? 2 : 3
                bad[:,1,1,1] .*= .5
                bad[:,1,1,id] .= bad[:,1,1,1].*(w[1]/w[id])
                @test !iszero(bad[:,1,1,id]) && iszero(C[:,1,1,id])
                @test bad[:,1,1,:]*w≈C[:,1,1,:]*w rtol=64eps()
            end
            write(path,bad)
            u["la_pairs"]["fine_rings"]["covariance"]["sha256"] = digest(path)
            reject_signed(check,c,d,u)
        end
    finally
        write(summary,saved[1])
        write(seal,saved[2])
        write(path,saved[3])
    end
    @test check(c;restart=d)["process"]=="checked"
end

function same_step(t,u)
    for key in ("axes","mode_files","channels","metrics","groups","offgrid","offgrid_files",
            "offgrid_controls","kernel_witness","inherited_kernels","la_pairs")
        @test t[key]==u[key]
    end
end

@testset "LA на сетке электронов, четыре опоры и смена оператора при рестарте" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        unused = joinpath(root,"unused")
        check(c;restart=nothing,from=:fresh) = R.run_modular(c,unused;restart,from,check=true)
        check_options(root)
        for (model,s,h) in (("M5",3,1),("M8",5,-1))
            path(name) = joinpath(root,model*name)
            z = card(root,model*"zero";model,offgrid=s,shift=0)
            old_z = card(root,model*"old_zero";model,offgrid=s,shift=0,la_sampling=nothing)
            check_plan(check(z),check(old_z),s,0)
            a = R.run_modular(z,path("zero"))
            b = R.run_modular(old_z,path("old_zero"))
            check_step(path("zero"),a,b,s,0)
            @test !ispath(joinpath(path("old_zero"),"inherited"))
            @test !ispath(joinpath(path("old_zero"),"la_pairs"))
            # У одного и того же теплового старта LA впервые меняет обе
            # свежие инжекции. Различие G,L,P возникает на следующем шаге.
            for key in keys(a["mode_files"])
                @test (a["mode_files"][key]!=b["mode_files"][key])==(key in ("fresh_n","fresh_p"))
            end
            for key in ("centres","transfer")
                @test a["offgrid_files"][key]==b["offgrid_files"][key]
                @test a["offgrid_controls"][key]==b["offgrid_controls"][key]
            end
            c = card(root,model*"field";model,offgrid=s,shift=h)
            old_c = card(root,model*"old_field";model,offgrid=s,shift=h,la_sampling=nothing)
            reject_operator(check,c,path("old_zero"))
            reject_operator(check,old_c,path("zero"))
            d = path("field")
            t = R.run_modular(c,d;restart=path("zero"),from=:fresh)
            u = R.run_modular(old_c,path("old_field");restart=path("old_zero"),from=:fresh)
            check_step(d,t,u,s,h)
            @test t["la_pairs"]==a["la_pairs"]
            @test t["restart_mode"]=="fresh" && t["previous_sha256"]==digest(joinpath(path("zero"),"summary.toml"))
            for key in ("n","p","U")
                @test t["mode_files"]["used_"*key]==a["mode_files"]["fresh_"*key]
                @test u["mode_files"]["used_"*key]==b["mode_files"]["fresh_"*key]
            end
            for key in ("G","L","P","profile")
                @test t["mode_files"][key]!=u["mode_files"][key]
            end
            repeat_step = R.run_modular(c,path("repeat");restart=d,from=:used)
            @test repeat_step["restart_mode"]=="used"
            @test repeat_step["previous_sha256"]==digest(joinpath(d,"summary.toml"))
            same_step(t,repeat_step)
            if model=="M5"
                twice = card(root,"twice";model,offgrid=s,shift=h,free=2,save_free=true)
                direct = R.run_modular(twice,path("twice");restart=path("zero"))
                split = R.run_modular(c,path("split");restart=d)
                @test only(direct["free_files"])==t["mode_files"]
                same_step(direct,split)
                check_tampering(check,c,d,t)
            else
                reverse = card(root,"reverse";model,offgrid=s,shift=-h,prepare="damped",steps=1,
                    accelerator="diagonal")
                v = R.run_modular(reverse,path("reverse");restart=d)
                @test v["shift"]==-t["shift"] && v["kernel_witness"]==t["kernel_witness"]
                @test v["la_pairs"]==t["la_pairs"]
                @test only(v["preparation"])["mode"]=="damped" && only(v["checks"])["mode"]=="free"
                @test check(c;restart=path("reverse"))["process"]=="checked"
            end
        end
        check_zeros(root,cfg,check)
        @test !ispath(unused)
    end
end
end
