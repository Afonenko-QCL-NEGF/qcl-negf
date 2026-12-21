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
        stride=get(cfg,"field_stride",0),_bdd_impurity_options(cfg)...)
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
    if haskey(cfg,"impurity_model")
        model = String(axes.impurity.model)
        model==p["impurity_model"]==cfg["impurity_model"] &&
            axes.impurity.debye_nm_inv===p["impurity_debye_nm_inv"] ||
            throw(ArgumentError("changed impurity screening on BDD axes"))
        row("impurity_model",cfg["impurity_model"],model,model,"model","impurity","resolved")
        channels = (;channels...,impurity=(;channels.impurity...,model))
    end
    if haskey(cfg,"donor_profile")
        profile = p["donor_profile"]
        row("donor_profile",cfg["donor_profile"],profile,profile,"model","geometry","resolved")
    end
    if haskey(cfg,"matsubara_annular_order")
        order = cfg["matsubara_annular_order"]
        row("matsubara_annular_order",order,order,order,"nodes_per_ring","thermal","resolved")
    end
    if haskey(cfg,"ifr_vertex")
        vertex = p["ifr_vertex"]
        row("ifr_vertex",cfg["ifr_vertex"],vertex,vertex,"model","IFR","resolved")
        channels = (;channels...,IFR=(;channels.IFR...,vertex))
    end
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
    haskey(p,"ifr_vertex") && (model["ifr_vertex"] = p["ifr_vertex"])
    haskey(p,"impurity_model") && (model["impurity_model"] = p["impurity_model"])
    get(p,"donor_profile","sheet")=="layer" && (model["donor_profile"] = "layer")
    algorithm = Dict(k=>v for (k,v) in cfg if k ∉ ("study","donor_center_nm","roughness",
        "la_vertex","la_cutoff_meV","ifr_vertex","donor_profile","impurity_model","dump_modes","dump_sources"))
    return Dict("input"=>report["input_sha256"],"model"=>_bdd_digest(model),
        "algorithm"=>_bdd_digest(algorithm),"implementation"=>_bdd_digest(report["source_identity"]))
end

function _bdd_applied!(report,chain,thermal)
    a = report["bdd_layout"]["axes"]
    p = thermal.problem
    applied = get!(report,"bdd_applied",Dict{String,Any}())
    if haskey(report["configuration"],"impurity_model")
        model = String(p.v.impurity_model)
        q = p.v.impurity_debye_nm_inv
        model==report["passport"]["impurity_model"]==a["impurity"]["model"] &&
            q===report["passport"]["impurity_debye_nm_inv"]===a["impurity"]["debye_nm_inv"] &&
            String(p.v.impurity_radial)==a["impurity"]["method"] ||
            throw(ArgumentError("changed periodic impurity operator"))
        applied["impurity_model"] = model
        applied["impurity_debye_nm_inv"] = q
    elseif hasproperty(p.v,:impurity_model) && p.v.impurity_model!==:single_2d
        throw(ArgumentError("unexpected periodic impurity operator"))
    end
    # Проверяем уже собранное ядро. Исходные амплитудные зонды в этой
    # модели остаются только при построении рамы.
    D = hasproperty(p.v,:interface_products) ? p.v.interface_products : nothing
    if haskey(report["configuration"],"ifr_vertex")
        !isnothing(D) && size(D)==(length(report["passport"]["interfaces_nm"]),p.nz) &&
            all(isfinite,D) && size(p.v.interface_probes)==(0,p.r) ||
            throw(ArgumentError("missing local IFR products in BDD operator"))
        applied["interface_products"] = [collect(d) for d in eachrow(D)]
    elseif !isnothing(D)
        throw(ArgumentError("unexpected local IFR products in BDD operator"))
    end
    q = get(applied,"quadrature",nothing)
    order = isnothing(q) ? a["la"]["order"] : q["applied"]["la_qz"]
    angles = isnothing(q) ? a["la"]["nangle"] : q["applied"]["la_angle"]
    p.en==a["energy"]["nodes"] && p.we==a["energy"]["cell_weights"] &&
        p.wk==a["k"]["weights"]==p.v.la.weights_k && p.v.la.radii==a["k_prime"]["nodes"] &&
        chain.periods==a["periods"] && p.r==report["dimensions"]["rank"] &&
        p.v.la.order==order && p.v.la.nangle==angles ||
        throw(ArgumentError("built BDD operators differ from the planned axes"))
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
    grid = LinkedCore.linked_contour_grid(cfg["lo_steps"],thermal.phonon_energy,thermal.thermal_energy)
    windows = LinkedCore.linked_bdd_window(grid,thermal.phonon_energy,out.mu;
        periods=cfg["bdd_periods"],stride=get(cfg,"field_stride",0))
    for (i,line) in pairs(out.contour.rules)
        expected = windows.lines[i].rule
        all(k->getproperty(line.report,k)==getproperty(expected,k),keys(expected)) ||
            throw(ArgumentError("thermal contour differs from planned rule"))
    end
    applied["window"] = _equilibrium_plain(windows)
end
