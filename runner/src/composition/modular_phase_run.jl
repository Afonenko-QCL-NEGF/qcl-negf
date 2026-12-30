export run_modular_phases

# Разные снимки QCLNEGF могут иметь один номер пакета. Проверяем API
# загруженного ядра при входе в фазовый расчёт, до чтения карточки.
function _require_phase_solver(core::Module)
    incompatible(reason) = throw(ArgumentError(
        "modular-phases requires QCLNEGF Solver phase API v1. " *
        "Check the active Julia Pkg environment. $reason"))
    isdefined(core,:linked_modular_phase_capabilities) &&
        applicable(core.linked_modular_phase_capabilities) ||
        incompatible("LinkedTransport.linked_modular_phase_capabilities() is missing")
    api = core.linked_modular_phase_capabilities()
    api isa NamedTuple && get(api,:version,nothing)===1 ||
        incompatible("Unsupported phase API version")
    for name in (:_modular_phase_bounds,:_modular_continuous_axes,:linked_modular_phase_budget,
            :linked_modular_phase_state,:linked_modular_phase_step,:linked_modular_phase_exchange,
            :linked_modular_phase_prepare,:linked_modular_phase_overlap_plan,
            :linked_modular_phase_overlap,:_modular_la_block_bytes)
        isdefined(core,name) || incompatible("LinkedTransport.$name is missing")
    end
    hasmethod(core.linked_modular_phase_prepare,Tuple{Any,Any},(:prepare,:steps,:blend,
        :regularize,:depth,:reduce_la,:blocked_la,:flux_steps,:real_history,:overlap,
        :number_transfer,:number_metric,:reuse_pairs,:spaced_history,:observe)) ||
        incompatible("Incompatible linked_modular_phase_prepare arguments")
    hasmethod(core.linked_modular_phase_step,Tuple{Any,Any},(:transfer,:check_pairs,:overlap,:grouped_la)) ||
        incompatible("Incompatible linked_modular_phase_step arguments")
    get(api,:coupling,nothing)==(:aligned,:overlap) &&
        get(api,:weighted_metric,false)===true && get(api,:number_balance,false)===true ||
        incompatible("Incomplete phase diagnostics")
    return nothing
end

# Не полагаемся на умолчание Solver при явном выборе legacy в карточке.
# Для автономных карточек без ключа сохраняем совместимость с прежним API.
function _phase_charge_options(r,charge_method)
    explicit = haskey(r,"phase_rule") && haskey(r["phase_rule"],"charge_method")
    return explicit || charge_method!==:legacy ? (;charge_method) : NamedTuple()
end

# Точки с n,p на каждом узле имеют собственную схему.
function _phase_admission(request,output,nodes,weights,transfer,degree;real_history=false,
        repeating=false,phase_la=:aligned,blocked_la=false,charge_method=:legacy)
    (;r,model,options,iteration) = request
    get(iteration,:accelerator,:diagonal)===:diagonal ||
        throw(ArgumentError("phase steps require the diagonal backend, omit accelerator or set diagonal"))
    iteration.steps>0 && iszero(options.shift) && iteration.prepare!==:thermal &&
        throw(ArgumentError("phase preparation at zero shift requires thermal"))
    transfer in (:resolved,:mean,:fixed_width) && LinkedCore._modular_diagonal_profile(model) &&
        options.backend===:band && options.dispersion===:causal &&
        (iszero(options.history) || 2<=options.history<=24) &&
        iteration.check_pairs && iteration.prepare in (:none,:thermal,:damped,:transfer) &&
        request.save_free && !any(k->haskey(r,k),("phase_power","phase_start","start_exchange",
            "start_fraction","group_start","mass_order","mass_near","radial_rule","offset",
            "quadrature","anderson","save_history","newton_acceptance")) ||
        throw(ArgumentError("expected a paired causal BDD card with save_free and no other quadrature"))
    bounds = LinkedCore._modular_phase_bounds(nodes,weights)
    # В этом формате ни исходный, ни контрольные шаги не пишут полные
    # матрицы G,L,P. Сохраняем резерв для ядер и осей, добавляем все
    # фактически записываемые массивы до окончательной проверки тома.
    # Андерсон получает только диагональные n,p,Γ и один U. Резерв
    # для этих векторов целиком входит в linked_modular_phase_budget.
    # Задача полных матриц не хранит вторую копию истории.
    base = (;request...,options=(;options...,history=0))
    a = _modular_admission(base,output;full_matrices=false)
    (;plan,environment) = a
    (;nz,ne,nk,pad) = plan
    LinkedCore._modular_continuous_axes(ne,nodes,weights,degree)
    history = iszero(iteration.steps) ? 0 : options.history
    charge = _phase_charge_options(r,charge_method)
    cost = LinkedCore.linked_modular_phase_budget(nz,ne,nk,pad,options.workers,length(nodes);
        history,degree,real_history,charge...)
    phase_la in (:aligned,:overlap) || throw(ArgumentError("unknown LA phase rule"))
    extended = if phase_la===:overlap
        transfer===:resolved && hasproperty(plan,:la_sampling) ||
            throw(ArgumentError("LA overlap requires resolved subcells and both resolved injections"))
        cut = LinkedCore._la_parameters(a.point.p,a.point.s,plan.step,options.la_options.cutoff).cap
        LinkedCore.linked_modular_phase_overlap_plan(plan,nodes,weights,cut)
    else
        nothing
    end
    record = 8big(ne)*nk*length(nodes)*(9nz+1)+16big(nz)^2*nk+16big(nz)
    logs = (iteration.free+iteration.steps)*big(length(nodes))*(2^15+256nz)
    # В подготовке хранятся диагональные линии с историей. Два полных
    # контрольных шага из _modular_resolved_cost (24 матрицы) во время
    # подготовки не вычисляются. Оставляем весь их резерв на свободном
    # участке, когда история уже освобождена. Ядра, обе меры, полные
    # рабочие массивы точки и журнал оплачиваются на обоих участках.
    base_bytes = big(environment["required_memory_bytes"])
    control = hasproperty(plan,:la_sampling) ? 24big(plan.matrix) : big(0)
    if control>0
        control<=plan.la_sampling.extra_bytes && base_bytes>=big(plan.required_bytes)+control ||
            error("inconsistent budget for the resolved LA controls")
    end
    free_cost = iszero(history) ? cost : LinkedCore.linked_modular_phase_budget(
        nz,ne,nk,pad,options.workers,length(nodes);history=0,degree)
    preparation = base_bytes-control+cost.extra_bytes+3logs
    free = base_bytes+free_cost.extra_bytes+3logs+record
    disk = environment["required_disk_bytes"]+(repeating ? 0 : iteration.free*record)+2logs
    if !isnothing(extended)
        preparation += extended.extra_bytes
        free += extended.extra_bytes
        disk += extended.disk_bytes
    end
    block_bytes = if blocked_la
        hasproperty(plan,:la_sampling) && model.groups!==:all_rings ||
            throw(ArgumentError("blocked_la requires resolved LA and one group"))
        span,radius = isnothing(extended) ? (ne,plan.la_sampling.fine_shifts) :
            (ne*extended.count,extended.shifts)
        LinkedCore._modular_la_block_bytes(nz,span,radius,options.workers)
    else
        0
    end
    preparation += block_bytes
    memory = max(preparation,free)
    max(memory,disk)<=typemax(Int) || throw(ArgumentError("phase plan exceeds address space"))
    env = _admit_execution_resources(;directory=_linked_output_directory(output),
        memory_bytes=Int(memory),disk_bytes=Int(disk))
    admission = (;a...,environment=env,max_bytes=min(a.max_bytes,Int(env["additional_safe_bytes"])))
    t = _modular_report(request,admission)
    t["schema"] = "qcl-modular-phases/v1"
    t["phase_audit_version"] = LinkedCore.linked_modular_phase_capabilities().version
    t["operator"]["quadrature"] = "fixed_phases"
    t["operator"]["rule"] = _equilibrium_plain((;nodes,weights,bounds,transfer))
    if degree>0
        t["operator"]["rule"]["gamma_degree"] = degree
        t["operator"]["rule"]["gamma_interpolation"] = "positive_bernstein_v1"
    end
    t["phase_budget"] = _equilibrium_plain((;cost...,history,
        preparation_bytes=Int(preparation),free_bytes=Int(free)))
    charge_method===:legacy || (t["charge_method"]=String(charge_method))
    if charge_method===:drift_krylov
        t["phase_budget"]["drift_plan"] = _equilibrium_plain(LinkedCore.linked_modular_phase_capabilities().drift_plan)
    end
    blocked_la && (t["phase_budget"]["la_block_bytes"]=block_bytes)
    if !isnothing(extended)
        rule = t["operator"]["rule"]
        rule["phase_la"] = "overlap_v1"
        rule["variant_id"] = string(model.id,"+LA-overlap-v1")
        rule["phase_la_plan"] = _equilibrium_plain(extended)
    end
    t["full_mass_verified"] = false
    _phase_series_plan(t,request)
    return admission,t
end

# У overlap шаг в ядре меньше шага оси сохранённых состояний. Контроль
# родителя использует новый план, но допускает переход из нуля в поле.
function _phase_check_kernels(record,t)
    model = _modular_model(record["request"])
    p = t["plan"]
    _modular_pair_identical(record["model"],_equilibrium_plain(model)) &&
        all(k->record["plan"][k]===p[k],("nz","nk","ne","modes","periods","step")) &&
        get(record["request"],"offgrid",1)===get(t["operator"],"offgrid",1) ||
        throw(ArgumentError("changed phase model or grid"))
    overlap = get(t["operator"]["rule"],"phase_la_plan",nothing)
    count = isnothing(overlap) ? 1 : overlap["count"]
    shifts = !isnothing(overlap) ? overlap["shifts"] :
        haskey(p,"la_sampling") ? p["la_sampling"]["fine_shifts"] : nothing
    _modular_check_profile_kernels(record,record["kernel_witness"],model,p["nz"],p["nk"],p["ne"];
        la_shifts=shifts,phase_count=count)
end

function _phase_parent(restart,t,from;reference=false)
    root,digest = restart
    summary = joinpath(root,"summary.toml")
    isdir(root) && !islink(root) && isfile(summary) && !islink(summary) &&
        _linked_file_digest(summary)==digest || throw(ArgumentError("changed phase parent"))
    old = TOML.parsefile(summary)
    haskey(old,"centre_control") && throw(ArgumentError("unexpected centre control in phase parent"))
    if haskey(t,"series")
        _modular_pair_identical(get(old,"series",nothing),t["series"]) ||
            throw(ArgumentError("changed phase parent series"))
    elseif haskey(old,"series") && !haskey(old["request"],"series_stage")
        throw(ArgumentError("phase series profile without a named parent stage"))
    end
    for k in ("schema","base_sha256","model","configuration","versions","passport",
            "source_identity","operator","mode_endian","measure","units")
        isequal(old[k],t[k]) || throw(ArgumentError("changed phase parent $k"))
    end
    old["process"]=="completed" && old["diagnostic_only"]===true &&
        old["physical_validation"]=="pending" && _modular_requested_shift(old) &&
        (old["shift"]==t["shift"] || (iszero(old["shift"]) && from===:fresh)) &&
        length(old["checks"])==old["iteration"]["free"] &&
        old["mu"] isa Float64 && isfinite(old["mu"]) ||
        throw(ArgumentError("incompatible phase restart"))
    parent = (;root,summary,old,from,digest)
    _phase_check_kernels(old,t)
    _modular_check_discretization(old)
    _modular_check_usage(old)
    _phase_charge_parent!(t,old;reference)
    for key in ("n","p","U")
        _phase_source(parent,t,key)
    end
    return parent
end

function _phase_source(parent,t,key)
    (;old,root,from) = parent
    p = t["plan"]
    nz = p["nz"]
    dims = key=="U" ? (nz,) : (nz,p["ne"],p["nk"],length(t["operator"]["rule"]["nodes"]))
    name = string(from,"_",key)
    i = length(old["checks"])
    path = joinpath(root,"step_$i",name*".bin")
    meta = old["checks"][i]["files"][name]
    !islink(dirname(path)) && !islink(path) && isfile(path) &&
        meta["element"]=="Float64" && Tuple(meta["shape"])==dims &&
        filesize(path)==8prod(big,dims) && _linked_file_digest(path)==meta["sha256"] ||
        throw(ArgumentError("invalid phase array $name"))
    return path,dims
end

function _phase_resume(parent,t)
    (;old,root) = parent
    for k in ("axes","kernel_witness")
        isequal(old[k],t[k]) || throw(ArgumentError("changed phase $k"))
    end
    rule = t["operator"]["rule"]
    function load(key)
        path,dims = _phase_source(parent,t,key)
        data = read!(path,Array{Float64}(undef,dims))
        meta = last(old["checks"])["files"][string(parent.from,"_",key)]
        bytes2hex(sha256(reinterpret(UInt8,vec(data))))==meta["sha256"] ||
            throw(ArgumentError("changed phase array $key"))
        return data
    end
    x = (;n=load("n"),p=load("p"),U=load("U"),mu=old["mu"],
        nodes=rule["nodes"],weights=rule["weights"],bounds=rule["bounds"],
        degree=get(rule,"gamma_degree",0))
    _linked_file_digest(joinpath(root,"summary.toml"))==parent.digest ||
        throw(ArgumentError("changed phase parent"))
    return x
end

function _phase_replay(replay,parent,t)
    !isnothing(parent) && parent.from===:used && length(replay)==t["iteration"]["free"] ||
        throw(ArgumentError("replay requires one reference per step and a used parent"))
    refs = NamedTuple[]
    previous = parent.old["checks"][end]["files"]
    for (i,(root,digest,j)) in enumerate(replay)
        p = _phase_parent((root,digest),t,:used;reference=true)
        old = p.old
        j isa Int && 1<=j<=length(old["checks"]) && old["mu"]==parent.old["mu"] &&
            old["axes"]==parent.old["axes"] && old["kernel_witness"]==parent.old["kernel_witness"] ||
            throw(ArgumentError("invalid phase replay reference"))
        row = old["checks"][j]
        mode = i==1 ? "used" : "fresh"
        all(k->row["files"]["used_"*k]==previous[mode*"_"*k],("n","p","U")) ||
            throw(ArgumentError("discontinuous phase replay reference"))
        push!(refs,(;root,digest,j,files=row["files"],row))
        previous = row["files"]
    end
    t["schema"] = "qcl-modular-phase-replay/v1"
    t["replay"] = [Dict("summary_sha256"=>r.digest,"step"=>r.j) for r in refs]
    return refs
end

function _phase_compared_array(ref,name,A)
    path = joinpath(ref.root,"step_$(ref.j)",name*".bin")
    meta = ref.files[name]
    !islink(dirname(path)) && !islink(path) && isfile(path) &&
        filesize(path)==sizeof(A) && meta["element"]==string(eltype(A)) &&
        Tuple(meta["shape"])==size(A) &&
        meta["sha256"]==_linked_file_digest(path)==bytes2hex(sha256(reinterpret(UInt8,vec(A)))) ||
        error("phase replay mismatch for $name at reference step $(ref.j)")
    return meta
end

function _phase_save_step(output,i,r;ref=nothing)
    root = isnothing(ref) ? mkdir(joinpath(output,"step_$i")) : nothing
    (;used,fresh,kinetics) = r
    arrays = (;used_n=used.n,used_p=used.p,used_U=used.U,fresh_n=fresh.n,
        fresh_p=fresh.p,fresh_U=fresh.U,kinetics...,r.mass)
    files = Dict{String,Any}()
    for (name,A) in pairs(arrays)
        all(isfinite,A) || error("nonfinite phase array $name")
        files[String(name)] = isnothing(ref) ? _equilibrium_binary(root,String(name),A) :
            _phase_compared_array(ref,String(name),A)
    end
    if !isnothing(ref)
        files==ref.files && _linked_file_digest(joinpath(ref.root,"summary.toml"))==ref.digest ||
            throw(ArgumentError("changed phase replay reference"))
    end
    powers = Dict(String(k)=>v.power for (k,v) in pairs(r.channels))
    record = _equilibrium_plain((;i,files,r.metrics,r.profile,r.window,r.rows,r.energy,r.failures,
        r.moments.current,r.moments.balance,powers,r.linear,r.phase_audit))
    if !isnothing(ref)
        isequal(record,merge(ref.row,Dict("i"=>i))) ||
            throw(ArgumentError("phase replay diagnostics mismatch at reference step $(ref.j)"))
    end
    return record
end

"""
    run_modular_phases(card, output; nodes, weights, transfer=:resolved, degree=0, regularize=false,
                       restart=nothing, from=:fresh, exchange=nothing, reduce_la=false, blocked_la=false,
                       flux_steps=0, real_history=false, replay=nothing, phase_la=:aligned, number_transfer=:original,
                       number_metric=false, reuse_pairs=false, spaced_history=false, grouped_free_la=false, check=false)

Прямой опыт на фиксированной мере внутри ячейки. Для рестарта укажите
пару (каталог, SHA-256 summary.toml). Обмен доли заполнения допустим
однократно из used полевой опоры. Внешние хвосты проверяются отдельно.
При history от 2 до 24 подготовка использует общую историю Андерсона
для всех фаз. Свободный участок не получает историю или коррекцию числа.
При новой подготовке история строится заново.
Для равномерных середин degree=1,3,7,11 выбирает непрерывную Γ с
неотрицательными коэффициентами Бернштейна. При рестарте степень и
границы остаются теми же. По умолчанию сохраняется ступенчатая Γ.
При regularize=true повторяем малую задачу Андерсона с увеличенной
диагональной поправкой только при пике коэффициентов больше 50.
При reduce_la=true для общей группы LA во время подготовки сначала
выполняется взвешенная сумма по кольцам. Опция blocked_la=true включает
для общей группы с разрешёнными передачами LA блочное умножение при подготовке.
Проверочные шаги выбирают способ суммирования независимо.
Параметр flux_steps задаёт число начальных шагов переноса с оценкой
потоков через разрезы энергии с шагом LO. Эти шаги входят в steps.
Параметр real_history включает вещественное хранение истории той же метрики.
При `spaced_history=true` в заполненной вещественной истории
`transfer` храним ближайшие шаги подряд и более ранние через один.
Записываем номера шагов в журнале. Глубина от трёх.

При `reuse_pairs=true` на подготовке с непрерывной Γ можно вычислить
одну дисперсию для нескольких колец с совпадающими по битам n и p.
Проверка заново сравнивает пары на каждом шаге. Свободный отклик сохраняет
полный расчёт. Способ записан в `preparation_sigma`.

При `number_metric=true` в вещественную историю для `:transfer`
входит и относительный остаток числа до нормировки. Его линейный прогноз
в каждой записи вне начальной балансировки не изменяет критерии проверки.

Опция `charge_method` выбирает подготовку на полной паре `:resolved`.
У `:anderson` сохраняется прежняя остановка. Метрика `:metric` включает
невязку числа, `:constrained` задаёт ограничение на коэффициенты истории.
Отдельные пробы `:krylov`, `:drift_krylov` и `:filling` требуют `phase_la=:aligned`.
`:drift_krylov` ограничивает дрейф при выборе шага на тех же столбцах,
что и `:krylov`. В журнале сохраняются оба линейных прогноза и прямой ответ.
По умолчанию действует `:legacy`. Восстановление свободной цепочки
наследует только происхождение метода, без новых поправок.

Для `:transfer` опция `number_transfer=:odds` заменяет коррекцию числа
одним множителем шансов для всех фаз после начального баланса потоков.
По умолчанию сохраняется `:original`. Свободные вызовы не получают поправок.
Для повторной проверки из used передайте в replay тройки (каталог,
SHA-256 сводки, номер шага) по одной на каждый свободный вызов. При
побитовом совпадении массивов с сохранённой цепочкой выпускается
квитанция повтора без вторых копий файлов. Для следующего рестарта
используйте исходную цепочку. Подготовка и обмен при повторе запрещены.
При phase_la=:overlap LA действует между равными интервалами всех фаз.
В варианте с суффиксом +LA-overlap-v1 ядра хранятся на оси интервалов,
сдвиги всех механизмов выражены в единицах шага этой оси.
При grouped_free_la=true равные ковариации LA выносятся за сумму
по кольцам у свободной подстановки и её проверки встречных потоков.
Для непосредственного контроля оставьте grouped_free_la=false.
"""
function run_modular_phases(card,output;kwargs...)
    _require_phase_solver(LinkedCore)
    return _run_modular_phases(_modular_request(abspath(card)),output;kwargs...)
end

function _run_modular_phases(request,output;nodes,weights,transfer=:resolved,degree::Int=0,restart=nothing,
        from=:fresh,exchange=nothing,regularize::Bool=false,reduce_la::Bool=false,blocked_la::Bool=false,
        flux_steps::Int=0,real_history::Bool=false,replay=nothing,phase_la=:aligned,
        grouped_free_la::Bool=false,number_transfer::Symbol=:original,
        charge_method::Symbol=:legacy,number_metric::Bool=charge_method===:metric,
        reuse_pairs::Bool=false,spaced_history::Bool=false,check=false,observe=identity)
    return _with_execution_threads() do
        !check && haskey(request.r,"series_stage") && !hasproperty(request,:series) &&
            throw(ArgumentError("named V843 phase execution requires run_modular_phase_card"))
        Base.ENDIAN_BOM==0x04030201 && !ispath(output) && !islink(output) &&
            from in (:fresh,:used) && (from===:fresh || !isnothing(restart)) ||
            throw(ArgumentError("new phase directory and valid restart required"))
        (;model,options,iteration) = request
        regularize && (options.history<2 || iteration.steps==0) &&
            throw(ArgumentError("regularize requires preparation with Anderson history"))
        spaced_history && !(iteration.prepare===:transfer && iteration.steps>0 &&
            real_history && options.history>=3) &&
            throw(ArgumentError("spaced_history requires transfer with real_history of depth >= 3"))
        reuse_pairs && !(iteration.steps>0 && degree>0) &&
            throw(ArgumentError("reuse_pairs requires a continuous Gamma and preparation"))
        blocked_la && !reduce_la && throw(ArgumentError("blocked_la requires reduce_la"))
        reduce_la && iteration.steps==0 &&
            throw(ArgumentError("reduce_la requires preparation"))
        number_transfer===:original || (number_transfer===:odds && iteration.prepare===:transfer && iteration.steps>0) ||
            throw(ArgumentError("number_transfer=:odds requires transfer preparation"))
        number_metric && !(real_history && iteration.prepare===:transfer && iteration.steps>0) &&
            throw(ArgumentError("number_metric requires transfer with real_history"))
        if charge_method!==:legacy
            charge_method in _PHASE_CHARGE_METHODS && transfer===:resolved &&
                iteration.prepare===:transfer && iteration.steps>flux_steps && !iszero(options.shift) &&
                real_history && options.history>=2 && number_metric==(charge_method===:metric) &&
                (phase_la===:aligned || !(charge_method in _PHASE_DERIVATIVES)) ||
                throw(ArgumentError("incompatible charge_method, phase rule or preparation"))
            hasmethod(LinkedCore.linked_modular_phase_prepare,Tuple{Any,Any},(:charge_method,)) &&
                hasmethod(LinkedCore.linked_modular_phase_budget,NTuple{6,Int},(:charge_method,)) ||
                throw(ArgumentError("charge_method requires a Solver with phase charge preparation and budget"))
            if charge_method===:drift_krylov
                api = LinkedCore.linked_modular_phase_capabilities()
                get(api,:drift_krylov,false)===true && hasproperty(api,:drift_plan) ||
                    throw(ArgumentError("drift_krylov requires a Solver with drift-constrained preparation"))
            end
        end
        iszero(flux_steps) || (model.lo!==:off && iteration.prepare===:transfer &&
            0<options.shift<=request.input.cfg["lo_steps"] &&
            0<flux_steps<iteration.steps) ||
            throw(ArgumentError("flux_steps requires a positive bias up to one LO quantum and more transfer steps"))
        real_history && (options.history<2 || iteration.steps==0) &&
            throw(ArgumentError("real_history requires Anderson preparation"))
        repeating = !isnothing(replay)
        repeating && (iteration.steps!=0 || !isnothing(exchange) || iteration.prepare!==:none) &&
            throw(ArgumentError("phase replay can only repeat free steps"))
        admission,t = _phase_admission(request,abspath(output),nodes,weights,transfer,degree;
            real_history,repeating,phase_la,blocked_la,charge_method)
        real_history && (t["history_storage"]="real_diagonal")
        regularize && (t["history_policy"]="retry_peak")
        reduce_la && (t["preparation_scatter"]=blocked_la ? "blocked_common_la_128" : "sum_common_la")
        grouped_free_la && (t["operator"]["grouped_free_la"]=true)
        flux_steps>0 && (t["flux_steps"]=flux_steps)
        number_transfer===:odds && (t["number_transfer"]="odds")
        number_metric && (t["number_metric"]="before")
        reuse_pairs && (t["preparation_sigma"]="identical_pairs")
        spaced_history && (t["history_spacing"]="alternate_old")
        (;point,plan,max_bytes) = admission
        if flux_steps>0
            factor = hasproperty(plan,:offgrid) ? plan.offgrid.factor : 1
            m = request.input.cfg["lo_steps"]*factor
            radius = hasproperty(plan,:la_sampling) ? plan.la_sampling.fine_shifts :
                factor*LinkedCore._la_parameters(point.p,point.s,plan.step*factor,options.la_options.cutoff).shifts
            2m<=plan.ne && radius<=m ||
                throw(ArgumentError("phase flux requires two LO blocks and LA transfers up to LO"))
        end
        parent = isnothing(restart) ? nothing : _phase_parent(restart,t,from)
        # Источник рестарта один. Последующие ссылки на снимки повтора
        # подтверждают результаты и не меняют происхождение первого used.
        if !isnothing(parent)
            t["previous_sha256"],t["restart_mode"] = parent.digest,String(parent.from)
        end
        refs = repeating ? _phase_replay(replay,parent,t) : nothing
        !isnothing(exchange) && iteration.steps>0 &&
            throw(ArgumentError("save exchange in a separate free step before phase preparation"))
        isnothing(exchange) || (from===:used && !iszero(t["shift"]) &&
            exchange isa Float64 && 0<exchange<1 && !haskey(parent.old,"exchange")) ||
            throw(ArgumentError("exchange requires an unmodified field input"))
        _modular_route!(t,request,isnothing(parent) ? nothing : parent.old;exchange,phase_la)
        _modular_unchanged(request,t,parent)
        _phase_series_unchanged(request,restart,from,replay)
        check && return t
        (;p,n,s,g,profiles) = point
        base = LinkedCore.linked_modular_problem(p,n,s,g,profiles,model;options...,history=0,max_bytes)
        inner = hasproperty(plan,:offgrid) ? LinkedCore.linked_modular_offgrid(base,plan.offgrid.factor) : base
        q = hasproperty(plan,:la_sampling) ?
            LinkedCore.linked_modular_resolved_la(inner,p;options.la_options) : inner
        _modular_axes!(t,q,plan)
        mkpath(dirname(abspath(output)))
        mkdir(output)
        overlap = if phase_la===:overlap
            ext = LinkedCore.linked_modular_phase_overlap(q,p,nodes,weights;options.la_options)
            _equilibrium_plain(ext.plan)==t["operator"]["rule"]["phase_la_plan"] ||
                error("changed LA phase plan")
            t["groups"] = _equilibrium_plain(ext.groups)
            ext
        else
            nothing
        end
        t["kernel_witness"] = _modular_kernel_witness(output,isnothing(overlap) ? q.op : overlap.op)
        _phase_check_kernels(t,t)
        state = if isnothing(parent)
            seed = LinkedCore.linked_modular_seed(q;width=request.width_meV/(1000s.E₀_eV))
            LinkedCore.linked_modular_phase_state(q,seed,nodes,weights;degree)
        else
            _phase_resume(parent,t)
        end
        if !isnothing(exchange)
            swapped = LinkedCore.linked_modular_phase_exchange(q,state;fraction=exchange)
            state = swapped.state
            t["exchange"] = _equilibrium_plain(swapped.report)
        end
        if iteration.steps>0
            track = hasmethod(LinkedCore.linked_modular_phase_prepare,Tuple{Any,Any},(:report_usage,)) ?
                (;report_usage=true) : NamedTuple()
            track = merge(track,_phase_charge_options(request.r,charge_method))
            prep = LinkedCore.linked_modular_phase_prepare(q,state;iteration.prepare,
                iteration.steps,iteration.blend,regularize,depth=options.history,reduce_la,blocked_la,flux_steps,
                real_history,overlap,number_transfer,number_metric,reuse_pairs,spaced_history,observe,track...)
            state = prep.state
            t["preparation"] = _equilibrium_plain(prep.records)
            # Свободный участок не получает историю или буферы подготовки.
            if options.history>0
                GC.gc(true)
            end
        end
        t["mu"] = state.mu
        t["checks"] = Any[]
        for i in 1:iteration.free
            r = LinkedCore.linked_modular_phase_step(q,state;transfer,check_pairs=true,overlap,
                grouped_la=grouped_free_la)
            isequal(state.mu,r.fresh.mu) || error("changed free chemical potential")
            push!(t["checks"],_phase_save_step(output,i,r;ref=repeating ? refs[i] : nothing))
            observe((;step=i,mode=:free,r.metrics,r.failures))
            state = r.fresh
        end
        t["process"] = "completed"
        t["method_usage"] = _modular_method_usage(t)
        _modular_unchanged(request,t,parent)
        _phase_series_unchanged(request,restart,from,replay)
        _equilibrium_publish(output,t)
        return t
    end
end
