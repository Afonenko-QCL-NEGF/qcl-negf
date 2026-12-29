# Один маршрут для оценки и исполнения. Повтор читает тот же вход,
# поэтому он не добавляет второго свободного шага к числу принятых.
function _zero_route(history,reclose_steps=0,zero_steps=1)
    zero_steps isa Int && zero_steps in (1,5) ||
        throw(ArgumentError("expected one or five free steps at zero bias"))
    history isa Int && history in (0,3) || throw(ArgumentError("expected history 0 or 3"))
    reclose_steps isa Int && (reclose_steps==0 || (reclose_steps>=3 && history==3)) ||
        throw(ArgumentError("expected at least three root steps and history 3"))
    reclose=reclose_steps>0
    function stage(name,prior,order;prepare=false,area_refine=false,free=false)
        options = (;subdivisions=2,interpolation=:hermite5,limiter=:continuous,
            area_order=order,area_rule=order==0 ? :gauss : :midpoint,area_stencil=order==0 ? 5 : 7,
            prepare_steps=prepare ? (reclose ? reclose_steps : 6) : 0,prepare_history=prepare ? history : 0,
            area_refine,mode=free ? :free : :neutral,thermal_scattering=:direct,packed_area=order!=0)
        area_refine && reclose && (options=(;options...,compare_refinement=true))
        prepare && reclose && (options=(;options...,prepare_metric=:root))
        return (;name,prior,options)
    end
    base=(stage("centre","",0),stage("base","centre",12),
        stage("prepared","base",12;prepare=true),stage("fine","prepared",24;area_refine=true))
    extra=reclose ? (stage("reclosed","fine",24;prepare=true),) : ()
    source=reclose ? "reclosed" : "fine"
    tail = ntuple(zero_steps-1) do i
        stage("free$(i+1)",i==1 ? "free" : "free$i",24;free=true)
    end
    return (base...,extra...,stage("free",source,24;free=true),tail...,stage("replay",source,24;free=true))
end

function _zero_plan(card,root,history,budget,reclose_steps=0,zero_steps=1)
    route = _zero_route(history,reclose_steps,zero_steps)
    reclose_steps>0 && _bdd_require_reclosure()
    plan = _run_equilibrium(card,root;check=true,lower_only=true,budget)
    _bdd_match_plan(plan,plan)
    versions = plan["versions"] = _bdd_versions()
    versions["tree_verified"] || throw(ArgumentError("load Pkg to verify the Solver tree"))
    env = plan["environment"]
    memory,disk = env["required_memory_bytes"],big(env["required_disk_bytes"])
    stages = Dict{String,Any}()
    methods = plan["method_usage"]["stages"] = Dict{String,Any}()
    for (;name,prior,options) in route
        a = options
        causal = _bdd_causal_budget_request(a)
        step = _run_equilibrium(card,root;check=true,budget,causal)
        _bdd_match_plan(plan,step)
        resources = step["environment"]
        stages[name] = Dict("previous"=>prior,"options"=>_equilibrium_plain(options),
            "memory_bytes"=>resources["required_memory_bytes"],"disk_bytes"=>resources["required_disk_bytes"],
            "storage"=>resources["field_storage"])
        origin = isempty(prior) ? :seed : iszero(stages[prior]["options"]["area_order"]) ? :centres : :area
        radial = _bdd_causal_radial(plan["configuration"],a.area_order)
        methods[name] = _bdd_causal_methods(stages[name]["options"],origin,get(radial,:radial_order,0))
        memory = max(memory,resources["required_memory_bytes"])
        disk += resources["required_disk_bytes"]
    end
    mass = _zero_mass_storage(plan["configuration"],stages["free"])
    memory = max(memory,Base.checked_add(stages["free"]["memory_bytes"],mass["memory_bytes"]))
    disk += (zero_steps+1)*big(mass["disk_bytes"])
    if isnothing(budget)
        _admit_execution_resources(;memory_bytes=memory,disk_bytes=Int(disk),
            directory=_linked_output_directory(root))
    else
        _bdd_slot_estimate(budget,memory,Int(disk))
    end
    disk<=env["available_disk_bytes"] || throw(ArgumentError("causal zero requires $disk bytes on disk"))
    plan["zero"] = Dict("stages"=>stages,"mass_storage"=>mass,"required_memory_bytes"=>memory,
        "required_disk_bytes"=>Int(disk),"prepare_history"=>history,"physical_validation"=>"pending")
    reclose_steps>0 && (plan["zero"]["reclose_steps"]=reclose_steps)
    zero_steps==5 && (plan["zero"]["zero_steps"]=zero_steps)
    return plan
end

"""
    plan_causal_zero(card; cpus, memory_bytes, disk_bytes, prepare_history=0, reclose_steps=0, zero_steps=1)

Проверить общую меру нуля, геометрию, дерево Solver и суммарный диск
всех поколений, включая повтор первого прямого возврата. Без решения.
"""
function plan_causal_zero(card::AbstractString; cpus::Int,memory_bytes::Int,disk_bytes::Int,
        prepare_history=0,reclose_steps=0,zero_steps=1)
    min(cpus,memory_bytes,disk_bytes)>0 || throw(ArgumentError("expected positive BDD resources"))
    _zero_plan(card,tempname(),prepare_history,(;cpus,memory_bytes,disk_bytes),reclose_steps,zero_steps)
end

function _zero_failure(row)
    m = row["metrics"]
    for (name,residual,limit) in (("transfer",!row["transfer"]["passed"],0),
            ("direct_number",abs(m["I"]-1),1e-10),("profile",m["L1"],1e-10),
            ("poisson",abs(m["rP"]),1e-9),("psd",-m["psd"],1e-10),("kms",m["kms"],1e-10))
        residual<=limit || return name
    end
    return "pending"
end

"""
    run_causal_zero(card, directory; prepare_history=0, reclose_steps=0, zero_steps=1, check=false)

Построить собственную нижнюю линию, пройти 24 и 48 позиций и повторить
первый прямой шаг при V=0. Вход в ненулевое поле не разрешается.
При `prepare_history=3` и `reclose_steps>=3` выполнить до указанного числа
обновлений Γ с полным корнем μ,U на каждой из двух мер. На удвоенной
мере история обнуляется. Даже при стагнации свободный контроль и повтор
остаются диагностическими. При `zero_steps=5` сохраняются пять прямых
поколений и спектральная масса каждого, включая наблюдение дрейфа после
первого физического отказа. Повтор первого не входит в эту пятёрку.
При проверке не создаёт выходов. Все промежуточные каталоги сохраняются.
"""
function run_causal_zero(card::AbstractString,directory::AbstractString;
        prepare_history=0,reclose_steps=0,zero_steps=1,check::Bool=false)
    root = abspath(directory)
    plan = _zero_plan(card,root,prepare_history,nothing,reclose_steps,zero_steps)
    check && return plan
    mkpath(dirname(root))
    mkdir(root)
    _equilibrium_publish(root,plan,"check.toml")
    seed = joinpath(root,"seed")
    initial = _run_equilibrium(card,seed;lower_only=true,expected=plan)
    status = initial["matsubara"]["continuation"]["status"]
    index = Dict{String,Any}("process"=>"started","seed_status"=>status,"physical_validation"=>"pending",
        "summaries"=>Dict("seed"=>_linked_file_digest(joinpath(seed,"summary.toml"))))
    if status!="causal_seed"
        index["process"] = "stopped"
        _equilibrium_publish(root,index)
        return index
    end
    direct = nothing
    mass_digest = nothing
    if zero_steps==5
        index["extra_mass_sha256"] = Dict{String,String}()
        index["extra_failures"] = Dict{String,String}()
    end
    for (;name,prior,options) in _zero_route(prepare_history,reclose_steps,zero_steps)
        restart = isempty(prior) ? nothing : joinpath(root,prior)
        out = joinpath(root,name)
        index["stage"] = name
        _equilibrium_publish(root,index)
        expected_origin = (;seed=index["summaries"]["seed"],
            prior=isempty(prior) ? nothing : index["summaries"][prior])
        row = _causal_step(card,seed,out;restart,expected_origin,mass=options.mode===:free,options...)
        _bdd_match_plan(plan,row)
        row["method_usage"]["causal"]==plan["method_usage"]["stages"][name] ||
            error("changed BDD causal interpolation or measure at $name")
        row["versions"]==plan["versions"] || error("changed BDD versions")
        row["environment"]["field_storage"]==plan["zero"]["stages"][name]["storage"] ||
            error("changed causal storage")
        index["summaries"][name] = _linked_file_digest(joinpath(out,"summary.toml"))
        if options.mode===:free
            parent = TOML.parsefile(joinpath(restart,"summary.toml"))
            row["previous_sha256"]==index["summaries"][prior] &&
                row["metrics"]["roots"]==0 && row["used_mu"]==row["fresh_mu"]==parent["fresh_mu"] &&
                all(k->row["mode_files"]["bdd_used_"*k]==parent["mode_files"]["bdd_fresh_"*k],
                    ("n","p","U")) || error("changed BDD zero free input at $name")
        end
        if name=="free"
            direct = row
            mass_digest = _linked_file_digest(joinpath(out,"mass","summary.toml"))
            index["first_failure"] = _zero_failure(row)
        elseif name=="replay"
            mass_digest==_linked_file_digest(joinpath(out,"mass","summary.toml")) ||
                error("BDD restart differs in spectral mass")
            index["mass_sha256"] = mass_digest
            for k in ("previous_sha256","causal_sha256","metrics","currents","transfer","mode_files")
                isequal(row[k],direct[k]) || error("BDD restart differs in $k")
            end
        elseif options.mode===:free
            index["extra_mass_sha256"][name] = _linked_file_digest(joinpath(out,"mass","summary.toml"))
            index["extra_failures"][name] = _zero_failure(row)
        end
    end
    index["process"] = "completed"
    index["replayed"] = true
    _equilibrium_publish(root,index)
    return index
end

function _equilibrium_zero_cli(args)
    length(args)>=2 || throw(ArgumentError("equilibrium-causal-zero expects CARD OUTPUT"))
    opts = _cli_options(args[3:end],("--prepare-history","--reclose-steps","--zero-steps","--check"))
    check = haskey(opts,"--check")
    check && opts["--check"]!="true" && throw(ArgumentError("--check only accepts true"))
    report = run_causal_zero(args[1:2]...;prepare_history=parse(Int,get(opts,"--prepare-history","0")),
        reclose_steps=parse(Int,get(opts,"--reclose-steps","0")),
        zero_steps=parse(Int,get(opts,"--zero-steps","1")),check)
    TOML.print(stdout,report;sorted=true)
    return 0
end
