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
end

function _bdd_replay_request!(report,mode,state,step,profile,operator,probes)
    mode in (:step,:poisson,:dyson,:integrate,:feedback) ||
        throw(ArgumentError("unknown BDD replay operation"))
    state in (:prepared,:used,:free) && (state===:free)==!isnothing(step) &&
        (isnothing(step) || (step isa Int && step>0)) && (mode!==:feedback || state===:prepared) ||
        throw(ArgumentError("invalid BDD state selector"))
    dim,env = report["dimensions"],report["environment"]
    nz,nk = dim["cells"],dim["rings"]
    (mode===:poisson)==!isnothing(profile) && (isnothing(profile) ||
        (profile isa AbstractVector{<:Real} && length(profile)==nz && all(isfinite,profile))) ||
        throw(ArgumentError("expected one charge per cell in fractions of the donor sheet"))
    isnothing(operator) || (mode===:step && operator isa NamedTuple && length(operator)==1 &&
        only(keys(operator)) in (:alloy,:covariance,:probes,:interfaces)) ||
        throw(ArgumentError("operator replacement requires a single operator and mode step"))
    isempty(probes) || mode===:step || throw(ArgumentError("probes need a full step"))
    _,shape = _bdd_inputs(report)["bdd_lower"]
    n = shape[3]
    # Для нуля сохраняются шесть наборов G,L,P,A и профили по кольцам.
    disk = mode===:feedback ? 6big(nz)*(nk*(40n+48)+24) : 14big(16)*prod(big,shape)+16nz
    controls = _bdd_probes(probes,shape)
    # Дополнительные объекты видны планировщику до запуска квадратуры.
    if !isempty(controls)
        nodes = sum(q->big(q.options.max_evaluations),controls)
        cost = (nodes+length(controls))*(4096+128big(shape[1])^2+64big(nz))
        memory = cost+big(env["required_memory_bytes"])+256big(dim["chain_cells"])^2
        memory<=env["additional_safe_bytes"] || throw(ArgumentError("insufficient memory for cell probes"))
        report["probe_memory_bytes"] = Int(memory)
        disk += cost
    end
    disk += 2^20
    disk<=env["available_disk_bytes"] || throw(ArgumentError("insufficient disk for BDD replay"))
    report["replay"] = _equilibrium_plain((;mode,state,step,controls,required_disk_bytes=Int(disk)))
    return controls
end

"""
    replay_equilibrium_state(card, source, directory; mode=:step, state=:prepared,
        step=nothing, profile=nothing, operator=nothing, check=false, probes=())

Проверить и воспроизвести сохранённый вход БДД. `source` — каталог primary
или replay. Для `state=:free` обязателен номер `step` из индекса v2.
`:used` выбирает последний вход. В режиме `:poisson` передайте профиль
в долях листа на ячейку. `:feedback` проверяет нуль отдельно от поля.
`operator` заменяет один оператор на том же входе при `mode=:step`.
Режимы `:dyson` и `:integrate` не обновляют источники. Все результаты
диагностические. При `check=true` результат не записывается.
"""
function replay_equilibrium_state(card::AbstractString,source::AbstractString,
        directory::AbstractString;mode=:step,state=:prepared,step=nothing,profile=nothing,
        operator=nothing,check::Bool=false,observe=identity,probes=())
    root = abspath(directory)
    report = _run_equilibrium(card,root;check=true)
    measurement = state===:used || mode===:feedback
    restart = _bdd_checkpoint(source,report;measurement)
    report["diagnostic_source"] = restart.diagnostic
    report["versions"] = _bdd_versions()
    controls = _bdd_replay_request!(report,mode,state,step,profile,operator,probes)
    report["schema"] = "qcl-bdd-measurement/v1"
    start = time()
    return _with_execution_threads() do
        original = report["restart_sha256"]
        input = _equilibrium_card(abspath(card))
        input.digest==report["input_sha256"] || throw(ArgumentError("changed card"))
        point = _equilibrium_point(input)
        (;chain,thermal,problem) = _equilibrium_operators!(report,point)
        isnothing(thermal) && throw(ArgumentError("quadrature unresolved during replay"))
        _bdd_applied!(report,chain,thermal)
        out,initial = _bdd_restore!(report,point,chain,thermal,nothing,restart)
        X = mode===:feedback ? nothing : _bdd_replay_input(initial,restart,state,step)
        cfg = report["configuration"]
        role = restart.t["matsubara"]["continuation"]["resume"] ? "replay" : "primary"
        summary = joinpath(restart.root,"summary.toml")
        delete!(report,"mode_files")
        delete!(report,"matsubara")
        report["source_role"] = role
        report["mu"] = out.mu
        report["rule"] = _equilibrium_plain(initial.rule)
        report["shift"] = initial.shift
        check && return report
        mkpath(dirname(root))
        mkdir(root)
        report["process"] = "started"
        _equilibrium_publish(root,report)
        try
            writer = mode===:feedback ? _bdd_charge_writer(joinpath(root,"charge"),
                summary,role,out.mu,problem.nz,problem.nk) : nothing
            callbacks = isnothing(writer) ? (;) : (;writer.observe_step,writer.spectrum)
            if !isnothing(operator)
                k = string(only(keys(operator)))
                report["replacement"] = _equilibrium_binary(root,"replacement_"*k,only(values(operator)))
            end
            measure = isempty(probes) ? nothing : _bdd_resonance_sink(report,point,root,controls)
            cpu = _bdd_cpu_seconds()
            timed = @timed LinkedCore.linked_bdd_replay(problem,chain,out,initial.lower;
                thermal.thermal_energy,thermal.phonon_energy,stride=cfg["field_stride"],
                electrostatics=(;profiles=point.profiles,grids=point.g,scales=point.s),
                grid=Symbol(cfg["matsubara_grid"]),state=X,mode,profile,operator,
                observe,measure,callbacks...)
            q = timed.value
            report["timing"] = Dict("cpu_seconds"=>_bdd_cpu_seconds()-cpu,
                "wall_seconds"=>timed.time,"gc_seconds"=>timed.gctime,"allocated_bytes"=>timed.bytes,
                "process_peak_rss_bytes"=>Sys.maxrss())
            if isnothing(writer)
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
    opts = _cli_options(args[4:end],("--check","--mode","--state","--step","--profile","--probes"))
    mode = Symbol(get(opts,"--mode","step"))
    state = Symbol(get(opts,"--state","prepared"))
    check = haskey(opts,"--check")
    check && opts["--check"]!="true" && throw(ArgumentError("--check only accepts true"))
    step = haskey(opts,"--step") ? parse(Int,opts["--step"]) : nothing
    profile = haskey(opts,"--profile") ? TOML.parsefile(opts["--profile"])["profile"] : nothing
    probes = haskey(opts,"--probes") ? TOML.parsefile(opts["--probes"])["probe"] : ()
    r = replay_equilibrium_state(args[1:3]...;mode,state,step,check,profile,probes)
    TOML.print(stdout,r["replay"];sorted=true)
    return 0
end
