# Проекторы центрального периода у двух цепей могут различаться в раме
# Ванье. У внешних интегралов фиксированной цепи всегда свой проектор.
const _MODULAR_FIELD_MASSES = ("projector","node","inner","reference_projector",
    "reference_inner","reference_left","reference_right")

function _modular_field_mass_witness(root,q,r,order;near=false)
    function integrate(name,n,bound=nothing)
        data = LinkedCore.linked_modular_field_mass(q,r;inside=n,outside=n,bound,
            reference=true,continuation=:auto,near)
        area = mkdir(joinpath(root,name))
        fileset = Dict{String,Any}()
        fixed = data.reference
        blocks = (;data.projector,data.node,data.inner,reference_projector=fixed.projector,
            reference_inner=fixed.inner,reference_left=fixed.left,reference_right=fixed.right)
        if near
            blocks = (;blocks...,near_left=data.near.left,near_right=data.near.right)
        end
        for (key,A) in pairs(blocks)
            all(isfinite,A) || error("nonfinite modular field mass $key")
            fileset[String(key)] = _equilibrium_binary(area,String(key),
                A isa Array{ComplexF64} ? A : ComplexF64.(A))
        end
        return _equilibrium_plain((;data.metrics,data.by_ring,data.bands,fileset))
    end
    low = integrate("low",order)
    high = integrate("high",2order,low["metrics"]["reference"]["bound"])
    return Dict("low"=>low,"high"=>high)
end

# При смене поля берём шаг и длины осей от проверяемой карточки,
# а знак сдвига, число представителей и начало полосы от родителя.
function _modular_field_mass_bands(ne,shift,periods)
    d = abs(shift)
    cut = rem(ne,d)
    lanes = iszero(cut) ? (1:d,) : (1:cut,cut+1:d)
    return map(lanes) do lane
        r = first(lane)
        count = fld(ne-r,d)+1
        first_centre = -fld(count,2)
        origin = r+(shift<0 ? (count-1)*d : 0)-first_centre*shift
        (;first=r,last=last(lane),origin,count,first_centre,last_centre=first_centre+count-1,
            periods=count+periods-1)
    end
end

function _modular_field_mass_files(area,files,plan,near)
    names = near ? (_MODULAR_FIELD_MASSES...,"near_left","near_right") : _MODULAR_FIELD_MASSES
    isdir(area) && !islink(area) && files isa AbstractDict && keys(files)==Set(names) &&
        Set(readdir(area))==Set(k*".bin" for k in names) ||
        throw(ArgumentError("invalid modular field mass fileset"))
    for k in names
        meta = files[k]
        projector = endswith(k,"projector")
        dims = projector ? [plan.nz,plan.nz] : [plan.nz,plan.nz,plan.nk]
        path = joinpath(area,k*".bin")
        meta isa AbstractDict && keys(meta)==Set(("shape","element","sha256")) &&
            meta["shape"] isa AbstractVector && all(x->x isa Int,meta["shape"]) &&
            meta["shape"]==dims && meta["element"]=="ComplexF64" && isfile(path) &&
            !islink(path) && filesize(path)==16prod(big,dims) ||
            throw(ArgumentError("invalid modular field mass file $k"))
        A = read!(path,Array{ComplexF64}(undef,Tuple(dims)))
        bytes2hex(sha256(reinterpret(UInt8,vec(A))))==meta["sha256"] && all(isfinite,A) &&
            (!projector || 0<norm(A)<Inf) || throw(ArgumentError("modified modular field mass $k"))
    end
end

function _modular_field_mass_rows(level,nk,extent)
    rows = level["by_ring"]
    metrics = level["metrics"]
    fixed = metrics["reference"]
    rows isa AbstractVector && length(rows)==nk && fixed["enabled"]===true ||
        throw(ArgumentError("invalid modular field mass rings"))
    for (k,row) in enumerate(rows)
        row["k"]===k && row["reference"]["enabled"]===true && row["reference"]["radius"]>=extent ||
            throw(ArgumentError("invalid modular field mass ring $k"))
    end
    for (s,data,fields) in ((metrics,rows,("window","node_inner","piece_error","mismatch","sigma_error","dyson")),
            (fixed,[r["reference"] for r in rows],("window","closure","inner_difference","dyson","radius")))
        for key in (fields...,"minimum_psd")
            all(x->x[key] isa Float64 && isfinite(x[key]) && (key=="minimum_psd" || x[key]>=0),data) ||
                throw(ArgumentError("invalid modular field mass $key"))
            extreme = key=="minimum_psd" ? minimum : maximum
            s[key]===extreme(x->x[key],data) || throw(ArgumentError("modular field mass aggregate $key"))
        end
    end
    bound = fixed["bound"]
    bound isa Float64 && fixed["radius"]<bound<Inf && bound==2fixed["radius"] ||
        throw(ArgumentError("invalid modular field mass external bound"))
    return bound
end

# Ближние полосы учитываются только на существующих внешних периодах.
# Число периодов проверяем для старого сдвига, даже при смене полярности.
function _modular_check_near(level,near,shift,h,voltage)
    m,rows = level["metrics"],level["by_ring"]
    haskey(m,"near")==near && all(r->haskey(r,"near")==near,rows) ||
        throw(ArgumentError("missing or unexpected near-strip diagnostics"))
    near || return
    a = m["near"]
    labels = ("minimum_psd","left_norm","right_norm","extended_window")
    a isa AbstractDict && keys(a)==Set(("lo","hi","periods","cells","variation",labels...)) &&
        a["cells"]===h*abs(shift) && a["periods"]===h &&
        a["lo"]===m["lo"]-h*abs(voltage) && a["hi"]===m["hi"]+h*abs(voltage) &&
        a["variation"] isa Float64 && 0<=a["variation"]<Inf ||
        throw(ArgumentError("invalid near-strip boundaries"))
    for r in rows
        x = r["near"]
        x isa AbstractDict && keys(x)==Set(("left_trace","right_trace",labels...)) &&
            all(v->v isa Float64 && isfinite(v),values(x)) &&
            all(k->x[k]>=0,("left_norm","right_norm","extended_window")) ||
            throw(ArgumentError("invalid near-strip ring diagnostics"))
    end
    for key in labels
        extreme = key=="minimum_psd" ? minimum : maximum
        a[key]===extreme(r->r["near"][key],rows) ||
            throw(ArgumentError("inconsistent near-strip aggregate $key"))
    end
end

function _modular_check_field_mass(root,t,plan,levels,order)
    (;nz,ne,nk,periods,step) = plan
    shift,req,op,source = t["shift"],t["request"],t["operator"],t["plan"]
    shift isa Int && -ne<shift<ne && !iszero(shift) && req["shift"]===shift &&
        get(req,"dispersion","causal")==op["dispersion"]=="causal" && op["quadrature"]=="centres" &&
        op["periods"]===periods && !haskey(t["metrics"],"kms") ||
        throw(ArgumentError("invalid modular field mass operator"))
    d = abs(shift)
    counts = unique([fld(ne,d),cld(ne,d)])
    expected = (;nz,ne,nk,shift,periods,step,voltage=shift*step,classes=d,pad=(periods÷2)*d)
    all(source[String(k)]===v for (k,v) in pairs(expected)) && source["lengths"] isa AbstractVector &&
        all(x->x isa Int,source["lengths"]) && source["lengths"]==counts ||
        throw(ArgumentError("invalid modular field mass parent plan"))
    a = t["axes"]
    en = a["en"]
    en isa AbstractVector && length(en)==ne && all(x->x isa Float64 && isfinite(x),en) &&
        a["step"]===step && a["nz"]===nz && a["ne"]===ne && a["nk"]===nk &&
        all(>(0),diff(en)) && maximum(abs,diff(en).-step)<=128eps(Float64)*max(maximum(abs,en),step) ||
        throw(ArgumentError("invalid modular field mass energy grid"))
    lo = first(en)-step/2
    hi = lo+ne*step
    bands = _modular_field_mass_bands(ne,shift,periods)
    extent = max(abs(lo),abs(hi))+(periods÷2)*abs(t["voltage"])
    near = haskey(req,"mass_near")
    if near
        cost = LinkedCore.linked_modular_field_near_plan(nz,nk,periods÷2,t["environment"]["julia_threads"])
        isequal(source["mass_near"],_equilibrium_plain(cost)) ||
            throw(ArgumentError("invalid near-strip resource plan"))
    end
    for (name,n) in (("low",order),("high",2order))
        level = levels[name]
        level isa AbstractDict && keys(level)==Set(("metrics","by_ring","bands","fileset")) ||
            throw(ArgumentError("invalid modular field mass level $name"))
        m = level["metrics"]
        rows = level["bands"]
        m["domain"]=="shared_inner" && m["full_sum_rule"]===false &&
            m["inside"]===n && m["outside"]===n && m["lo"]===lo && m["hi"]===hi &&
            m["reference"]["periods"]===periods && m["slots"]===min(nk,t["environment"]["julia_threads"]) &&
            m["required_bytes"] isa Int && t["storage"]["required_bytes"]<m["required_bytes"]<=
                t["environment"]["additional_safe_bytes"] &&
            rows isa AbstractVector && length(rows)==length(bands) ||
            throw(ArgumentError("invalid modular field mass plan $name"))
        for (row,b) in zip(rows,bands)
            all(row[String(k)]===v for (k,v) in pairs(b)) && row["points"] isa Int &&
                row["points"]>0 && row["method"] in ("fft","direct") ||
                throw(ArgumentError("invalid modular field mass band $name"))
        end
        bound = _modular_field_mass_rows(level,nk,extent)
        isfinite(bound/step) && bound===levels["low"]["metrics"]["reference"]["bound"] &&
            m["points"]===sum(r->r["points"],rows) && m["reference"]["points"] isa Int &&
            m["reference"]["points"]>0 && m["reference"]["method"] in ("fft","direct") ||
            throw(ArgumentError("inconsistent modular field mass orders"))
        _modular_check_near(level,near,shift,periods÷2,t["voltage"])
        _modular_field_mass_files(joinpath(root,name),level["fileset"],plan,near)
    end
    return nothing
end
