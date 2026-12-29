# Счётчики относятся к текущему вызову. Перенесённый префикс Андерсона
# остаётся в preparation для воспроизведения, но не оплачивается второй раз.
function _modular_method_usage(t)
    prep = get(t,"preparation",Any[])
    inherited = haskey(t,"history_window") ? t["history_window"]["inherited"] : 0
    rows = view(prep,inherited+1:length(prep))
    depth = get(t["request"],"history",0)
    mix(r) = r["mixing"]
    flux(r) = haskey(r["metrics"],"flux_peak")
    mixed = count(!flux,rows)
    usage = _equilibrium_plain((;requested_steps=t["iteration"]["steps"],inherited,
        preparation_steps=length(rows),free_steps=length(t["checks"]),
        flux_steps=count(flux,rows),blend_steps=mixed,history_depth=depth,
        linear_steps=depth<2 ? mixed : 0,
        history_steps=depth<2 ? 0 : mixed,
        multi_column_steps=count(r->length(mix(r)["coeff"])>1,rows),
        combined_steps=count(r->any(!iszero,mix(r)["coeff"][1:end-1]),rows),
        joint_steps=count(r->haskey(mix(r),"joint"),rows)))
    if haskey(t,"newton")
        j = t["newton"]
        usage["newton"] = Dict(k=>j[k] for k in ("status","calls","f_calls","jv_calls","accepted"))
    end
    if haskey(t,"phase_budget")
        usage["phase"] = _modular_phase_usage(t,rows)
    end
    if haskey(t["plan"],"radial")
        usage["radial"] = _modular_radial_usage(t,rows)
    end
    return usage
end

function _modular_phase_usage(t,rows)
    mix(r) = r["mixing"]
    m = _equilibrium_plain((;
        regularization_checks=count(r->haskey(mix(r),"raw_peak"),rows),
        regularized_steps=count(r->get(mix(r),"regularized",false),rows),
        spaced_steps=count(r->any(>(1),diff(get(mix(r),"history_steps",Int[]))),rows),
        number_predictions=count(r->haskey(mix(r),"number_prediction"),rows),
        odds_steps=count(r->haskey(r["metrics"],"odds_iterations"),rows),
        odds_corrections=count(r->get(r["metrics"],"odds_iterations",0)>0,rows)))
    if haskey(t,"charge_method")
        m["charge"] = _phase_charge_usage(t,rows)
    elseif any(r->haskey(r,"charge"),rows)
        throw(ArgumentError("phase preparation missing charge_method"))
    end
    # Старый Solver мог записать выбранный режим без счётчика срабатываний.
    reported = count(r->haskey(r,"usage"),rows)
    reported in (0,length(rows)) || throw(ArgumentError("incomplete phase usage"))
    m["operator_counts"] = isempty(rows) ? "no_preparation" : iszero(reported) ? "unavailable" : "recorded"
    iszero(reported) && return m
    for k in ("reused_pairs","common_la_calls","blocked_la_calls")
        all(r->r["usage"][k] isa Int && r["usage"][k]>=0,rows) ||
            throw(ArgumentError("invalid phase usage for $k"))
        m[k] = sum(r->r["usage"][k],rows)
    end
    scatter = get(t,"preparation_scatter","")
    all(r->r["usage"]["reused_pairs"]<t["axes"]["nk"],rows) &&
        (iszero(m["reused_pairs"]) || haskey(t,"preparation_sigma")) &&
        (iszero(m["common_la_calls"]) || scatter=="sum_common_la") &&
        (iszero(m["blocked_la_calls"]) || scatter=="blocked_common_la_128") ||
        throw(ArgumentError("phase usage disagrees with requested algorithms"))
    return m
end

function _modular_radial_usage(t,rows)
    plan = t["plan"]["radial"]
    poles = plan["radial_rule"]=="rational"
    # Координатный БДД считает инерцию без плотной матрицы пучка.
    inertia = get(plan,"radial_inertia",false) && t["plan"]["modes"]>0
    scope = poles ? (inertia ? "poles_and_inertia" : "poles") : (inertia ? "inertia" : "inactive")
    fallbacks(v) = sum(r->r["radial"]["fallback"],v;init=0)
    # Полные правила есть только у сохранённых свободных шагов. Fallback
    # известен по всем. Отсутствие полюсов также даёт Гаусса без fallback.
    modes = [r["rule"]["mode"] for step in t["radial_files"] for r in step["rings"]]
    return _equilibrium_plain((;rank_scope=scope,primary_node_budget=plan["use_poles"],
        preparation_fallback_rings=fallbacks(rows),free_fallback_rings=fallbacks(t["checks"]),
        saved_free_steps=length(t["radial_files"]),saved_rational_rings=count(==("rational"),modes),
        saved_gauss_rings=count(==("gauss"),modes),saved_fallback_rings=count(==("direct"),modes)))
end

function _modular_check_usage(t)
    haskey(t,"method_usage") || return nothing
    try
        isequal(t["method_usage"],_modular_method_usage(t)) ||
            throw(ArgumentError("inconsistent modular method usage"))
    catch e
        e isa Union{KeyError,BoundsError,TypeError,MethodError,DimensionMismatch} || rethrow()
        throw(ArgumentError("malformed modular method usage"))
    end
    return nothing
end
