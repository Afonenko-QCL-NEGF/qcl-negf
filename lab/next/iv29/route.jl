"""Контроль подписанных этапов 140 К. Уравнения и повтор выполняет штатный Runner."""
module IV29
using TOML, Test
include("../shift28/run.jl")
const V = V843Shift
const R = V.R

function verify(plan, spec, card, model, la, versions, cap)
    V.check(plan,model,la,spec,versions,cap)
    req, route, m = plan["request"],plan["execution_route"],plan["model"]
    @assert isequal(req,TOML.parsefile(card))
    @assert m["impurity"] && m["lo"]=="bulk_single_mode"
    @assert m["ifr"] === (model in ("S5","M8"))
    @assert m["alloy"] === (model in ("S4","S5","M7","M8"))
    @assert route["representation"]=="bdd_coordinates" && route["la"]=="inelastic_paired"
    @assert route["groups"]==(startswith(model,"M") ? "two_lo_one_elsewhere" : "one_per_channel")
    @assert route["phase_la"]==la && route["free_transfer"]=="resolved"
    @assert route["start"]==(isempty(spec["parent"]) ? "seed" : spec["from"])
    @assert route["origin_seed_factor"]==1.0 && route["periods"]==9 && route["check_pairs"]
    @assert route["flux_steps"]==req["phase_rule"]["flux_steps"]
    @assert route["history"]==(req["steps"]>0 ? req["history"] : 0)
    @assert all(k->route[k]==req[k],("model","prepare","steps","free","accelerator"))
    @assert get(route,"charge_method",nothing)==get(req["phase_rule"],"charge_method",nothing)
    @assert get(route,"exchange_fraction",nothing)==get(req["phase_rule"],"exchange",nothing)
    @assert abs(plan["voltage"]*plan["passport"]["E0_eV"]*1000-spec["mV"])<1e-12
end

"""Подключить только подписанный собственный нуль из отдельного возврата.

Квитанцию и допуск по пяти шагам передаёт независимый читатель. Старые
каталоги открываются только на чтение. В новый результат входят их SHA.
"""
function attach_zero!(meta, cards, plans, seed)
    batch = seed.batch
    @assert isabspath(batch) && realpath(batch)==batch
    @assert V.sha(joinpath(batch,"receipt.sha256"))==seed.receipt
    old = TOML.parsefile(joinpath(batch,"metrics.toml"))
    @assert old["process"]=="completed" && isempty(old["indices"])
    @assert Set(keys(old["stages"]))==Set(("Z","Zr"))
    for k in ("app","versions","model","phase_la","settings","preview","mode","index_sha256","profile_sha256")
        @assert isequal(old[k],meta[k])
    end
    previous = joinpath(batch,"cards",meta["model"],"examples","v843-spectrum")
    for f in ("index.toml","profile.toml","expanded.toml","Z.toml","Zr.toml")
        @assert V.sha(joinpath(previous,f))==V.sha(joinpath(cards,f))
    end
    for k in ("Z","Zr")
        stage = old["stages"][k]
        summary = joinpath(batch,k,"summary.toml")
        @assert !islink(summary) && V.sha(summary)==stage["sha256"]==seed.summaries[k]
        row = TOML.parsefile(summary)
        @assert row["request"]==TOML.parsefile(joinpath(cards,k*".toml"))
        @assert row["execution_route"]==stage["route"] && row["method_usage"]==stage["usage"]
        @assert length(row["checks"])==(k=="Z" ? 5 : 1)
        @assert all(s->isempty(s["failures"]),row["checks"])
        @assert get(row,"previous_sha256",nothing)==(k=="Z" ? nothing : seed.summaries["Z"])
        dest = joinpath(plans,k*".toml")
        cp(joinpath(batch,"plans",k*".toml"),dest)
        @assert V.sha(dest)==stage["plan_sha256"]
        meta["stages"][k]=stage
    end
    meta["seed_receipt"]=seed.receipt
    meta["seed_report"]=seed.report
end

function execute(input,work,id,la,mode,points,app,versions; seed=nothing, before_stage=identity)
    @assert id in V.V843PhaseInputs._V843_IV_MODELS && la in ("aligned","overlap")
    @assert mode in ("pilot","preview","fine") && allunique(points) && all(in((-1,1,27,35)),points)
    cap = parse(Int,ENV["QCL_SLOT_MEMORY_BYTES"])
    mkdir(work)
    cp(input,joinpath(work,"cards"))
    cards = joinpath(work,"cards",id,"examples","v843-spectrum")
    file(k) = joinpath(cards,k*".toml")
    idx = TOML.parsefile(file("index"))
    source = TOML.parsefile("examples/v843-spectrum/phases-140K.toml")
    pilot = mode=="pilot"
    if pilot
        @assert source["transfer_steps"]==1040
        source["transfer_steps"]=17
    end
    @assert TOML.parsefile(file("profile"))==source
    @assert pilot || V.sha(file("profile"))==V.sha("examples/v843-spectrum/phases-140K.toml")
    preview = mode!="fine"
    s = idx["settings"]
    @assert idx["preview"]===preview && idx["model"]==id
    @assert s["balance_flux"] && s["phase_la"]==la && s["charge_method"]=="legacy"
    family = source[V.V843PhaseInputs._v843_phase_family(id)]
    @assert s["lo_steps"]==(preview ? 64 : family["lo_steps"])
    @assert s["midpoints"]==(preview ? 2 : family["midpoints"])
    @assert idx["profile_sha256"]==V.sha(file("profile"))
    @assert isnothing(seed) || (mode=="fine" && length(points)==1)
    folder(k) = joinpath(!isnothing(seed) && k in ("Z","Zr") ? seed.batch : work,k)
    ref(k) = (folder(k),V.sha(joinpath(folder(k),"summary.toml")))
    meta=Dict{String,Any}("app"=>app,"versions"=>versions,"process"=>"started","model"=>id,
        "indices"=>points,"preview"=>preview,"mode"=>mode,"settings"=>s,"phase_la"=>la,
        "diagnostic_only"=>true,"physical_validation"=>"pending","stages"=>Dict{String,Any}(),
        "index_sha256"=>V.sha(file("index")),"profile_sha256"=>idx["profile_sha256"])
    save() = R._equilibrium_publish(work,meta,"metrics.toml")
    plans = mkdir(folder("plans"))
    function stage(k)
        meta["current"]=k
        save()
        spec=idx["cards"][k]
        parent=spec["parent"]
        restart=isempty(parent) ? nothing : ref(parent)
        @assert isnothing(restart) || last(restart)==meta["stages"][parent]["sha256"]
        args=[file(k),folder(k),"--check","true"]
        if !isnothing(restart)
            append!(args,["--restart",first(restart),"--sha256",last(restart),"--from",spec["from"]])
        end
        spec["repeat"] && append!(args,["--repeat","true"])
        path=joinpath(plans,k*".toml")
        GC.gc(true)
        before_stage(k)
        redirect_stdio(stdout=path) do
            @assert R._modular_phases_cli(args)==0
        end
        pl=TOML.parsefile(path)
        verify(pl,spec,file(k),id,la,versions,cap)
        @assert !ispath(folder(k))
        if endswith(k,"-H") || endswith(k,"-C")
            wrong=ref(first(k,4)*(endswith(k,"-H") ? "C0" : "F"))
            @test_throws ArgumentError R.run_modular_phase_card(file(k),folder(k);restart=wrong,from=:used,check=true)
            @test_throws ArgumentError R.run_modular_phase_card(file(k),folder(k);restart,from=:fresh,check=true)
        elseif spec["repeat"]
            @test_throws ArgumentError R.run_modular_phase_card(file(k),folder(k);restart,from=:used,check=true)
        end
        @assert !ispath(folder(k))
        function watch(r)
            if r.step==1 || r.step%16==0 || r.mode==:free
                println("QCL_STEP ",k," ",r.step," ",r.mode," ",time()," ",Sys.maxrss()," ",R._bdd_cpu_seconds())
                flush(stdout)
            end
        end
        t=R.run_modular_phase_card(file(k),folder(k);restart,from=Symbol(spec["from"]),
            replay=spec["repeat"] ? :last : nothing,observe=watch)
        verify(t,spec,file(k),id,la,versions,cap)
        @assert all(x->isequal(pl[x],t[x]),("request","configuration","passport","execution_route","model","operator","plan"))
        u=t["method_usage"]
        @assert u["requested_steps"]==t["request"]["steps"]
        @assert u["free_steps"]==t["request"]["free"]==length(t["checks"])
        @assert u["flux_steps"]==t["execution_route"]["flux_steps"]
        @assert u["preparation_steps"]==length(get(t,"preparation",[]))
        @assert t["process"]=="completed" && Sys.maxrss()<cap
        meta["stages"][k]=Dict("sha256"=>last(ref(k)),"parent"=>parent,"plan_sha256"=>V.sha(path),
            "route"=>t["execution_route"],"usage"=>u,"first_failures"=>first(t["checks"])["failures"])
        save()
    end
    cpu=R._bdd_cpu_seconds()
    t0=time()
    try
        if isnothing(seed)
            stage("Z")
            stage("Zr")
        else
            attach_zero!(meta,cards,plans,seed)
        end
        for h in points, name in ("F","Fr","D2","C0","H","Hr","C","Cr")
            stage((h<0 ? "m" : "p")*lpad(string(abs(h)),2,'0')*"-"*name)
        end
        @assert V.sha(file("index"))==meta["index_sha256"]
        if !isnothing(seed)
            @assert V.sha(joinpath(seed.batch,"receipt.sha256"))==seed.receipt
            @assert all(k->last(ref(k))==seed.summaries[k],("Z","Zr"))
        end
        meta["process"]="completed"
    catch e
        meta["reason"]=sprint(showerror,e)
        meta["process"]="stopped"
        rethrow()
    finally
        meta["rss"]=Int(Sys.maxrss())
        meta["seconds"]=time()-t0
        meta["cpu"]=R._bdd_cpu_seconds()-cpu
        save()
        V.seal(work,meta)
    end
end
end
