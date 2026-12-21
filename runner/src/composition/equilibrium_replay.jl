# Вход полевого шага и замеры используют те же построители, что новый ход.
# Чтение отдельного шага не меняет ни исходный каталог, ни контрольную точку.
function _bdd_replay_input(initial,source,used,step)
    (;t,root,spec) = source
    used===:prepared && return initial.prepared
    directory,files,prefix = root,t["mode_files"],"bdd_used_"
    if used===:free
        b = t["matsubara"]["continuation"]
        steps = [q["step"] for q in b["history"] if q["mode"]=="free"]
        step in steps || throw(ArgumentError("requested step is not free"))
        directory = root*"_free"
        path = joinpath(directory,"index.toml")
        !islink(directory) && isfile(path) && !islink(path) ||
            throw(ArgumentError("missing free-state index"))
        index = TOML.parsefile(path)
        index["schema"]=="qcl-bdd-free/v2" && index["steps"]==steps &&
            index["input_sha256"]==t["input_sha256"] &&
            index["summary_sha256"]==_linked_file_digest(joinpath(root,"summary.toml")) ||
            throw(ArgumentError("incompatible free-state index"))
        if step==last(steps)
            directory = root
        else
            files,prefix = index["files"],"bdd_free_$(step)_"
        end
    end
    function load(k)
        T,shape = spec[source.diagnostic ? "bdd_used_$k" : "bdd_prepared_$k"]
        name = prefix*string(k)
        record = get(files,name,nothing)
        path = joinpath(directory,name*".bin")
        !isnothing(record) && record["shape"]==collect(shape) && record["element"]==string(T) &&
            isfile(path) && !islink(path) && filesize(path)==sizeof(T)*prod(big,shape) ||
            throw(ArgumentError("missing or malformed $name"))
        a = read!(path,Array{T}(undef,shape))
        bytes2hex(sha256(reinterpret(UInt8,vec(a))))==record["sha256"] && all(isfinite,a) ||
            throw(ArgumentError("damaged $name"))
        return a
    end
    return NamedTuple{_BDD_STATE_KEYS}(map(load,_BDD_STATE_KEYS))
end

function _bdd_replay_output!(report,root,state,result)
    files = report["mode_files"] = Dict{String,Any}()
    _bdd_save_state!(files,root,"used",state)
    if hasproperty(result,:data)
        for (k,array) in pairs(result.data)
            name = "bdd_"*String(k)
            files[name] = _equilibrium_binary(root,name,array)
        end
    end
    if hasproperty(result,:fresh)
        _bdd_save_state!(files,root,"fresh",result.fresh)
    end
    for k in (:charge,:currents,:transfer,:gauss,:changed,:profile,:U,:jump_error,:boundary)
        hasproperty(result,k) && (report[string(k)] = _equilibrium_plain(result[k]))
    end
    if hasproperty(result,:annular)
        _bdd_annular_output!(report,root,result)
    end
end

function _bdd_annular_limit(control)
    control isa Union{NamedTuple,AbstractDict} ||
        throw(ArgumentError("expected an annular control table"))
    isempty(control) && return 256
    length(control)==1 && only(keys(control)) in (:max_dimension,"max_dimension") ||
        throw(ArgumentError("only max_dimension controls the annular step"))
    limit = only(values(control))
    limit isa Int && limit>0 || throw(ArgumentError("invalid annular matrix limit"))
    return limit
end

function _bdd_annular_plan!(report,plan)
    replay = report["replay"]
    n = (big(report["rule"]["length"])+2big(report["rule"]["pad"]))*report["dimensions"]["rings"]
    memory = big(replay["required_memory_bytes"])+plan.required_bytes
    disk = big(replay["required_disk_bytes"])+4*8n
    memory<=report["environment"]["additional_safe_bytes"] ||
        throw(ArgumentError("insufficient memory for the annular BDD step"))
    disk<=report["environment"]["available_disk_bytes"] ||
        throw(ArgumentError("insufficient disk for the annular BDD step"))
    replay["annular_plan"] = _equilibrium_plain(plan)
    replay["required_disk_bytes"] = Int(disk)
    replay["required_memory_bytes"] = Int(memory)
end

function _bdd_annular_output!(report,root,q)
    q.changed===:annular && q.physical_validation===:pending && iszero(q.transfer.amount) &&
        report["replay"]["annular_plan"]==_equilibrium_plain(q.annular_plan) &&
        q.annular_plan.max_dimension==q.annular.max_dimension ||
        error("unexpected annular operation or changed plan")
    methods = (:contacts,:positive,:full)
    reasons = (:none,:small,:order,:breakdown,:dimension,:decomposition,:kinetic_skew)
    (;lower,upper) = q.annular
    n = report["rule"]["length"]+2report["rule"]["pad"]
    size(lower)==(n,report["dimensions"]["rings"]) && !isempty(upper) &&
        last(upper).passed && all(x->x.method in methods && x.fallback in reasons &&
            x.reason===(x.method===:full ? :full : :tolerance) && 0<=x.closure<=1e-8,lower) ||
        error("incomplete annular step")
    # Порядок индексов совпадает с линией Solver, включая оба запаса.
    code = (;method=map(a->Int(findfirst(==(a.method),methods)),lower),
        order=map(a->a.order,lower),fallback=map(a->Int(findfirst(==(a.fallback),reasons)),lower),
        closure=map(a->a.closure,lower))
    for (key,array) in pairs(code)
        name = "annular_"*string(key)
        report["mode_files"][name] = _equilibrium_binary(root,name,array)
    end
    report["annular"] = _equilibrium_plain((;methods,reasons,upper,q.check))
end

function _bdd_replay_request!(report,mode,state,step,profile,operator,probes;compare_update=false)
    mode in (:step,:annular,:poisson,:dyson,:integrate,:feedback,:basis,:tails,:joint) ||
        throw(ArgumentError("unknown BDD replay operation"))
    state in (:prepared,:used,:free) && (state===:free)==!isnothing(step) &&
        (isnothing(step) || (step isa Int && step>0)) && (!(mode in (:feedback,:basis,:tails)) || state===:prepared) ||
        throw(ArgumentError("invalid BDD state selector"))
    dim,env = report["dimensions"],report["environment"]
    nz,nk = dim["cells"],dim["rings"]
    (mode===:poisson)==!isnothing(profile) && (isnothing(profile) ||
        (profile isa AbstractVector{<:Real} && length(profile)==nz && all(isfinite,profile))) ||
        throw(ArgumentError("expected one charge per cell in fractions of the donor sheet"))
    isnothing(operator) || (mode===:step && operator isa NamedTuple && length(operator)==1 &&
        only(keys(operator)) in (:alloy,:covariance,:probes,:interfaces)) ||
        throw(ArgumentError("operator replacement requires a single operator and mode step"))
    if !isnothing(operator) && haskey(report["configuration"],"ifr_vertex") && haskey(operator,:probes)
        throw(ArgumentError("a local_product IFR operator has no amplitude probes"))
    end
    compare_update isa Bool && (!compare_update || !isempty(probes)) ||
        throw(ArgumentError("compare_update needs BDD cell probes"))
    isempty(probes) || mode===:step || throw(ArgumentError("probes need a full step"))
    _,shape = _bdd_inputs(report)["bdd_lower"]
    n = shape[3]
    # Для нуля сохраняются шесть наборов G,L,P,A и профили по кольцам.
    disk = mode===:feedback ? 6big(nz)*(nk*(40n+48)+24) : 14big(16)*prod(big,shape)+16nz
    if !isnothing(operator)
        replacement = only(values(operator))
        replacement isa Array{Float64} || throw(ArgumentError("expected real replacement matrix"))
        disk += sizeof(replacement)
    end
    node_bytes = 4096+128big(shape[1])^2+64big(nz)
    available = min(env["available_disk_bytes"]-disk,
        env["additional_safe_bytes"]-env["required_memory_bytes"])
    count = compare_update ? 7 : 1
    controls = _bdd_probes(probes,shape;max_cells=available÷(count*node_bytes))
    # Дополнительные объекты видны планировщику до запуска квадратуры.
    if !isempty(controls)
        nodes = sum(q->big(q.options.max_evaluations),controls)
        cost = count*(nodes+length(controls))*node_bytes
        memory = cost+big(env["required_memory_bytes"])+count*256big(dim["chain_cells"])^2
        memory<=env["additional_safe_bytes"] || throw(ArgumentError("insufficient memory for cell probes"))
        report["probe_memory_bytes"] = Int(memory)
        disk += cost
    end
    disk += 2^20
    disk<=env["available_disk_bytes"] || throw(ArgumentError("insufficient disk for BDD replay"))
    report["replay"] = _equilibrium_plain((;mode,state,step,controls,required_disk_bytes=Int(disk)))
    compare_update && (report["replay"]["compare_update"] = true)
    return controls
end

"""
    replay_equilibrium_state(card, source, directory; mode=:step, state=:prepared,
        step=nothing, profile=nothing, operator=nothing, check=false, probes=(), compare_update=false, control=(;))

Проверить и воспроизвести сохранённый вход БДД. `source` — каталог primary
или replay. Для `state=:free` обязателен номер `step` из индекса v2.
`:used` выбирает последний вход. В режиме `:poisson` передайте профиль
в долях листа на ячейку. `:feedback` проверяет нуль отдельно от поля.
`operator` заменяет один оператор на том же входе при `mode=:step`.
Для `:basis`, `:tails` и `:joint` задайте в `control` лимит `max_bytes`
и параметры проверки. Первые две операции измеряют нулевую опору.
`:joint` сравнивает два шага энергии и два радиальных правила.
`:annular` усредняет обе линии по площади при постоянной Σ внутри
каждого кольца. Узлы теплового нуля и вершины рассеяния остаются
прежними. Параметр `control.max_dimension` ограничивает размер
матрицы при обращении на вещественной оси, по умолчанию 256.
Режимы `:dyson` и `:integrate` не обновляют источники. Все результаты
диагностические. При `check=true` результат не записывается.
"""
function replay_equilibrium_state(card::AbstractString,source::AbstractString,
        directory::AbstractString;mode=:step,state=:prepared,step=nothing,profile=nothing,
        operator=nothing,check::Bool=false,observe=identity,probes=(),compare_update=false,control=(;),cache=nothing)
    root = abspath(directory)
    report = _run_equilibrium(card,root;check=true)
    isnothing(cache) || (mode===:step && cache isa LinkedCore.LinkedBDDReplayCache) ||
        throw(ArgumentError("expected LinkedBDDReplayCache for a full step"))
    thermal_only = mode in (:basis,:tails,:feedback)
    measurement = state===:used || thermal_only
    restart = _bdd_checkpoint(source,report;measurement)
    report["diagnostic_source"] = restart.diagnostic
    report["versions"] = _bdd_versions()
    controls = _bdd_replay_request!(report,mode,state,step,profile,operator,probes;compare_update)
    annular = mode===:annular ? _bdd_annular_limit(control) : nothing
    audit = isnothing(annular) ? _bdd_audit_options(mode,control,report) : nothing
    if !isnothing(audit)
        report["replay"]["control"] = _equilibrium_plain(audit)
        report["replay"]["required_disk_bytes"] += audit.max_bytes
    end
    env = report["environment"]
    memory = big(get(report,"probe_memory_bytes",env["required_memory_bytes"]))
    isnothing(cache) || (memory += cache.max_bytes)
    isnothing(audit) || (memory += audit.max_bytes)
    memory<=env["additional_safe_bytes"] || throw(ArgumentError("insufficient memory for BDD replay"))
    report["replay"]["required_memory_bytes"] = Int(memory)
    if !isnothing(cache)
        report["replay"]["cache_bytes"] = cache.max_bytes
    end
    report["schema"] = "qcl-bdd-measurement/v1"
    start = time()
    return _with_execution_threads() do
        original = report["restart_sha256"]
        input = _equilibrium_card(abspath(card))
        input.digest==report["input_sha256"] || throw(ArgumentError("changed card"))
        point = _equilibrium_point(input)
        for key in ("donor_profile","impurity_model","impurity_debye_nm_inv","impurity_radial","ifr_vertex")
            get(point.witness,key,nothing)===get(report["passport"],key,nothing) ||
                throw(ArgumentError("changed replay input $key"))
        end
        for key in ("study_sha256","device_sha256","resolved_physics","faces_nm",
                "interfaces_nm","required_faces_nm","donor_cells_cm2","sheet_cm2",
                "spin","k_nm_inv","radial_weights","lo_meV","E0_eV","L0_m","lattice_K","lo_K","cells")
            point.witness[key]==report["passport"][key] ||
                throw(ArgumentError("changed replay input $key"))
        end
        (;chain,thermal,problem,geo) = _equilibrium_operators!(report,point)
        isnothing(thermal) && throw(ArgumentError("quadrature unresolved during replay"))
        _bdd_applied!(report,chain,thermal)
        out,initial = _bdd_restore!(report,point,chain,thermal,nothing,restart)
        X = thermal_only ? nothing : _bdd_replay_input(initial,restart,state,step)
        cfg = report["configuration"]
        role = restart.t["matsubara"]["continuation"]["resume"] ? "replay" : "primary"
        summary = joinpath(restart.root,"summary.toml")
        delete!(report,"mode_files")
        delete!(report,"matsubara")
        report["source_role"] = role
        report["mu"] = out.mu
        report["rule"] = _equilibrium_plain(initial.rule)
        report["shift"] = initial.shift
        if !isnothing(annular)
            isdefined(LinkedCore,:linked_bdd_annular_plan) ||
                throw(ArgumentError("the pinned Solver lacks annular BDD replay"))
            plan = LinkedCore.linked_bdd_annular_plan(problem,chain,initial.rule;
                κ=point.g.κ,max_dimension=annular)
            _bdd_annular_plan!(report,plan)
        end
        panels = nothing
        if mode in (:basis,:tails)
            frequencies = mode===:basis ? (audit.frequency,) : audit.frequencies
            all(i->checkbounds(Bool,out.omega,i),frequencies) ||
                throw(ArgumentError("unknown imaginary frequency"))
        end
        if mode===:tails
            panels = _bdd_tail_panels(point,report,audit)
            report["replay"]["nodes"] = Dict(string(k)=>length(getproperty(panels,k).nodes)
                for k in (:energy,:k,:k_prime))
        end
        if mode===:joint
            plan = LinkedCore.linked_bdd_joint_plan(problem,chain,out;
                thermal.thermal_energy,thermal.phonon_energy,stride=cfg["field_stride"],
                electrostatics=(;profiles=point.profiles,grids=point.g,scales=point.s),
                grid=Symbol(cfg["matsubara_grid"]),audit...)
            report["replay"]["joint_plan"] = _equilibrium_plain(plan)
        end
        check && return report
        mkpath(dirname(root))
        mkdir(root)
        report["process"] = "started"
        _equilibrium_publish(root,report)
        try
            writer = mode===:feedback ? _bdd_charge_writer(joinpath(root,"charge"),
                summary,role,out.mu,problem.nz,problem.nk) : nothing
            callbacks = isnothing(writer) ? (;) : (;writer.observe_step,writer.spectrum)
            isnothing(annular) || (callbacks = (;callbacks...,annular_limit=annular))
            if !isnothing(operator)
                k = string(only(keys(operator)))
                report["replacement"] = _equilibrium_binary(root,"replacement_"*k,only(values(operator)))
            end
            measure = isempty(probes) ? nothing : _bdd_resonance_sink(report,point,root,controls;compare_update)
            if !isnothing(cache)
                tolerances = (;sigma=cfg["tolerance"],poisson=cfg["poisson_tolerance"])
                observe_cache(q) = (report["cache"] = _equilibrium_plain(q))
                callbacks = (;callbacks...,cache,tolerances,observe_cache)
            end
            cpu = _bdd_cpu_seconds()
            timed = if !isnothing(audit)
                @timed _bdd_auxiliary(mode,audit,report,point,geo,chain,thermal,out,initial,X,observe,panels)
            else
                @timed LinkedCore.linked_bdd_replay(problem,chain,out,initial.lower;
                thermal.thermal_energy,thermal.phonon_energy,stride=cfg["field_stride"],
                electrostatics=(;profiles=point.profiles,grids=point.g,scales=point.s),
                grid=Symbol(cfg["matsubara_grid"]),state=X,mode,profile,operator,
                observe,measure,callbacks...)
            end
            q = timed.value
            report["timing"] = Dict("cpu_seconds"=>_bdd_cpu_seconds()-cpu,
                "wall_seconds"=>timed.time,"gc_seconds"=>timed.gctime,"allocated_bytes"=>timed.bytes,
                "process_peak_rss_bytes"=>Sys.maxrss())
            if !isnothing(audit)
                files = report["mode_files"] = Dict{String,Any}()
                report["audit"] = _bdd_auxiliary_output!(files,root,string(mode),q)
            elseif isnothing(writer)
                _bdd_replay_output!(report,root,X,q)
            else
                writer.finish(q)
                report["feedback"] = _equilibrium_plain((;q.status,q.reason,steps=length(q.history)))
            end
            _linked_file_digest(summary)==original || throw(ArgumentError("changed checkpoint"))
            report["process"] = "completed"
            return report
        catch err
            report["process"] = err isa InterruptException ? "cancelled" : "failed"
            report["error"] = sprint(showerror,err)
            rethrow()
        finally
            report["maxrss_bytes"],report["elapsed_seconds"] = Sys.maxrss(),time()-start
            _equilibrium_publish(root,report)
        end
    end
end

function _equilibrium_replay_cli(args)
    length(args)>=3 || throw(ArgumentError("equilibrium-replay expects CARD RESULT OUTPUT"))
    opts = _cli_options(args[4:end],("--check","--mode","--state","--step","--profile","--probes","--control"))
    mode = Symbol(get(opts,"--mode","step"))
    state = Symbol(get(opts,"--state","prepared"))
    check = haskey(opts,"--check")
    check && opts["--check"]!="true" && throw(ArgumentError("--check only accepts true"))
    step = haskey(opts,"--step") ? parse(Int,opts["--step"]) : nothing
    profile = haskey(opts,"--profile") ? TOML.parsefile(opts["--profile"])["profile"] : nothing
    spec = haskey(opts,"--probes") ? TOML.parsefile(opts["--probes"]) : Dict()
    all(k->k in ("probe","compare_update"),keys(spec)) &&
        (!haskey(opts,"--probes") || !isempty(get(spec,"probe",()))) ||
        throw(ArgumentError("expected nonempty [[probe]] and optional compare_update"))
    probes = get(spec,"probe",())
    compare_update = get(spec,"compare_update",false)
    control = haskey(opts,"--control") ? TOML.parsefile(opts["--control"]) : (;)
    r = replay_equilibrium_state(args[1:3]...;mode,state,step,check,profile,probes,compare_update,control)
    TOML.print(stdout,r["replay"];sorted=true)
    return 0
end
