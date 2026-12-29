include("equilibrium_replay_cells.jl")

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
        names = _bdd_free_names(index["schema"],steps)
        index["steps"]==steps && keys(index["files"])==names &&
            Set(file for file in readdir(directory) if endswith(file,".bin"))==Set(name*".bin" for name in names) &&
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
        return _bdd_replay_array(directory,files,name,T,shape)
    end
    return NamedTuple{_BDD_STATE_KEYS}(map(load,_BDD_STATE_KEYS))
end

function _bdd_replay_output!(report,root,state,result)
    if !haskey(report,"cell") && (haskey(report["replay"],"drive_boundary") || hasproperty(result,:drive_boundary))
        get(report["replay"],"drive_boundary",nothing)=="shared_paired" &&
            get(result,:drive_boundary,nothing)===:shared_paired ||
            error("BDD native replay boundary differs from the requested boundary")
        report["drive_boundary"] = String(result.drive_boundary)
    end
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

function _bdd_replay_profile(path)
    spec = TOML.parsefile(path)
    length(spec)==1 && haskey(spec,"profile") ||
        throw(ArgumentError("--profile expects exactly one profile array"))
    return spec["profile"]
end

# Фиксируем внешний вход в плане проверки до вызова Solver. Режим и размер
# сами по себе не позволяют отличить два профиля или две замены ядра.
function _bdd_replay_external(mode,nz,profile,operator)
    (mode===:poisson)==!isnothing(profile) && (isnothing(profile) ||
        (profile isa AbstractVector{<:Real} && length(profile)==nz &&
            all(x->!(x isa Bool) && isfinite(x),profile))) ||
        throw(ArgumentError("expected one charge per cell in fractions of the donor sheet"))
    isnothing(operator) || (mode===:step && operator isa NamedTuple && length(operator)==1 &&
        only(keys(operator)) in (:alloy,:covariance,:probes,:interfaces)) ||
        throw(ArgumentError("operator replacement requires a single operator and mode step"))
    isnothing(profile) || return (;profile=collect(profile))
    isnothing(operator) && return (;)
    replacement = only(values(operator))
    replacement isa Array{Float64} && all(isfinite,replacement) ||
        throw(ArgumentError("expected finite real replacement matrix"))
    return (;operator=only(keys(operator)),replacement_sha256=_field_digest(replacement))
end

function _bdd_replay_request!(report,mode,state,step,profile,operator,probes;compare_update=false)
    mode in (:step,:poisson,:dyson,:integrate,:feedback,:basis,:tails,:joint) ||
        throw(ArgumentError("unknown BDD replay operation"))
    state in (:prepared,:used,:free) && (state===:free)==!isnothing(step) &&
        (isnothing(step) || (step isa Int && step>0)) && (!(mode in (:feedback,:basis,:tails)) || state===:prepared) ||
        throw(ArgumentError("invalid BDD state selector"))
    dim,env = report["dimensions"],report["environment"]
    nz,nk = dim["cells"],dim["rings"]
    external = _bdd_replay_external(mode,nz,profile,operator)
    get(external,:operator,nothing)===:probes && get(report["configuration"],"bdd_interface","amplitude")=="local_product" &&
        throw(ArgumentError("amplitude probe replacement is incompatible with local IFR"))
    compare_update isa Bool && (!compare_update || !isempty(probes)) ||
        throw(ArgumentError("compare_update needs BDD cell probes"))
    isempty(probes) || mode===:step || throw(ArgumentError("probes need a full step"))
    _,shape = _bdd_inputs(report)["bdd_lower"]
    n = shape[3]
    # Для нуля сохраняются шесть наборов G,L,P,A и профили по кольцам.
    disk = mode===:feedback ? 6big(nz)*(nk*(40n+48)+24) : 14big(16)*prod(big,shape)+16nz
    if !isnothing(operator)
        disk += sizeof(only(values(operator)))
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
    report["replay"] = _equilibrium_plain((;mode,state,step,controls,external...,required_disk_bytes=Int(disk)))
    compare_update && (report["replay"]["compare_update"] = true)
    return controls
end

"""
    replay_equilibrium_state(card, source, directory; mode=:step, state=:prepared,
        step=nothing, profile=nothing, operator=nothing, check=false, probes=(), compare_update=false, control=(;),
        cell_continuation=:native, drive_boundary=:window_paired, cell_restart=nothing)

Проверить и воспроизвести сохранённый вход БДД. `source` — каталог primary
или replay. Для `state=:free` обязателен номер `step` из индекса v1, v2 или v3.
`:used` выбирает последний вход. В режиме `:poisson` передайте профиль
в долях листа на ячейку. `:feedback` проверяет нуль отдельно от поля.
`operator` заменяет один оператор на том же входе при `mode=:step`.
Для `:basis`, `:tails` и `:joint` задайте в `control` лимит `max_bytes`
и параметры проверки. Первые две операции измеряют нулевую опору.
`:joint` сравнивает два шага энергии и два радиальных правила.
Режимы `:dyson` и `:integrate` не обновляют источники. Все результаты
диагностические. При `check=true` результат не записывается.

Для `:step`, `:dyson` и `:integrate` при `cell_continuation=:native`
можно задать `drive_boundary=:shared_paired`. У всех энергий одного
класса сдвига будут общие торцы. Нужен ненулевой сдвиг. Замена
оператора, кеш и локальные пробы здесь неприменимы.

Для `:step` на постоянных ячейках задайте `cell_continuation=:full`
или контроль `:cut` либо `:pad`. На первом шаге берутся n, p, U из
выбранного источника. Установите `drive_boundary=:shared_paired` для
общих торцов класса или оставьте `:window_paired`. Прямой Пуассон
использует профиль I. Для повтора с новыми инжекциями передайте
каталог предыдущего шага как `cell_restart` на неизменных карточке,
источнике, выборе состояния, мере и режиме. Сырой выход H записан
в `bdd_fresh_h.bin`, продолжение свежей Γ — в `bdd_cell_h.bin`.
"""
function replay_equilibrium_state(card::AbstractString,source::AbstractString,
        directory::AbstractString;mode=:step,state=:prepared,step=nothing,profile=nothing,
        operator=nothing,check::Bool=false,observe=identity,probes=(),compare_update=false,control=(;),cache=nothing,
        cell_continuation=:native,drive_boundary=:window_paired,cell_restart=nothing)
    cells = _bdd_replay_cells(mode,cell_continuation,drive_boundary,cell_restart,operator,probes,cache)
    root = abspath(directory)
    report = _run_equilibrium(card,root;check=true)
    isnothing(cache) || (mode===:step && cache isa LinkedCore.LinkedBDDReplayCache) ||
        throw(ArgumentError("expected LinkedBDDReplayCache for a full step"))
    thermal_only = mode in (:basis,:tails,:feedback)
    radial = get(report["configuration"],"bdd_radial_order",0)
    if radial>0 && !thermal_only
        isempty(probes) && isnothing(cache) && mode in (:step,:dyson,:integrate,:poisson) ||
            throw(ArgumentError("nodal probes, joint replay and cache cannot use an integrated BDD state"))
    end
    active_radial = mode in (:step,:dyson,:integrate) ? radial : 0
    usage = report["method_usage"]
    # Паспорт исходной точки содержит поле и тепловой цикл. В повторе
    # берём из него только ядра и явно отмечаем выбранную подстановку.
    delete!(usage,"thermal")
    delete!(usage,"field")
    state_source = thermal_only ? :thermal : isnothing(cell_restart) ? state : :cell_restart
    usage["replay"] = _bdd_replay_methods(mode,active_radial,state_source)
    if mode in (:step,:dyson,:integrate)
        usage["replay"]["drive_boundary"] = String(drive_boundary)
    end
    measurement = state===:used || thermal_only
    restart = _bdd_checkpoint(source,report;measurement)
    cells && restart.t["matsubara"]["continuation"]["status"]=="causal_seed" &&
        throw(ArgumentError("для повтора нужны полевые инжекции"))
    report["diagnostic_source"] = restart.diagnostic
    report["versions"] = _bdd_versions()
    controls = _bdd_replay_request!(report,mode,state,step,profile,operator,probes;compare_update)
    audit = _bdd_audit_options(mode,control,report)
    if !isnothing(audit)
        report["replay"]["control"] = _equilibrium_plain(audit)
        report["replay"]["required_disk_bytes"] += audit.max_bytes
    end
    env = report["environment"]
    memory = big(get(report,"probe_memory_bytes",env["required_memory_bytes"]))
    boundary_options,extra = _bdd_replay_boundary!(report,cell_continuation,drive_boundary)
    memory += extra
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
        drive_boundary===:shared_paired && initial.shift!=report["bdd_layout"]["axes"]["shift"] &&
            throw(ArgumentError("different shared BDD replay shift"))
        if cells
            X = _bdd_cell_input!(report,cell_restart,X)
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
            callbacks = (;callbacks...,boundary_options...)
            if active_radial>0
                callbacks = (;callbacks...,radial_order=active_radial)
            end
            if !isnothing(operator)
                k = string(only(keys(operator)))
                report["replacement"] = _equilibrium_binary(root,"replacement_"*k,only(values(operator)))
                report["replacement"]["sha256"]==report["replay"]["replacement_sha256"] ||
                    throw(ArgumentError("BDD replacement differs from the requested operator"))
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
            isnothing(operator) || String(q.changed)==report["replay"]["operator"] ||
                error("Solver changed BDD replacement operator")
            isnothing(profile) || isequal(q.profile,report["replay"]["profile"]) ||
                error("Solver changed BDD Poisson profile")
            report["timing"] = Dict("cpu_seconds"=>_bdd_cpu_seconds()-cpu,
                "wall_seconds"=>timed.time,"gc_seconds"=>timed.gctime,"allocated_bytes"=>timed.bytes,
                "process_peak_rss_bytes"=>Sys.maxrss())
            if !isnothing(audit)
                files = report["mode_files"] = Dict{String,Any}()
                report["audit"] = _bdd_auxiliary_output!(files,root,string(mode),q)
            elseif cells
                _bdd_cell_output!(report,root,q)
                if !isnothing(cell_restart)
                    _linked_file_digest(joinpath(cell_restart,"summary.toml"))==report["cell"]["previous_sha256"] ||
                        throw(ArgumentError("changed BDD cell parent"))
                end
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
    opts = _cli_options(args[4:end],("--check","--mode","--state","--step","--profile","--probes","--control",
        "--cell-continuation","--drive-boundary","--cell-restart"))
    mode = Symbol(get(opts,"--mode","step"))
    state = Symbol(get(opts,"--state","prepared"))
    haskey(opts,"--state") && mode in (:basis,:tails,:feedback) &&
        throw(ArgumentError("--state is not used by basis, tails or feedback"))
    haskey(opts,"--drive-boundary") && !(mode in (:step,:dyson,:integrate)) &&
        throw(ArgumentError("--drive-boundary requires --mode step, dyson or integrate"))
    haskey(opts,"--control") && !(mode in (:basis,:tails,:joint)) &&
        throw(ArgumentError("--control requires --mode basis, tails or joint"))
    check = haskey(opts,"--check")
    check && opts["--check"]!="true" && throw(ArgumentError("--check only accepts true"))
    step = haskey(opts,"--step") ? parse(Int,opts["--step"]) : nothing
    haskey(opts,"--profile") && mode!==:poisson &&
        throw(ArgumentError("--profile requires --mode poisson"))
    profile = haskey(opts,"--profile") ? _bdd_replay_profile(opts["--profile"]) : nothing
    spec = haskey(opts,"--probes") ? TOML.parsefile(opts["--probes"]) : Dict()
    all(k->k in ("probe","compare_update"),keys(spec)) &&
        (!haskey(opts,"--probes") || !isempty(get(spec,"probe",()))) ||
        throw(ArgumentError("expected nonempty [[probe]] and optional compare_update"))
    probes = get(spec,"probe",())
    compare_update = get(spec,"compare_update",false)
    control = haskey(opts,"--control") ? TOML.parsefile(opts["--control"]) : (;)
    cell_continuation = Symbol(get(opts,"--cell-continuation","native"))
    drive_boundary = Symbol(get(opts,"--drive-boundary","window_paired"))
    cell_restart = get(opts,"--cell-restart",nothing)
    r = replay_equilibrium_state(args[1:3]...;mode,state,step,check,profile,probes,compare_update,control,
        cell_continuation,drive_boundary,cell_restart)
    output = check ? merge(r["replay"],Dict("method_usage"=>r["method_usage"])) : r["replay"]
    TOML.print(stdout,output;sorted=true)
    return 0
end
