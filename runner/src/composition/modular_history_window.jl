# В файле столбцы записаны от старейшего к последнему. На диске только
# длинные пробы. Остальные части окна восстанавливаются из журнала.
function _modular_write_window!(directory,report,w,parent)
    spec = report["plan"]["history_window"]
    req = report["request"]
    method = get(req,"anderson","fixed")
    compact = get(req,"accelerator","none")=="diagonal"
    packed = spec["packed"]
    count = min(w.completed,req["history"])
    source = !isnothing(parent) && parent.from===:history ? parent.t : nothing
    inherited = isnothing(source) ? 0 : length(source["preparation"])
    discarded = isnothing(source) ? 0 : source["history_window"]["discarded"]+length(source["checks"])
    files = Dict{String,Any}()
    area = mkdir(joinpath(directory,"history"))
    for name in (:residual,:trial)
        group = w[name]
        length(group)==count || error("unexpected Anderson column count")
        path = joinpath(area,String(name)*".bin")
        open(path,"w") do io
            for v in group
                v isa Vector{ComplexF64} && length(v)==packed && all(isfinite,v) ||
                    error("invalid Anderson vector")
                write(io,v)==16packed || error("truncated Anderson vector")
            end
        end
        files[String(name)] = Dict("sha256"=>_linked_file_digest(path),"shape"=>[packed,count],
            "element"=>"ComplexF64")
    end
    report["history_window"] = _equilibrium_plain((;schema="qcl-modular-history/v1",method,compact,
        packed,w.completed,inherited,discarded,w.scale,files))
    return nothing
end

function _modular_window_file(area,key,files,packed,m)
    path = joinpath(area,key*".bin")
    meta = files[key]
    keys(meta)==Set(("element","shape","sha256")) && meta["shape"] isa Vector &&
        all(x->x isa Int,meta["shape"]) && meta["shape"]==[packed,m] &&
        meta["element"]=="ComplexF64" && isfile(path) && !islink(path) &&
        filesize(path)==16big(packed)*m && _linked_file_digest(path)==meta["sha256"] ||
        throw(ArgumentError("invalid Anderson $key file"))
    return nothing
end

function _modular_check_window(directory,t)
    try
        _modular_window_metadata(directory,t)
    catch e
        e isa Union{KeyError,BoundsError,DimensionMismatch,InexactError,TypeError,MethodError} || rethrow()
        throw(ArgumentError("malformed Anderson checkpoint"))
    end
end

function _modular_window_row(row,it,i,h)
    mix = row["mixing"]
    c,b = mix["coeff"],mix["peak"]
    row["step"]===i && row["mode"]==it["prepare"] &&
        row["mu"] isa Float64 && isfinite(row["mu"]) &&
        c isa Vector && length(c)==min(i,h) && all(x->x isa Float64 && isfinite(x),c) &&
        b isa Float64 && 0<b<Inf && abs(sum(c)-1.)<=8length(c)*eps(Float64)*sum(abs,c) || return false
    failed = haskey(mix,"failure")
    failed && (haskey(mix,"joint") || mix["failure"]!==true || b!=1.) && return false
    return (failed || b>50.) ? (all(iszero,c[1:end-1]) && last(c)==1.) : maximum(abs,c)==b
end

function _modular_window_metadata(directory,t)
    req,plan = t["request"],t["plan"]
    area = joinpath(directory,"history")
    enabled = haskey(req,"save_history")
    resumed = get(t,"restart_mode","")=="history"
    enabled==haskey(plan,"history_window")==haskey(t,"history_window")==(ispath(area) || islink(area)) &&
        (enabled || !resumed) || throw(ArgumentError("missing or unexpected Anderson checkpoint"))
    enabled || return nothing
    h,it,w = req["history"],t["iteration"],t["history_window"]
    a = t["axes"]
    method = get(req,"anderson","fixed")
    compact = get(req,"accelerator","none")=="diagonal"
    steps,free = req["steps"],get(req,"free",1)
    prep,checks = t["preparation"],t["checks"]
    req["save_history"]===true && !haskey(it,"save_history") &&
        steps isa Int && 1<=steps<=1049 && free isa Int && 1<=free<=1050-steps &&
        1<=length(prep)<=steps && free===length(checks) && t["steps"]===length(prep)+free &&
        steps===it["steps"] && it["free"]===free && (free==1 || get(req,"save_free",false)===true) &&
        req["prepare"]==it["prepare"] && it["prepare"] in ("thermal","transfer","charge","damped") &&
        method in ("fixed","joint","joint_floor") && h isa Int && 2<=h<=24 &&
        h===plan["history"]===t["storage"]["history"] &&
        all(k->a[k]===plan[k],("nz","ne","nk")) &&
        it["blend"]===Float64(get(req,"blend",0.5)) && 0<it["blend"]<=1 &&
        it["check_pairs"]===get(req,"check_pairs",true) && it["check_pairs"] isa Bool &&
        get(it,"accelerator","none")==get(req,"accelerator","none") &&
        last(prep)["mu"]===t["mu"] && all(i->_modular_window_row(prep[i],it,i,h),eachindex(prep)) &&
        all(i->checks[i]["step"]===length(prep)+i && checks[i]["mode"]=="free" &&
            checks[i]["mu"]===t["mu"],eachindex(checks)) ||
        throw(ArgumentError("inconsistent Anderson history and step counts"))
    for (i,row) in enumerate(prep)
        ready = _modular_window_ready(row)
        (i==length(prep))==(ready || i==steps) ||
            throw(ArgumentError("inconsistent Anderson stopping rule"))
    end
    cost = LinkedCore.linked_modular_window_plan(a["nz"],a["ne"],a["nk"],h,steps,compact)
    memory = big(t["storage"]["required_bytes"])+cost.extra_bytes
    for part in ("anderson","cell","radial")
        haskey(plan,part) && (memory+=plan[part]["extra_bytes"])
    end
    isequal(_equilibrium_plain(cost),plan["history_window"]) &&
        t["environment"]["required_memory_bytes"]>=plan["required_bytes"]>=memory &&
        t["environment"]["required_disk_bytes"]>=cost.disk_bytes ||
        throw(ArgumentError("inconsistent Anderson storage plan"))
    keys(w)==Set(("schema","method","compact","packed","completed","inherited","discarded","scale","files")) &&
        w["schema"]=="qcl-modular-history/v1" && w["method"]==method && w["compact"]===compact &&
        w["packed"]===cost.packed && w["completed"]===length(prep) &&
        w["inherited"] isa Int && 0<=w["inherited"]<w["completed"] &&
        w["discarded"] isa Int && 0<=w["discarded"]<=1050-steps-free &&
        (w["inherited"]>0)==resumed==(w["discarded"]>0) &&
        (!resumed || (haskey(t,"previous_sha256") && !haskey(req,"start_fraction"))) &&
        w["scale"] isa Vector && length(w["scale"])==(method=="fixed" ? 5 : 0) &&
        all(x->x isa Float64 && 0<x<Inf,w["scale"]) ||
        throw(ArgumentError("changed Anderson history header"))
    files = w["files"]
    keys(files)==Set(("residual","trial")) && isdir(area) && !islink(area) &&
        Set(readdir(area))==Set(("residual.bin","trial.bin")) ||
        throw(ArgumentError("unexpected Anderson window contents"))
    for key in ("residual","trial")
        _modular_window_file(area,key,files,cost.packed,min(w["completed"],h))
    end
    return nothing
end

# Изменение геометрии, входных параметров, ядра, способа решения или
# напряжения начинает новую историю. Свободные действия являются отдельными
# проверками. Суммарная стоимость не обнуляется при делении подготовки.
function _modular_window_link(t,report)
    old,r = t["request"],report["request"]
    stripped(v) = filter(p->first(p) ∉ ("steps","free","save_free","offset","start_fraction"),v)
    haskey(t,"history_window") && get(r,"save_history",false)===true && !haskey(r,"start_fraction") &&
        t["shift"]===report["shift"] && isequal(stripped(old),stripped(r)) &&
        length(t["preparation"])==t["iteration"]["steps"]<r["steps"] &&
        t["history_window"]["discarded"]+length(t["checks"])+r["steps"]+get(r,"free",1)<=1050 ||
        throw(ArgumentError("incompatible Anderson continuation, changed controls or exhausted budget"))
    _modular_window_ready(last(t["preparation"])) &&
        throw(ArgumentError("the saved preparation already reached its stopping criterion"))
    return nothing
end

function _modular_window_ready(row)
    m = row["metrics"]
    keys_needed = ("wn","wp","width","dU","rP","I")
    all(k->get(m,k,nothing) isa Float64 && isfinite(m[k]),keys_needed) &&
        get(m,"dmu",0.) isa Float64 && isfinite(get(m,"dmu",0.)) ||
        throw(ArgumentError("invalid Anderson convergence record"))
    metrics = (;(Symbol(k)=>m[k] for k in keys_needed)...,dmu=get(m,"dmu",0.))
    return LinkedCore._modular_preready(metrics) &&
        (!haskey(row,"cell") || row["cell"]["reason"]=="consistent") &&
        (!haskey(row,"radial") || isempty(row["radial"]["gates"]))
end

function _modular_resume_window(parent)
    (isnothing(parent) || parent.from!==:history) && return nothing
    (;t,summary,digest,directory) = parent
    w = t["history_window"]
    completed = w["completed"]
    m = min(t["request"]["history"],completed)
    packed = w["packed"]
    function columns(key)
        file = joinpath(directory,"history",key*".bin")
        isfile(file) && !islink(file) && filesize(file)==16big(packed)*m ||
            throw(ArgumentError("changed Anderson file $key"))
        ctx = SHA.SHA2_256_CTX()
        out = open(file,"r") do io
            cols = Vector{ComplexF64}[]
            for _ in 1:m
                v = read!(io,Vector{ComplexF64}(undef,packed))
                SHA.update!(ctx,reinterpret(UInt8,v))
                push!(cols,v)
            end
            eof(io) || throw(ArgumentError("trailing bytes in Anderson file $key"))
            cols
        end
        bytes2hex(SHA.digest!(ctx))==w["files"][key]["sha256"] ||
            throw(ArgumentError("changed Anderson digest for $key"))
        return out
    end
    residual = columns("residual")
    trial = columns("trial")
    rows = @view t["preparation"][end-m+1:end]
    scale = Vector{Float64}(w["scale"])
    coeff = Vector{Float64}(last(rows)["mixing"]["coeff"])
    dU,profile,number = Vector{Float64}[],Vector{Float64}[],Float64[]
    if w["method"]!="fixed"
        for row in rows
            j = row["mixing"]["joint"]
            push!(dU,Vector{Float64}(j["dU"]))
            push!(profile,Vector{Float64}(j["profile"]))
            push!(number,j["number"])
        end
    end
    _linked_file_digest(summary)==digest || throw(ArgumentError("changed Anderson summary"))
    return (;completed,residual,trial,scale,dU,profile,number,coeff)
end
