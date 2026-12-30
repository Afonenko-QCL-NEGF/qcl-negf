include("modular_phase_reference.jl")

# Идентичность этапа серии нельзя восстановить по одному напряжению или
# имени выходного каталога. Индекс и роль проверяются до выделения памяти.
function _phase_series_entry(cards,stage,r,digest,n)
    entry = get(cards,stage,nothing)
    entry isa AbstractDict && get(r,"series_stage",nothing)==stage &&
        get(r,"base",nothing)=="expanded.toml" && get(entry,"sha256",nothing)==digest ||
        throw(ArgumentError("changed phase series card $stage"))
    h = get(entry,"index",nothing)
    h isa Int && -1<=h<=136 && n isa Int && n>0 && iszero(n%64) ||
        throw(ArgumentError("invalid phase series axis"))
    prefix = h==0 ? "" : (h<0 ? "m" : "p")*lpad(string(abs(h)),2,'0')*"-"
    parents = h==0 ? ("Z"=>"","Zr"=>"Z") :
        ("F"=>"Z","Fr"=>prefix*"F","D2"=>prefix*"F","C0"=>prefix*"F",
         "H"=>prefix*"F","C"=>prefix*"C0","Hr"=>prefix*"H","Cr"=>prefix*"C")
    pos = findfirst(p->stage==prefix*first(p),parents)
    isnothing(pos) && throw(ArgumentError("invalid phase series stage $stage"))
    role,parent = parents[pos]
    from = role in ("Z","F","D2") ? "fresh" : "used"
    repeat = endswith(role,"r")
    shift = h*div(n,64)
    prepare = role=="Z" ? "thermal" : role in ("H","C") ? "transfer" : "none"
    free = role=="Z" ? 5 : role=="D2" ? 2 : role in ("H","C") ? 8 : 1
    length(entry)==7 && get(entry,"mV",nothing)===h*0.5734375 &&
        get(entry,"shift",nothing)===shift && get(r,"shift",nothing)===shift &&
        get(entry,"parent",nothing)==parent && get(entry,"from",nothing)==from &&
        get(entry,"repeat",nothing)===repeat && get(r,"prepare",nothing)==prepare &&
        get(r,"free",nothing)===free &&
        get(r["phase_rule"],"exchange",nothing)===(role=="C0" ? 0.01 : nothing) ||
        throw(ArgumentError("inconsistent phase series index or operation for $stage"))
    return (;parent,from,repeat)
end

function _phase_diagnostic_measure(t)
    p,c = t["passport"],t["configuration"]
    _modular_v843_140k(p) || return
    id = t["request"]["model"]
    family = first(id,2)
    family in ("S3","M6") || return
    n,m = _v843_phase_axes(family)
    op = t["operator"]
    rule = op["rule"]
    low = String[]
    c["energy_lo_min"] > -8 && push!(low,"energy_lo_min")
    c["energy_lo_max"] < 36 && push!(low,"energy_lo_max")
    c["lo_steps"] < n && push!(low,"lo_steps")
    get(op,"offgrid",1) < 3 && push!(low,"offgrid")
    length(rule["nodes"]) < m && push!(low,"midpoints")
    get(rule,"gamma_degree",0) < 7 && push!(low,"gamma_degree")
    get(op,"la_sampling","inherited")=="resolved" || push!(low,"la_sampling")
    c["rings"] < 4 && push!(low,"rings")
    c["kmax_nm_inv"] < .6 && push!(low,"kmax_nm_inv")
    c["bdd_periods"] < 9 && push!(low,"bdd_periods")
    sum(c["cells"]) < 11 && push!(low,"cells")
    c["angles"] < 64 && push!(low,"angles")
    get(c,"la_order",16) < 16 && push!(low,"la_order")
    get(c,"la_nangle",32) < 16 && push!(low,"la_nangle")
    get(c,"la_phase_limit",8.) > 8 && push!(low,"la_phase_limit")
    get(c,"la_vertex","cell")=="cell" || push!(low,"la_vertex")
    c["la_cutoff_meV"] < 19 && push!(low,"la_cutoff_meV")
    isempty(low) || @warn "Диагностическая мера V843 $id ниже профиля phases-140K.toml" fields=low
    return nothing
end

function _phase_series_plan(t,request)
    req = t["request"]
    haskey(req,"series_stage") || return _phase_diagnostic_measure(t)
    # Лабораторный вызов _phase_admission оценивает ресурсы до получения
    # родителя. Отметку даёт только публичная сверка всего маршрута.
    hasproperty(request,:series) && (t["series"] = request.series)
    p,c = t["passport"],t["configuration"]
    faces = [0.,4.4,10.65,11.74,18.39,20.67,29.15,30.06,36.16]
    mv = req["shift"] * (36.7 / p["lo_steps"])
    _modular_v843_140k(p) && p["lo_meV"]==36.7 &&
        p["spin"]==2 && p["sheet_cm2"]==3.25e10 && p["donor_center_nm"]==2.2 &&
        c["bdd_coordinates"] && c["rank"]==sum(c["cells"])==11 &&
        c["bdd_periods"]==9 && c["eta_meV"]==0 &&
        p["error_nm"]<=p["tolerance_nm"] && p["voltage_per_period_V"]==0 &&
        maximum(abs,p["faces_nm"][1 .+ [0;cumsum(c["cells"])]]-faces)<=p["tolerance_nm"] &&
        maximum(abs,p["interfaces_nm"]-faces[1:8])<=p["tolerance_nm"] &&
        t["shift"]==req["shift"]*req["offgrid"] &&
        isapprox(t["voltage"]*p["E0_eV"]*1e3,mv;rtol=1.e-12) ||
        throw(ArgumentError("phase series material or voltage differs from the V843 profile"))
    return nothing
end

function _phase_series_settings(plan,r,n)
    s = get(plan,"settings",nothing)
    counts = ("positive_flux_steps","transfer_steps","thermal_steps","thermal_history",
              "field_history","lo_steps","midpoints")
    s isa AbstractDict && length(s)==length(counts)+3 &&
        all(k->get(s,k,nothing) isa Int && s[k]>0,counts) &&
        get(s,"balance_flux",nothing) isa Bool &&
        _v843_phase_methods(get(s,"phase_la",nothing),get(s,"charge_method",nothing)) &&
        all(k->haskey(r,k),("history","steps","prepare","shift")) ||
        throw(ArgumentError("invalid phase series settings"))
    v = r["phase_rule"]
    m = length(v["nodes"])
    prep = r["prepare"]
    field = prep=="transfer"
    flux = field && s["balance_flux"] && 0<r["shift"]<=n ? s["positive_flux_steps"] : 0
    expected = prep=="thermal" ? s["thermal_steps"] : field ? s["transfer_steps"] : 0
    get(r,"seed_factor",1.)===1. ||
        throw(ArgumentError("V843 series requires the original 0.5 meV seed"))
    rule = _v843_phase_rule(m,s["phase_la"],s["charge_method"],expected,field,flux,haskey(v,"exchange"))
    get(s,"lo_steps",nothing)===n && get(s,"midpoints",nothing)===m &&
        r["steps"]===expected && r["history"]===(field ? s["field_history"] : s["thermal_history"]) &&
        get(r,"check_pairs",false)===true && get(r,"save_free",false)===true &&
        get(r,"blend",nothing)===.5 && get(r,"offgrid",nothing)===3 &&
        get(r,"la_sampling",nothing)=="resolved" && _modular_pair_identical(v,rule) ||
        throw(ArgumentError("phase series preparation or measure differs from index"))
    return nothing
end

function _phase_series(card,request)
    index = joinpath(dirname(card),"index.toml")
    marked = haskey(request.r,"series_stage")
    !marked && !ispath(index) && !islink(index) && return nothing
    isfile(index) && !islink(index) || throw(ArgumentError("missing phase series index"))
    plan = TOML.parsefile(index)
    cards = get(plan,"cards",nothing)
    stage = first(splitext(basename(card)))
    if !marked && cards isa AbstractDict && !haskey(cards,stage)
        return nothing
    end
    marked && cards isa AbstractDict && basename(card)==stage*".toml" &&
        get(plan,"schema",nothing)=="qcl-v843-phase-cards/v1" &&
        get(plan,"model",nothing)==request.r["model"] &&
        get(plan,"base_sha256",nothing)==request.input.digest ||
        throw(ArgumentError("invalid phase series manifest or missing series_stage"))
    n = request.input.cfg["lo_steps"]
    preview = get(plan,"preview",nothing)
    m = length(request.r["phase_rule"]["nodes"])
    id = plan["model"]
    get(plan,"series_version",nothing)===1 ||
        throw(ArgumentError("regenerate the V843 phase series index with series_version=1"))
    preview isa Bool && get(request.r,"offgrid",nothing)===3 &&
        (preview ? id in _V843_PREVIEW_MODELS && n==64 && m in (2,3,4) :
         id in ("S3","M6") && (n,m)==_v843_phase_axes(id)) ||
        throw(ArgumentError("phase series measure differs from the declared preview mode"))
    _v843_phase_base(request.input.cfg,n;expanded=true)
    _phase_series_settings(plan,request.r,n)
    profile = joinpath(dirname(card),"profile.toml")
    isfile(profile) && !islink(profile) || throw(ArgumentError("missing phase series profile"))
    bytes = read(profile)
    bytes2hex(sha256(bytes))==get(plan,"profile_sha256",nothing) ||
        throw(ArgumentError("changed phase series profile"))
    source = _v843_phase_profile(TOML.parse(String(bytes)))
    s = plan["settings"]
    all(k->isequal(source[k],s[k]),("positive_flux_steps","thermal_history","transfer_steps")) &&
        all(k->!haskey(source,k) || isequal(source[k],s[k]),("phase_la","charge_method","balance_flux")) &&
        (preview ? s["thermal_steps"]===224 && s["field_history"]===(startswith(plan["model"],"S") ? 16 : 20) :
         all(k->isequal(get(get(source,plan["model"],Dict()),k,nothing),s[k]),
             ("lo_steps","midpoints","thermal_steps","field_history"))) ||
        throw(ArgumentError("phase series index differs from profile"))
    route = _phase_series_entry(cards,stage,request.r,request.digest,n)
    # Список полей можно расширять. На старых этапах должны совпадать
    # сама карточка, её происхождение и фактические параметры всей серии.
    stamp = Dict(k=>plan[k] for k in ("profile_sha256","preview","settings"))
    return (;route...,cards,stage,n,plan,stamp)
end

function _phase_series_unchanged(request,restart,from,replay)
    hasproperty(request,:series) || return
    spec = _phase_series(request.card,request)
    _modular_pair_identical(spec.stamp,request.series) ||
        throw(ArgumentError("V843 phase profile changed during execution"))
    _phase_series_restart(request.card,request,restart,from,replay;spec)
    return nothing
end

function _phase_series_restart(card,request,restart,from,replay;spec=_phase_series(card,request))
    isnothing(spec) && return nothing
    (;parent,repeat,cards,stage,n) = spec
    isempty(parent)==isnothing(restart) && Symbol(spec.from)===from &&
        repeat == !isnothing(replay) ||
        throw(ArgumentError("phase series $stage requires parent '$parent', from=$(spec.from), repeat=$repeat"))
    isempty(parent) && return nothing
    root,hash = restart
    summary = joinpath(root,"summary.toml")
    input = joinpath(dirname(card),parent*".toml")
    isdir(root) && !islink(root) && isfile(summary) && !islink(summary) &&
        isfile(input) && !islink(input) && _linked_file_digest(summary)==hash ||
        throw(ArgumentError("missing or changed phase series parent $parent"))
    old = TOML.parsefile(summary)
    bytes = read(input)
    digest = bytes2hex(sha256(bytes))
    r = TOML.parse(String(bytes))
    _modular_pair_identical(get(old,"series",nothing),spec.stamp) ||
        throw(ArgumentError("changed phase series parent profile"))
    get(old,"input_sha256",nothing)==digest && isequal(get(old,"request",nothing),r) &&
        get(r,"model",nothing)==request.r["model"] ||
        throw(ArgumentError("wrong phase series parent for $stage, expected $parent"))
    prior = _phase_series_entry(cards,parent,r,digest,n)
    _phase_series_settings(spec.plan,r,n)
    get(old,"restart_mode",nothing)==(isempty(prior.parent) ? nothing : prior.from) &&
        get(get(old,"exchange",Dict()),"fraction",nothing)===get(r["phase_rule"],"exchange",nothing) &&
        length(get(old,"checks",()))==r["free"] &&
        haskey(old,"replay")==prior.repeat ||
        throw(ArgumentError("inconsistent phase series parent operation $parent"))
    if repeat && replay!==:last
        length(replay)==1 && only(replay)==(root,hash,length(old["checks"])) ||
            throw(ArgumentError("phase series requires replay of the last parent step"))
    end
    return nothing
end
