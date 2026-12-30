include("modular_input.jl")
include("modular_direct_newton.jl")
include("modular_anderson.jl")
include("modular_history_window.jl")
include("modular_profile.jl")
include("modular_discretization.jl")
include("modular_usage.jl")
include("modular_checkpoint.jl")
include("modular_witness.jl")
include("modular_cell_moments.jl")
include("modular_cell.jl")
include("modular_cell_panels.jl")
include("modular_cell_envelope.jl")
include("modular_cell_refinement.jl")
include("modular_inertia.jl")
include("modular_radial.jl")
include("modular_offgrid.jl")
include("modular_resolved_la.jl")
include("modular_fill_start.jl")
include("modular_exchange_start.jl")
include("modular_group_start.jl")
include("modular_phase.jl")
include("modular_phase_charge.jl")
include("modular_phase_run.jl")
include("modular_phase_series.jl")
include("modular_phase_card.jl")

export run_modular

function _modular_report(request,admission)
    (;r,digest,model,input,options,iteration) = request
    (;plan,point,environment) = admission
    (;phases,tails,dispersion,periods,backend) = options
    versions = _bdd_versions()
    versions["tree_verified"] || throw(ArgumentError("load Pkg to verify the modular Solver"))
    # Для смены поля сохраняются представление и дискретизация.
    # Число шагов и метод подготовки относятся к конкретному вызову.
    operator = (;phases,tails,dispersion,periods,backend,quadrature=:centres)
    if hasproperty(iteration,:quadrature)
        operator = (;operator...,iteration.quadrature,iteration.cell_level,iteration.guard_order)
        hasproperty(iteration,:cell_rule) && (operator = (;operator...,iteration.cell_rule))
        hasproperty(iteration,:cell_moments) && (operator = (;operator...,iteration.cell_moments))
        hasproperty(iteration,:cell_support) && (operator = (;operator...,iteration.cell_support))
        hasproperty(iteration,:cell_candidate_limit) && (operator = (;operator...,iteration.cell_candidate_limit))
    end
    haskey(r,"offgrid") && (operator=(;operator...,offgrid=r["offgrid"]))
    haskey(r,"la_sampling") && (operator=(;operator...,la_sampling=r["la_sampling"]))
    radial = _modular_radial_options(r)
    isnothing(radial) || (operator = (;operator...,radial...))
    return _equilibrium_plain((;schema="qcl-modular/v1",process="checked",physical_validation="pending",
        diagnostic_only=true,mode_endian="little",request=r,input_sha256=digest,base_sha256=input.digest,
        versions,source_identity=_linked_package_identity(),toolchain=_runtime_toolchain_provenance(),
        configuration=input.cfg,passport=point.witness,model,operator,iteration,environment,plan,
        plan.shift,plan.voltage,measure="spin dE/(2pi) k dk/(2pi)",energy_origin="Eref",
        units=(;energy="E0",voltage="E0/e",current="A/cm^2",power="W/cm^2",profile="N0")))
end

function _modular_axes!(report,q,plan)
    (;op,line,units,storage) = q
    (op.nz,op.ne,op.nk,line.d,line.voltage,storage.matrix)==
        (plan.nz,plan.ne,plan.nk,plan.classes,plan.voltage,plan.matrix) &&
        storage.required_bytes<=plan.required_bytes || error("modular storage plan mismatch")
    space = first(line.spaces)
    project = LinkedCore.linked_modular_projector(space)
    axes = _equilibrium_plain((;op.en,op.wk,op.step,op.kT,op.nz,op.nk,op.ne,units...,
        space.geometry.links,faces_nm=report["passport"]["faces_nm"]))
    report["axes"] = axes
    hasproperty(plan,:radial) && (report["radial_faces"]=copy(q.radial.faces))
    report["groups"] = _equilibrium_plain(q.groups)
    report["storage"] = _equilibrium_plain(storage)
    report["projector_re"] = vec(real(project))
    report["projector_im"] = vec(imag(project))
    return axes
end

function _modular_produce!(directory,request,admission,report,parent,observe)
    (;model,options,iteration) = request
    (;point,plan,max_bytes) = admission
    (;p,n,s,g,profiles) = point
    t = time()
    base = LinkedCore.linked_modular_problem(p,n,s,g,profiles,model;options...,max_bytes)
    inherited = hasproperty(plan,:offgrid) ? LinkedCore.linked_modular_offgrid(base,plan.offgrid.factor) : base
    resolved = hasproperty(plan,:la_sampling)
    q = resolved ? LinkedCore.linked_modular_resolved_la(inherited,p;options.la_options) : inherited
    axes = _modular_axes!(report,q,plan)
    start = if isnothing(parent)
        LinkedCore.linked_modular_seed(q;width=request.width_meV/(1000s.E₀_eV))
    else
        _modular_resume(parent,axes)
    end
    mkpath(dirname(directory))
    mkdir(directory)
    report["kernel_witness"] = _modular_kernel_witness(directory,q.op)
    if resolved
        old = _modular_kernel_witness(mkdir(joinpath(directory,"inherited")),inherited.op)
        isnothing(parent) || isequal(parent.t["inherited_kernels"],old) ||
            throw(ArgumentError("inherited modular kernels differ on restart"))
        report["inherited_kernels"] = old
        rings = _modular_pair_witness(directory,q.la_pairs)
        isnothing(parent) || _modular_pair_identical(parent.t["la_pairs"],rings) ||
            throw(ArgumentError("LA ring pairs or their masks differ on restart"))
        report["la_pairs"] = rings
    end
    if !isnothing(parent)
        report["kernel_witness"]==parent.t["kernel_witness"] ||
            throw(ArgumentError("modular kernels differ on restart"))
    end
    if haskey(request.r,"start_fraction")
        fraction = Float64(request.r["start_fraction"])
        start = LinkedCore.linked_modular_fill_start(q,start;fraction)
        report["fill_start"] = _modular_fill_witness(directory,start,fraction)
    elseif !isnothing(request.group_start)
        group = LinkedCore.linked_modular_fill_group(q,start;request.group_start...)
        start = group.state
        root = mkdir(joinpath(directory,"group_start"))
        files = Dict(k=>_equilibrium_binary(root,k,start[Symbol(k)]) for k in ("n","p","U"))
        report["group_start"] = Dict("info"=>_equilibrium_plain(group.info),"files"=>files)
    elseif haskey(request.r,"start_exchange")
        start = _modular_exchange_begin!(directory,report,parent,q,start)
    elseif haskey(request.r,"phase_start")
        start = _modular_phase_start!(report,parent,q,start)
    end
    free_files,cell_files,radial_files = Any[],Any[],Any[]
    adaptive = hasproperty(iteration,:quadrature)
    radial = hasproperty(iteration,:radial_rule)
    function save(i,r)
        i<iteration.free || return
        folder = joinpath(directory,"free_"*string(i))
        mkdir(folder)
        push!(free_files,_modular_write_arrays(folder,r,plan))
        adaptive && push!(cell_files,_modular_write_cell(directory,basename(folder),i,r))
        radial && push!(radial_files,_modular_write_radial(folder,i,r,plan))
    end
    save_step = request.save_free ? save : nothing
    resume_history = _modular_resume_window(parent)
    save_history = if haskey(request.r,"save_history")
        w->_modular_write_window!(directory,report,w,parent)
    end
    stats = @timed LinkedCore.linked_modular_iterate(q,start;iteration...,observe,save_step,
        resume_history,save_history)
    request.save_free && (report["free_files"]=free_files)
    if adaptive
        push!(cell_files,_modular_write_cell(directory,"",iteration.free,stats.value.result))
        report["cell_files"] = cell_files
    end
    if radial
        push!(radial_files,_modular_write_radial(directory,iteration.free,stats.value.result,plan))
        report["radial_files"] = radial_files
    end
    report["groups"] = _equilibrium_plain(LinkedCore.linked_modular_groups(q,stats.value.result))
    if hasproperty(plan,:offgrid)
        witness = @timed if resolved && adaptive
            LinkedCore.linked_modular_joint_control(base,inherited,q,stats.value.result;
                cell_candidate_limit=get(request.iteration,:cell_candidate_limit,4096))
        elseif resolved
            LinkedCore.linked_modular_resolved_control(base,inherited,q,stats.value.result)
        elseif adaptive
            LinkedCore.linked_modular_subcell_control(base,q,stats.value.result;
                cell_candidate_limit=get(request.iteration,:cell_candidate_limit,4096))
        else
            LinkedCore.linked_modular_offgrid_control(base,q,stats.value.result)
        end
        _modular_save_offgrid!(directory,report,witness.value,plan)
        report["offgrid_resources"] = _equilibrium_plain((;seconds=witness.time,bytes=witness.bytes,
            compile_seconds=witness.compile_time,gc_seconds=witness.gctime))
    end
    if haskey(request.r,"phase_power")
        report["phase_power"] = _equilibrium_plain(LinkedCore.linked_modular_phase_power(q,stats.value.result))
    end
    if request.offset
        report["offset"] = _equilibrium_plain(LinkedCore.linked_modular_offset(q,stats.value.result))
    end
    if request.mass_order>0
        report["mass"] = _modular_mass_witness(directory,q,stats.value.result,request.mass_order;
            near=haskey(request.r,"mass_near"))
    end
    report["iteration_resources"] = _equilibrium_plain((;seconds=stats.time,bytes=stats.bytes,
        gc_seconds=stats.gctime,compile_seconds=stats.compile_time))
    _modular_unchanged(request,report,parent)
    prefix = isnothing(resume_history) ? nothing : parent.t["preparation"]
    _modular_save!(directory,report,stats.value,plan;prefix,admission.la_input)
    report["elapsed_seconds"] = time()-t
    report["maxrss_bytes"] = Int(Sys.maxrss())
    _equilibrium_publish(directory,report)
    return report
end

# Отдельный маршрут центров не читает фазовый профиль. Проверяем
# фактический оператор, в том числе у копий карточки и при рестарте.
function _modular_centre_control(report)
    id = report["model"]["id"]
    return _modular_v843_140k(report["passport"]) &&
        (startswith(id,"S3") || startswith(id,"M6")) &&
        report["operator"]["quadrature"]=="centres"
end

function _confirm_modular_centres!(report; check, allow_centres)
    _modular_centre_control(report) || return
    id = report["model"]["id"]
    cfg = report["configuration"]
    limits = (cfg["energy_lo_min"],cfg["energy_lo_max"])
    message = "V843 140 K $id, centres $limits LO, $(cfg["lo_steps"])/LO. " *
        "Use modular-phases with cards generated from phases-140K.toml for the reference. " *
        "For a diagnostic centre calculation specify --allow-centres true (allow_centres=true in Julia)."
    check || allow_centres || throw(ArgumentError(message))
    report["centre_control"] = Dict("explicit"=>allow_centres, "reference"=>false)
    allow_centres || @warn message
    return nothing
end

function _check_centre_parent(t)
    haskey(t,"centre_control") || return # Архив до явной маркировки.
    c = t["centre_control"]
    _modular_centre_control(t) && c isa AbstractDict && length(c)==2 &&
        get(c,"explicit",nothing)===true && get(c,"reference",nothing)===false ||
        throw(ArgumentError("invalid diagnostic centre control on restart"))
    return nothing
end

"""
    run_modular(card, directory; check=false, restart=nothing, from=:fresh, observe=identity, allow_centres=false)

Проверить или выполнить диагностическую точку E0, M1…M10 либо S0…S5. Карточка
задаёт путь к физическому входу, модель и целый сдвиг на решётке энергий.
Для S3, M6 и их вариантов II на V843 при 140 К расчёт по центрам
требует явного `allow_centres=true` на старте и при рестарте.
При `check=true` видны параметры диагностического контроля.
Фазовую опору задаёт `phases-140K.toml` через `modular-phases`.
В S основное представление `bdd_coordinates`. В E0 и S0…S3 доступны
`wannier_5`, `wannier_8`, `wannier_11`, `wannier_14` и `wannier_17`.
Ранг проекции не может превышать число координатных ячеек периода.
Для S3 и M6 суффикс `IIAngle` разрешает `impurity_angular_order`,
а `IIArea` и `IIPairs` — `impurity_pair_order` для интеграла по площадям.
В `IIPairs` сохраняются пары всех колец примеси. Во всех трёх вариантах
у LO сохраняется одна группа в S3 и две в M6.
При одном радиальном блоке в каждом канале
электронная сетка сохраняется, обе свежие инжекции общие по выходному кольцу.
Для повтора последнего свободного шага выберите его вход `from=:used`,
для продолжения — пересобранную пару и потенциал `from=:fresh`.
В карточке перехода из нуля в поле `start_fraction` задаёт долю начального
заполнения при той же ширине. Для БДД M3…M8 и S0…S5 другой старт `group_start`
переносит заполнение между двумя компонентами при том же полном числе
на первом полевом шаге. Поправку делают однократно до подготовки.
Для двух стартов на совместной мере БДД `start_exchange=0.01` задаёт
однократный обмен n и p на том же ненулевом поле. Требуется `from=:used`
из одного свободного шага с `save_free=true`. По интегралам L и P задаются
две доли обмена с неизменной Γ. При совпадении узлов и весов первого шага
сохраняется полный лист. Подготовка поля при таком старте выключена.
Проверка `check=true` читает входы и рестарт, не создавая каталога результата.
При `quadrature = "adaptive"` контроль центров, фазы и две контурные
массы хранятся вместе с ячеечными средними. Параметры `cell_level`,
`cell_rule`, `cell_moments` и `guard_order` входят в оператор и сохраняются
при рестарте. При `cell_moments=true` дополнительно сохраняются матрицы
первых двух моментов L и P, обеих дуг и показатели концентрации на гранях.
С `cell_rule="resonance"` при уровне 5…8 по этим моментам на каждой
подстановке заново выбираются участки сгущения фаз. Сохраняются также
отметки, границы, порядки и признаки недостаточного разрешения.
С `cell_support="audit"` у правила `"resonance"` для выбранных фаз и
объединения с контрольными сохраняются экстремумы до взвешивания.
Проверяются достижимость M₀ и открытые промежутки по M₀, M₁ и M₂.
Режим не меняет фаз или весов, явный пропуск блокирует приёмку.
В `cell_support="refine"` возможен один повторный выбор панелей внутри
подстановки. Сохраняются исходная и окончательная геометрии, ограничения
вкладов, диагонали и след по пробным узлам, список исходных отметок.
При изменении поля контроль выполняется заново.
При `radial_rule = "gauss"` или `"rational"` на центрах энергии два
прямых расчёта и правила по площади кольца входят в ту же опись.
При `radial_inertia=true` на гранях пересчитывается инерция, отдельно
сохраняются интегралы по половинам колец. Правило, порядок, пределы
числа узлов и ранга и выбор контроля инерции при рестарте сохраняются.
Нечётное `offgrid = 3` … `15` делит каждую исходную ячейку на равные части.
На БДД M3…M8 и S0…S5 при 3 или 5 частях и `quadrature = "adaptive"` сохраняются
обе инжекции каждой части при единой внутренней мере. Сравнение `within`
показывает переход от центра к интегралу при фиксированном входе.
Внутри части n и p постоянны, в нуле это требует отдельной проверки KMS.
Нужна ленточная цепь без истории подготовительных шагов.
При нескольких свободных шагах укажите `save_free=true`.
На БДД M5…M8 и S0…S5 при дроблении на 3 или 5 частей `la_sampling="resolved"`
пересобирает акустические переходы на шаге подузлов. Исходная дискретизация
и её перенос сохраняются для сравнения с подстановкой новой LA на двух
входах. На каждом входе обе меры используют общие G, L и P. До
усреднения сохраняются диагонали ковариаций LA для каждой пары колец,
её вес и кинематическая граница. При рестарте они сверяются с входом.
Для смены оператора нужен новый старт. Обычный рестарт требует прежний выбор.
В поле на БДД M3…M8 и S0…S5 `phase_power=true` на свободном шаге сравнивает порядок
усреднения мощности. При рестарте `from=:fresh` на прежнем поле
`phase_start="resolved"` сохраняет обе инжекции. Варианты `"mean"`,
`"mean_n"`, `"mean_p"` усредняют по ячейке обе или указанную инжекцию
только при входе. Для нескольких шагов необходимо `save_free=true`.
Сдвиг в карточке относится к исходному шагу, в результате — к дроблёному.
Сохраняются прямой контроль на старых центрах и его перенос в новую меру.
При совместном выборе LA и адаптивной квадратуры опора `retained`
показывает ответ с исходной LA в центре, `held` — на средних L и P.
Изменение ядра при фиксированных L и P измеряют `exchange_actual`
и `exchange_integrated`. Среднее пофазных произведений хранится отдельно.
При `cell_rule="resonance"` параметр `cell_candidate_limit` задаёт предел
хранения отметок до выбора панелей. Положительное целое, по умолчанию 4096.
Лимит хранения отделён от числа узлов и от длины подготовки. Изменение
явно заданного предела требует нового старта даже при одинаковом размере буфера.
Для проверки спектра в поле по центрам выберите `mass_order` от 2 до 64.
Опция `mass_near=true` дополнительно сохраняет доступную массу с обеих
сторон энергетического окна на существующих внешних периодах.
Дальнее продолжение не определено, `full_sum_rule` остаётся ложным.
При `history >= 2` варианты `anderson = "joint"` и `"joint_floor"`
записывают нормы шести невязок. Вторая схема ограничивает вес уже
малых поправок U, профиля и числа. Рестарт проверяет прошлую историю.
При `from=:used` и `from=:fresh` следующая подготовка начинает новое окно.
При `prepare="transfer_newton"` с `newton_acceptance="direct"` каждая
проба после разогрева использует полный отклик. Оценки по допускам,
состояние окна и отклонённые пробы входят в проверку при рестарте.
Требуются `steps` от 225 до 1042, `free=8`, `save_free=true` и проверка пар.
Для точного продолжения подготовки Андерсона на том же поле запишите
`save_history=true` в обеих карточках и выберите `from=:history`.
При нескольких свободных шагах требуется `save_free=true`.
Задайте увеличенную суммарную длину подготовки. Уже выполненные
свободные пробы входят в бюджет 1050, новая свободная серия начинается
заново. Изменять физические параметры или метрику при переносе нельзя.
"""
function run_modular(card::AbstractString,directory::AbstractString;check::Bool=false,
        restart=nothing,from=:fresh,observe=identity,allow_centres::Bool=false)
    return _with_execution_threads() do
        Base.ENDIAN_BOM==0x04030201 || throw(ArgumentError("little endian required"))
        output = abspath(directory)
        !ispath(output) && !islink(output) || throw(ArgumentError("modular requires a new output directory"))
        from in (:fresh,:used,:history) && (from===:fresh || !isnothing(restart)) ||
            throw(ArgumentError("select used, fresh or history with a restart"))
        request = _modular_request(abspath(card))
        admission = _modular_admission(request,output)
        report = _modular_report(request,admission)
        _confirm_modular_centres!(report;check,allow_centres)
        parent = isnothing(restart) ? nothing : _modular_parent(abspath(restart),report,admission.plan,from;admission.la_input)
        if haskey(request.r,"start_fraction") || !isnothing(request.group_start)
            !isnothing(parent) && from===:fresh && iszero(parent.t["shift"]) ||
                throw(ArgumentError("start_fraction and group_start require fresh data from zero bias"))
        end
        if haskey(request.r,"phase_start")
            !isnothing(parent) && from===:fresh && parent.t["shift"]===admission.plan.shift ||
                throw(ArgumentError("phase_start requires fresh offgrid data at the same bias"))
        end
        _modular_exchange_parent(request,parent,admission.plan)
        _modular_route!(report,request,isnothing(parent) ? nothing : parent.t)
        _modular_unchanged(request,report,parent)
        check && return report
        return _modular_produce!(output,request,admission,report,parent,observe)
    end
end

function _modular_cli(arguments)
    length(arguments)>=2 || throw(ArgumentError("modular expects CARD OUTPUT"))
    opts = _cli_options(arguments[3:end],("--restart","--from","--check","--allow-centres"))
    allow_centres = haskey(opts,"--allow-centres")
    allow_centres && opts["--allow-centres"]!="true" &&
        throw(ArgumentError("--allow-centres only accepts true"))
    check = haskey(opts,"--check")
    check && opts["--check"]!="true" && throw(ArgumentError("--check only accepts true"))
    restart = get(opts,"--restart",nothing)
    haskey(opts,"--from") && isnothing(restart) && throw(ArgumentError("--from requires --restart"))
    from = Symbol(get(opts,"--from","fresh"))
    function observe(row)
        println("QCL_STEP ",row)
        flush(stdout)
    end
    result = run_modular(arguments[1],arguments[2];check,restart,from,observe,allow_centres)
    if check
        TOML.print(stdout,result;sorted=true)
    else
        println("QCL_MODULAR model=",result["model"]["id"]," shift=",result["shift"],
            " steps=",result["steps"]," tail=",result["tail"]," physical_validation=pending")
    end
    return 0
end
