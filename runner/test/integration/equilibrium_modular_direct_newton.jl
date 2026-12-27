module EquilibriumModularDirectNewtonTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

digest(f) = bytes2hex(open(sha256,f))

function card(root,name;newton_acceptance="direct",options...)
    # Малое смешивание удерживает синтетический разогрев вдали от корня.
    r = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml","model"=>"M5",
        "shift"=>1,"prepare"=>"transfer_newton","steps"=>227,"free"=>8,"history"=>0,
        "check_pairs"=>true,"save_free"=>true,"accelerator"=>"diagonal","blend"=>1.e-8)
    isnothing(newton_acceptance) || (r["newton_acceptance"]=newton_acceptance)
    for (key,value) in pairs(options)
        r[String(key)] = value
    end
    file = joinpath(root,name*".toml")
    open(io->TOML.print(io,r;sorted=true),file,"w")
    return file
end

function check_options(root,check)
    for bad in ((;newton_acceptance="raw"),(;newton_acceptance=true),(;newton_acceptance="Direct"),
            (;prepare="transfer"),(;shift=0),(;model="M4"),(;model="M9"),(;steps=224),(;steps=1043),
            (;free=7),(;free=9),(;save_free=false),(;check_pairs=false),(;backend="direct"),
            (;accelerator="none"),(;dispersion="truncated"),(;mass_order=2),(;offset=true),
            (;history=2,anderson="joint"),(;history=2,save_history=true),(;offgrid=3),
            (;quadrature="adaptive"),(;radial_rule="gauss"),(;start_fraction=.75))
        @test_throws ArgumentError check(card(root,"bad";bad...))
    end
    for (model,steps) in (("M5",225),("M6",227),("M7",227),("M8",1042))
        @test check(card(root,"ok";model,steps,shift=-1))["process"]=="checked"
    end
end

function check_plan(t,old)
    key = "newton_acceptance"
    @test t["operator"]==old["operator"] && !haskey(t["operator"],key)
    @test t["iteration"][key]==t["request"][key]=="direct"
    @test t["plan"][key]==Dict("extra_bytes"=>2^24,"disk_bytes"=>2^24)
    for section in ("iteration","request","plan")
        @test filter(x->first(x)!=key,t[section])==old[section]
    end
    for kind in ("required_memory_bytes","required_disk_bytes")
        @test t["environment"][kind]==old["environment"][kind]+2^24
    end
    # К памяти обычного плана уже добавлены GMRES и проверка пробного F.
    p = old["plan"]
    n = 2*p["nz"]*p["ne"]*p["nk"]+p["nz"]
    @test old["environment"]["required_memory_bytes"]==p["required_bytes"]+8*n*17+8*3*22
end

const RAW = ("I","rP","mean","dU","wn","wp","width")
const CURRENT = ("spread","seam_L1","continuity_L1","collision_used","collision_fresh","continuity_max")
const POWER = ("field_plus_used","field_plus_fresh","energy_continuity","seam_power")
const READINGS = (RAW...,"dyson","psd_relative","jump",CURRENT...,POWER...,"window")

# Восстанавливаем решение по исходным показаниям. Проверяем каждую
# величину до деления, окно учитываем отдельно от двадцати остальных.
function score(m)
    ratios = Dict{String,Float64}()
    failed = String[]
    function add(name,value,limit)
        @test isfinite(value) && value>=0
        value>limit && push!(failed,name)
        ratios[name] = value/limit
    end
    add("direct_number",abs(m["I"]-1),1.e-10)
    add("poisson",m["rP"],1.e-9)
    add("mean",abs(m["mean"]),1.e-10)
    add("dU",m["dU"],1.e-7)
    for key in ("wn","wp","width","dyson")
        add(key,m[key],1.e-8)
    end
    add("psd",max(0.,-m["psd_relative"]),1.e-10)
    add("jump",m["jump"],1.e-10)
    for key in CURRENT
        add(key,abs(m[key]),.05)
    end
    for key in POWER
        add(key,abs(m[key]),5.e-5)
    end
    add("window",m["window"],1.e-3)
    W = pop!(ratios,"window")
    return Dict("metrics"=>Dict(k=>m[k] for k in READINGS),"ratios"=>ratios,
        "R"=>maximum(values(ratios)),"W"=>W,"failures"=>failed)
end

function verify_score(d,raw)
    @test d==score(d["metrics"])
    @test length(d["metrics"])==21 && length(d["ratios"])==20
    @test raw==Dict(k=>d["metrics"][k] for k in RAW)
    return max(abs(1-raw["I"]),abs(raw["mean"]),raw["rP"],raw["dU"],raw["wn"],raw["wp"],raw["width"])
end

function check_history(t,warm,events)
    j = t["newton"]
    @test t["preparation"]==warm["preparation"]
    @test length(t["preparation"])==j["warmup"]==224
    @test all(r->r["mode"]=="transfer",t["preparation"])
    @test warm["newton"]["status"]=="warmup_only" && warm["newton"]["calls"]==0
    @test all(k->!haskey(warm["newton"],k),("acceptance","initial_direct","direct"))
    @test j["acceptance"]=="direct" && j["budget"]==j["calls"]==3
    @test j["f_calls"]==2 && j["jv_calls"]==1 && t["steps"]==224+3+8
    @test t["groups"]["groups"]==t["groups"]["rings"]["groups"]==1

    # Старый режим с ровно 224 transfer отдаёт эту пару первому
    # свободному шагу. Его полное измерение служит опорой начального F.
    before = j["initial_direct"]
    @test before==score(warm["metrics"])
    initial = verify_score(before,j["initial"])
    @test length(events)==224+2+8
    @test events[225].step==225 && events[225].outer==0 && events[225].mode===:newton
    @test events[226].step==227 && events[226].outer==1 && events[226].mode===:newton
    @test [r.step for r in events[227:end]]==collect(228:235)
    @test all(r->r.mode===:free,events[227:end])

    row = only(j["history"])
    probe = only(row["trials"])
    @test row["step"]==227 && row["previous"]==initial && row["gmres"]["iterations"]==1
    @test probe["calls"]==row["calls"]==3 && probe["alpha"]==1.
    accepted = false
    if probe["valid"]
        candidate = probe["direct"]
        @test verify_score(candidate,probe["metrics"])==probe["merit"]
        number = probe["metrics"]["I"]
        measured = number>0 && isfinite(inv(number))
        @test measured==probe["measurable"]
        @test probe["number_growth"]==abs(number-1)-abs(j["initial"]["I"]-1)
        accepted = measured && (before["W"]>1 || candidate["W"]<=1) &&
            candidate["R"]<before["R"] && (candidate["R"]<=(1-1.e-4*probe["alpha"])*before["R"] ||
                candidate["R"]<=1)
    else
        @test !haskey(probe,"direct") && !isempty(probe["reason"])
    end
    @test probe["accepted"]===row["accepted"]===accepted && j["accepted"]==Int(accepted)
    @test row["alpha"]==(accepted ? probe["alpha"] : 0.)
    @test row["metrics"]==j["metrics"]==(accepted ? probe["metrics"] : j["initial"])
    @test row["direct"]==j["direct"]==(accepted ? probe["direct"] : before)
    @test row["merit"]==j["merit"]==verify_score(j["direct"],j["metrics"])
    ready = j["merit"]<=1.e-11 && j["direct"]["R"]<=1
    @test j["status"]==(ready ? "prepared" : "budget")
    @test j["direct"]==score(first(t["checks"])["metrics"])
    if !accepted
        @test first(t["free_files"])==warm["mode_files"]
    end
end

function check_free(d,t)
    @test length(t["checks"])==8 && length(t["free_files"])==7
    tail = 0
    for (i,row) in enumerate(t["checks"])
        @test row["step"]==227+i && row["mode"]=="free" && row["mu"]==t["mu"]
        failed = score(row["metrics"])["failures"]
        tail = isempty(failed) ? tail+1 : 0
        @test row["failures"]==failed && row["tail"]==tail
        files = i==8 ? t["mode_files"] : t["free_files"][i]
        area = i==8 ? d : joinpath(d,"free_"*string(i))
        @test length(files)==12
        for (name,item) in files
            @test digest(joinpath(area,name*".bin"))==item["sha256"]
        end
        for name in ("profile","current")
            values = read!(joinpath(area,name*".bin"),Vector{Float64}(undef,length(row[name])))
            @test values==row[name]
        end
        @test sum(row["profile"])≈row["metrics"]["I"] rtol=2.e-12
        if i>1
            prev = t["free_files"][i-1]
            for key in ("n","p","U")
                @test files["used_"*key]==prev["fresh_"*key]
            end
        end
    end
    @test tail==t["tail"] && t["metrics"]==last(t["checks"])["metrics"]
end

# Обе сводки подменены согласованно. Проверка только внешней SHA-256
# пропустила бы неверное решение, ложную готовность или скрытое действие.
function reject_changes(check,c,d)
    summary,seal = joinpath(d,"summary.toml"),joinpath(d,"modular.toml")
    saved = read(summary),read(seal)
    original = TOML.parsefile(summary)
    try
        for kind in (:policy,:missing,:initial,:accepted,:window,:failure,:ratio,:peak,
                :first,:budget,:memory,:disk,:reserve)
            u = deepcopy(original)
            j = u["newton"]
            row = only(j["history"])
            probe = only(row["trials"])
            final = j["direct"]
            kind===:policy && (j["acceptance"]="raw")
            kind===:missing && delete!(u["iteration"],"newton_acceptance")
            kind===:initial && delete!(j,"initial_direct")
            kind===:first && (u["checks"][1]["metrics"]["jump"]+=1.)
            kind===:budget && (j["budget"]+=1)
            kind===:memory && (u["environment"]["required_memory_bytes"]-=1)
            kind===:disk && (u["environment"]["required_disk_bytes"]-=1)
            kind===:reserve && (u["plan"]["newton_acceptance"]["extra_bytes"]+=1)
            kind===:peak && (final["R"]=2*final["R"]+1)
            kind===:ratio && (final["ratios"]["psd"]+=1.)
            kind===:window && (final["W"]=final["W"]>1 ? .5 : 2.)
            if kind===:failure
                v = final["failures"]
                final["failures"] = "window" in v ? filter(!=("window"),v) : vcat(v,["window"])
            elseif kind===:accepted
                flag = !probe["accepted"]
                probe["accepted"] = row["accepted"] = flag
                row["alpha"] = flag ? probe["alpha"] : 0.
                j["accepted"] = Int(flag)
            end
            R._equilibrium_publish(d,R._modular_seal(u),"modular.toml")
            u["seal_sha256"] = digest(seal)
            R._equilibrium_publish(d,u)
            @test_throws ArgumentError check(c;restart=d)
        end
    finally
        write(summary,saved[1])
        write(seal,saved[2])
    end
    first_input = joinpath(d,"free_1","used_n.bin")
    bytes = read(first_input)
    try
        changed = copy(bytes)
        changed[end] ⊻= 0x01
        write(first_input,changed)
        @test_throws ArgumentError check(c;restart=d,from=:used)
    finally
        write(first_input,bytes)
    end
    @test check(c;restart=d)["process"]=="checked"
end

@testset "Прямая проверка шага Ньютона и восемь свободных подстановок" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        unused = joinpath(root,"unused")
        check(c;restart=nothing,from=:fresh) = R.run_modular(c,unused;restart,from,check=true)
        check_options(root,check)
        c = card(root,"direct")
        old = check(card(root,"original";newton_acceptance=nothing))
        check_plan(check(c),old)
        reference = card(root,"warm";newton_acceptance=nothing,steps=224,free=1,save_free=false)
        warm = R.run_modular(reference,joinpath(root,"control"))
        d = joinpath(root,"result")
        events = NamedTuple[]
        t = R.run_modular(c,d;observe=r->push!(events,r))
        @test t["process"]=="completed" && t["diagnostic_only"] && t["physical_validation"]=="pending"
        @test t["input_sha256"]==digest(c) && t["seal_sha256"]==digest(joinpath(d,"modular.toml"))
        @test t["operator"]==warm["operator"] && t["kernel_witness"]==warm["kernel_witness"]
        @test t["axes"]==warm["axes"] && t["passport"]==warm["passport"]
        disk = TOML.parsefile(joinpath(d,"summary.toml"))
        for key in ("newton","free_files","mode_files","checks","iteration","request","plan")
            @test disk[key]==t[key]
        end
        check_plan(t,old)
        check_history(t,warm,events)
        check_free(d,t)

        # Приём шага задаёт способ подготовки. Проверку последнего used
        # можно повторять обычным полным ходом без разогрева и Ньютона.
        plain = card(root,"repeat";newton_acceptance=nothing,prepare="none",steps=0,
            accelerator="none",free=1,save_free=false)
        @test check(plain;restart=d,from=:used)["process"]=="checked"
        reject_changes(check,plain,d)
        replay = R.run_modular(plain,joinpath(root,"replay");restart=d,from=:used)
        @test replay["restart_mode"]=="used" && replay["previous_sha256"]==digest(joinpath(d,"summary.toml"))
        @test !haskey(replay,"newton") && !haskey(replay["plan"],"newton_acceptance")
        @test replay["mode_files"]==t["mode_files"] && replay["metrics"]==t["metrics"]
        @test replay["channels"]==t["channels"] && replay["groups"]==t["groups"]
        @test check(c;restart=joinpath(root,"replay"))["process"]=="checked"
        @test !ispath(unused)
    end
end
end
