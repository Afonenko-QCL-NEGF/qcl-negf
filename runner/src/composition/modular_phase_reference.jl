# Единый контракт для генератора на стандартной библиотеке Julia и для
# Runner. Равное число узлов не делает шаги LO и фазы взаимозаменяемыми.
const _V843_S_MODELS = ("S3","S4","S5")
const _V843_M_MODELS = ("M6","M7","M8")
const _V843_IV_MODELS = (_V843_S_MODELS..., _V843_M_MODELS...)
const _V843_PREVIEW_MODELS = (_V843_IV_MODELS...,
    "S3IIAngle","S3IIArea","S3IIPairs","M6IIAngle","M6IIArea","M6IIPairs")

# Наследуются оси и бюджет подготовки. Модель, её нуль и источники
# остаются собственными. Варианты примесей II доступны только в обзоре.
function _v843_phase_family(id)
    id in _V843_S_MODELS && return "S3"
    id in _V843_M_MODELS && return "M6"
    throw(ArgumentError("no named V843 phase measure for $id"))
end
_v843_phase_axes(id) = _v843_phase_family(id)=="S3" ? (192,12) : (256,9)
_modular_v843_140k(p) = get(p,"device",nothing)=="dupont-v843" &&
    get(p,"lattice_K",nothing)==get(p,"lo_K",nothing)==140

_v843_phase_methods(la,method) = la in ("aligned","overlap") &&
    method in ("legacy","anderson","metric","constrained","krylov","drift_krylov","filling") &&
    (la=="aligned" || !(method in ("krylov","drift_krylov","filling")))

# Набор ключей фиксирован только у именованной серии. В частности,
# дополнительный number_transfer меняет способ коррекции числа.
function _v843_phase_rule(m,la,method,steps,transfer,flux,swap)
    rule = Dict{String,Any}("nodes"=>[(j-.5)/m-.5 for j in 1:m],"weights"=>fill(1.0/m,m),
        "transfer"=>"resolved","phase_la"=>la,"gamma_degree"=>7,
        "real_history"=>steps>0,"regularize"=>transfer,"flux_steps"=>flux,
        "reduce_la"=>steps>0,"grouped_free_la"=>true)
    swap && (rule["exchange"]=.01)
    if transfer
        rule["charge_method"] = method
        method=="metric" && (rule["number_metric"]=true)
    end
    return rule
end

function _v843_profile_keys(c,section,required,optional=())
    c isa AbstractDict || throw(ArgumentError("expected a table for $section"))
    for k in keys(c)
        k in required || k in optional || throw(ArgumentError("unknown $section key: $k"))
    end
    for k in required
        haskey(c,k) || throw(ArgumentError("missing $section key: $k"))
    end
end

function _v843_phase_profile(c)
    counts = ("energy_lo_min","energy_lo_max","offgrid","gamma_degree","thermal_history",
              "thermal_free","transfer_steps","field_free","positive_flux_steps")
    _v843_profile_keys(c,"profile",("schema","base","points","unit_mV","exchange","S3","M6",counts...),
                 ("phase_la","charge_method","balance_flux"))
    all(k->c[k] isa Int,counts) && c["thermal_history"] in 2:24 &&
        c["schema"]=="qcl-v843-phase-profile/v1" && c["base"]=="modular-140K.toml" &&
        c["points"]==[0,-1,1,27,35] && all(x->x isa Int,c["points"]) &&
        c["unit_mV"]==0.5734375 && (c["energy_lo_min"],c["energy_lo_max"])==(-8,36) &&
        c["offgrid"]==3 && c["gamma_degree"]==7 && c["exchange"]==.01 &&
        c["thermal_free"]==5 && c["field_free"]==8 &&
        0<c["positive_flux_steps"]<c["transfer_steps"]<=1050-c["field_free"]-2 ||
        throw(ArgumentError("inconsistent diagnostic profile"))
    _v843_phase_methods(get(c,"phase_la","aligned"),get(c,"charge_method","legacy")) &&
        get(c,"balance_flux",true) isa Bool || throw(ArgumentError("invalid profile options"))
    for id in ("S3","M6")
        m = c[id]
        _v843_profile_keys(m,id,("lo_steps","midpoints","thermal_steps","field_history"))
        all(x->x isa Int && x>0,values(m)) &&
            (m["lo_steps"],m["midpoints"])==_v843_phase_axes(id) &&
            m["thermal_steps"] in 1:1045 &&
            m["field_history"] in 2:24 || throw(ArgumentError("invalid measure or budget for $id"))
    end
    return c
end

# Базовый шаблон даёт 64 шага. В expanded.toml значение и верхний
# край уже заменены на выбранные при подготовке серии.
function _v843_phase_base(c,n;expanded)
    cells = get(c,"cells",nothing)
    edges = get(c,"gauss_edges",nothing)
    orders = get(c,"gauss_orders",nothing)
    get(c,"study",nothing)=="zero-140K.yaml" && get(c,"bdd_coordinates",false)===true &&
        get(c,"rank",nothing)===11 && get(c,"bdd_periods",nothing)===9 &&
        cells isa AbstractVector && all(x->x isa Int,cells) && cells==[1,2,1,1,1,2,1,2] &&
        all(k->get(c,k,nothing) isa Union{Int,Float64} && iszero(c[k]),("eta_meV","phase")) &&
        get(c,"energy_lo_min",nothing)===-8 && (!expanded || get(c,"energy_lo_max",nothing)===36) &&
        get(c,"lo_steps",nothing)===n && get(c,"seed_meV",nothing)===.5 ||
        throw(ArgumentError("V843 series requires the declared BDD grid, energy window and 0.5 meV seed"))
    get(c,"kmax_nm_inv",nothing)==0.6 &&
        edges==[0.,(1/6)^2,0.25,(5/6)^2,1.] && all(v->v isa Union{Int,Float64},edges) &&
        orders isa AbstractVector && length(orders)==4 && all(v->v isa Int && v>=1,orders) &&
        get(c,"rings",nothing) isa Int && sum(big,orders)==c["rings"] ||
        throw(ArgumentError("V843 series requires four Gauss panels up to 0.6 nm^-1"))
    all(k->get(c,k,nothing) isa Int && c[k]>=16,("la_nangle","la_order")) &&
        get(c,"angles",nothing) isa Int && c["angles"]>=64 &&
        get(c,"la_vertex",nothing)=="cell" &&
        get(c,"la_phase_limit",nothing) isa Union{Int,Float64} && 0<c["la_phase_limit"]<=8 &&
        get(c,"la_cutoff_meV",nothing) isa Union{Int,Float64} && 19<=c["la_cutoff_meV"]<Inf ||
        throw(ArgumentError("V843 series scattering resolution below profile"))
    return nothing
end
