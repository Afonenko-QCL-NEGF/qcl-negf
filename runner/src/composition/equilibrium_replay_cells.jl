# Исходный вход и следующий шаг используют одну проверку размеров и
# фактически прочитанных байтов. Невостребованные матрицы сверяем потоком.
function _bdd_replay_array(directory,files,name,T,shape;load=true)
    record = get(files,name,nothing)
    path = joinpath(directory,name*".bin")
    record isa AbstractDict && get(record,"shape",nothing)==collect(shape) &&
        all(x->x isa Int,record["shape"]) && get(record,"element",nothing)==string(T) &&
        _bdd_transport_hash(get(record,"sha256",nothing)) && isfile(path) && !islink(path) &&
        filesize(path)==sizeof(T)*prod(big,shape) || throw(ArgumentError("missing or malformed $name"))
    if !load
        _linked_file_digest(path)==record["sha256"] || throw(ArgumentError("damaged $name"))
        return nothing
    end
    a = read!(path,Array{T}(undef,shape))
    bytes2hex(sha256(reinterpret(UInt8,vec(a))))==record["sha256"] && all(isfinite,a) ||
        throw(ArgumentError("damaged $name"))
    return a
end

function _bdd_replay_cells(mode,method,boundary,previous,operator,probes,cache)
    if method===:native
        isnothing(previous) || throw(ArgumentError("cell restart requires cut, pad or full"))
        # Локальная проверка резонанса собирает отдельное окно периодов.
        # Её нельзя выдавать за измерение на цепи с общими торцами.
        boundary===:window_paired || (boundary===:shared_paired &&
            mode in (:step,:dyson,:integrate) && isnothing(operator) &&
            isnothing(cache) && isempty(probes)) ||
            throw(ArgumentError("native shared_paired requires step, dyson or integrate without replacement, cache or probes"))
        return false
    end
    (method===:cut || method===:pad || method===:full) && mode===:step &&
        (boundary===:window_paired || boundary===:shared_paired) && isempty(probes) &&
        isnothing(operator) && isnothing(cache) &&
        (isnothing(previous) || (previous isa AbstractString && !isempty(previous))) ||
        throw(ArgumentError("invalid BDD cell replay options"))
    return true
end

function _bdd_shared_plan!(report)
    axes,cfg = report["bdd_layout"]["axes"],report["configuration"]
    m = big(axes["contour"]["length"])+2big(axes["contour"]["pad"])
    shift = axes["shift"]
    shift isa Int && 0<abs(big(shift))<=m ||
        throw(ArgumentError("shared_paired requires a nonzero BDD shift within the contour"))
    report["replay"]["drive_boundary"] = "shared_paired"
    # По одному комплексному хвосту и две инжекции с каждой стороны.
    # Верхняя линия без инжекций использует меньше памяти.
    return 64m*cfg["rings"] + Threads.nthreads(:default)*(16big(cfg["rank"])+16)
end

function _bdd_replay_boundary!(report,cell_continuation,drive_boundary)
    cells = cell_continuation!==:native
    shared = drive_boundary===:shared_paired
    cells || shared || return (;),0
    report["versions"]["tree_verified"] || throw(ArgumentError("load Pkg to verify the Solver"))
    hasmethod(LinkedCore.linked_bdd_replay,Tuple{LinkedCore.LinkedProblem,Any,Any,Any},
        (:cell_continuation,:drive_boundary)) ||
        throw(ArgumentError("the loaded Solver lacks BDD replay boundary options"))
    memory = cells ? _bdd_cell_plan!(report,cell_continuation,drive_boundary) : 0
    shared && (memory += _bdd_shared_plan!(report))
    return (;cell_continuation,drive_boundary),memory
end

# Мера Γ не растёт. Контакты используют по c дополнительных энергий
# с каждой стороны рабочего контура. Все оценки до проверки в BigInt.
function _bdd_cell_plan!(report,cell_continuation,drive_boundary)
    op,cfg = report["replay"],report["configuration"]
    a = report["bdd_layout"]["axes"]
    contour = a["contour"]
    n,pad = big(contour["length"]),big(contour["pad"])
    c = abs(big(a["shift"]))*(a["periods"]÷2)
    depth = cell_continuation===:full ? pad+c : cell_continuation===:pad ? pad : big(0)
    m,span = n+2pad,n+2depth
    block = 16big(cfg["rank"])^2*cfg["rings"]
    # Дополнительно к стандартной выгрузке записываются H входа, G
    # со сдвигами и H от свежих инжекций. Рестарт читает свежие n,p,U.
    disk = op["required_disk_bytes"]+block*(span+m+n)+2^20
    disk<=report["environment"]["available_disk_bytes"] ||
        throw(ArgumentError("insufficient disk for BDD cell replay"))
    op["required_disk_bytes"] = Int(disk)
    op["cell_continuation"] = String(cell_continuation)
    op["drive_boundary"] = String(drive_boundary)
    report["axis_convention"] = "rank,rank,energy,ring in column-major order, U on spatial cells"
    report["measure"] = "constant Gamma=n+p per energy cell, E/E0, upper y in steps, g_s deltaE/(2pi) times k dk/(2pi)"
    report["cell"] = _equilibrium_plain((;cell_continuation,drive_boundary,
        radial_order=get(cfg,"bdd_radial_order",0),depth=Int(depth),index=1))
    # Буферы Γ, Γ′, r, h, h′ и повторного входа. На каждый блок
    # продолжения нужна одна общая таблица коэффициентов для всех колец.
    return block*(span+2m+8n)+16*128*n
end

const _BDD_CELL_PARENT = ("schema","identities","input_sha256","configuration","source_identity",
    "versions","restart_sha256","mode_endian","bdd_layout","bdd_applied","rule","passport",
    "dimensions","channels","execution_options","mu","shift","source_role","diagnostic_source",
    "axis_convention","measure")

function _bdd_cell_seal(t)
    fields = ("schema","input_sha256","restart_sha256","versions","mode_endian","shift",
        "rule","mu","replay","cell","mode_files","changed","errors","check","transfer",
        "profile","complement","gauss","jump_error","boundary","charge","currents")
    all(k->haskey(t,k),fields) || throw(ArgumentError("incomplete BDD cell step"))
    return Dict(k=>t[k] for k in fields)
end

function _bdd_cell_files(t)
    cfg,rule = t["configuration"],t["rule"]
    r,k,n = cfg["rank"],cfg["rings"],rule["length"]
    shape(m) = (r,r,m,k)
    files = Dict{String,Tuple}()
    for key in ("S","G","Y","L","P","cell_h")
        files["bdd_"*key] = (ComplexF64,shape(n))
    end
    for prefix in ("bdd_used_","bdd_fresh_")
        for key in ("r","n","p","h")
            files[prefix*key] = (ComplexF64,shape(n))
        end
        files[prefix*"U"] = (Float64,(sum(cfg["cells"]),))
    end
    files["bdd_cell_upper"] = (ComplexF64,shape(n+2t["cell"]["depth"]))
    files["bdd_cell_green"] = (ComplexF64,shape(n+2rule["pad"]))
    return files
end

function _bdd_cell_input!(report,previous,X)
    axes = report["bdd_layout"]["axes"]
    report["shift"]==axes["shift"] && all(k->report["rule"][k]==axes["contour"][k],
        ("length","pad","step")) || throw(ArgumentError("different BDD cell grid"))
    isnothing(previous) && return (;X.n,X.p,X.U)
    path = joinpath(abspath(previous),"summary.toml")
    root = dirname(path)
    seal = joinpath(root,"cell_seal.toml")
    isdir(root) && !islink(root) && isfile(path) && !islink(path) && isfile(seal) && !islink(seal) ||
        throw(ArgumentError("missing BDD cell checkpoint"))
    raw = read(path)
    signature = bytes2hex(sha256(raw))
    t = TOML.parse(String(raw))
    for k in _BDD_CELL_PARENT
        haskey(t,k) && isequal(t[k],report[k]) || throw(ArgumentError("different BDD cell restart $k"))
    end
    get(t,"process",nothing)=="completed" && get(t,"physical_validation",nothing)=="pending" &&
        get(t,"changed",nothing)=="cell_continuation" || throw(ArgumentError("incomplete BDD cell restart"))
    sealed = read(seal)
    bytes2hex(sha256(sealed))==get(t,"cell_seal_sha256",nothing) &&
        isequal(TOML.parse(String(sealed)),_bdd_cell_seal(t)) ||
        throw(ArgumentError("changed BDD cell seal"))
    op,source,want = t["replay"],t["cell"],report["cell"]
    for k in ("mode","state","step","cell_continuation","drive_boundary")
        isequal(get(op,k,nothing),get(report["replay"],k,nothing)) ||
            throw(ArgumentError("different BDD cell selection $k"))
    end
    for k in ("cell_continuation","drive_boundary","radial_order","depth")
        isequal(get(source,k,nothing),want[k]) || throw(ArgumentError("different BDD cell $k"))
    end
    index = get(source,"index",nothing)
    index isa Int && index>0 && (index==1 ? !haskey(source,"previous_sha256") :
        _bdd_transport_hash(get(source,"previous_sha256",nothing))) &&
        all(k->_bdd_transport_hash(get(source,k,nothing)),("input_sha256","state_sha256")) &&
        iszero(t["transfer"]["amount"]) || throw(ArgumentError("invalid BDD cell restart metadata"))
    spec,files = _bdd_cell_files(report),t["mode_files"]
    Set(keys(files))==Set(keys(spec))==Set(splitext(name)[1] for name in readdir(root) if endswith(name,".bin")) ||
        throw(ArgumentError("unexpected BDD cell arrays"))
    for (name,(T,shape)) in spec
        name in _BDD_TRANSPORT_ARRAYS || _bdd_replay_array(root,files,name,T,shape;load=false)
    end
    n,p,U = map(name->_bdd_replay_array(root,files,name,spec[name]...),_BDD_TRANSPORT_ARRAYS)
    want["index"] = Base.checked_add(index,1)
    want["previous_sha256"] = signature
    return (;n,p,U,cell_continuation=Symbol(source["cell_continuation"]),
        input_sha256=source["input_sha256"],state_sha256=source["state_sha256"])
end

function _bdd_cell_output!(report,root,q)
    cell = report["cell"]
    c,z = q.cell,q.restart
    String(q.cell_continuation)==cell["cell_continuation"] && z.cell_continuation===q.cell_continuation &&
        String(q.drive_boundary)==cell["drive_boundary"] && q.radial_order==cell["radial_order"] &&
        q.changed===:cell_continuation && q.physical_validation===:pending && c.depth==cell["depth"] &&
        iszero(q.transfer.amount) && isfinite(c.h_maximum) && isfinite(c.h_relative) &&
        z.n===q.fresh.n && z.p===q.fresh.p && z.U===q.fresh.U &&
        _bdd_transport_hash(z.input_sha256) && _bdd_transport_hash(z.state_sha256) ||
        error("unexpected BDD cell result")
    pad,n = report["rule"]["pad"],report["rule"]["length"]
    q.used.h==view(c.upper,:,:,c.depth+1:c.depth+n,:) &&
        q.data.Y==view(c.green,:,:,pad+1:pad+n,:) || error("inconsistent BDD cell centre")
    _bdd_replay_output!(report,root,q.used,q)
    files = report["mode_files"]
    for key in (:upper,:green,:h)
        name = "bdd_cell_"*String(key)
        files[name] = _equilibrium_binary(root,name,c[key])
    end
    spec = _bdd_cell_files(report)
    keys(files)==keys(spec) && all(name->files[name]["shape"]==collect(spec[name][2]) &&
        files[name]["element"]==string(spec[name][1]),keys(spec)) || error("incorrect BDD cell output axes")
    merge!(cell,_equilibrium_plain((;c.h_relative,c.h_maximum,z.input_sha256,z.state_sha256)))
    merge!(report,_equilibrium_plain((;q.complement,q.check,q.errors)))
    _equilibrium_publish(root,_bdd_cell_seal(report),"cell_seal.toml")
    report["cell_seal_sha256"] = _linked_file_digest(joinpath(root,"cell_seal.toml"))
    return nothing
end
