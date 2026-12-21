# В карточке задана исходная разбивка. Число дочерних ячеек становится
# известно после разрешения устройства. Второй допуск использует этот размер.
function _bdd_refinement(cfg)
    v = get(cfg,"bdd_refinement",nothing)
    isnothing(v) && return nothing
    names = ("uniform_levels","interface_levels","donor_levels")
    v isa AbstractDict && all(k->k=="max_cells" || k in names,keys(v)) &&
        get(v,"max_cells",nothing) isa Int && sum(big,cfg["cells"])<=v["max_cells"] &&
        all(k->get(v,k,0) isa Int && 0<=get(v,k,0)<=60,names) &&
        any(k->get(v,k,0)>0,names) || throw(ArgumentError("invalid or empty bdd_refinement"))
    return (;max_cells=v["max_cells"],uniform_levels=get(v,"uniform_levels",0),
        interface_levels=get(v,"interface_levels",0),donor_levels=get(v,"donor_levels",0))
end

function _bdd_resolved_input(input,point)
    isnothing(point.refinement) && return input
    cfg = copy(input.cfg)
    cfg["cells"] = point.n.spatial_layer_cells
    return (;input...,cfg,nz=big(point.n.N_z))
end

_bdd_inelastic_base(scatter) = ScatteringOptions(;LO=scatter.LO,acoustic=false,
    impurity=scatter.impurity,IFR=scatter.IFR,alloy=scatter.alloy)

function _bdd_quadrature_plan(cfg,point,a,workers)
    table = get(cfg,"bdd_quadrature",nothing)
    isnothing(table) && return nothing
    table isa AbstractDict && all(k->k in ("atol","rtol","max_depth","impurity_order",
        "controls"),keys(table)) || throw(ArgumentError("invalid bdd_quadrature"))
    raw = get(table,"controls",Dict())
    raw isa AbstractDict && all(v->v isa AbstractDict,values(raw)) ||
        throw(ArgumentError("expected per-axis quadrature tables"))
    options = (;(Symbol(k)=>v for (k,v) in table if k!="controls")...)
    if haskey(cfg,"ifr_vertex")
        options = (;options...,ifr_vertex=Symbol(cfg["ifr_vertex"]))
    end
    controls = (;(Symbol(k)=>(;(Symbol(name)=>x for (name,x) in v)...) for (k,v) in raw)...)
    plan = LinkedCore.linked_bdd_quadrature_plan(point.p,point.s,point.g,
        _bdd_inelastic_base(point.scatter);rank=cfg["rank"],cutoff=a.cutoff_meV*u"meV",
        vertex=Symbol(a.vertex),a.nangle,a.order,a.phase_limit,workers,
        roughness=Symbol(cfg["roughness"]),lo_longitudinal=point.quadrature.lo_longitudinal,
        impurity_radial=Symbol(get(cfg,"impurity_radial","node")),grid=Symbol(cfg["matsubara_grid"]),
        controls,options...,_bdd_impurity_options(cfg)...)
    get(plan.options,:impurity_model,:single_2d)===Symbol(get(cfg,"impurity_model","single_2d")) &&
        get(plan.axes,:impurity_debye_nm_inv,nothing)===get(point.witness,"impurity_debye_nm_inv",nothing) ||
        throw(ArgumentError("changed impurity model in BDD quadrature plan"))
    get(plan.options,:ifr_vertex,:amplitude)===Symbol(get(cfg,"ifr_vertex","amplitude")) ||
        throw(ArgumentError("changed IFR vertex in BDD quadrature plan"))
    return plan
end

# Исчерпание порядка — завершённый диагностический исход. Не выдаём
# непроверенные операторы за начальное состояние для шагов Мацубары.
function _bdd_quadrature_stop!(report)
    report["construction_converged"] = report["discrete_stationary"] = false
    m = report["matsubara"] = Dict{String,Any}("status"=>"quadrature_unresolved",
        "history"=>Any[],"free_count"=>0)
    cfg = report["configuration"]
    haskey(cfg,"field_steps") || return
    b = m["continuation"] = Dict{String,Any}(_BDD_CONTINUATION_RULES...,
        "stride"=>cfg["field_stride"],"resume"=>false,"free_count"=>0,
        "checkpoint"=>false,"status"=>"blocked_quadrature","physical_validation"=>"pending")
    b["screen"] = _bdd_screen(b)
end
