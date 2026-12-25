# Переход на поле возможен только с согласованных мнимой оси и двух
# верхних линий. Свободный участок воспроизводится без истории смешивания.
const _BDD_STATE_KEYS = (:r,:n,:p,:h,:U)
const _BDD_CONTINUATION_RULES = ("window_rule"=>"vertex-window-v1",
    "screen_rule"=>_BDD_SCREEN_RULE,"zero_rule"=>"free-zero-v1",
    "optical_rule"=>"optical-zero-v1","mass_rule"=>"extended-line-v1")

_bdd_rules_match(b) = all(get(b,k,nothing)==v for (k,v) in _BDD_CONTINUATION_RULES)

function _bdd_field_storage(input,grid,threads=Threads.nthreads(:default);la_storage=nothing)
    (;cfg,nz) = input
    (!haskey(cfg,"field_steps") || isnothing(grid)) && return (;memory=0,disk=0)
    r,k,n,pad = big.((cfg["rank"],cfg["rings"],grid.length,grid.pad))
    shift = abs(big(cfg["field_stride"]))*grid.stride
    0<shift<n || throw(ArgumentError("non-overlapping BDD field windows"))
    reach = shift*(cfg["bdd_periods"]÷2)
    full = n+2pad
    pairs = big(nz)*(nz+1)÷2
    band = min(k*n-1,(pad+reach+1)*k-1)
    mat = 16r^2*k*n
    # Две полосатые матрицы, кэш торцов, рабочие массивы свёрток,
    # два вектора на каждую из десяти сохранённых подстановок.
    factor = 16*(3band+1)*n*k
    contacts = 16*(full+2reach)*(r+2)^2*min(k,threads)
    work = 16full*k*(4pairs+72r^2+8nz)
    # Обе ориентации вершины сохраняют шесть полных матриц дисперсии
    # и четыре матрицы перехода к частотам Мацубары. Строки БДД
    # восстанавливаются для одного кольца за раз. Дополнительно одна
    # временная матрица нужна при сборке банка.
    poles = cfg["matsubara_grid"]=="standard" ? 106 : 160
    vertex = 16*(7full^2 + 4full*poles + nz*r*(8full+poles))
    # Сохраняем вход первого свободного шага, две соседние группы из
    # шести строк контакта и скалярные оценки на полной полосе обеих осей.
    window = 4mat+8nz+16*12r*k*full+8*24k*full
    history = 8192big(cfg["field_steps"])+1024big(cfg["max_dress"])+128*(nz*k+n)
    # Опора и пять шагов без наложения fΓ. Сохраняются четыре
    # полных профиля по ячейкам и кольцам и решения каждой проверки.
    history += 6*(8192+128*nz*k)
    memory = factor+contacts+work+vertex+window+2history+256big(2)^20
    # Продолжение выполняется после решения и измерения вершины.
    # Исходные профили и опоры нужны одновременно с расширенной осью.
    pad>0 || throw(ArgumentError("BDD mass check requires a phonon shift"))
    guard = cld(reach+max(2pad,12),pad)*pad
    span = full+2guard
    extended_contacts = 16*(span+2reach)*(r+2)^2*min(k,threads)
    extended = 16*(span+full)*k*(2pairs+24r^2+8nz)+extended_contacts
    memory = max(memory,extended+2history+256big(2)^20)
    # Σ нуля, подготовленный вход, последний вход и полный выход,
    # самоэнергия расширенной оси и центральный интеграл каждого кольца.
    disk = 13mat+24nz+2history+16r^2*k*(n+2guard+1)
    # Первая подстановка до переноса: вход r,n,p,h,U, две плотности
    # в координатах, верхняя диагональ и индекс с привязкой к входу.
    packed = (;)
    if haskey(cfg,"bdd_radial_order")
        if isdefined(LinkedCore,:linked_field_radial_workspace)
            # У радиальной подготовки нет вершинного окна и продолжения
            # спектра. Диск резервируем по прежней полной схеме пары.
            q = LinkedCore.linked_field_radial_workspace(n,k,pad,shift,cfg["bdd_periods"],threads)
            factor = q.original_band + q.lu_band + q.row_work
            # Независимый верхний размер при обновлении производной.
            # Считаем старую историю до сборки мусора, предыдущие G,Y,L,P,
            # S и вход, текущие данные, опоры, столбцы V и текущие веса.
            ng = div(la_storage.kernel,8nz^2*(k*(k+1)÷2))+1
            mixed = 20*16*(n*k*(3r*(r+1)÷2+r^2)+nz)
            banks = 32q.tile_rows*k*pairs+16pairs*k^2*ng
            response = 48full*k*(pairs+nz+r^2)+8*(pairs+nz)*k^2*ng+
                8full*k*(3+2*(cfg["bdd_periods"]÷2))
            refresh = mixed+banks+response+12*16full*k*r^2+13mat
            # Два пространственных буфера на участок и два резерва на
            # полную ось для весов и производной в обычной подстановке.
            work = 16k*(2q.tile_rows*pairs+full*(2pairs+72r^2+8nz))
            vertex = window = extended = extended_contacts = 0
            memory = factor+contacts+work+2history+256big(2)^20
            memory<=typemax(Int) || throw(ArgumentError("BDD field exceeds address space"))
            refresh<=typemax(Int) || throw(ArgumentError("BDD refresh exceeds address space"))
            packed = (;refresh=Int(refresh),original_band=Int(q.original_band),lu_band=Int(q.lu_band),
                row_work=Int(q.row_work),tile_rows=Int(q.tile_rows))
        end
        # Аккумулятор и очередная пара линий при четырёх кинетиках подготовки.
        radial = 16full*k*(6r^2+9nz+2)+8big(nz)*k*cfg["bdd_radial_order"]
        memory += radial
        isempty(packed) || (memory += max(0,packed.refresh-work-radial))
    end
    capture = haskey(cfg,"bdd_start")
    if capture
        start_work = 32nz*n*k+128nz*k+65536
        start_disk = 4mat+8nz+start_work
        memory += start_work
        disk += start_disk
    end
    max(memory,disk)<=typemax(Int) || throw(ArgumentError("BDD field exceeds address space"))
    start = capture ? (;start_work=Int(start_work),start_disk=Int(start_disk)) : (;)
    return (;memory=Int(memory),disk=Int(disk),start...,packed...,single_matrix=Int(mat),factor=Int(factor),
        thread_contacts=Int(contacts),work=Int(work),vertex=Int(vertex),window=Int(window),
        history=Int(history),extension=Int(extended),extended_contacts=Int(extended_contacts))
end

function _bdd_save_state!(files,directory,prefix,state)
    for k in _BDD_STATE_KEYS
        name = "bdd_$(prefix)_$(k)"
        files[name] = _equilibrium_binary(directory,name,getproperty(state,k))
    end
end

# Промежуточные входы храним отдельно от контракта рестарта. Полный
# выход шага совпадает со следующим входом только на свободном участке.
struct _BDDEvidence{F}
    progress::F
    directory::String
    steps::Vector{Int}
    files::Dict{String,Any}
end
(s::_BDDEvidence)(row) = s.progress(row)

# В старом v2 на NTFS имена p и P совпадали. В v3 разные пространства
# имён нужны для всех четырёх функций Грина, в том числе на последнем шаге.
function _bdd_free_names(schema,steps)
    schema in ("qcl-bdd-free/v1","qcl-bdd-free/v2","qcl-bdd-free/v3") ||
        throw(ArgumentError("unknown BDD free schema"))
    names = Set{String}()
    for step in steps
        prefix = "bdd_free_$(step)_"
        if step != last(steps)
            for k in _BDD_STATE_KEYS
                push!(names,prefix*string(k))
                schema=="qcl-bdd-free/v1" || push!(names,prefix*"fresh_"*string(k))
            end
        end
        if schema != "qcl-bdd-free/v1"
            green = schema=="qcl-bdd-free/v3" ? "green_" : ""
            for k in (:G,:Y,:L,:P)
                push!(names,prefix*green*string(k))
            end
        end
    end
    return names
end

function _bdd_capture!(s::_BDDEvidence,step,state,final)
    if isempty(s.steps)
        mkdir(s.directory)
    else
        step==last(s.steps)+1 || error("non-contiguous free steps")
    end
    push!(s.steps,step)
    if !final
        _bdd_save_state!(s.files,s.directory,"free_$step",state.used)
        _bdd_save_state!(s.files,s.directory,"free_$(step)_fresh",state.fresh)
    end
    for key in (:G,:Y,:L,:P)
        name = "bdd_free_$(step)_green_$key"
        s.files[name] = _equilibrium_binary(s.directory,name,getproperty(state.data,key))
    end
    return nothing
end

function _bdd_publish_capture(s::_BDDEvidence,path,report)
    history = get(report["matsubara"]["continuation"],"history",[])
    expected = [row["step"] for row in history if row["mode"]=="free"]
    schema = "qcl-bdd-free/v3"
    expected==s.steps && keys(s.files)==_bdd_free_names(schema,expected) &&
        length(Set(lowercase.(collect(keys(s.files)))))==length(s.files) ||
        error("incomplete free-state export")
    isempty(expected) && return
    data = Dict("schema"=>schema,"steps"=>expected,"files"=>s.files,
        "input_sha256"=>report["input_sha256"],
        "summary_sha256"=>_linked_file_digest(joinpath(path,"summary.toml")))
    _equilibrium_publish(s.directory,data,"index.toml")
end

function _bdd_capture_disk(plan)
    cfg = plan["configuration"]
    shapes = _bdd_inputs(plan)
    raw = sum(_BDD_STATE_KEYS) do k
        T,shape = shapes["bdd_prepared_$k"]
        sizeof(T)*prod(big.(shape))
    end
    count = min(cfg["free_steps"],cfg["field_steps"])
    # В последней паре used/fresh уже есть в основном каталоге.
    green = 4sizeof(ComplexF64)*prod(big,shapes["bdd_prepared_n"][2])
    return big(4096)+2max(0,count-1)*(raw+6*4096)+count*(green+5*4096)
end

function _bdd_lower!(files,directory,lower)
    name = "bdd_lower"
    haskey(files,name) || (files[name] = _equilibrium_binary(directory,name,lower.used))
    return _equilibrium_plain((;lower.passed,lower.history,lower.free_count))
end

function _bdd_mass!(files,directory,mass)
    mass.report.kind=="extended-line-v1" && mass.report.source=="used" ||
        error("неверная опора спектральной массы")
    if mass.report.status===:conditional
        for key in (:h,:Y0)
            name = "bdd_mass_$key"
            files[name] = _equilibrium_binary(directory,name,getproperty(mass,key))
        end
    elseif !(mass.report.status===:unresolved && isnothing(mass.h) && isnothing(mass.Y0))
        error("неверное состояние проверки спектральной массы")
    end
    return _equilibrium_plain(mass.report)
end

function _bdd_continue!(report,point,chain,thermal,out,directory,observe,t,initial;lower_only=false)
    cfg = report["configuration"]
    files,zero = report["mode_files"],report["matsubara"]
    stride = cfg["field_stride"]
    b = zero["continuation"] = Dict{String,Any}(
        _BDD_CONTINUATION_RULES...,
        "stride"=>stride,"resume"=>!isnothing(initial),"free_count"=>0,
        "checkpoint"=>false,"status"=>"blocked_zero","physical_validation"=>"pending",
        "measure"=>"g_s radial step/(2pi), densities per donor sheet, A/cm2, W/cm2",
        "closure"=>"paired_cauchy","axes"=>"rank,rank,energy,ring")
    radial = haskey(cfg,"bdd_radial_order") ? (;radial_order=cfg["bdd_radial_order"]) : (;)
    isempty(radial) || (b["radial_order"] = radial.radial_order)
    capture_start = haskey(cfg,"bdd_start")
    capture_start && (b["start_rule"] = cfg["bdd_start"])
    if !hasproperty(out,:contour) || !out.contour.passed || out.status!==:converged
        b["screen"] = _bdd_screen(b)
        return
    end
    b["mu"],b["potential"] = out.mu,out.potential
    b["status"] = "lower"
    report["solve_seconds"] = time()-t
    _equilibrium_publish(directory,report)
    function save(s)
        b["lower"] = _bdd_lower!(files,directory,s.lower)
        if isnothing(initial)
            _bdd_save_state!(files,directory,"prepared",s.prepared)
        end
        b["rule"] = _equilibrium_plain(s.rule)
        b["shift"] = s.shift
        b["voltage"] = s.shift*s.rule.step
        b["voltage_mV"] = b["voltage"]*1e3*thermal.energy_eV
        b["checkpoint"] = true
        seal = _bdd_seal(report)
        path = joinpath(directory,"bdd_checkpoint.toml")
        write(path,seal)==sizeof(seal) || error("incomplete BDD checkpoint")
        b["checkpoint_sha256"] = bytes2hex(sha256(seal))
        b["status"] = "prepared"
        report["solve_seconds"] = time()-t
        _equilibrium_publish(directory,report)
    end
    if !isnothing(initial)
        if capture_start
            b["start_origin_sha256"] = initial.start_origin_sha256
        else
            save(initial)
        end
    end
    function zero_record(q)
        haskey(b,"zero_transfer") && error("repeated BDD zero transfer")
        b["zero_transfer"] = _bdd_zero_transfer(q)
    end
    function start_record(q)
        _bdd_start!(directory,report,q)
        isnothing(initial) || save(initial)
    end
    function progress(q)
        if q.stage===:bridge
            hasproperty(q,:free_zero) || error("отсутствует проверка свободного нуля")
            hasproperty(q,:optical) || error("отсутствует проверка входной ширины нуля")
            b["bridge"] = _equilibrium_plain(q)
        end
        observe(q)
    end
    capture = observe isa _BDDEvidence ?
        (;free_record=(step,state,final)->_bdd_capture!(observe,step,state,final)) : (;)
    start = capture_start ? (;start_record,zero_record) : (;)
    z = LinkedCore.linked_matsubara_field(thermal.problem,chain,out;
        thermal.thermal_energy,thermal.phonon_energy,stride,steps=cfg["field_steps"],
        seed=cfg["seed_meV"]/(1e3*thermal.energy_eV),max_dress=cfg["max_dress"],
        grid=Symbol(cfg["matsubara_grid"]),free_steps=cfg["free_steps"],
        electrostatics=(;profiles=point.profiles,grids=point.g,scales=point.s),
        observe=progress,checkpoint=save,restart=initial,lower_only,start...,capture...,radial...)
    get(z,:radial_order,nothing)===get(b,"radial_order",nothing) || error("changed BDD field measure")
    b["lower"] = _bdd_lower!(files,directory,z.lower)
    merge!(b,_equilibrium_plain((;z.rule,z.shift,z.voltage,z.status,z.history,z.free_count)))
    foreach(_bdd_check_transfer_row,b["history"])
    b["voltage_mV"] = z.voltage*1e3*thermal.energy_eV
    if z.status===:causal_seed
        lower_only && isnothing(initial) && !b["checkpoint"] && z.lower.passed && isempty(z.history) ||
            error("invalid lower-only result")
        seal = _bdd_seal(report;diagnostic=true)
        path = joinpath(directory,"bdd_diagnostic.toml")
        write(path,seal)==sizeof(seal) || error("incomplete lower-only diagnostic")
        b["diagnostic_sha256"] = bytes2hex(sha256(seal))
    end
    if hasproperty(z,:state)
        state = z.state
        capture_start && _bdd_verify_start(directory,report)
        _bdd_save_state!(files,directory,"used",state.used)
        _bdd_save_state!(files,directory,"fresh",state.fresh)
        merge!(b,_equilibrium_plain((;state.charge,state.gauss,state.currents)))
        b["flux_rule"] = "complex-energy-v1"
        if !b["checkpoint"] && z.status===:budget
            # Измерение отказа возможно даже до первого свободного шага.
            # Этот вход не является началом штатного рестарта.
            seal = _bdd_seal(report;diagnostic=true)
            path = joinpath(directory,"bdd_diagnostic.toml")
            write(path,seal)==sizeof(seal) || error("incomplete diagnostic BDD input")
            b["diagnostic_sha256"] = bytes2hex(sha256(seal))
        end
        if isempty(radial) && z.status in (:stationary,:unbalanced)
            b["mass"] = _bdd_mass!(files,directory,z.mass)
        end
        if hasproperty(z,:vertex) && !isnothing(z.vertex)
            b["vertex"] = _equilibrium_plain(z.vertex)
            b["vertex_power"] = _equilibrium_plain(z.vertex_power)
            if !isnothing(z.vertex_window)
                b["vertex_window"] = _equilibrium_plain(z.vertex_window)
            end
        end
    end
    b["screen"] = _bdd_screen(b)
    report["discrete_stationary"] = z.status===:stationary
    report["solve_seconds"] = time()-t
    return
end

# Состав входа определяется из текущей физической сетки. Имена в отчёте
# не участвуют в выборе файлов для открытия или копирования.
function _bdd_inputs(report;diagnostic=false,seed=false)
    cfg,p = report["configuration"],report["passport"]
    nz,r,k = sum(cfg["cells"]),cfg["rank"],cfg["rings"]
    count = cfg["matsubara_grid"]=="standard" ? 106 : 160
    Ω = p["lo_meV"]/(1e3*p["E0_eV"])
    grid = LinkedCore.linked_contour_grid(cfg["lo_steps"],Ω,p["acoustic"]["kT"];
        _bdd_contour_options(cfg)...)
    shape = (r,r,grid.length,k)
    imshape = (r,r,count,k)
    set = Dict{String,Tuple}("bdd_frame"=>(Float64,(nz,r)),"bdd_diagonal"=>(Float64,(nz,k)),
        "bdd_links"=>(Float64,(nz-1,)),"matsubara_moment"=>(Float64,(count,)),
        "bdd_lower"=>(ComplexF64,shape))
    for name in ("matsubara_G","matsubara_previous_G","matsubara_used","matsubara_fresh")
        set[name] = (ComplexF64,endswith(name,"G") ? imshape : (imshape...,5))
    end
    for i in 1:2, key in ("used","fresh","previous")
        set["contour_$(i)_$(key)"] = (ComplexF64,shape)
    end
    seed && return set
    for name in _BDD_STATE_KEYS
        prefix = diagnostic ? "used" : "prepared"
        set["bdd_$(prefix)_$(name)"] = name===:U ? (Float64,(nz,)) : (ComplexF64,shape)
    end
    return set
end

function _bdd_seal(report;diagnostic=false)
    m = report["matsubara"]
    b = m["continuation"]
    seed = diagnostic && b["status"]=="causal_seed"
    data = Dict(k=>b[k] for k in
        ("mu","potential","rule","shift","stride","closure","lower"))
    haskey(b,"radial_order") && (data["radial_order"] = b["radial_order"])
    if haskey(report["configuration"],"bdd_start")
        data["start_rule"] = b["start_rule"]
        seed || (data["start_origin_sha256"] = b["start_origin_sha256"])
    end
    for (name,_) in _BDD_CONTINUATION_RULES
        data[name] = b[name]
    end
    data["files"] = Dict(name=>report["mode_files"][name] for name in keys(_bdd_inputs(report;diagnostic,seed)))
    diagnostic && (data["scope"]="measurement_only")
    data["thermal"] = Dict(k=>m[k] for k in keys(m) if k!="continuation")
    for k in ("bdd_layout","bdd_applied","identities")
        data[k] = report[k]
    end
    data["input"] = report["input_sha256"]
    data["source"] = report["source_identity"]
    return sprint(io->TOML.print(io,data;sorted=true))
end

function _bdd_checkpoint(directory,report;measurement=false)
    cfg = report["configuration"]
    _is_matsubara(cfg) && haskey(cfg,"field_steps") && directory isa AbstractString ||
        throw(ArgumentError("restart requires a BDD field card and a checkpoint directory"))
    root = abspath(directory)
    source = joinpath(root,"summary.toml")
    isdir(root) && !islink(root) && isfile(source) && !islink(source) ||
        throw(ArgumentError("missing BDD checkpoint"))
    raw = read(source)
    t = TOML.parse(String(copy(raw)))
    for k in ("bdd_layout","identities","input_sha256","configuration","channels","source_identity","execution_options")
        get(t,k,nothing)==report[k] || throw(ArgumentError("different restart $k"))
    end
    get(t["passport"],"impurity_radial",nothing)==get(report["passport"],"impurity_radial",nothing) ||
        throw(ArgumentError("different BDD restart passport impurity_radial"))
    get(t["passport"],"bdd_contour_span",nothing)===get(cfg,"bdd_contour_span",nothing) ||
        throw(ArgumentError("different BDD restart contour span"))
    for k in ("study_sha256","device_sha256","resolved_physics","faces_nm","interfaces_nm",
            "required_faces_nm","donor_cells_cm2","sheet_cm2","spin","k_nm_inv","radial_weights",
            "lo_meV","E0_eV","L0_m","lattice_K","lo_K","cells")
        get(t["passport"],k,nothing)==report["passport"][k] ||
            throw(ArgumentError("different BDD restart passport $k"))
    end
    m = get(t,"matsubara",nothing)
    b = isnothing(m) ? nothing : get(m,"continuation",nothing)
    diagnostic = measurement && !isnothing(b) && get(b,"checkpoint",nothing)===false &&
        get(b,"status",nothing) in ("budget","causal_seed") && get(t,"process",nothing)=="completed" &&
        haskey(b,"diagnostic_sha256")
    !isnothing(b) && (diagnostic || get(b,"checkpoint",false)===true) && b["closure"]=="paired_cauchy" &&
        _bdd_rules_match(b) &&
        m["status"]=="converged" && m["contour"]["passed"]===true &&
        t["construction_converged"]===true && t["physical_validation"]=="pending" &&
        b["stride"]==cfg["field_stride"] && b["mu"]==last(m["history"])["mu"] &&
        b["lower"]["passed"]===true && b["lower"]["free_count"]>=8 &&
        t["mode_endian"]==(Base.ENDIAN_BOM == 0x04030201 ? "little" : "big") ||
        throw(ArgumentError("incomplete or incompatible BDD checkpoint"))
    get(cfg,"bdd_radial_order",nothing)===get(b,"radial_order",nothing) ||
        throw(ArgumentError("different BDD field measure"))
    get(cfg,"bdd_start",nothing)==get(b,"start_rule",nothing) ||
        throw(ArgumentError("different BDD first-map rule"))
    seed = diagnostic && b["status"]=="causal_seed"
    if seed
        b["resume"]===false && b["free_count"]===0 && isempty(b["history"]) &&
            !any(key->haskey(b,key),("bridge","start_origin_sha256","start_sha256")) &&
            !ispath(joinpath(root,"bdd_checkpoint.toml")) ||
            throw(ArgumentError("unexpected BDD field state in causal seed"))
    elseif haskey(cfg,"bdd_start")
        _bdd_verify_start(root,t)
    end
    spec = _bdd_inputs(report;diagnostic,seed)
    seed && Set(keys(t["mode_files"]))!=Set(keys(spec)) &&
        throw(ArgumentError("unexpected BDD causal seed files"))
    for (name,(T,shape)) in spec
        v = get(t["mode_files"],name,nothing)
        path = joinpath(root,name*".bin")
        !isnothing(v) && v["element"]==string(T) && v["shape"]==collect(shape) &&
            isfile(path) && !islink(path) && filesize(path)==sizeof(T)*prod(big,shape) &&
            _linked_file_digest(path)==v["sha256"] || throw(ArgumentError("invalid BDD restart $name"))
    end
    kind = diagnostic ? "diagnostic" : "checkpoint"
    seal = joinpath(root,"bdd_$(kind).toml")
    isfile(seal) && !islink(seal) && _linked_file_digest(seal)==b[kind*"_sha256"] &&
        read(seal,String)==_bdd_seal(t;diagnostic) || throw(ArgumentError("altered BDD checkpoint"))
    report["restart_sha256"] = bytes2hex(sha256(raw))
    return (;root,t,spec,diagnostic)
end

function _bdd_restore!(report,point,chain,thermal,directory,restart)
    (;root,t,spec) = restart
    files = report["mode_files"] = Dict{String,Any}()
    for name in keys(spec)
        source = joinpath(root,name*".bin")
        target = isnothing(directory) ? source : joinpath(directory,name*".bin")
        isfile(source) && !islink(source) || throw(ArgumentError("lost BDD restart $name"))
        isnothing(directory) || cp(source,target)
        files[name] = t["mode_files"][name]
        !islink(target) && _linked_file_digest(target)==files[name]["sha256"] ||
            throw(ArgumentError("changed BDD restart $name"))
    end
    function array(name)
        T,shape = spec[name]
        data = read!(joinpath(something(directory,root),name*".bin"),Array{T}(undef,shape))
        all(isfinite,data) || throw(ArgumentError("nonfinite BDD restart $name"))
        return data
    end
    for k in ("mode_endian","mu_meV","mu_absolute_meV","hartree_meV","construction_converged")
        report[k] = t[k]
    end
    report["discrete_stationary"] = false
    for (name,value) in report["bdd_applied"]
        t["bdd_applied"][name]==value || throw(ArgumentError("changed operator $name"))
    end
    m = report["matsubara"] = deepcopy(t["matsubara"])
    b = pop!(m,"continuation")
    array("bdd_frame")==chain.frame && array("bdd_diagonal")==chain.diagonal &&
        array("bdd_links")==chain.links && chain.left==m["left"] && chain.right==m["right"] &&
        chain.periods==m["periods"] && chain.hop==m["hop"] && m["kT"]==thermal.thermal_energy &&
        b["potential"].*(1e3*thermal.energy_eV)==t["hartree_meV"] ||
        throw(ArgumentError("chain, temperature or reference potential changed"))
    keys_rule = (:first,:length,:pad,:step,:phase,:y,:cut,:tau)
    rule(x) = NamedTuple{keys_rule}(Tuple(x[string(k)] for k in keys_rule))
    function line(i)
        r = m["contour"]["rules"][i]
        summary = (;rule(r)...,passed=r["passed"],free_count=r["free_count"],by_ring=r["by_ring"])
        return (;report=summary,used=i==1 ? array("contour_1_used") : nothing)
    end
    out = (;status=:converged,potential=b["potential"],mu=b["mu"],omega=m["omega"],indices=m["indices"],
        moment=array("matsubara_moment"),G=array("matsubara_G"),used=array("matsubara_used"),
        contour=(;passed=true,rules=(line(1),line(2))),_bdd_contour_options(report["configuration"])...)
    _bdd_window!(report,thermal,out)
    report["bdd_applied"]==t["bdd_applied"] ||
        throw(ArgumentError("changed BDD contour or moment at restart"))
    prepared = restart.diagnostic ? nothing : NamedTuple{_BDD_STATE_KEYS}(Tuple(array("bdd_prepared_$(k)") for k in _BDD_STATE_KEYS))
    lower = (;used=array("bdd_lower"),passed=true,free_count=b["lower"]["free_count"],
        history=b["lower"]["history"])
    restored = (;rule=rule(b["rule"]),shift=b["shift"],out.mu,out.potential,lower,prepared)
    haskey(b,"radial_order") && (restored = (;restored...,radial_order=b["radial_order"]))
    if haskey(b,"start_rule") && b["status"]!="causal_seed"
        restored = (;restored...,start_origin_sha256=b["start_origin_sha256"])
    end
    return out,restored
end
