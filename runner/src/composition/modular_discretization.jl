function _modular_layers(p)
    cells,faces,edges = (p[k] for k in ("cells","faces_nm","required_faces_nm"))
    !isempty(cells) && all(n->n isa Int && n>0,cells) &&
        length(edges)==length(cells)+1 && length(faces)==sum(cells)+1 ||
        throw(ArgumentError("missing modular layer or empty well/barrier"))
    _check_spatial_interfaces(faces,edges)
    # Номера рёбер от нуля, независимо от индексации Julia и Python.
    stops = [0; cumsum(cells)]
    actual = faces[1 .+ stops]
    tol = _spatial_face_tolerance(last(edges))
    widths = diff(actual)
    tol===p["tolerance_nm"] && maximum(abs,actual .- edges)<=tol &&
        maximum(abs,widths .- diff(edges))<=2tol ||
        throw(ArgumentError("modular layer faces or widths changed"))
    return (;face_indices_zero_based=stops,faces_nm=actual,widths_nm=widths,tolerance_nm=tol)
end

# Исходная карточка остаётся в configuration. Для оператора действуют
# только представление и группы Solver, выбранные именем и запросом.
function _modular_discretization(t,model)
    c,p,a,op = (t[k] for k in ("configuration","passport","plan","operator"))
    nz,nk,nw = a["nz"],a["nk"],a["modes"]
    nz===sum(p["cells"])===length(p["faces_nm"])-1 &&
        nk===length(p["k_nm_inv"])===length(p["radial_weights"])===c["rings"] &&
        a["periods"]===c["bdd_periods"]===op["periods"] &&
        nw===LinkedCore._modular_choice(model,nk).modes && 0<=nw<=nz ||
        throw(ArgumentError("modular discretization disagrees with Solver plan"))
    channels = String.(_modular_diagonal_channels(model))
    groups = Dict(name=>_modular_expected_groups(model,name,nk) for name in channels)
    # Внутренние узлы энергии, подцентры и фазы Блоха — три разные оси.
    rule = get(op,"rule",nothing)
    phase = op["quadrature"]=="fixed_phases"
    samples = phase ? length(rule["nodes"]) : 0
    sub = get(op,"offgrid",1)
    a["ne"]===length(p["energy_meV"])*sub ||
        throw(ArgumentError("modular discretization energy mesh"))
    la = p["acoustic"]
    acoustic = (;model=model.la,order=la["order"],angles=la["nangle"],
        cutoff_meV=la["cutoff_meV"],vertex=la["vertex"],
        sampling=get(op,"la_sampling","inherited"),
        phase=phase ? (haskey(rule,"phase_la") ? "overlap" : "aligned") : "none")
    ii = if !model.impurity
        (;rule="off")
    elseif hasproperty(model,:impurity_pair_order)
        (;rule="cell_pair",order=model.impurity_pair_order)
    elseif hasproperty(model,:impurity_angular_order)
        (;rule="gauss_angle",order=model.impurity_angular_order)
    else
        (;rule="node",order=c["angles"])
    end
    warnings = String[]
    v843 = get(p,"device",nothing)=="dupont-v843"
    v843 && p["cells"]==[1,2,1,1,1,2,1,2] && push!(warnings,"V843_BDD_11")
    v843 && nk==4 && push!(warnings,"V843_K_4")
    ii.rule=="node" && push!(warnings,"impurity_forward_node")
    model.covariance===:D && push!(warnings,"diagonal_source_covariance")
    return _equilibrium_plain((;schema="qcl-modular-discretization/v1",
        diagnostic_only=true,grid_convergence="unverified",warnings,
        model=model.id,representation=model.representation,coordinates=nz,
        wannier_modes=nw,states_per_period=iszero(nw) ? nz : nw,
        bloch_phases=iszero(nw) ? 0 : op["phases"],tails=op["tails"],
        bdd_periods=a["periods"],cells=p["cells"],layers=_modular_layers(p),
        rings=nk,kmax_nm_inv=c["kmax_nm_inv"],
        radial_method=p["radial_method"],radial_rule=get(op,"radial_rule","nodes"),
        energy_centres=a["ne"],lo_steps=p["lo_steps"],subcentres=sub,
        fixed_phase_nodes=samples,energy_rule=op["quadrature"],
        covariance=model.covariance,groups,acoustic,impurity=ii,
        lo_longitudinal=model.lo===:off ? "off" : p["lo_longitudinal"],
        roughness=model.ifr ? p["roughness"] : "off",
        reference_window=(;modes=c["modes"],periods=c["periods"],base_rank=c["rank"]),
        lo_qz_axis_active=false,free_steps=t["iteration"]["free"]))
end

# При рестарте число шагов относится к своей карточке, а оператор
# сверяется и с новым планом. Прямой вызов Julia не пишет phase_rule.
function _modular_route_matches(t,route)
    r,op,it = t["request"],t["operator"],t["iteration"]
    free = it["free"]
    free isa Int && 1<=free<=1050 && free===route["free"]===get(r,"free",1) ||
        return false
    if t["process"]=="completed"
        t["checks"] isa AbstractVector && length(t["checks"])===free || return false
    end
    phase = op["quadrature"]=="fixed_phases"
    phase==haskey(t,"phase_budget")==haskey(route,"phase_la") || return false
    if r["schema"]=="qcl-modular-phase-input/v1"
        phase && r["phase_rule"]["phase_la"]==route["phase_la"] || return false
    elseif r["schema"]!="qcl-modular-input/v1" || haskey(r,"phase_rule")
        return false
    end
    phase || return t["schema"]=="qcl-modular/v1" && !haskey(op,"rule")
    t["schema"] in ("qcl-modular-phases/v1","qcl-modular-phase-replay/v1") || return false
    rule = op["rule"]
    if route["phase_la"]=="aligned"
        return !any(k->haskey(rule,k),("phase_la","variant_id","phase_la_plan"))
    end
    return route["phase_la"]=="overlap" && get(rule,"phase_la",nothing)=="overlap_v1" &&
        rule["variant_id"]==string(route["model"],"+LA-overlap-v1") &&
        rule["phase_la_plan"]["count"]===length(rule["nodes"]) &&
        op["la_sampling"]=="resolved" && rule["transfer"]=="resolved"
end

function _modular_check_discretization(t)
    try
        model = _modular_model(t["request"])
        route = t["execution_route"]
        expected = _equilibrium_plain(model)
        get(route,"discretization_version",nothing)===1 && _modular_route_matches(t,route) &&
            all(k->route[k]==expected[k],("representation","la","groups")) &&
            route["model"]==expected["id"] && route["periods"]===t["plan"]["periods"] &&
            route["shift"]===t["shift"] && _modular_pair_identical(t["model"],expected) &&
            _modular_pair_identical(t["discretization"],_modular_discretization(t,model)) ||
            throw(ArgumentError("inconsistent modular discretization"))
    catch e
        e isa Union{KeyError,BoundsError,TypeError,MethodError,DimensionMismatch} || rethrow()
        throw(ArgumentError("missing or malformed modular discretization"))
    end
    return nothing
end
