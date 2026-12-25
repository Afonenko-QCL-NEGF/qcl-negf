# План хранит правило для μ, а отчёт — фактические узлы. Не подставляем
# оценку μ из предыдущего запуска при проверке новой карточки.
const _BDD_LAYOUT_SCHEMA = "qcl-negf-bdd-layout/v3"

function _bdd_digest(record)
    text = sprint(io->TOML.print(io,record;sorted=true))
    return bytes2hex(sha256(text))
end

function _bdd_layout(input,point,report)
    cfg,p = input.cfg,report["passport"]
    a = input.acoustic
    method = input.quadrature.lo_longitudinal
    axes = LinkedCore.linked_bdd_axes(point.p,point.s,point.g;
        grid=Symbol(cfg["matsubara_grid"]),cutoff=a.cutoff_meV*u"meV",
        a.order,a.nangle,a.phase_limit,vertex=Symbol(a.vertex),longitudinal=method,
        impurity=Symbol(get(cfg,"impurity_radial","node")),periods=cfg["bdd_periods"],
        stride=get(cfg,"field_stride",0),_bdd_contour_options(cfg)...)
    if 1 in get(cfg,"gauss_orders",())
        # Грани панели с несколькими узлами и грани ячеек меры различны.
        cutoff = cfg["kmax_nm_inv"] * (point.s.L₀_m*1e9)
        k = (;axes.k...,panel_edges_t=cutoff^2 .* cfg["gauss_edges"],
            orders=cfg["gauss_orders"],faces_t=4π .* [0.;cumsum(axes.k.weights)])
        axes = (;axes...,k,k_prime=deepcopy(k))
    end
    if haskey(cfg,"bdd_radial_order") && !hasproperty(axes.k,:faces_t)
        k = (;axes.k...,faces_t=4π .* [0.;cumsum(axes.k.weights)])
        axes = (;axes...,k,k_prime=deepcopy(k))
    end
    dim = report["dimensions"]
    rows = Dict{String,Any}()
    function row(name,requested,derived,applied,unit,stage,reason;source="card")
        rows[name] = (;requested,derived,applied,unit,source,stage,reason)
    end
    for (key,value,stage) in (("cells",p["cells"],"geometry"),
            ("rings",length(axes.k.nodes),"radial"),("angles",length(axes.angular.nodes),"scattering"),
            ("rank",dim["rank"],"projection"),("interface_count",dim["interface_count"],"projection"),
            ("periods",dim["window_cells"]÷dim["cells"],"window"),
            ("modes",dim["window_modes"]÷cfg["periods"],"window"),
            ("bdd_periods",axes.periods,"chain"),("lo_steps",axes.energy.lo_steps,"energy"),
            ("la_nangle",axes.la.nangle,"LA"),("la_order",axes.la.order,"LA"))
        refined = key=="cells" && !isnothing(point.refinement)
        requested = refined ? input.requested["cells"] : get(cfg,key,value)
        row(key,requested,value,value,"count",stage,refined ? "nested_bisection" : "direct";
            source=haskey(input.requested,key) ? "card" : "default")
    end
    row("energy_nodes",[cfg["energy_lo_min"],cfg["energy_lo_max"]],Int(input.ne),
        length(axes.energy.nodes),"nodes","input","inclusive_LO_bounds")
    active = get(cfg,"matsubara_contour",false)
    row("working_nodes",Int(input.ne),axes.contour.length,active ? axes.contour.length : 0,
        "nodes","contour",active ? "thermal_span_and_LO_stride" : "disabled";source="Solver")
    row("pad",cfg["lo_steps"],axes.contour.pad,active ? axes.contour.pad : 0,
        "nodes_per_side","contour",active ? "one_LO" : "disabled";source="Solver")
    row("field_stride",get(cfg,"field_stride",0),axes.contour.stride,axes.shift,
        "steps","field","preserve_voltage")
    for (key,val,unit) in (("qz_nodes",length(point.g.qᶻ),"nodes"),
            ("qmax_nm_inv",last(point.g.qᶻ)/(point.s.L₀_m*1e9),"1/nm"))
        row(key,cfg[key],val,method===:axis ? val : "unused",unit,"LO",
            method===:axis ? "finite_axis" : "analytic_continuum")
    end
    for (name,value,unit,stage) in (
            ("kmax_nm_inv",sqrt(4π*sum(axes.k.weights))/(point.s.L₀_m*1e9),"1/nm","radial"),
            ("donor_center_nm",p["donor_centroid_nm"],"nm","geometry"),
            ("la_cutoff_meV",axes.la.cap*p["E0_eV"]*1e3,"meV","LA"),
            ("la_phase_limit",axes.la.phase_limit,"rad","LA"),
            ("la_vertex",axes.la.vertex,"model","LA"),
            ("matsubara_grid",axes.imaginary.grid,"grid","thermal"),
            ("impurity_radial",axes.impurity.method,"rule","impurity"),
            ("lo_longitudinal",axes.qz.method,"rule","LO"))
        row(name,get(cfg,name,value),value,value,unit,stage,"resolved";
            source=haskey(input.requested,name) ? "card" : "default")
    end
    limits = LinkedCore.linked_matsubara_tolerances(cfg["tolerance"],cfg["poisson_tolerance"])
    for (name,value,unit,stage) in (("tolerance",limits.tolerance,"relative","thermal"),
            ("poisson_tolerance",limits.poisson_tolerance,"E0","Poisson"))
        row(name,cfg[name],value,value,unit,stage,cfg[name]>value ? "solver_limit" : "direct";
            source=haskey(input.requested,name) ? "card" : "default")
    end
    # На мнимой оси начальные Σ равны нулю. Затравка нужна только
    # для подготовки нижней линии при продолжении в поле.
    field = haskey(cfg,"field_steps")
    seed = cfg["seed_meV"]
    row("seed_meV",seed,seed,field ? seed : "unused","meV","lower",
        field ? "lower_initialization" : "field_disabled")
    row("eta_meV",cfg["eta_meV"],0.,0.,"meV","thermal","required_zero")
    for (name,unit,stage) in (("projection_limit","relative","projection"),
            ("max_dress","steps","thermal"),("free_steps","steps","verification"),
            ("poisson_steps","steps","Poisson"),("field_steps","steps","field"),
            ("bdd_radial_order","nodes","field"),("bdd_coordinates","bool","projection"),
            ("bdd_interface","model","IFR"),("bdd_kernel_groups","count","scattering"),
            ("bdd_kernel_reduced","bool","scattering"),("bdd_contour_span","LO","energy"),
            ("phase","step","energy"))
        haskey(cfg,name) || continue
        row(name,cfg[name],cfg[name],cfg[name],unit,stage,"direct";
            source=haskey(input.requested,name) ? "card" : "default")
    end
    radial = p["radial_method"]
    channels = (;LO=(;angular=:uniform,radial,longitudinal=method),
        LA=(;angular=:midpoint_half_circle,radial,longitudinal=:positive_gauss),
        impurity=(;angular=axes.impurity.method===:node ? :uniform : :pair_transfer,
            radial,axes.impurity.method),IFR=(;angular=:uniform,radial),
        alloy=(;angular=:local,radial))
    quadrature = _bdd_quadrature_plan(cfg,point,a,p["acoustic"]["workers"])
    if !isnothing(quadrature)
        if axes.impurity.method===:node
            channels = (;channels...,impurity=(;channels.impurity...,angular=:gauss_squared))
        end
        for key in ("angles","la_order","la_nangle","la_phase_limit","qz_nodes")
            key=="qz_nodes" && method===:continuum && continue
            rows[key] = (;rows[key]...,applied="pending",reason="adaptive_verification")
        end
    end
    return _equilibrium_plain((;schema=_BDD_LAYOUT_SCHEMA,axes,channels,settings=rows,
        quadrature,refinement=get(p,"refinement",nothing),
        contour_enabled=active,field_enabled=field,
        centres_L0=point.g.x,widths_L0=point.g.wˣ,
        faces_nm=p["faces_nm"],interfaces_nm=p["interfaces_nm"],
        required_faces_nm=p["required_faces_nm"],tolerance_nm=p["tolerance_nm"],
        window_modes=dim["window_modes"],retained_modes=dim["retained_modes"]))
end

function _bdd_identities(report)
    p,cfg = report["passport"],report["configuration"]
    model = Dict(k=>p[k] for k in ("resolved_physics","donor_center_nm","roughness","spin","sheet_cm2"))
    model["LA"] = Dict(k=>p["acoustic"][k] for k in ("model","vertex","cutoff_meV"))
    haskey(p,"bdd_interface") && (model["bdd_interface"]=p["bdd_interface"])
    haskey(p,"bdd_kernel_groups") && (model["bdd_kernel_groups"]=p["bdd_kernel_groups"])
    algorithm = Dict(k=>v for (k,v) in cfg if k ∉ ("study","donor_center_nm","roughness","bdd_interface","bdd_kernel_groups",
        "la_vertex","la_cutoff_meV","dump_modes","dump_sources"))
    return Dict("input"=>report["input_sha256"],"model"=>_bdd_digest(model),
        "algorithm"=>_bdd_digest(algorithm),"implementation"=>_bdd_digest(report["source_identity"]))
end

function _bdd_applied!(report,chain,thermal)
    a = report["bdd_layout"]["axes"]
    p = thermal.problem
    applied = get!(report,"bdd_applied",Dict{String,Any}())
    cfg = report["configuration"]
    if haskey(cfg,"bdd_kernel_groups")
        p.v.radial_groups==cfg["bdd_kernel_groups"] && p.v.reduced===cfg["bdd_kernel_reduced"] ||
            error("BDD radial kernel was not applied")
        applied["bdd_kernel_groups"] = p.v.radial_groups
        applied["bdd_kernel_reduced"] = p.v.reduced
    end
    if haskey(cfg,"bdd_coordinates")
        cfg["bdd_coordinates"] && !(chain.frame==I && p.v.coordinate_frame==I && p.v.la.frame==I) &&
            error("BDD coordinate basis was not applied")
        applied["bdd_coordinates"] = cfg["bdd_coordinates"]
    end
    if haskey(cfg,"bdd_interface")
        String(p.v.interface)==cfg["bdd_interface"] || error("BDD interface model was not applied")
        applied["bdd_interface"] = String(p.v.interface)
        if p.v.interface===:local_product
            applied["interface_covariance"] = [collect(c) for c in eachcol(p.v.interface_covariance)]
        end
    end
    q = get(applied,"quadrature",nothing)
    order = isnothing(q) ? a["la"]["order"] : q["applied"]["la_qz"]
    angles = isnothing(q) ? a["la"]["nangle"] : q["applied"]["la_angle"]
    p.en==a["energy"]["nodes"] && p.we==a["energy"]["cell_weights"] &&
        p.wk==a["k"]["weights"]==p.v.la.weights_k && p.v.la.radii==a["k_prime"]["nodes"] &&
        chain.periods==a["periods"] && p.r==report["dimensions"]["rank"] &&
        p.v.la.order==order && p.v.la.nangle==angles ||
        throw(ArgumentError("built BDD operators differ from the planned axes"))
    if haskey(a["k"],"faces_t")
        q = chain.radial
        q.faces==a["k"]["faces_t"] && q.nodes==a["k"]["nodes"] && q.weights==p.wk ||
            throw(ArgumentError("геометрия БДД не совпадает с планом"))
        applied["radial"] = _equilibrium_plain((;q.base,q.slope,q.faces,q.nodes,q.weights))
    end
    merge!(applied,_equilibrium_plain((;rank=p.r,chain.periods,chain.maximum_mode_loss,
        nangle=p.v.la.nangle,order=p.v.la.order,la_groups=length(p.v.la.emission),
        active_la=report["passport"]["acoustic"]["active"])))
end

function _bdd_window!(report,thermal,out)
    a = report["bdd_layout"]["axes"]
    out.indices==a["imaginary"]["indices"] && out.omega==a["imaginary"]["omega"] ||
        throw(ArgumentError("built Matsubara grid differs from plan"))
    applied = report["bdd_applied"]
    applied["moment"] = out.moment
    hasproperty(out,:contour) || return
    cfg = report["configuration"]
    grid = LinkedCore.linked_contour_grid(cfg["lo_steps"],thermal.phonon_energy,thermal.thermal_energy;
        _bdd_contour_options(cfg)...)
    grid.span==a["contour"]["span"] && grid.length==a["contour"]["length"] &&
        get(out,:contour_span,nothing)==get(cfg,"bdd_contour_span",nothing) ||
        throw(ArgumentError("BDD contour span differs from plan"))
    windows = LinkedCore.linked_bdd_window(grid,thermal.phonon_energy,out.mu;
        periods=cfg["bdd_periods"],stride=get(cfg,"field_stride",0))
    for (i,line) in pairs(out.contour.rules)
        expected = windows.lines[i].rule
        all(k->getproperty(line.report,k)==getproperty(expected,k),keys(expected)) ||
            throw(ArgumentError("thermal contour differs from planned rule"))
    end
    applied["window"] = _equilibrium_plain(windows)
end
