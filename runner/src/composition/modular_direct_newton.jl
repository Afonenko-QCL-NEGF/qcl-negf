# Отбор проб относится к подготовке. Матрицы последнего свободного шага
# можно повторить и без подготовки, поэтому метка не входит в operator.
function _modular_direct_options(r)
    haskey(r,"newton_acceptance") || return
    r["newton_acceptance"]=="direct" && get(r,"prepare","none")=="transfer_newton" &&
        LinkedCore._modular_la_profile(_modular_model(r)) && get(r,"accelerator","none")=="diagonal" &&
        get(r,"steps",0) isa Int && 225<=r["steps"]<=1042 && get(r,"free",1)===8 &&
        get(r,"shift",0) isa Int && !iszero(get(r,"shift",0)) &&
        get(r,"check_pairs",true)===true && get(r,"save_free",false)===true &&
        get(r,"quadrature","centres")=="centres" && get(r,"backend","band")=="band" &&
        get(r,"dispersion","causal")=="causal" && get(r,"mass_order",0)===0 &&
        get(r,"offset",false)===false &&
        !any(k->haskey(r,k),("save_history","anderson","start_fraction","group_start",
            "radial_rule","offgrid","phase_start","phase_power","la_sampling","mass_near")) ||
        throw(ArgumentError("direct Newton acceptance needs 225:1042 transfer_newton actions on causal M5…M8 or S0…S5 BDD centres, pair checks and 8 saved free steps"))
end

function _modular_direct_markers(t)
    req = t["request"]
    active = haskey(req,"newton_acceptance")
    j = get(t,"newton",nothing)
    active==haskey(t["iteration"],"newton_acceptance")==haskey(t["plan"],"newton_acceptance") &&
        !haskey(t["operator"],"newton_acceptance") && !haskey(t,"newton_acceptance") &&
        (!active || j isa AbstractDict) &&
        (isnothing(j) || (j isa AbstractDict &&
            active==haskey(j,"acceptance")==haskey(j,"initial_direct")==haskey(j,"direct"))) ||
        throw(ArgumentError("inconsistent modular Newton acceptance markers"))
    _modular_direct_options(req)
    return active
end

function _modular_direct_budget(t)
    p,j,env = t["plan"],t["newton"],t["environment"]
    op,it = t["operator"],t["iteration"]
    cost = LinkedCore.linked_modular_direct_plan()
    steps = it["steps"]
    extra = LinkedCore._modular_transfer_newton_bytes(p["nz"],p["ne"],p["nk"],steps)
    disk = _modular_base_disk(p,steps,8,true)+cost.disk_bytes
    mem = big(p["required_bytes"])+extra+cost.extra_bytes
    it["newton_acceptance"]==j["acceptance"]=="direct" && it["check_pairs"]===true &&
        it["free"]===8 && length(t["free_files"])==7 &&
        op["quadrature"]=="centres" && op["backend"]=="band" && op["dispersion"]=="causal" &&
        t["request"]["shift"]===t["shift"]===p["shift"] &&
        t["request"]["model"]==t["model"]["id"] &&
        t["model"]["representation"]=="bdd_coordinates" && t["model"]["covariance"]=="D" &&
        isequal(p["newton_acceptance"],_equilibrium_plain(cost)) &&
        all(k->!haskey(p,k),("offgrid","cell","radial","anderson","history_window","la_sampling")) &&
        p["required_bytes"] isa Int && env["required_memory_bytes"] isa Int &&
        env["required_disk_bytes"] isa Int && mem==env["required_memory_bytes"]<=env["additional_safe_bytes"] &&
        disk==env["required_disk_bytes"]<=env["available_disk_bytes"] && j["f_calls"]>=1 &&
        all(j[String(k)]===v for (k,v) in pairs(LinkedCore._MODULAR_TRANSFER_NEWTON)) ||
        throw(ArgumentError("changed modular direct Newton plan"))
end

# В журнале хранятся и прежние семь строк, и полный набор. Повторить
# решение на стороне Solver, не восстанавливая вершины поиска по одному R.
function _modular_direct_score(row,metrics,shift)
    names = LinkedCore._MODULAR_FIELD_READINGS
    values = row["metrics"]
    keys(values)==Set(String.(names)) && all(k->values[k] isa Float64,keys(values)) ||
        throw(ArgumentError("incomplete modular Newton direct measurements"))
    v = NamedTuple{names}(map(k->values[String(k)],names))
    score = LinkedCore._modular_newton_direct(v,shift)
    m = (;v.I,v.wn,v.wp,v.width,v.rP,v.dU,v.mean)
    isequal(_equilibrium_plain(score),row) && isequal(_equilibrium_plain(m),metrics) ||
        throw(ArgumentError("changed modular Newton direct score"))
    return score,LinkedCore._modular_newton_merit(m)
end

function _modular_direct_log(t)
    j,shift = t["newton"],t["shift"]
    state = j["initial_direct"]
    score,merit = _modular_direct_score(state,j["initial"],shift)
    nf,nj = 1,0
    for (i,r) in enumerate(j["history"])
        prev = score.metrics.I
        !LinkedCore._modular_newton_ready(merit,score) && r["previous"]===merit &&
            prev>0 && isfinite(inv(prev)) && nf+nj+2<=j["budget"] &&
            r["gmres"]["iterations"] isa Int && 0<=r["gmres"]["iterations"]<=j["krylov"] &&
            length(r["trials"])<=j["backtracks"]+1 ||
            throw(ArgumentError("unexpected Newton search after stop"))
        g = r["gmres"]
        if haskey(g,"verified")
            g["verified"]===true && g["stop"] in ("linear_tolerance","invariant_space") &&
                1<=g["iterations"]<j["krylov"] && nf+nj+g["iterations"]+2<=j["budget"] ||
                throw(ArgumentError("invalid Newton closure check"))
            nj += 1
        end
        nj += g["iterations"]
        taken,alpha = false,0.
        for (u,y) in enumerate(r["trials"])
            !taken && y["valid"] isa Bool && y["accepted"] isa Bool &&
                y["alpha"]===ldexp(1.,1-u) && y["calls"] isa Int && nf+nj<j["budget"] ||
                throw(ArgumentError("invalid modular Newton trial"))
            if !y["valid"]
                !haskey(y,"direct") && !y["accepted"] && !isempty(y["reason"]) &&
                    (y["calls"]==nf+nj+1 || (y["calls"]==nf+nj && y["clipped"]==0)) ||
                    throw(ArgumentError("invalid modular Newton rejection"))
                nf = y["calls"]-nj
                continue
            end
            nf += 1
            candidate,m = _modular_direct_score(y["direct"],y["metrics"],shift)
            number = candidate.metrics.I
            measurable = number>0 && isfinite(inv(number))
            taken = LinkedCore._modular_direct_accept(score,candidate,y["alpha"],measurable)
            y["calls"]==nf+nj && y["measurable"]===measurable && y["accepted"]===taken &&
                y["merit"]===m && y["number_growth"]===abs(number-1.)-abs(prev-1.) ||
                throw(ArgumentError("altered decision for modular Newton proposal"))
            if taken
                state,score,merit,alpha = y["direct"],candidate,m,y["alpha"]
            end
        end
        r["f_calls"]===nf && r["jv_calls"]===nj && r["accepted"]===taken &&
            r["merit"]===merit && r["alpha"]===alpha && isequal(r["direct"],state) &&
            r["number_growth"]===abs(score.metrics.I-1.)-abs(prev-1.) &&
            isequal(r["metrics"],Dict(k=>state["metrics"][k] for k in keys(j["initial"]))) &&
            (taken || i==length(j["history"])) ||
            throw(ArgumentError("inconsistent modular Newton rollback"))
    end
    j["status"] in ("prepared","budget","zero_number","linear_failure","border_cancelled",
        "line_search_failed","outer_limit") && !isempty(j["reason"]) ||
        throw(ArgumentError("unknown modular Newton termination"))
    first_free = first(t["checks"])
    j["f_calls"]===nf && j["jv_calls"]===nj && j["merit"]===merit &&
        isequal(state,j["direct"]) && isequal(j["metrics"],Dict(k=>state["metrics"][k] for k in keys(j["initial"]))) &&
        all(first_free["metrics"][k]===v for (k,v) in state["metrics"]) &&
        isequal(first_free["failures"],state["failures"]) &&
        ((j["status"]=="prepared")==LinkedCore._modular_newton_ready(merit,score)) ||
        throw(ArgumentError("first free step does not reproduce the retained Newton input"))
end

function _modular_check_direct_newton(t)
    try
        _modular_direct_budget(t)
        _modular_direct_log(t)
    catch e
        e isa Union{KeyError,BoundsError,TypeError} || rethrow()
        throw(ArgumentError("incomplete modular direct Newton history"))
    end
    return nothing
end
