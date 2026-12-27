module EquilibriumModularSTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("equilibrium_pair.jl")

# Независимая таблица. Даже при отключении LO у S0/S2 остаётся
# неупругая акустика. Названия каналов совпадают с именами на диске.
const CHANNELS = Dict(
    "S0"=>("acoustic",),
    "S1"=>("acoustic","LO"),
    "S2"=>("acoustic","impurity"),
    "S3"=>("acoustic","LO","impurity"),
    "S4"=>("acoustic","LO","impurity","alloy"),
    "S5"=>("acoustic","LO","impurity","alloy","IFR"))
const IDS = ("S0","S1","S2","S3","S4","S5")
const MATCH = Dict("S1"=>"M5","S3"=>"M6","S4"=>"M7","S5"=>"M8")
const BDD = "bdd_coordinates"
const JOINT = (;offgrid=3,la_sampling="resolved",quadrature="adaptive",cell_level=2,
    guard_order=2,accelerator="diagonal",save_free=true)
digest(file) = bytes2hex(open(sha256,file))

function fixture(root;wannier=false)
    cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
        "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
        "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
        "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
    if wannier
        # Обе проекции на одних девяти координатах. Грани слоёв и
        # дискретизация легированного слоя те же, что в базовой задаче.
        cfg["cells"] = [1,2,1,2,2,1]
        cfg["rank"] = 9
    end
    mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
    # Относительный путь сохраняется и при проверке на другом узле.
    study = joinpath(root,"point.yaml")
    doc = YAML.load_file(study)
    sources = doc["configuration"]["sources"]
    input = only(sources)
    cp(input,joinpath(root,basename(input)))
    doc["configuration"]["sources"] = [basename(input)]
    YAML.write_file(study,doc)
    return root
end

function card(root,name,model;options...)
    r = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml",
        "model"=>model,"shift"=>0,"check_pairs"=>true)
    for (k,v) in pairs(options)
        isnothing(v) ? delete!(r,String(k)) : (r[String(k)]=v)
    end
    path = joinpath(root,name*".toml")
    open(io->TOML.print(io,r;sorted=true),path,"w")
    return path
end

function profile(t,id,rep)
    active = CHANNELS[id]
    @test t["model"]==Dict("id"=>id,"representation"=>rep,
        "lo"=>("LO" in active ? "bulk_single_mode" : "off"),"la"=>"inelastic_paired",
        "impurity"=>("impurity" in active),"alloy"=>("alloy" in active),"ifr"=>("IFR" in active),
        "groups"=>"one_per_channel","covariance"=>"D")
    @test t["request"]["model"]==id && get(t["request"],"representation",BDD)==rep
    @test t["diagnostic_only"] && t["physical_validation"]=="pending"
    @test t["plan"]["modes"]==(rep==BDD ? 0 : rep=="wannier_5" ? 5 : 8)
    @test t["operator"]["tails"]==(rep==BDD ? 0 : 1)
    @test t["iteration"]["check_pairs"] && t["plan"]["nk"]==2
    p = t["passport"]
    @test p["acoustic"]["model"]=="inelastic" && !p["acoustic"]["elastic"]
    @test p["acoustic"]["shifts"]==2 && p["lo_steps"]==8
    @test p["donor_center_nm"]==23. && p["sheet_cm2"]>0
    @test sum(p["donor_cells_cm2"])≈p["sheet_cm2"] rtol=2.e-13
    @test p["error_nm"]<=p["tolerance_nm"]
    @test length(p["donor_cells_cm2"])==t["plan"]["nz"]
    @test t["environment"]["required_memory_bytes"]>=t["plan"]["required_bytes"]
end

function block(dir,name,record,T,dims)
    file = joinpath(dir,name*".bin")
    @test record==Dict("shape"=>collect(dims),"element"=>string(T),"sha256"=>digest(file))
    @test filesize(file)==sizeof(T)*prod(dims)
    x = read!(file,Array{T}(undef,dims))
    @test all(isfinite,x)
    return x
end

function covariance(dir,t,name,groups=1)
    k = t["kernel_witness"][name]
    @test k["group"]==(groups==1 ? [1,1] : [1,2])
    dims = (t["axes"]["nz"],1,length(k["shifts"]),groups*(groups+1)÷2)
    return block(joinpath(dir,"kernels"),name*"_covariance",k["covariance"],Float64,dims)
end

# Прямая свёртка в обратном порядке. Сначала берём вклад входного
# кольца и энергии, затем распределяем его по двум выходным энергиям.
# При нулевой передаче единственный вклад имеет единичный вес.
function accumulate_s!(n,p,L,P,w,C,kernel)
    z,ne = size(n)
    for (r,m) in enumerate(kernel["shifts"])
        em,ab = kernel["emission"][r],kernel["absorption"][r]
        for j in eachindex(w), e in 1:ne, i in 1:z
            x = w[j]*C[i,1,r,1]*L[i,i,e,j]
            y = w[j]*C[i,1,r,1]*P[i,i,e,j]
            if iszero(m)
                n[i,e] += x
                p[i,e] += y
                continue
            end
            if e>m
                n[i,e-m] += em*x
                p[i,e-m] += ab*y
            end
            if e+m<=ne
                n[i,e+m] += ab*x
                p[i,e+m] += em*y
            end
        end
    end
end

function sources(dir,t)
    a,files = t["axes"],t["mode_files"]
    z,e = a["nz"],a["ne"]
    read_matrix(name) = block(dir,name,files[name],ComplexF64,(z,z,e,2))
    G,L,P = read_matrix("G"),read_matrix("L"),read_matrix("P")
    @test G[:,:,:,1]!=G[:,:,:,2] && L[:,:,:,1]!=L[:,:,:,2] && P[:,:,:,1]!=P[:,:,:,2]
    n,p = zeros(ComplexF64,z,e),zeros(ComplexF64,z,e)
    channels = Set(CHANNELS[t["model"]["id"]])
    g = t["groups"]
    @test keys(t["kernel_witness"])==keys(t["channels"])==keys(g["channels"])==channels
    @test Set(r["channel"] for r in g["transfers"])==channels
    @test g["plan_matches"] && g["groups"]==g["rings"]["groups"]==1
    @test sum(g["charge"])≈t["metrics"]["I"] rtol=2.e-13
    @test Set(readdir(joinpath(dir,"kernels")))==Set(name*"_covariance.bin" for name in channels)
    s = get(t["request"],"offgrid",1)
    for name in channels
        k = t["kernel_witness"][name]
        C = covariance(dir,t,name)
        shifts = name=="LO" ? [8s] : name=="acoustic" ?
            collect(0:(s==1 ? 2 : 4)) : [0]
        @test k["shifts"]==shifts && haskey(t["channels"][name],"pairs")
        @test [r["shift"] for r in g["transfers"] if r["channel"]==name]==shifts
        @test any(>(0.),C)
        if name=="acoustic"
            @test any(>(0.),C[:,:,2,1]) && k["emission"][2]>k["absorption"][2]>0
        end
        accumulate_s!(n,p,L,P,a["wk"],C,k)
    end
    for (key,expected) in (("fresh_n",n),("fresh_p",p))
        A = read_matrix(key)
        @test isequal(A[:,:,:,1],A[:,:,:,2])
        @test all(iszero(A[i,j,u,1]) for i in 1:z,j in 1:z,u in 1:e if i != j)
        @test [A[i,i,u,1] for i in 1:z,u in 1:e]≈expected rtol=2.e-13
    end
end

function match_model(dir,t,other,r)
    @test r["model"]["id"]==MATCH[t["model"]["id"]]
    @test r["model"]["groups"]=="two_lo_one_elsewhere"
    for key in ("representation","lo","la","impurity","alloy","ifr","covariance")
        @test t["model"][key]==r["model"][key]
    end
    @test t["axes"]==r["axes"] && t["passport"]==r["passport"] && t["mu"]==r["mu"]
    @test keys(t["channels"])==keys(r["channels"])
    for name in keys(t["channels"])
        name=="LO" && continue
        @test t["kernel_witness"][name]==r["kernel_witness"][name]
        @test t["channels"][name]==r["channels"][name]
    end
    for key in keys(t["mode_files"])
        @test (t["mode_files"][key]!=r["mode_files"][key])==(key in ("fresh_n","fresh_p"))
    end
    # В M два кольца дают три независимые пары. Для одной группы
    # учитываются обе перестановки межкольцевой пары в исходной мере.
    C = covariance(other,r,"LO",2)
    a,b = t["axes"]["wk"]./sum(t["axes"]["wk"])
    direct = a^2*C[:,:,:,1]+2a*b*C[:,:,:,2]+b^2*C[:,:,:,3]
    @test covariance(dir,t,"LO")[:,:,:,1]≈direct rtol=2.e-13
end

function added_channel(x,y,name)
    @test Set(keys(y["channels"]))==union(Set(keys(x["channels"])),Set((name,)))
    @test x["passport"]["donor_cells_cm2"]==y["passport"]["donor_cells_cm2"]
    @test x["mu"]==y["mu"] && x["axes"]==y["axes"]
    for k in keys(x["channels"])
        @test x["kernel_witness"][k]==y["kernel_witness"][k]
    end
    # До первой подстановки источники заданы одинаково. Ядро нового
    # канала меняет обе свежие инжекции. Заряд и шаг Пуассона не меняются.
    for key in keys(x["mode_files"])
        @test (x["mode_files"][key]!=y["mode_files"][key])==(key in ("fresh_n","fresh_p"))
    end
end

function reject(f,check,dir,t)
    summary,seal = joinpath(dir,"summary.toml"),joinpath(dir,"modular.toml")
    saved = read(summary),read(seal)
    try
        u = deepcopy(t)
        f(u)
        R._equilibrium_publish(dir,R._modular_seal(u),"modular.toml")
        u["seal_sha256"] = digest(seal)
        R._equilibrium_publish(dir,u)
        @test_throws ArgumentError check(dir)
    finally
        write(summary,saved[1])
        write(seal,saved[2])
    end
end

function tamper_profile(check,d,t)
    # Обе подписи обновляются. Профиль, представление, группы колец
    # и заданный в Пуассоне лист проверяются независимо друг от друга.
    for (key,value) in (("representation","wannier_5"),("lo","off"),
            ("groups","two_lo_one_elsewhere"),("impurity",false),("covariance","full"))
        reject(check,d,t) do u
            u["model"][key] = value
        end
    end
    reject(check,d,t) do u
        u["request"]["representation"] = "wannier_5"
    end
    reject(check,d,t) do u
        u["plan"]["modes"] = 5
    end
    reject(check,d,t) do u
        u["projector_re"][1] = .5
    end
    reject(check,d,t) do u
        u["passport"]["donor_cells_cm2"] .*= 0.
    end
    reject(check,d,t) do u
        u["passport"]["sheet_cm2"] = 0.
    end
    reject(check,d,t) do u
        u["kernel_witness"]["LO"]["group"][2] = 2
    end
    reject(check,d,t) do u
        u["kernel_witness"]["LO"]["shifts"][1] -= 1
    end
    reject(check,d,t) do u
        delete!(u["groups"]["channels"],"impurity")
    end
    @test check(d)["process"]=="checked"
end

function joint_plan(t,s)
    p = t["plan"]
    la = p["la_sampling"]
    @test p["ne"]==49s && p["offgrid"]["factor"]==s
    @test p["shift"]==s*t["request"]["shift"]
    @test la["coarse_shifts"]==2 && la["fine_shifts"]==(s==3 ? 4 : 6)
    @test la["step"]==p["step"] && la["pair_version"]==1
    @test t["operator"]["la_sampling"]=="resolved"
    @test p["cell"]["max_nodes"]==3 && p["cell"]["max_real"]==7
    @test p["joint_la"]==Dict("version"=>1,"extra_bytes"=>12p["matrix"]+2^20)
    @test t["environment"]["required_memory_bytes"]==
        p["required_bytes"]+la["extra_bytes"]+p["joint_la"]["extra_bytes"]
end

function joint_result(d,t,n)
    id = t["model"]["id"]
    profile(t,id,BDD)
    joint_plan(t,3)
    sources(d,t)
    active = Set(CHANNELS[id])
    old,new = t["inherited_kernels"],t["kernel_witness"]
    @test keys(old)==keys(new)==active
    @test old["acoustic"]["shifts"]==[0,3,6] && new["acoustic"]["shifts"]==[0,1,2,3,4]
    @test old["acoustic"]["group"]==new["acoustic"]["group"]==[1,1]
    for key in ("original_rings","fine_rings")
        @test t["la_pairs"][key]["group"]==[1,2]
    end
    @test all(k->k=="acoustic" || new[k]==old[k],active)
    @test t["steps"]==length(t["checks"])==length(t["cell_files"])==n
    @test length(t["free_files"])==n-1 && isempty(t["preparation"])
    previous = nothing
    for i in 1:n
        files = i==n ? t["mode_files"] : t["free_files"][i]
        centres = t["cell_files"][i]
        row = t["checks"][i]
        @test row["mode"]=="free" && row["step"]==centres["step"]==i
        @test keys(centres["channels"])==active && !row["cell"]["coverage_verified"]
        for key in ("n","p","U")
            @test centres["mode_files"]["used_"*key]==files["used_"*key]
            if !isnothing(previous)
                @test files["used_"*key]==previous["fresh_"*key]
            end
        end
        previous = files
    end
    # Сравниваем перенос на уточнённую сетку, пересборку на центрах
    # и на средних. В каждом случае обе LA получают одни и те же L,P.
    f = t["offgrid_files"]
    r = t["offgrid_controls"]
    @test keys(f)==keys(r)==Set(("centres","transfer","rebuilt","retained","held"))
    @test all(v->keys(v["channels"])==active,values(r))
    direct = last(t["cell_files"])
    for (left,right,y,b) in (("transfer","rebuilt",f["rebuilt"],r["rebuilt"]),
            ("retained","direct",direct["mode_files"],direct),
            ("held","result",t["mode_files"],t))
        @testset "$left → $right" begin
            for key in keys(y)
                @test (f[left][key]!=y[key])==(key in ("fresh_n","fresh_p"))
            end
            for name in active
                @test (r[left]["channels"][name]!=b["channels"][name])==(name=="acoustic")
            end
        end
    end
end

# Можно оставить тот же вход и все успешные выходы для независимого чтения.
function exercise(root)
    fixture(root)
    w = fixture(mkdir(joinpath(root,"wannier"));wannier=true)
    unused = joinpath(root,"unused")
    check(c,dir=nothing) = R.run_modular(c,unused;restart=dir,check=true)
    for id in ("S","s0","S6","S01")
        @test_throws ArgumentError check(card(root,"bad",id))
    end
    for id in ("S4","S5"), rep in ("wannier_5","wannier_8")
        @test_throws ArgumentError check(card(w,"bad",id;representation=rep))
    end
    for bad in ((;representation="wannier_6"),(;representation=true),(;groups="all_rings"),
            (;lo="bulk_single_mode"),(;impurity=true),(;accelerator="block"),
            (;accelerator="wannier"),(;tails=1))
        @test_throws ArgumentError check(card(root,"bad","S0";bad...))
    end
    for bad in ((;offgrid=7),(;dispersion="truncated"),(;backend="direct"),
            (;history=2),(;check_pairs=false),(;free=2,save_free=false),
            (;la_sampling="inherited"),(;accelerator="block"))
        @test_throws ArgumentError check(card(root,"bad","S3";JOINT...,bad...))
    end

    # Все 6+4+4 сочетаний. Для проекций нужны настоящие координаты
    # в материале и свой проектор, даже при той же диагонали рассеяния.
    completed = 0
    centres = Dict{String,Any}()
    for id in IDS
        reps = id in ("S4","S5") ? (BDD,) : (BDD,"wannier_5","wannier_8")
        for rep in reps
            area = rep==BDD ? root : w
            name = id*"_"*rep
            c = card(area,name,id;representation=rep)
            plan = check(c)
            profile(plan,id,rep)
            @test plan["process"]=="checked" && !ispath(unused)
            @test plan["plan"]["nz"]==(rep==BDD ? 7 : 9)
            d = joinpath(area,"out_"*name)
            t = R.run_modular(c,d)
            @test t["process"]=="completed" && t["input_sha256"]==digest(c)
            @test t["plan"]==plan["plan"] && t["seal_sha256"]==digest(joinpath(d,"modular.toml"))
            profile(t,id,rep)
            sources(d,t)
            @test check(c,d)["process"]=="checked"
            completed += 1
            if rep!=BDD
                other = rep=="wannier_5" ? "wannier_8" : "wannier_5"
                @test_throws ArgumentError check(card(w,"changed",id;representation=other),d)
                @test_throws ArgumentError check(card(w,"joint",id;representation=rep,JOINT...))
                a = check(card(w,"warm",id;representation=rep,accelerator="wannier",
                    prepare="thermal",steps=1),d)
                @test a["iteration"]["accelerator"]=="wannier"
                continue
            end
            plain = card(root,id,id)
            centres[id] = t
            implied = check(plain,d)
            @test implied["model"]==t["model"] && implied["plan"]==t["plan"]
            if haskey(MATCH,id)
                m = MATCH[id]
                mc = card(root,m,m)
                other = joinpath(root,"out_"*m)
                r = R.run_modular(mc,other)
                match_model(d,t,other,r)
                @test check(mc,other)["process"]=="checked"
                @test_throws ArgumentError check(mc,d)
                @test_throws ArgumentError check(plain,other)
            end
            if id=="S3"
                tamper_profile(x->check(c,x),d,t)
                @test_throws ArgumentError check(card(root,"no_impurity","S1"),d)
            end
            if id in ("S1","S3")
                field = card(root,"from_zero_"*id,id;shift=1)
                next = R.run_modular(field,joinpath(root,"fresh_"*id);restart=d,from=:fresh)
                @test next["previous_sha256"]==digest(joinpath(d,"summary.toml"))
                @test next["restart_mode"]=="fresh" && next["mu"]==t["mu"]
                for key in ("n","p","U")
                    @test next["mode_files"]["used_"*key]==t["mode_files"]["fresh_"*key]
                end
            end
        end
    end
    @test completed==14
    for (x,y,channel) in (("S0","S1","LO"),("S2","S3","LO"),
            ("S0","S2","impurity"),("S1","S3","impurity"),
            ("S3","S4","alloy"),("S4","S5","IFR"))
        added_channel(centres[x],centres[y],channel)
    end

    for id in IDS
        for s in (3,5)
            t = check(card(root,"joint",id;JOINT...,offgrid=s,shift=1,free=8))
            profile(t,id,BDD)
            joint_plan(t,s)
            centre = check(card(root,"centres",id;offgrid=s,la_sampling="resolved"))
            @test centre["plan"]["la_sampling"]==t["plan"]["la_sampling"]
            @test !haskey(centre["plan"],"cell") && !haskey(centre["plan"],"joint_la")
        end
        if id in ("S1","S3")
            # В том же совместном операторе меняется только запрошенный
            # объём списка отметок. Цена прохода по фазам остаётся общей.
            for limit in (4096,8192)
                t = check(card(root,"guard",id;JOINT...,shift=1,free=8,cell_rule="resonance",
                    cell_level=5,guard_order=32,cell_moments=true,cell_support="refine",
                    cell_candidate_limit=limit))
                profile(t,id,BDD)
                cell = t["plan"]["cell"]
                @test t["operator"]["cell_candidate_limit"]==limit
                @test cell["candidate_capacity"]==min(limit,6762)
                @test cell["max_nodes"]==31 && cell["max_real"]==81
                @test t["plan"]["joint_la"]["version"]==1
            end
        end
        for options in ((;offgrid=3,phase_power=true),(;radial_rule="gauss"),
                (;prepare="transfer_newton",steps=225,accelerator="diagonal",
                    newton_acceptance="direct",free=8,save_free=true))
            @test check(card(root,"option",id;shift=-1,options...))["process"]=="checked"
        end
    end

    for id in ("S0","S1","S2","S3")
        n = id in ("S1","S3") ? 8 : 1
        shift = id in ("S0","S1") ? 1 : -1
        c = card(root,"series_"*id,id;JOINT...,shift,free=n)
        d = joinpath(root,"field_"*id)
        t = R.run_modular(c,d)
        joint_result(d,t,n)
        one = card(root,"one_"*id,id;JOINT...,shift)
        @test check(one,d)["process"]=="checked"
        @test_throws ArgumentError check(card(root,"wrong",id;JOINT...,shift,la_sampling=nothing),d)
        @test_throws ArgumentError check(card(root,"wrong",id;JOINT...,shift,offgrid=5),d)
        if n==8
            again = R.run_modular(one,joinpath(root,"again_"*id);restart=d,from=:used)
            @test again["previous_sha256"]==digest(joinpath(d,"summary.toml"))
            @test again["mode_files"]==t["mode_files"] && again["metrics"]==t["metrics"]
            @test only(again["checks"])["cell"]==last(t["checks"])["cell"]
            @test again["offgrid_files"]==t["offgrid_files"] && again["offgrid"]==t["offgrid"]
        else
            # Отсутствие LO проверяем на диске и в журнале обеих мер LA.
            for witness in ("kernel_witness","inherited_kernels")
                reject(x->check(one,x),d,t) do u
                    u[witness]["LO"] = deepcopy(u[witness]["acoustic"])
                end
            end
            reject(x->check(one,x),d,t) do u
                u["groups"]["channels"]["LO"] = deepcopy(u["groups"]["channels"]["acoustic"])
            end
        end
        for witness in ("kernel_witness","inherited_kernels")
            reject(x->check(one,x),d,t) do u
                u[witness]["acoustic"]["group"][2] = 2
            end
            reject(x->check(one,x),d,t) do u
                u[witness]["acoustic"]["absorption"][2] *= .5
            end
        end
        @test check(one,d)["process"]=="checked"
    end
    @test !ispath(unused)
    return nothing
end
end
