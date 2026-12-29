function _bdd_require_reclosure()
    isdefined(LinkedCore,:linked_bdd_causal_step) &&
        hasmethod(LinkedCore.linked_bdd_causal_step,Tuple{LinkedCore.LinkedProblem,Any,Any,Any},
            (:prepare_metric,:compare_refinement)) ||
        throw(ArgumentError("Solver lacks BDD root preparation and frozen refinement comparison"))
end

# Первое решение в центрах даёт лишь стартовую ширину. От первой
# квадратуры по энергии до свободного повтора используется мера поля.
function _bdd_causal_radial(cfg,area_order)
    (iszero(area_order) || !haskey(cfg,"bdd_radial_order")) && return (;)
    isdefined(LinkedCore,:linked_bdd_radial_rule) &&
        hasmethod(LinkedCore.linked_bdd_causal_step,Tuple{LinkedCore.LinkedProblem,Any,Any,Any},
            (:radial_order,)) || throw(ArgumentError("Solver lacks radial BDD causal quadrature"))
    return (;radial_order=cfg["bdd_radial_order"])
end

# Задаём один порядок аргументов для оценки автономного шага и этапов нуля.
# Усечённый список в плане незаметно заменял метрику :root на :width.
function _bdd_causal_budget_request(a)
    verify_transfer = a.area_order!=0 && a.mode in (:free,:driven)
    source_steps = get(a,:source_steps,0)
    return (a.subdivisions,a.interpolation,a.area_order,a.area_rule,a.area_stencil,
        a.thermal_scattering,a.prepare_steps,a.prepare_history,a.packed_area,verify_transfer,
        a.mode===:driven,get(a,:prepare_charge,false),get(a,:drive_boundary,:window),
        get(a,:prepare_kinetic,false),get(a,:prepare_constrained,false),source_steps,
        get(a,:source_history,0),get(a,:source_budget,source_steps),get(a,:contour_charge,false),
        !isnothing(get(a,:observable,nothing)),get(a,:prepare_metric,:width))
end

# Проверяем фактические подписи сразу после чтения, до следующей подстановки.
function _bdd_causal_origin(report,expected)
    isnothing(expected) && return
    report["restart_sha256"]==expected.seed &&
        get(report,"previous_sha256",nothing)==expected.prior ||
        throw(ArgumentError("changed causal zero seed or previous stage"))
end

# Нулевая проверка заменяет полевую подготовку. Тепловой резерв, оси,
# LA и место под сводки проверяются общим допуском до построения операторов.
function _bdd_causal_storage(input,grid,threads,la,m,interpolation=:linear,area_order=0,
        area_rule=:gauss,area_stencil=5,thermal_scattering=:direct,prepare_steps=0,prepare_history=0,packed::Bool=false,verify_transfer::Bool=false,driven::Bool=false,
        prepare_charge::Bool=false,drive_boundary=:window,prepare_kinetic::Bool=false,prepare_constrained::Bool=false,
        source_steps=0,source_history=0,source_budget=source_steps,contour_charge::Bool=false,
        observable::Bool=false,prepare_metric=:width)
    _bdd_area_control(area_order,interpolation,area_rule,area_stencil) || throw(ArgumentError("invalid BDD area order"))
    _bdd_width_control(prepare_steps,prepare_history,area_order,area_rule,
        driven ? :driven : :neutral;prepare_metric)
    if _bdd_width_floored(prepare_metric)
        (prepare_metric===:contour_floor)==contour_charge && (!contour_charge || thermal_scattering===:direct) ||
            throw(ArgumentError("incompatible BDD charge and width limits"))
    end
    !isnothing(grid) && haskey(input.cfg,"field_steps") ||
        throw(ArgumentError("causal step requires a BDD field card"))
    z,r,k,n,pad = big.((input.nz,input.cfg["rank"],input.cfg["rings"],grid.length,grid.pad))
    n,pad = m*n,m*pad
    pairs = z*(z+1)÷2
    groups = div(la.kernel,8z^2*(k*(k+1)÷2))+1
    full = n+2pad
    if observable
        return _bdd_observable_storage(n,full,z,r,k,2area_order,threads)
    end
    rows = min(n,max(256,2pad))+2pad
    matrix = 16r^2*k*n
    # Обе ветви начинают с прямоугольных ядер линейных шапок.
    # На повторе линейный путь требует двух квадратных ядер, а Эрмит
    # хранит ядра БПФ, коэффициенты и рабочие массивы каждого потока.
    kernels = 32n^2
    smooth = (;)
    if interpolation===:hermite5
        seed = 32n*grid.length
        slots = min(k,threads)
        fft = 16*(14n + slots*(6n+3r^2*n+2r^2)) + 8n*k
        kernels = max(seed,fft)
        smooth = (;seed_kernels=seed,smooth_buffers=fft)
    elseif interpolation!==:linear
        throw(ArgumentError("unknown causal BDD interpolation"))
    end
    positions,retained = 1,0
    if area_order>0
        positions = q = 2area_order
        # Один проход по кольцам. Ядро (3q,3q,2n), поля W,D,F,R,H
        # и предыдущие R,H, две входные полосы, план БПФ и по два
        # массива на группу 16 столбцов, матрица проверки и множители.
        g = min(threads,cld(r*(r+1)÷2,16))
        lattice = 16*(18n*q^2+(7q+2)*r^2*n+96n*q*(1+2g)+r^2)+8n*q
        root = 8n*q*(z+4)
        retained = 2matrix
        kernels = max(smooth.smooth_buffers,lattice,root)
        smooth = (;smooth_buffers=smooth.smooth_buffers,area_positions=q,
            lattice_buffers=lattice,root_buffers=root,retained_inputs=retained)
    end
    work = 16k*(2rows*pairs+pairs*k*groups+full*(24r^2+10z))
    if thermal_scattering===:real
        # Один вещественный треугольник вместо двух комплексных.
        # A на внешней сетке, новая Γ в полосе, обе пары таблиц
        # сдвигов при смене типа и участки из 64 строк на поток.
        real_buffers = 8k*(rows*pairs+r^2*(full+n))+48n*groups+512threads*(k+1)
        work += real_buffers-32k*rows*pairs
        smooth = (;smooth...,real_buffers)
    elseif thermal_scattering!==:direct
        throw(ArgumentError("unknown BDD thermal scattering"))
    end
    _bdd_boundary_control(drive_boundary,driven)
    contacts = 16full*(r+2)^2*min(k,threads)+512z^2*threads
    if driven
        shift = abs(big(input.cfg["field_stride"]))*grid.stride*m
        0<shift<n && area_order>0 && area_rule===:midpoint && verify_transfer ||
            throw(ArgumentError("invalid causal field shift or measure"))
        # Для обеих границ за пределами центральной полосы сохраняются
        # две строки контакта для каждого кольца и каждой энергии.
        reach = shift*(input.cfg["bdd_periods"]÷2)
        contacts += 32*(2reach)*(r+2)*k
        if drive_boundary in (:shared,:shared_paired)
            # Два комплексных хвоста и два набора инжекций для узла.
            # На смене стороны передаётся только вектор и набор интенсивностей.
            channels = prepare_charge || prepare_constrained ? 4 : 2
            contacts += full*k*(32+16channels) + threads*(16r+8channels)
        end
        if drive_boundary in (:window_paired,:shared_paired)
            # Рабочие копии L и P с нулевым краем до свёртки.
            contacts += 32full*k*r^2
        end
    end
    # Локальный источник на ячейку, кольцо и поток, интегралы
    # и буферы балансов для одной позиции энергетической меры.
    flow = 8*(z*k*threads+12n+64z+128)
    memory = kernels+work+contacts+retained+flow
    disk = 6matrix*positions+16z+32z*k
    radial = _bdd_causal_radial(input.cfg,area_order)
    if !isempty(radial)
        # Диагонали всех радиусов и одна дополнительная пара линий
        # с двумя кинетиками, пока предыдущая сумма ещё в памяти.
        order = radial.radial_order
        radial_buffers = 8k*(z+2+z*threads)*order + (order>1 ? 16full*k*(4r^2+6z+1) : 0)
        memory += radial_buffers
        smooth = (;smooth...,radial_buffers)
    end
    if packed
        area_order>0 || throw(ArgumentError("packed storage requires area quadrature"))
        packing = 8r^2*min(n,64)
        memory += packing
        disk -= 5matrix*positions÷2
        smooth = (;smooth...,packing)
    end
    if verify_transfer
        area_order>0 || throw(ArgumentError("transfer requires area quadrature"))
        transfer = 4matrix + 4096positions
        memory += transfer
        disk += 4096positions
        smooth = (;smooth...,transfer)
    end
    if prepare_charge
        driven || throw(ArgumentError("charge preparation requires driven BDD transfer"))
        # Два дополнительных канала нижней линии с плотностью и потоком,
        # при GL также временная пара до добавления в среднее по кольцу.
        copies = get(input.cfg,"bdd_radial_order",0)>1 ? 2 : 1
        charge = 2copies*full*k*(16r^2+8*(2z+1)) + 2matrix
        memory += charge
        smooth = (;smooth...,charge)
    end
    if prepare_kinetic
        driven && drive_boundary===:shared_paired && !prepare_charge && iszero(prepare_steps) ||
            throw(ArgumentError("kinetic preparation requires shared paired BDD transfer"))
        kine = _bdd_kinetic_storage(n,pad,k,z,r,groups,shift,positions,threads)
        memory += kine.kinetic_buffers
        disk += kine.kinetic_log
        smooth = (;smooth...,kine...)
    end
    if prepare_constrained
        driven && verify_transfer && drive_boundary===:shared_paired && !prepare_charge &&
            !prepare_kinetic && iszero(prepare_steps) ||
            throw(ArgumentError("constrained preparation requires shared paired BDD transfer"))
        copies = get(input.cfg,"bdd_radial_order",0)>1 ? 2 : 1
        reserve = _bdd_constraint_storage(n,full,k,z,r,positions,matrix,copies)
        memory += reserve.constrained_buffers
        disk += reserve.constrained_log
        smooth = (;smooth...,reserve...)
    end
    if _bdd_source_control(source_steps,source_history,source_budget,prepare_constrained)
        reserve = _bdd_source_storage(input.cfg,z,matrix,positions,source_steps,source_history,source_budget)
        memory += reserve.source_buffers
        disk += reserve.source_input+reserve.source_log
        smooth = (;smooth...,reserve...)
    end
    if prepare_steps>0
        width = _bdd_width_storage(n,positions,r,k,z,threads,prepare_steps,prepare_history,prepare_metric)
        memory += width.prepare_buffers
        disk += width.prepare_triangle+width.prepare_log
        smooth = (;smooth...,width...)
    end
    if contour_charge
        t = min(k,threads)
        reserve = 8n*positions*(160+8t)+16k*(n+32)*(2r^2+6z+8)+4096*(r^2+z)*t
        memory += reserve
        smooth = (;smooth...,contour_buffers=reserve)
    end
    max(memory,disk)<=typemax(Int) || throw(ArgumentError("BDD causal storage overflow"))
    return (;memory=Int(memory),disk=Int(disk),single_matrix=Int(matrix),
        map(Int,smooth)...,
        flow_buffers=Int(flow),kernels=Int(kernels),work=Int(work),thread_contacts=Int(contacts),tile_rows=Int(rows))
end

include("equilibrium_causal_area.jl")
include("equilibrium_causal_charge.jl")
include("equilibrium_causal_kinetic.jl")
include("equilibrium_causal_constrained.jl")
include("equilibrium_causal_sources.jl")
include("equilibrium_causal_lines.jl")
include("equilibrium_causal_contour.jl")
include("equilibrium_causal_width.jl")
include("equilibrium_causal_mass.jl")
include("equilibrium_causal_observable.jl")
include("equilibrium_field_probe.jl")
function _bdd_area_control(order,interpolation,rule,stencil)
    order===0 && return rule===:gauss && stencil===5
    return order isa Int && interpolation===:hermite5 && rule isa Symbol && rule in (:gauss,:midpoint) &&
        (order in (2,4,6,8) || (rule===:midpoint && order in (12,16,24))) &&
        stencil isa Int && stencil in (5,7)
end

const _BDD_CAUSAL_SCHEMA_V1 = "qcl-bdd-causal/v1"
const _BDD_CAUSAL_SCHEMA = "qcl-bdd-causal/v2"

# Нумерацию строит Solver. На записи и рестарте сверяем с фактической
# мерой и сдвигами, включая их знак. Analysis заново обходит все рёбра.
function _bdd_check_energy_groups(g,n,stride,shifts)
    g isa AbstractDict && Set(keys(g))==Set(("n","stride","shifts","active","offsets",
        "period","labels","groups")) && g["n"]===n && g["stride"]===stride &&
        g["shifts"]==shifts && all(h->h isa Int,g["shifts"]) &&
        length(g["active"])==length(shifts) && all(b->b isa Bool,g["active"]) &&
        g["period"] isa Int && g["groups"] isa Int &&
        1<=g["groups"]<=g["period"]<=n && length(g["labels"])==g["period"] &&
        all(i->i isa Int && 1<=i<=g["groups"],g["labels"]) &&
        all(i->i isa Int && 0<i<n,g["offsets"]) ||
        throw(ArgumentError("different BDD energy groups"))
    return nothing
end

function _bdd_causal_energy_groups(t)
    if get(t,"schema",nothing)!=_BDD_CAUSAL_SCHEMA
        haskey(t,"energy_groups") && throw(ArgumentError("unexpected BDD energy groups"))
        return nothing
    end
    rule,op = t["rule"],t["causal"]
    a = t["bdd_layout"]["axes"]
    h = Base.checked_mul(a["contour"]["stride"],op["subdivisions"])
    shifts = [h.*a["la"]["shifts"];rule["pad"]]
    return _bdd_check_energy_groups(get(t,"energy_groups",nothing),rule["length"],
        get(op,"drive_shift",0),shifts)
end

function _bdd_causal_seal(t)
    _bdd_causal_energy_groups(t)
    _bdd_contour_report(t)
    if haskey(t,"potential_factors")
        t["causal"]["mode"]=="neutral" && haskey(t,"nodes") ||
            throw(ArgumentError("BDD potential factors outside neutral quadrature"))
        _bdd_potential_factors(t,t["metrics"])
    end
    if haskey(t,"potential_trace")
        op=t["causal"]
        op["mode"]=="neutral" && haskey(op,"area_order") && haskey(t,"nodes") &&
            !haskey(op,"contour_charge") ||
            throw(ArgumentError("BDD potential trace outside direct neutral quadrature"))
        z=sum(t["configuration"]["cells"])
        _bdd_potential_trace(t,t["metrics"],z,t["used_mu"])
    end
    keys = ("schema","causal","restart_sha256","identities","mode_files","mode_endian",
        "rule","used_mu","fresh_mu","metrics","versions","previous_sha256","nodes","radial",
        "currents","preparation","transfer","frozen","potential_factors","potential_trace",
        "source_preparation","energy_groups","contour","field_probe")
    return Dict(k=>t[k] for k in keys if haskey(t,k))
end

const _BDD_TRANSPORT_ARRAYS = ("bdd_fresh_n","bdd_fresh_p","bdd_fresh_U")
_bdd_transport_hash(x) = x isa AbstractString && ncodeunits(x)==64 && occursin(r"^[0-9a-f]{64}$",x)

# Квитанцию выпускают только после проверки полного родителя. Ожидаемый
# SHA-256 приходит отдельно от каталога. Сводка остаётся побитно исходной.
function _bdd_transport_receipt(root,expected)
    _bdd_transport_hash(expected) || throw(ArgumentError("invalid BDD transport SHA-256"))
    names = ("transport.toml","summary.toml","causal.toml",map(k->k*".bin",_BDD_TRANSPORT_ARRAYS)...)
    isdir(root) && !islink(root) && Set(readdir(root))==Set(names) &&
        all(name->isfile(joinpath(root,name)) && !islink(joinpath(root,name)),names) ||
        throw(ArgumentError("invalid BDD transport directory"))
    raw = read(joinpath(root,"transport.toml"))
    bytes2hex(sha256(raw))==expected || throw(ArgumentError("changed BDD transport receipt"))
    receipt = TOML.parse(String(raw))
    fields = ("summary_sha256","source_sha256","input_sha256","causal_sha256")
    length(receipt)==6 && get(receipt,"schema",nothing)=="qcl-negf-bdd-transport/v1" &&
        all(k->_bdd_transport_hash(get(receipt,k,nothing)),fields) &&
        get(receipt,"verified_arrays",nothing) isa Int && receipt["verified_arrays"] in (12,13,14) ||
        throw(ArgumentError("invalid BDD transport receipt"))
    return receipt
end

function _bdd_transport_check(receipt,t,report)
    receipt["source_sha256"]==t["restart_sha256"] && receipt["input_sha256"]==t["input_sha256"] &&
        receipt["causal_sha256"]==t["causal_sha256"] &&
        receipt["verified_arrays"]==length(t["mode_files"]) ||
        throw(ArgumentError("different BDD transport origin"))
    want = report["causal"]
    # Обе ветви читают только свежие n,p,U и μ. Корень строит Γ заново
    # с пустой историей. Ни одна разность со старым входом не переносится.
    free = get(want,"mode",nothing)=="free" && !haskey(want,"prepare_steps") &&
        !haskey(want,"prepare_history") && !haskey(want,"prepare_metric")
    root = get(want,"mode",nothing)=="neutral" && get(want,"prepare_metric",nothing)=="root" &&
        get(want,"prepare_history",nothing)===3 && get(want,"prepare_steps",nothing) isa Int &&
        want["prepare_steps"]>=3 && get(want,"area_rule",nothing)=="midpoint" &&
        !haskey(want,"verify_transfer")
    driven = get(want,"mode",nothing)=="driven" && get(t["causal"],"mode",nothing)=="driven" &&
        get(want,"verify_transfer",false)===true && get(want,"drive_boundary","")=="shared_paired" &&
        !any(k->haskey(want,k),("prepare_charge","prepare_kinetic","prepare_constrained",
            "prepare_steps","prepare_history","prepare_metric","source_steps","source_history","source_budget"))
    (free || root || driven) && !haskey(want,"area_refine") && !haskey(want,"compare_refinement") &&
        !haskey(want,"thermal_scattering") ||
        throw(ArgumentError("BDD transport requires a direct free step or a fresh root solve"))
    for row in (t,report)
        op = row["causal"]
        get(op,"area_format",nothing)=="hermitian-v1" && !haskey(op,"width_mix") &&
            get(op,"area_order",0)>0 && get(op,"area_order",0)===want["area_order"] &&
            get(row["configuration"],"bdd_radial_order",nothing)===2 &&
            haskey(row,"radial") && get(row["radial"],"order",nothing)===2 ||
            throw(ArgumentError("BDD transport requires unchanged packed GL2 quadrature"))
    end
end

function _bdd_boundary_control(boundary,driven)
    boundary isa Symbol && (boundary===:window ||
        (driven && boundary in (:shared,:shared_paired,:window_paired))) ||
        throw(ArgumentError("invalid causal BDD drive boundary"))
    return nothing
end

function _bdd_drive_option(op)
    haskey(op,"drive_boundary") || return :window
    key=op["drive_boundary"]
    op["mode"]=="driven" && key isa String &&
        key in ("shared","shared_paired","window_paired") ||
        throw(ArgumentError("invalid stored BDD drive boundary"))
    return Symbol(key)
end

function _bdd_drive!(report,initial,m)
    cfg = report["configuration"]
    shift = Base.checked_mul(cfg["field_stride"],report["bdd_layout"]["axes"]["contour"]["stride"])
    shift===initial.shift && 0<abs(big(shift))<initial.rule.length ||
        throw(ArgumentError("changed BDD field shift at origin"))
    s = Base.checked_mul(m,shift)
    report["causal"]["drive_shift"] = s
    report["causal"]["voltage"] = s*report["rule"]["step"]
end

function _bdd_drive_previous(op,want)
    previous=_bdd_drive_option(op)
    boundary=_bdd_drive_option(want)
    if op["mode"]=="driven"
        want["mode"]=="driven" && previous===boundary && op["drive_shift"]===want["drive_shift"] &&
            op["voltage"]===want["voltage"] && get(op,"verify_transfer",false)===true ||
            throw(ArgumentError("changed BDD drive on restart"))
    elseif haskey(op,"drive_shift") || haskey(op,"voltage")
        throw(ArgumentError("unexpected BDD drive at zero bias"))
    end
    if want["mode"]=="driven"
        get(op,"area_format",nothing)=="hermitian-v1" &&
            (op["mode"] in ("free","driven") || (op["mode"]=="neutral" && get(op,"prepare_metric","")=="root")) ||
            throw(ArgumentError("BDD field requires a packed free step or root on the same measure"))
    end
    return nothing
end

function _bdd_causal_restart(previous,report;transport_sha256=nothing)
    transport = !isnothing(transport_sha256)
    transport && isnothing(previous) && throw(ArgumentError("missing BDD transport restart"))
    isnothing(previous) && return nothing
    path = joinpath(abspath(previous),"summary.toml")
    root = dirname(path) # Конечный разделитель скрывает ссылку от islink.
    receipt = transport ? _bdd_transport_receipt(root,transport_sha256) : nothing
    isdir(root) && !islink(root) && isfile(path) && !islink(path) ||
        throw(ArgumentError("missing BDD causal restart"))
    raw = read(path)
    signature = bytes2hex(sha256(raw))
    transport && signature!=receipt["summary_sha256"] && throw(ArgumentError("changed BDD transport summary"))
    t = TOML.parse(String(raw))
    haskey(t,"field_probe") && throw(ArgumentError("BDD field probe cannot be continued"))
    for k in ("schema","identities","input_sha256","configuration","source_identity","versions",
            "restart_sha256","mode_endian","bdd_layout","bdd_applied","rule","passport")
        get(t,k,nothing)==report[k] || throw(ArgumentError("different BDD causal restart $k"))
    end
    seal = joinpath(root,"causal.toml")
    isfile(seal) && !islink(seal) || throw(ArgumentError("missing BDD causal seal"))
    sealed = read(seal)
    bytes2hex(sha256(sealed))==t["causal_sha256"] && TOML.parse(String(sealed))==_bdd_causal_seal(t) ||
        throw(ArgumentError("changed BDD causal restart"))
    transport && _bdd_transport_check(receipt,t,report)
    haskey(t,"currents") || throw(ArgumentError("missing BDD causal currents"))
    _bdd_frozen_report(t)
    op = t["causal"]
    !haskey(op,"thermal_scattering") || (op["thermal_scattering"]=="real" && op["mode"]=="neutral") ||
        throw(ArgumentError("incompatible BDD thermal scattering"))
    t["process"]=="completed" && t["physical_validation"]=="pending" &&
        op["mode"] in ("neutral","free","driven") && op["subdivisions"]===report["causal"]["subdivisions"] &&
        op["interpolation"]==report["causal"]["interpolation"] &&
        t["fresh_mu"] isa Float64 && isfinite(t["fresh_mu"]) && t["used_mu"]==t["fresh_mu"] ||
        throw(ArgumentError("incompatible BDD causal restart"))
    _bdd_drive_previous(op,report["causal"])
    _bdd_contour_previous(op,report["causal"])
    _bdd_charge_report(t)
    get(op,"limiter",nothing)==get(report["causal"],"limiter",nothing) &&
        (!haskey(op,"limiter") || (op["limiter"]=="continuous" && op["interpolation"]=="hermite5")) ||
        throw(ArgumentError("changed BDD causal limiter"))
    cfg = t["configuration"]
    z,r,k = sum(cfg["cells"]),cfg["rank"],cfg["rings"]
    shape = (r,r,t["rule"]["length"],k)
    order = _bdd_area_previous(t,report)
    radial = order>0 && haskey(cfg,"bdd_radial_order")
    radial==haskey(t,"radial") && (!radial || isequal(t["radial"],get(report,"radial",nothing))) ||
        throw(ArgumentError("changed BDD causal radial quadrature"))
    order>0 && (shape = (shape...,2order))
    files = t["mode_files"]
    function load(name,T,size;read_data=false)
        v = get(files,name,nothing)
        v isa AbstractDict && get(v,"element",nothing)==string(T) && get(v,"shape",nothing)==collect(size) ||
            throw(ArgumentError("malformed BDD causal metadata $name"))
        if transport
            length(v)==3 && v["shape"] isa Vector && all(d->d isa Int,v["shape"]) &&
                _bdd_transport_hash(get(v,"sha256",nothing)) ||
                throw(ArgumentError("malformed BDD transport metadata $name"))
            name in _BDD_TRANSPORT_ARRAYS || return nothing
        end
        file = joinpath(root,name*".bin")
        isfile(file) && !islink(file) && filesize(file)==sizeof(T)*prod(big,size) ||
            throw(ArgumentError("malformed BDD causal restart $name"))
        if read_data
            a = read!(file,Array{T}(undef,size))
            all(isfinite,a) && bytes2hex(sha256(reinterpret(UInt8,vec(a))))==v["sha256"] ||
                throw(ArgumentError("damaged BDD causal restart $name"))
            return a
        end
        _linked_file_digest(file)==v["sha256"] || throw(ArgumentError("changed BDD causal $name"))
        return nothing
    end
    packed = haskey(op,"area_format")
    packed && !(order>0 && op["area_format"]=="hermitian-v1") &&
        throw(ArgumentError("unexpected BDD block format"))
    hermitian = packed ? Float64 : ComplexF64
    for name in ("r","n","p","h")
        load("bdd_used_"*name,name=="h" ? ComplexF64 : hermitian,shape)
    end
    load("bdd_used_U",Float64,(z,))
    if haskey(t,"potential_trace")
        # При переносе родителя массив использованного U может быть удалён.
        # Его подпись должна по-прежнему совпадать с концом протокола.
        last_U=Float64.(last(t["potential_trace"])["U"])
        bytes2hex(sha256(reinterpret(UInt8,last_U)))==files["bdd_used_U"]["sha256"] ||
            throw(ArgumentError("different BDD potential trace on restart"))
    end
    for name in ("T","D","I","FA")
        load("bdd_"*name,Float64,(z,k))
    end
    prepared = _bdd_width_report(t)
    if prepared
        load("bdd_width",Float64,(shape[3]*2order,r*(r+1)÷2,k))
    end
    sources = _bdd_source_report(t)
    if sources
        load("bdd_candidate_n",ComplexF64,shape)
        load("bdd_candidate_p",ComplexF64,shape)
    end
    length(files)==12+prepared+2sources || throw(ArgumentError("unexpected BDD causal array"))
    n = load("bdd_fresh_n",hermitian,shape;read_data=iszero(order))
    p = load("bdd_fresh_p",hermitian,shape;read_data=iszero(order))
    U = load("bdd_fresh_U",Float64,(z,);read_data=true)
    if sources && !transport
        log = t["source_preparation"]["log"]
        input_U = load("bdd_used_U",Float64,(z,);read_data=true)
        last(log)["input"]==input_U && norm(last(log)["output"]-U,Inf)<=1.e-10 ||
            throw(ArgumentError("changed BDD source preparation potential"))
    end
    report["previous_sha256"] = signature
    if order>0
        readblock = _bdd_area_store(root,shape;previous=true,packed,mixed=haskey(report["causal"],"width_mix"))
        state = (;get=readblock,U,mu=t["fresh_mu"],order)
        haskey(op,"contour_charge") && (state=(;state...,contour_charge=true))
        if op["mode"]=="driven"
            state=(;state...,drive_shift=op["drive_shift"])
            haskey(op,"drive_boundary") && (state=(;state...,drive_boundary=_bdd_drive_option(op)))
        end
        if radial
            a = t["radial"]
            state = (;state...,radial=(;order=a["order"],nodes=a["nodes"],weights=a["weights"],faces=a["faces"]))
        end
        if haskey(op,"area_rule")
            state = (;state...,area_rule=Symbol(op["area_rule"]),area_stencil=op["area_stencil"])
        end
    else
        state = (;n,p,U,mu=t["fresh_mu"])
    end
    return haskey(op,"limiter") ? (;state...,limiter=Symbol(op["limiter"])) : state
end

function _bdd_causal_save!(report,root,result,storage=nothing;observations=nothing)
    if report["schema"]==_BDD_CAUSAL_SCHEMA
        hasproperty(result,:energy_groups) || throw(ArgumentError("missing BDD energy groups"))
        report["energy_groups"] = _equilibrium_plain(result.energy_groups)
        _bdd_causal_energy_groups(report)
    end
    isequal(get(report,"radial",nothing),_equilibrium_plain(get(result,:radial,nothing))) ||
        error("different applied BDD causal radial quadrature")
    files = report["mode_files"] = Dict{String,Any}()
    if isnothing(storage)
        _bdd_save_state!(files,root,"used",result.used)
        for k in (:n,:p)
            name = "bdd_fresh_$(k)"
            files[name] = _equilibrium_binary(root,name,result.fresh[k])
        end
    else
        isequal(report["nodes"],_equilibrium_plain(result.nodes)) ||
            error("different applied BDD area rule")
        merge!(files,storage.records())
        files["bdd_used_U"] = _equilibrium_binary(root,"bdd_used_U",result.used.U)
    end
    files["bdd_fresh_U"] = _equilibrium_binary(root,"bdd_fresh_U",result.fresh.U)
    for (k,a) in pairs(result.data)
        name = "bdd_$(k)"
        files[name] = _equilibrium_binary(root,name,a)
    end
    op = report["causal"]
    get(result,:drive_boundary,:window)===_bdd_drive_option(op)===
        get(result.fresh,:drive_boundary,:window) ||
        error("different applied BDD drive boundary")
    get(result,:drive_shift,nothing)===get(op,"drive_shift",nothing) &&
        get(result,:voltage,nothing)===get(op,"voltage",nothing) ||
        error("different applied BDD field shift")
    report["metrics"] = _equilibrium_plain(result.metrics)
    haskey(op,"contour_charge")===get(result,:contour_charge,false)===
        get(result.fresh,:contour_charge,false)===hasproperty(result,:contour) ||
        error("different applied BDD contour charge")
    if hasproperty(result,:contour)
        report["contour"] = _equilibrium_plain(result.contour)
    end
    if hasproperty(result,:potential_factors)
        report["potential_factors"] = copy(result.potential_factors)
    end
    if hasproperty(result,:potential_trace)
        isequal(last(result.potential_trace).U,result.used.U) ||
            error("different applied BDD potential trace")
        report["potential_trace"] = _equilibrium_plain(result.potential_trace)
    end
    report["currents"] = _equilibrium_plain(result.currents)
    report["used_mu"] = result.used_mu
    report["fresh_mu"] = result.fresh.mu
    report["rule"]==_equilibrium_plain(result.rule) || error("different applied BDD causal rule")
    if hasproperty(result,:transfer)
        report["transfer"] = _equilibrium_plain(result.transfer)
    end
    hasproperty(result,:frozen) && (report["frozen"]=_equilibrium_plain(result.frozen))
    _bdd_frozen_report(report)
    _bdd_charge_report(report)
    _bdd_source_save!(report,root,result)
    _bdd_width_save!(report,root,result,observations)
    _equilibrium_publish(root,_bdd_causal_seal(report),"causal.toml")
    report["causal_sha256"] = _linked_file_digest(joinpath(root,"causal.toml"))
end

"""
    causal_equilibrium_step(card, source, directory; subdivisions=1, mode=:neutral,
        interpolation=:linear, area_order=0, area_rule=:gauss, area_stencil=5,
        width_mix=1.0, thermal_scattering=:direct, limiter=:dyadic, area_refine=false, compare_refinement=false,
        prepare_steps=0, prepare_history=0, prepare_metric=:width, prepare_charge=false, contour_charge=false,
        drive_boundary=:window, prepare_kinetic=false, prepare_constrained=false, packed_area=area_order!=0,
        source_steps=0, source_history=0, source_budget=source_steps, restart=nothing,
        transport_sha256=nothing, check=false)

Выполнить один диагностический шаг в нуле или после включения поля. Нужен прежний вход
БДД и каталог primary или replay с той же версией. Первый шаг определяет
тепловой корень. При повторе передайте каталог предыдущего шага как
`restart`. В режиме `:free` обе инжекции, U и μ берутся без поправок.
Для `:driven` нужен прямой шаг или корень Γ на той же упакованной
срединной мере. Смещение из карточки переводится в узлы текущего
шага энергии. По каждой позиции проверяется обычный полевой проход
без подбора заряда. Из поля допустимо продолжение только в том же поле.
Это диагностический режим, KMS в поле не накладывается.
При `drive_boundary=:shared` связанные полем энергии получают общие границы
вместо отдельных окон `:window`. Суффикс `_paired` в `:shared_paired` и
`:window_paired` ограничивает свежие инжекции парными переходами.
В нуле сохраняется обычный путь. После входа в поле вариант менять нельзя.
В поле `prepare_charge=true` включает подготовку по суммарному прямому
числу. Одно перераспределение между n и p сохраняет Γ. Отчёт содержит
исходное отклонение, отклик на f(E)p, выбранное направление, долю переноса
и исходные невязки. Для свободного продолжения опустите этот параметр.
При рестарте полевая подготовка сохраняет свою метку и при нулевой доле.
Отдельный вариант `prepare_kinetic=true` на `:shared_paired` вычисляет
перенос по каждой энергии и кольцу при единой строке I. Оценка полосы
берётся для худшего порядка энергий. Смещения записываются с быстрым
индексом кольца. Вариант `prepare_constrained=true` на `:shared_paired`
с `limiter=:continuous` применяет один шаг с двумя пробными направлениями
на энергиях источников. Все три вида подготовки взаимоисключающие.
В последнем варианте `source_steps>0` задаёт число шагов подготовки.
Нулевая глубина `source_history` отключает прогноз. Глубина от двух
включает его, а `source_budget` ограничивает число обращений вместе с
отклонёнными пробами. Каждый запуск начинает с пустой истории. Исходная
пара последнего шага записывается в `bdd_candidate_n,p` в полном формате.
Для свободного продолжения сохраните границы и меру и опустите флаги подготовки.
Первый шаг использует линейные шапки. Для пересобранной ширины задайте
`:linear` или `:hermite5` до начала серии и сохраняйте выбор при повторе.
Число частей энергетической ячейки 1, 2 или 4. Для `hermite5` можно перейти
с центров на квадратуру `area_order` 2, 4, 6 или 8 через повторный корень.
Позиции задаёт `area_rule` (`:gauss` или `:midpoint`). Для равномерных
позиций допустимы также порядки 12, 16 и 24. На повторе с позиций используются
5 или 7 соседей (`area_stencil`), при переходе с центров всегда 5.
Для `hermite5` можно задать `limiter=:continuous` уже при первом вызове.
Значение ограничителя сохраняется при всех последующих рестартах.
В тепловой подготовке `thermal_scattering=:real` вычисляет свежую
пару инжекций по сумме проверенных кинетик. Свободный шаг требует
обычную прямую свёртку `:direct`.
При `area_refine=true` на повторном тепловом шаге удвойте порядок
равномерной меры без смешивания. Оба контура и новая Γ строятся по
одной и той же исходной ширине. При последующем рестарте сохраните
новый порядок и выключите уточнение. При `compare_refinement=true`
перед новым корнем дополнительно сравниваются два интеграла fA при
фиксированных свежей Γ, μ и U предшественника.
На повторном тепловом шаге `width_mix` задаёт долю свежей Γ.
По умолчанию переносится вся Γ. Для `:free` смешивание запрещено.
При повторе на той же равномерной мере `prepare_steps` задаёт число
тепловых обновлений Γ и U перед полным шагом. При `prepare_history=0`
используется среднее с долей 1/2, при положительной глубине — Андерсон
с проверкой положительности. История начинается заново при каждом вызове.
При ненулевой истории `prepare_metric=:joint` включает в метрику Андерсона
обе тепловые инжекции, потенциал, число и профиль наряду с Γ.
Вариант `prepare_metric=:joint_floor` ограничивает вес трёх малых
невязок. Для поправки U, профиля по z ячейкам и числа до подбора μ
нижние пределы норм составляют 10⁻¹⁰ kT, 10⁻¹⁰ / √z и 10⁻¹¹.
В журнале `floor.denominators` хранятся квадраты масштабов Γ, n, p,
U, профиля и числа после ограничения, в `floor.limited` — признаки
срабатывания по последним трём блокам.
`prepare_metric=:guarded` строит экстраполяцию по Γ и сравнивает пробную
и прямую подстановки по семи невязкам на следующем тепловом шаге.
При `prepare_metric=:root` задайте `prepare_history=3` и прямое рассеяние.
На каждой пробе выполняются обе причинные линии и полный поиск μ,U.
В журнале сохраняются исходный корень и принятые обновления, при
стагнации также контрольное восстановление последней принятой Γ.
По умолчанию `prepare_metric=:width` использует только Γ.

При `contour_charge=true` на повторной равномерной мере подготовка
`prepare_metric=:contour` определяет μ и потенциал по замкнутому контуру.
Для этой же меры с указанными пределами задайте `prepare_metric=:contour_floor`.
Затем оставьте `contour_charge=true` и задайте `mode=:free` без подготовки.
Сводка `contour` хранит заряд и профиль по обеим линиям и вертикалям, а
`metrics` и `contour.direct_U` — контроль прямого интеграла занятой компоненты.
Проверка сходимости требует отдельного разрешения прямого интеграла.
Уточнение, смешивание и свободный шаг требуют отключённой подготовки.
На квадратуре по умолчанию пять эрмитовых полей записываются без потерь,
`h` остаётся комплексной. Для контроля задайте `packed_area=false`.
На свободной квадратуре сверяется вход полевого Дайсона при V=0.
Для компактного рестарта укажите в `transport_sha256` внешний SHA-256
квитанции `transport.toml` от проверенного полного предшественника.
На той же упакованной мере GL2 без смешивания допускаются `mode=:free`,
повторный корень `mode=:neutral, prepare_metric=:root` с новой историей
и прямое продолжение `mode=:driven` в том же поле с `:shared_paired`.
По умолчанию требуются все массивы предшественника.
При `check=true` проверить
ресурсы и исходные массивы без записи и без подстановки.

Для диагностики второго шага передайте исходный свободный нуль Z в
`probe_zero`, его непосредственный полевой шаг A в `restart` и
`probe_role=:pair` (свежая пара из A при потенциале из Z) либо
`:potential` (потенциал из A при паре из Z). Требуется `:shared_paired`.
Обе подстановки записываются с двумя подписями и исключаются из рестартов.
"""
function causal_equilibrium_step(card::AbstractString,source::AbstractString,directory::AbstractString;
        subdivisions=1,mode=:neutral,interpolation=:linear,area_order=0,
        area_rule=:gauss,area_stencil=5,width_mix=1.0,thermal_scattering=:direct,
        limiter=:dyadic,area_refine=false,compare_refinement=false,prepare_steps=0,prepare_history=0,prepare_metric=:width,
        prepare_charge=false,contour_charge=false,drive_boundary=:window,prepare_kinetic=false,prepare_constrained=false,packed_area::Bool=area_order!=0,
        source_steps=0,source_history=0,source_budget=source_steps,
        restart=nothing,transport_sha256=nothing,probe_role=nothing,probe_zero=nothing,check::Bool=false)
    return _causal_step(card,source,directory;subdivisions,mode,interpolation,area_order,area_rule,
        area_stencil,width_mix,thermal_scattering,limiter,area_refine,compare_refinement,prepare_steps,prepare_history,
        prepare_metric,prepare_charge,contour_charge,drive_boundary,prepare_kinetic,prepare_constrained,packed_area,
        source_steps,source_history,source_budget,restart,transport_sha256,probe_role,probe_zero,check)
end

function _causal_step(card,source,directory;subdivisions,mode,interpolation,area_order,
        area_rule,area_stencil,width_mix=1.,thermal_scattering,limiter,area_refine,compare_refinement=false,
        prepare_steps,prepare_history,prepare_metric=:width,prepare_charge=false,contour_charge=false,drive_boundary=:window,
        prepare_kinetic=false,prepare_constrained=false,source_steps=0,source_history=0,source_budget=source_steps,
        packed_area,restart,transport_sha256=nothing,probe_role=nothing,probe_zero=nothing,
        check=false,mass=false,observable=nothing,expected_origin=nothing)
    probe = _bdd_probe_control(probe_role,probe_zero,restart,mode,drive_boundary,
        isnothing(transport_sha256) && !mass && isnothing(observable) &&
        prepare_charge===false && prepare_kinetic===false && prepare_constrained===false &&
        prepare_steps===0 && source_steps===0 && !contour_charge && thermal_scattering===:direct)
    if !isnothing(transport_sha256)
        _bdd_transport_hash(transport_sha256) && restart isa AbstractString &&
            (mode===:free || (mode===:neutral && prepare_metric===:root) ||
                (mode===:driven && drive_boundary===:shared_paired && !prepare_charge &&
                    !prepare_kinetic && !prepare_constrained)) &&
            packed_area===true && area_order isa Int && area_order>0 && width_mix===1. ||
            throw(ArgumentError("invalid BDD transport controls"))
    end
    mass && !(mode===:free && area_order===24 && area_rule===:midpoint && area_stencil===7) &&
        throw(ArgumentError("unexpected BDD mass route"))
    subdivisions isa Int && subdivisions in (1,2,4) && interpolation in (:linear,:hermite5) &&
        _bdd_area_control(area_order,interpolation,area_rule,area_stencil) && (area_order===0 || !isnothing(restart)) &&
        (limiter===:dyadic || (limiter===:continuous && interpolation===:hermite5)) &&
        (thermal_scattering===:direct || (mode===:neutral && thermal_scattering===:real)) &&
        width_mix isa Float64 && 0<width_mix<=1 &&
        (width_mix==1 || (area_order>0 && mode===:neutral)) &&
        area_refine isa Bool && (!area_refine || (width_mix==1. && mode===:neutral &&
            area_rule===:midpoint && area_order in (4,8,12,16,24))) &&
        (isnothing(restart) || restart isa AbstractString) &&
        (mode===:neutral || (mode===:free && !isnothing(restart)) ||
            (mode===:driven && restart isa AbstractString && packed_area===true && area_order>0 &&
                area_rule===:midpoint && limiter===:continuous)) ||
        throw(ArgumentError("invalid causal BDD controls"))
    _bdd_width_control(prepare_steps,prepare_history,area_order,area_rule,mode,width_mix,area_refine;prepare_metric)
    _bdd_contour_control(contour_charge,prepare_metric,mode,area_rule,area_order,
        thermal_scattering,area_refine,width_mix,restart)
    compare_refinement isa Bool && (!compare_refinement || area_refine) ||
        throw(ArgumentError("comparison requires BDD refinement"))
    (compare_refinement || prepare_metric===:root) && _bdd_require_reclosure()
    prepare_metric===:root && thermal_scattering!==:direct &&
        throw(ArgumentError("BDD root preparation requires direct scattering"))
    if prepare_metric!==:width
        hasmethod(LinkedCore.linked_bdd_causal_step,Tuple{LinkedCore.LinkedProblem,Any,Any,Any},
            (:prepare_metric,)) || throw(ArgumentError("Solver lacks BDD preparation metric selection"))
    end
    _bdd_boundary_control(drive_boundary,mode===:driven)
    if drive_boundary!==:window
        hasmethod(LinkedCore.linked_bdd_causal_step,Tuple{LinkedCore.LinkedProblem,Any,Any,Any},
            (:drive_boundary,)) || throw(ArgumentError("Solver lacks BDD drive boundary selection"))
    end
    prepare_charge isa Bool && (!prepare_charge || mode===:driven) ||
        throw(ArgumentError("charge preparation requires driven BDD transfer"))
    prepare_kinetic isa Bool && (!prepare_kinetic ||
        (mode===:driven && drive_boundary===:shared_paired && !prepare_charge && iszero(prepare_steps))) ||
        throw(ArgumentError("kinetic preparation requires shared paired BDD transfer"))
    prepare_constrained isa Bool && (!prepare_constrained ||
        (mode===:driven && drive_boundary===:shared_paired && !prepare_charge && !prepare_kinetic &&
         limiter===:continuous && iszero(prepare_steps))) ||
        throw(ArgumentError("constrained preparation requires shared paired BDD transfer and continuous limiter"))
    if prepare_constrained
        hasmethod(LinkedCore.linked_bdd_causal_step,Tuple{LinkedCore.LinkedProblem,Any,Any,Any},
            (:prepare_constrained,)) || throw(ArgumentError("Solver lacks constrained BDD preparation"))
    end
    if prepare_kinetic
        hasmethod(LinkedCore.linked_bdd_causal_step,Tuple{LinkedCore.LinkedProblem,Any,Any,Any},
            (:prepare_kinetic,:kinetic_budget)) || throw(ArgumentError("Solver lacks BDD kinetic preparation"))
    end
    if prepare_charge
        hasmethod(LinkedCore.linked_bdd_causal_step,Tuple{LinkedCore.LinkedProblem,Any,Any,Any},
            (:prepare_charge,)) || throw(ArgumentError("Solver lacks BDD direct charge preparation"))
    end
    sources = _bdd_source_control(source_steps,source_history,source_budget,prepare_constrained)
    if sources
        hasmethod(LinkedCore.linked_bdd_causal_step,Tuple{LinkedCore.LinkedProblem,Any,Any,Any},
            (:source_steps,:source_history,:source_budget)) ||
            throw(ArgumentError("Solver lacks BDD source preparation"))
    end
    verify_transfer = area_order!=0 && mode in (:free,:driven)
    root = abspath(directory)
    causal = _bdd_causal_budget_request((;subdivisions,interpolation,area_order,area_rule,
        area_stencil,thermal_scattering,prepare_steps,prepare_history,packed_area,mode,
        prepare_charge,drive_boundary,prepare_kinetic,prepare_constrained,source_steps,
        source_history,source_budget,contour_charge,observable,prepare_metric))
    report = _run_equilibrium(card,root;check=true,causal)
    original = _bdd_checkpoint(source,report;measurement=true)
    report["schema"] = _BDD_CAUSAL_SCHEMA
    report["versions"] = _bdd_versions()
    report["versions"]["tree_verified"] || throw(ArgumentError("load Pkg to verify the Solver"))
    options = (;subdivisions,mode,interpolation)
    report["causal"] = _equilibrium_plain(options)
    if contour_charge
        report["causal"]["contour_charge"]=true
        options=(;options...,contour_charge)
    end
    packed_area && (report["causal"]["area_format"]="hermitian-v1")
    verify_transfer && (report["causal"]["verify_transfer"]=true)
    if drive_boundary!==:window
        report["causal"]["drive_boundary"]=String(drive_boundary)
        options=(;options...,drive_boundary)
    end
    if prepare_charge
        report["causal"]["prepare_charge"]=true
        options=(;options...,prepare_charge)
    end
    if prepare_constrained
        report["causal"]["prepare_constrained"]=true
        options=(;options...,prepare_constrained)
    end
    if sources
        control = (;source_steps,source_history,source_budget)
        merge!(report["causal"],_equilibrium_plain(control))
        options = (;options...,control...)
    end
    if prepare_kinetic
        report["causal"]["prepare_kinetic"]=true
        budget=report["environment"]["field_storage"]["kinetic_band"]
        options=(;options...,prepare_kinetic,kinetic_budget=budget)
    end
    if prepare_steps>0
        report["causal"]["prepare_steps"] = prepare_steps
        report["causal"]["prepare_history"] = prepare_history
        if prepare_metric!==:width
            report["causal"]["prepare_metric"]=String(prepare_metric)
            options=(;options...,prepare_metric)
        end
    end
    if compare_refinement
        report["causal"]["compare_refinement"]=true
        options=(;options...,compare_refinement)
    end
    limiter===:continuous && (report["causal"]["limiter"]="continuous")
    thermal_scattering===:real && (report["causal"]["thermal_scattering"]="real")
    if area_order>0
        report["causal"]["area_order"] = area_order
        area_refine && (report["causal"]["area_refine"]=true)
        width_mix<1 && (report["causal"]["width_mix"] = width_mix)
        if area_rule!==:gauss || area_stencil!=5
            report["causal"]["area_rule"] = String(area_rule)
            report["causal"]["area_stencil"] = area_stencil
        end
        report["nodes"] = _equilibrium_plain(LinkedCore.linked_bdd_causal_nodes(area_order;area_rule))
    end
    start = time()
    return _with_execution_threads() do
        input = _equilibrium_card(abspath(card))
        input.digest==report["input_sha256"] || throw(ArgumentError("changed BDD card"))
        point = _equilibrium_point(input)
        for k in ("study_sha256","device_sha256","resolved_physics","faces_nm","interfaces_nm",
                "required_faces_nm","donor_cells_cm2","sheet_cm2","spin","k_nm_inv","radial_weights",
                "lo_meV","E0_eV","L0_m","lattice_K","lo_K","cells")
            point.witness[k]==report["passport"][k] || throw(ArgumentError("changed BDD input $k"))
        end
        (;chain,thermal,problem) = _equilibrium_operators!(report,point)
        isnothing(thermal) && throw(ArgumentError("BDD quadrature unresolved"))
        _bdd_applied!(report,chain,thermal)
        radial = _bdd_causal_radial(input.cfg,area_order)
        if !isempty(radial)
            rule = LinkedCore.linked_bdd_radial_rule(chain,point.g.κ,point.g.wᵏ,radial.radial_order)
            report["radial"] = _equilibrium_plain(rule)
        end
        out,initial = _bdd_restore!(report,point,chain,thermal,nothing,original)
        report["passport"]==original.t["passport"] || throw(ArgumentError("changed BDD passport"))
        delete!(report,"matsubara")
        delete!(report,"mode_files")
        rule,m = initial.rule,subdivisions
        report["rule"] = _equilibrium_plain((;rule...,length=rule.length*m,first=rule.first*m,
            pad=rule.pad*m,step=rule.step/m,y=rule.y*m))
        mode===:driven && _bdd_drive!(report,initial,m)
        state = _bdd_causal_restart(restart,report;transport_sha256)
        _bdd_causal_origin(report,expected_origin)
        if probe
            state = _bdd_probe_state(report,probe_zero,restart,probe_role,state)
        end
        if !isnothing(observable)
            return _bdd_observable!(root,card,source,restart,observable,report,state,point,problem,
                chain,thermal.thermal_energy;check)
        end
        origin = isnothing(state) ? :seed : hasproperty(state,:get) ? :area : :centres
        report["method_usage"]["causal"] = _bdd_causal_methods(report["causal"],origin,
            get(radial,:radial_order,0))
        check && return report
        cfg = report["configuration"]
        mkpath(dirname(root))
        mkdir(root)
        report["process"] = "started"
        _equilibrium_publish(root,report)
        try
            storage = area_order===0 ? nothing : _bdd_area_store(root,
                (cfg["rank"],cfg["rank"],report["rule"]["length"],cfg["rings"],2area_order);packed=packed_area)
            observations = nothing
            if prepare_steps>0
                observations = _bdd_width_observer(state)
                storage = (;storage...,prepare=observations.observe)
            end
            timed = @timed LinkedCore.linked_bdd_causal_step(problem,chain,out,initial.lower;
                thermal.thermal_energy,thermal.phonon_energy,stride=cfg["field_stride"],
                electrostatics=(;profiles=point.profiles,grids=point.g,scales=point.s),
                grid=Symbol(cfg["matsubara_grid"]),restart=state,area_order,area_rule,area_stencil,storage,
                width_mix,thermal_scattering,limiter,area_refine,prepare_steps,prepare_history,
                verify_transfer,radial...,options...)
            get(timed.value,:limiter,:dyadic)===limiter &&
                get(timed.value.fresh,:limiter,:dyadic)===limiter || error("changed BDD limiter")
            get(timed.value,:thermal_scattering,:direct)===thermal_scattering ||
                error("changed BDD thermal scattering")
            get(timed.value,:area_refine,false)===area_refine || error("changed BDD area refinement")
            if compare_refinement
                timed.value.frozen.mu===state.mu && timed.value.frozen.U==state.U ||
                    error("different BDD refinement state")
            end
            get(timed.value,:width_mix,1.)===width_mix || error("changed BDD width mixing")
            hasproperty(timed.value,:transfer)==verify_transfer || error("missing BDD transfer")
            _bdd_causal_save!(report,root,timed.value,storage;observations)
            mass && _zero_mass!(root,report,problem,chain,timed.value,storage,state)
            report["solve_gc_seconds"] = timed.gctime
            report["solve_seconds"],report["solve_allocated_bytes"] = timed.time,timed.bytes
            _linked_file_digest(joinpath(source,"summary.toml"))==report["restart_sha256"] ||
                throw(ArgumentError("changed BDD source"))
            isnothing(restart) || _linked_file_digest(joinpath(restart,"summary.toml"))==
                report["previous_sha256"] || throw(ArgumentError("changed BDD restart"))
            if probe
                # После последнего чтения проверяем оба полных состояния и получившуюся смесь.
                previous = copy(report)
                _bdd_causal_restart(restart,previous)
                previous["previous_sha256"]==report["previous_sha256"] ||
                    throw(ArgumentError("changed BDD field probe first step"))
                _bdd_probe_state(report,probe_zero,restart,probe_role,state;verify=true)
            elseif !isnothing(transport_sha256)
                # После последнего чтения повторно сверяем квитанцию,
                # состав каталога, обе инжекции и потенциал.
                _bdd_causal_restart(restart,report;transport_sha256)
            elseif !isnothing(state) && hasproperty(state,:get)
                prior = TOML.parsefile(joinpath(restart,"summary.toml"))
                inputs = width_mix<1 ? ("bdd_used_n","bdd_used_p","bdd_fresh_n","bdd_fresh_p") :
                    ("bdd_fresh_n","bdd_fresh_p")
                for key in inputs
                    _linked_file_digest(joinpath(restart,key*".bin"))==prior["mode_files"][key]["sha256"] ||
                        throw(ArgumentError("changed BDD area restart $key"))
                end
            end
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

function _equilibrium_causal_options(args)
    length(args)>=3 || throw(ArgumentError("equilibrium-causal expects CARD RESULT OUTPUT"))
    opts = _cli_options(args[4:end],("--subdivisions","--mode","--interpolation","--area-order",
        "--area-rule","--area-stencil","--area-refine","--compare-refinement","--width-mix","--thermal-scattering","--limiter",
        "--prepare-steps","--prepare-history","--prepare-metric","--contour-charge","--prepare-charge","--prepare-kinetic",
        "--prepare-constrained","--source-steps","--source-history","--source-budget",
        "--drive-boundary","--restart","--probe-role","--probe-zero","--check"))
    haskey(opts,"--drive-boundary") && get(opts,"--mode","neutral")!="driven" &&
        throw(ArgumentError("--drive-boundary requires --mode driven"))
    haskey(opts,"--contour-charge") && opts["--contour-charge"]!="true" &&
        throw(ArgumentError("--contour-charge only accepts true"))
    haskey(opts,"--prepare-charge") && opts["--prepare-charge"]!="true" &&
        throw(ArgumentError("--prepare-charge only accepts true"))
    haskey(opts,"--prepare-kinetic") && opts["--prepare-kinetic"]!="true" &&
        throw(ArgumentError("--prepare-kinetic only accepts true"))
    haskey(opts,"--prepare-constrained") && opts["--prepare-constrained"]!="true" &&
        throw(ArgumentError("--prepare-constrained only accepts true"))
    haskey(opts,"--compare-refinement") && opts["--compare-refinement"]!="true" &&
        throw(ArgumentError("--compare-refinement only accepts true"))
    haskey(opts,"--area-refine") && opts["--area-refine"]!="true" &&
        throw(ArgumentError("--area-refine only accepts true"))
    check = haskey(opts,"--check")
    check && opts["--check"]!="true" && throw(ArgumentError("--check only accepts true"))
    return (;subdivisions=parse(Int,get(opts,"--subdivisions","1")),
        mode=Symbol(get(opts,"--mode","neutral")),interpolation=Symbol(get(opts,"--interpolation","linear")),
        area_order=parse(Int,get(opts,"--area-order","0")),area_rule=Symbol(get(opts,"--area-rule","gauss")),
        area_stencil=parse(Int,get(opts,"--area-stencil","5")),
        area_refine=haskey(opts,"--area-refine"),compare_refinement=haskey(opts,"--compare-refinement"),
        width_mix=parse(Float64,get(opts,"--width-mix","1")),
        prepare_steps=parse(Int,get(opts,"--prepare-steps","0")),
        prepare_history=parse(Int,get(opts,"--prepare-history","0")),
        contour_charge=haskey(opts,"--contour-charge"),
        prepare_metric=Symbol(get(opts,"--prepare-metric","width")),prepare_charge=haskey(opts,"--prepare-charge"),
        drive_boundary=Symbol(get(opts,"--drive-boundary","window")),prepare_kinetic=haskey(opts,"--prepare-kinetic"),
        prepare_constrained=haskey(opts,"--prepare-constrained"),
        source_steps=parse(Int,get(opts,"--source-steps","0")),
        source_history=parse(Int,get(opts,"--source-history","0")),
        source_budget=parse(Int,get(opts,"--source-budget",get(opts,"--source-steps","0"))),
        limiter=Symbol(get(opts,"--limiter","dyadic")),
        probe_role=haskey(opts,"--probe-role") ? Symbol(opts["--probe-role"]) : nothing,
        probe_zero=get(opts,"--probe-zero",nothing),
        thermal_scattering=Symbol(get(opts,"--thermal-scattering","direct")),restart=get(opts,"--restart",nothing),check)
end

function _equilibrium_causal_cli(args)
    options = _equilibrium_causal_options(args)
    report = causal_equilibrium_step(args[1:3]...;options...)
    TOML.print(stdout,options.check ? report : report["metrics"];sorted=true)
    return 0
end
