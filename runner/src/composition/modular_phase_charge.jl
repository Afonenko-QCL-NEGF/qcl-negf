const _PHASE_DERIVATIVES = (:krylov,:drift_krylov,:filling)
const _PHASE_CHARGE_METHODS = (:anderson,:metric,:constrained,_PHASE_DERIVATIVES...)

# Проверяем происхождение и фактическую пробу до записи сводки и на
# рестарте. Интервал достижимости по малой матрице пересчитывает Analysis.
function _phase_drift_trial(c,plan)
    d = c["detail"]
    c["checked"] && c["accepted"]==d["accepted"]==(d["reason"]=="accepted") &&
        d["reason"]==c["reason"] && 1<=d["raw_calls"]==c["raw_calls"]<=plan["raw_calls"] &&
        0<=d["tangent_calls"]==c["tangent_calls"]<=plan["tangent_calls"] ||
        throw(ArgumentError("invalid drift Krylov usage"))
    prefix = c["accepted"] ? "trial_" : "initial_"
    all(k->c[k]==d[prefix*k],("Q","D","residual")) ||
        throw(ArgumentError("inconsistent drift Krylov response"))
    if c["accepted"]
        1<=d["rank"]==d["basis_rank"]==d["columns"]<=plan["max_columns"] && d["mask_changed"]==0 &&
            d["drift_mode"] in ("minimum","band","reserve") &&
            d["drift_low"]<=d["drift_target"]<=d["drift_high"] ||
            throw(ArgumentError("invalid accepted drift Krylov step"))
    end
end

# В сводке отличаем контроль сырой пары от применения коррекции.
# Счётчики составляем по журналу заново, в том числе при рестарте.
function _phase_charge_usage(t,rows)
    method = t["charge_method"]
    method isa String && Symbol(method) in _PHASE_CHARGE_METHODS &&
        !isempty(rows) && (method=="metric")==haskey(t,"number_metric") ||
        throw(ArgumentError("invalid phase charge method"))
    plan = get(t["phase_budget"],"drift_plan",nothing)
    if method=="drift_krylov"
        api = LinkedCore.linked_modular_phase_capabilities()
        hasproperty(api,:drift_plan) && isequal(plan,_equilibrium_plain(api.drift_plan)) ||
            throw(ArgumentError("inconsistent drift Krylov plan"))
    elseif !isnothing(plan)
        throw(ArgumentError("unexpected drift Krylov plan"))
    end
    attempts = applied = checked = raw_calls = tangent_calls = 0
    for (j,r) in enumerate(rows)
        c = r["charge"]
        method==c["method"] && all(k->c[k] isa Bool,("attempted","accepted","checked","ready","exhausted")) &&
            (!c["accepted"] || c["attempted"]) && (!c["ready"] || c["checked"]) &&
            all(k->c[k] isa Int && c[k]>=0,("raw_calls","tangent_calls")) ||
            throw(ArgumentError("invalid phase charge flags"))
        attempts += c["attempted"]
        applied += c["accepted"]
        checked += c["checked"]
        raw_calls += c["raw_calls"]
        tangent_calls += c["tangent_calls"]
        for (key,n) in (("attempts",attempts),("applied",applied),("rejected",attempts-applied))
            c[key] isa Int && c[key]==n || throw(ArgumentError("invalid phase charge counts"))
        end
        if c["checked"]
            all(k->c[k] isa Float64 && isfinite(c[k]),("Q","D","wn","wp","width","dU","rP","residual")) ||
                throw(ArgumentError("missing phase charge response"))
        end
        if method=="drift_krylov"
            c["attempted"]==(j>get(t,"flux_steps",0) && j>=t["iteration"]["steps"]-1) ||
                throw(ArgumentError("invalid drift Krylov schedule"))
            c["attempted"] && _phase_drift_trial(c,plan)
        end
        c["exhausted"]==(j==t["iteration"]["steps"] && !c["ready"]) ||
            throw(ArgumentError("invalid phase charge budget status"))
    end
    c = last(rows)["charge"]
    legacy_stop = get(c,"legacy_stop",false)
    c["checked"] && (c["ready"] || c["exhausted"] || (method=="anderson" && legacy_stop)) ||
        throw(ArgumentError("incomplete phase charge response"))
    return _equilibrium_plain((;method,attempts,applied,rejected=attempts-applied,checked,raw_calls,tangent_calls,
        ready=c["ready"],exhausted=c["exhausted"],legacy_stop))
end

# Имя в charge_origin указывает на последний участок подготовки.
# В повторе/продолжении исходная карточка не включает новую подготовку.
function _phase_charge_parent!(t,old;reference)
    method = get(old,"charge_method","legacy")
    rule = get(old["request"],"phase_rule",nothing)
    if !isnothing(rule)
        get(rule,"charge_method","legacy")==method ||
            throw(ArgumentError("phase parent charge_method differs from card"))
    end
    origin = get(old,"charge_origin",nothing)
    if method!="legacy"
        isnothing(origin) && haskey(old,"method_usage") ||
            throw(ArgumentError("missing or ambiguous phase charge parent"))
        c = last(old["preparation"])["charge"]
        I = first(old["checks"])["metrics"]["I"]
        abs(c["Q"]-(I-1.))<=1.e-12 &&
            (length(old["checks"])<2 || abs(c["D"]-(old["checks"][2]["metrics"]["I"]-I))<=2.e-12) ||
            throw(ArgumentError("inconsistent phase charge parent response"))
        origin = method
    elseif !isnothing(origin)
        origin isa String && Symbol(origin) in _PHASE_CHARGE_METHODS &&
            haskey(old,"previous_sha256") && old["iteration"]["prepare"]=="none" ||
            throw(ArgumentError("invalid phase charge origin"))
    end
    if reference
        origin==get(t,"charge_origin",nothing) ||
            throw(ArgumentError("changed phase replay charge origin"))
    elseif !isnothing(origin)
        if t["iteration"]["prepare"]=="none"
            t["charge_origin"] = origin
        else
            get(t,"charge_method",nothing)==origin ||
                throw(ArgumentError("changed phase restart charge method"))
        end
    end
    return nothing
end
