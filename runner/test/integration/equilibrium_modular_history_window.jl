module EquilibriumModularHistoryWindowTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

digest(path) = bytes2hex(open(sha256,path))

function card(root,name;options...)
    r = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml","model"=>"M5",
        "shift"=>0,"accelerator"=>"diagonal","prepare"=>"thermal","steps"=>1,"free"=>1,
        "history"=>3,"blend"=>.5,"check_pairs"=>true,"save_history"=>true)
    for (k,v) in pairs(options)
        isnothing(v) ? delete!(r,String(k)) : (r[String(k)]=v)
    end
    path = joinpath(root,name*".toml")
    open(io->TOML.print(io,r;sorted=true),path,"w")
    return path
end

function plan(t)
    req,p = t["request"],t["plan"]
    nz,ne,nk = p["nz"],p["ne"],p["nk"]
    compact = req["accelerator"]=="diagonal"
    ring = ne*(compact ? nz : nz*(nz+1)÷2)
    w = p["history_window"]
    @test req["save_history"]===true && !haskey(t["iteration"],"save_history")
    @test w["packed"]==3ring*nk+nz && w["capacity"]==req["history"]
    @test w["disk_bytes"]==32*w["packed"]*min(req["steps"],req["history"])
    @test w["extra_bytes"]>0 && t["environment"]["required_memory_bytes"]>=p["required_bytes"]
    @test t["environment"]["required_disk_bytes"]>=w["disk_bytes"]
    return (;compact,ring,nz,nk,packed=w["packed"])
end

# После смешивания диагональных источников сначала ограничивается
# знак, а в нуле заново заполняется ширина при последнем μ.
function check_diagonal(firstdir,t,trial,coeff)
    a = t["axes"]
    nz,ne,nk = a["nz"],a["ne"],a["nk"]
    block = nz*ne*nk
    pair(i) = reshape(max.(0.,real.(trial[i*block+1:(i+1)*block,:])*coeff),nz,ne,nk)
    n,p = pair(1),pair(2)
    if t["iteration"]["prepare"]=="thermal"
        x = reshape((a["en"].-t["mu"])./a["kT"],1,ne,1)
        total = n+p
        n,p = total./(1 .+ exp.(x)),total./(1 .+ exp.(-x))
    end
    for (name,expected) in (("n",n),("p",p))
        A = read!(joinpath(firstdir,"used_"*name*".bin"),zeros(ComplexF64,nz,nz,ne,nk))
        @test [A[i,i,e,k] for i=1:nz,e=1:ne,k=1:nk]≈expected rtol=2e-12 atol=1e-14
    end
end

# Прямое чтение столбцов в порядке F. Сверяем хвосты U, кольцевые
# нормы и результат последнего смешивания с первым свободным входом.
function window(dir,t;inherited=0,discarded=0)
    (;compact,ring,nz,nk,packed) = plan(t)
    req,w,rows = t["request"],t["history_window"],t["preparation"]
    @test t["seal_sha256"]==digest(joinpath(dir,"modular.toml"))
    @test TOML.parsefile(joinpath(dir,"modular.toml"))["history_window"]==w
    @test TOML.parsefile(joinpath(dir,"summary.toml"))["history_window"]==w
    @test w["schema"]=="qcl-modular-history/v1" && w["compact"]===compact
    @test w["method"]==get(req,"anderson","fixed") && w["packed"]==packed
    @test w["inherited"]==inherited && w["discarded"]==discarded
    n = w["completed"]
    m = min(n,req["history"])
    @test n==length(rows)==req["steps"]
    @test t["steps"]==n+req["free"]<=1050-discarded
    @test [r["step"] for r in rows]==collect(1:n)
    @test [r["step"] for r in t["checks"]]==collect(n+1:t["steps"])
    @test all(i->length(rows[i]["mixing"]["coeff"])==min(i,req["history"]),1:n)
    @test last(rows)["mu"]==t["mu"]==first(t["checks"])["mu"]
    fixed = w["method"]=="fixed"
    if fixed
        @test length(w["scale"])==5 && all(x->isfinite(x) && x>0,w["scale"])
        @test w["scale"][4:5]==[1.e-22,.01sqrt(nz)]
    else
        @test isempty(w["scale"])
    end
    files = w["files"]
    area = joinpath(dir,"history")
    @test keys(files)==Set(("residual","trial"))
    @test Set(readdir(area))==Set(("residual.bin","trial.bin"))
    function read_columns(name)
        meta,file = files[name],joinpath(area,name*".bin")
        @test meta["shape"]==[packed,m] && meta["element"]=="ComplexF64"
        @test digest(file)==meta["sha256"] && filesize(file)==16packed*m
        A = read!(file,Matrix{ComplexF64}(undef,packed,m))
        @test all(isfinite,A) && (!compact || all(isreal,A))
        return A
    end
    delta,trial = read_columns("residual"),read_columns("trial")
    for j in 1:m
        row = rows[n-m+j]
        du = delta[end-nz+1:end,j]
        @test all(isreal,du)
        if fixed
            @test maximum(abs,du)*w["scale"][5]≈row["metrics"]["dU"] rtol=2e-14
        else
            joint = row["mixing"]["joint"]
            @test real.(du)==joint["dU"]
            blocks = reshape(delta[1:end-nz,j],ring,nk,3)
            for (g,key) in enumerate(("width","n","p"))
                norm2 = sum(t["axes"]["wk"][k]*sum(abs2,view(blocks,:,k,g)) for k=1:nk)
                @test norm2≈last(joint[key]) rtol=2.e-12
            end
        end
    end
    firstdir = req["free"]==1 ? dir : joinpath(dir,"free_1")
    U = read!(joinpath(firstdir,"used_U.bin"),zeros(nz))
    coeff = last(rows)["mixing"]["coeff"]
    combined = real.(trial[end-nz+1:end,:])*coeff
    @test combined≈U rtol=2e-12 atol=1e-14
    compact && check_diagonal(firstdir,t,trial,coeff)
    return (;delta,trial)
end

function continue_from(root,name,c,dir,t,reference)
    events = Int[]
    dest = joinpath(root,name)
    out = R.run_modular(c,dest;restart=dir,from=:history,observe=r->push!(events,r.step))
    old = t["history_window"]
    inherited = old["completed"]
    discarded = old["discarded"]+length(t["checks"])
    @test out["previous_sha256"]==digest(joinpath(dir,"summary.toml"))
    @test out["restart_mode"]=="history" && events==collect(inherited+1:out["steps"])
    @test out["preparation"][1:inherited]==t["preparation"]
    @test out["method_usage"]["inherited"]==inherited
    @test out["method_usage"]["history_steps"]==length(out["preparation"])-inherited
    data = window(dest,out;inherited,discarded)
    if !isnothing(reference)
        for key in ("preparation","checks","steps","tail","mu","mode_files","metrics","channels")
            @test isequal(out[key],reference[key])
        end
        @test get(out,"free_files",nothing)==get(reference,"free_files",nothing)
        @test out["history_window"]["files"]==reference["history_window"]["files"]
        @test out["history_window"]["scale"]==reference["history_window"]["scale"]
    end
    return out,data
end

function reseal(dir,u)
    R._equilibrium_publish(dir,R._modular_seal(u),"modular.toml")
    u["seal_sha256"] = digest(joinpath(dir,"modular.toml"))
    R._equilibrium_publish(dir,u)
end

# Изменённые копии получают новую подпись. Вариант с подменой самих
# векторов проходит через восстановление Solver до следующего шага.
function tamper(root,dir,t,next,ordinary)
    summary,seal = joinpath(dir,"summary.toml"),joinpath(dir,"modular.toml")
    originals = read(summary),read(seal)
    check(c=next;from=:history) = R.run_modular(c,joinpath(root,"unused");restart=dir,from,check=true)
    try
        for change in (:remove,:request,:plan,:blend,:pairs,:schema,:method,:compact,:packed,:count,
                :inherited,:discarded,:scale,:shape,:element,:hash,:file,:step,:coeff)
            bad = deepcopy(t)
            w = bad["history_window"]
            change===:remove && delete!(bad,"history_window")
            change===:request && delete!(bad["request"],"save_history")
            change===:plan && (bad["plan"]["history_window"]["disk_bytes"]+=1)
            change===:blend && (bad["iteration"]["blend"]=.25)
            change===:pairs && (bad["iteration"]["check_pairs"]=false)
            change===:schema && (w["schema"]="qcl-modular-history/v0")
            change===:method && (w["method"]="fixed")
            change===:compact && (w["compact"]=false)
            change===:packed && (w["packed"]+=1)
            change===:count && (w["completed"]+=1)
            change===:inherited && (w["inherited"]=1)
            change===:discarded && (w["discarded"]=1)
            change===:scale && (w["scale"]=[1.])
            change===:shape && reverse!(w["files"]["trial"]["shape"])
            change===:element && (w["files"]["residual"]["element"]="Float64")
            change===:hash && (w["files"]["trial"]["sha256"]=repeat("0",64))
            change===:file && delete!(w["files"],"residual")
            change===:step && (first(bad["preparation"])["step"]=0)
            change===:coeff && (last(bad["preparation"])["mixing"]["coeff"][1]+=.1)
            reseal(dir,bad)
            @test_throws ArgumentError check()
        end
    finally
        write(summary,originals[1])
        write(seal,originals[2])
    end
    for key in ("residual","trial")
        file = joinpath(dir,"history",key*".bin")
        original = read(file)
        try
            changed = copy(original)
            changed[1] ⊻= 0x01
            write(file,changed)
            @test_throws ArgumentError check()
            @test_throws ArgumentError check(ordinary;from=:fresh)
            write(file,original[1:end-1])
            @test_throws ArgumentError check(ordinary;from=:used)
        finally
            write(file,original)
        end
    end
    for trial in (true,false)
        file = trial ? joinpath(dir,"history","trial.bin") : joinpath(dir,"free_1","used_U.bin")
        original = read(file)
        try
            bad = deepcopy(t)
            bytes = copy(original)
            if trial
                meta = bad["history_window"]["files"]["trial"]
                data = reshape(reinterpret(ComplexF64,bytes),meta["shape"]...)
                data[end,:] .+= .125
            else
                meta = first(bad["free_files"])["used_U"]
                reinterpret(Float64,bytes)[1] += .125
            end
            write(file,bytes)
            meta["sha256"] = digest(file)
            reseal(dir,bad)
            @test_throws ArgumentError R.run_modular(next,joinpath(root,"broken_$trial");restart=dir,from=:history)
        finally
            write(file,original)
            write(summary,originals[1])
            write(seal,originals[2])
        end
    end
    @test check()["process"]=="checked"
end

@testset "Перенос окна Андерсона между подготовками" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        unused = joinpath(root,"unused")
        check(c;restart=nothing,from=:fresh) = R.run_modular(c,unused;restart,from,check=true)
        for bad in ((;history=0),(;history=1),(;history=25),(;save_history=false),
                (;save_history=1),(;save_history="true"),(;free=2),(;free=2,save_free=false),
                (;steps=0,prepare="none"),(;prepare="transfer_newton",shift=1))
            @test_throws ArgumentError check(card(root,"bad";bad...))
        end
        ordinary = card(root,"ordinary";steps=0,prepare="none",save_history=nothing)
        @test !haskey(check(ordinary)["plan"],"history_window")
        @test plan(check(card(root,"depth";history=24))).compact
        joint = (;anderson="joint_floor")
        a = card(root,"head";joint...,free=2,save_free=true)
        b = card(root,"middle";joint...,steps=2)
        c = card(root,"end";joint...,steps=4,free=2,save_free=true)
        @test_throws ArgumentError check(b;from=:history)
        directdir,dir = joinpath(root,"direct"),joinpath(root,"first")
        reference = R.run_modular(c,directdir)
        window(directdir,reference)
        firstpart = R.run_modular(a,dir)
        initial = window(dir,firstpart)
        @test plan(check(b;restart=dir,from=:history)).compact
        for bad in ((;steps=1),(;history=2),(;anderson="joint"),(;anderson=nothing),
                (;accelerator="none"),(;blend=.4),(;prepare="damped"),(;model="M8"),
                (;save_history=nothing),(;check_pairs=false),(;seed_factor=2.),(;dispersion="truncated"))
            target = card(root,"change";joint...,steps=2,bad...)
            @test_throws ArgumentError check(target;restart=dir,from=:history)
        end
        tamper(root,dir,firstpart,b,ordinary)
        middle,overlap = continue_from(root,"second",b,dir,firstpart,nothing)
        @test overlap.delta[:,1]==initial.delta[:,1] && overlap.trial[:,1]==initial.trial[:,1]
        second = joinpath(root,"second")
        # Две свободные проверки первого участка и одна второго уже потрачены.
        boundary = card(root,"limit";joint...,steps=1046)
        @test check(boundary;restart=second,from=:history)["process"]=="checked"
        @test_throws ArgumentError check(card(root,"over";joint...,steps=1047);restart=second,from=:history)
        final,rolled = continue_from(root,"resumed",c,second,middle,reference)
        @test final["history_window"]["discarded"]==3
        @test rolled.delta[:,1]==overlap.delta[:,2] && rolled.trial[:,1]==overlap.trial[:,2]

        # Обычный рестарт повторяет последний свободный шаг или берёт
        # свежий выход. Любая новая подготовка начинает пустое окно.
        replay = joinpath(root,"replay")
        repeated = R.run_modular(ordinary,replay;restart=dir,from=:used)
        @test repeated["mode_files"]==firstpart["mode_files"] && !haskey(repeated,"history_window")
        @test_throws ArgumentError check(b;restart=replay,from=:history)
        resetdir = joinpath(root,"reset")
        reset = R.run_modular(b,resetdir;restart=dir,from=:fresh)
        window(resetdir,reset)
        @test first(reset["preparation"])["mixing"]["coeff"]==[1.]

        # Полная упаковка и постоянные масштабы. Ровно заполненное
        # окно глубины два сдвигается на первом же продолжении.
        full = (;accelerator="none",prepare="damped",shift=-1,history=2)
        base = card(root,"full";full...,steps=2)
        next = card(root,"longer";full...,steps=3)
        fd = joinpath(root,"fixed")
        previous = R.run_modular(base,fd)
        window(fd,previous)
        whole = R.run_modular(next,joinpath(root,"whole"))
        continue_from(root,"fixed_again",next,fd,previous,whole)
        # У fixed нет отдельных таблиц Грама в журнале. Изменяем
        # ранние строки, сохраняя все последние состояния и подписи.
        for change in (:coeff,:nan,:mu,:short,:early,:ready)
            bad = deepcopy(previous)
            rows = bad["preparation"]
            change===:coeff && (last(rows)["mixing"]["coeff"]=[1.,1.])
            change===:nan && (first(rows)["mixing"]["coeff"][1]=NaN)
            change===:mu && (first(rows)["mu"]=Inf)
            change===:short && (bad["request"]["steps"]=bad["iteration"]["steps"]=3)
            if change in (:ready,:early)
                # Ни в середине префикса, ни в его конце не должен
                # сработать критерий остановки до возобновления.
                m = (change===:early ? first(rows) : last(rows))["metrics"]
                for key in ("wn","wp","width","dU","rP")
                    m[key] = 0.
                end
                m["I"] = 1.
            end
            reseal(fd,bad)
            @test_throws ArgumentError check(next;restart=fd,from=:history)
        end
        bad = deepcopy(previous)
        bad["history_window"]["scale"][5] *= 2.
        reseal(fd,bad)
        @test_throws ArgumentError R.run_modular(next,joinpath(root,"altered_scale");restart=fd,from=:history)

        # При включении поля заполнение меняется один раз до первого шага.
        field = (;anderson="joint",shift=2,prepare="transfer")
        head = card(root,"field";field...,start_fraction=.75)
        rest = card(root,"rest";field...,steps=3,offset=true)
        long = card(root,"series";field...,steps=3,offset=true,start_fraction=.75)
        origin = joinpath(root,"origin")
        prefix = R.run_modular(head,origin;restart=directdir)
        window(origin,prefix)
        @test_throws ArgumentError check(long;restart=origin,from=:history)
        @test_throws ArgumentError check(card(root,"flip";field...,shift=-2,steps=3);restart=origin,from=:history)
        series = R.run_modular(long,joinpath(root,"series");restart=directdir)
        resumed,_ = continue_from(root,"field_again",rest,origin,prefix,series)
        @test !haskey(resumed,"fill_start") && resumed["mu"]==reference["mu"]
        @test resumed["offset"]==series["offset"]
        @test !ispath(unused)
    end
end
end
