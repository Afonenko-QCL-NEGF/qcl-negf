# Внешние ключи принадлежат конкретной мере заряда. Чтение старого входа
# не создаёт ни отметки о контуре, ни нулей вместо непроведённых проверок.
function _bdd_contour_control(enabled,metric,mode,rule,order,thermal,refine,mix,restart)
    enabled isa Bool || throw(ArgumentError("invalid BDD contour charge"))
    if !enabled
        metric in (:contour,:contour_floor) && throw(ArgumentError("missing BDD contour charge"))
        return
    end
    ((mode===:neutral && metric in (:contour,:contour_floor)) || (mode===:free && metric===:width)) &&
        rule===:midpoint && order>0 && thermal===:direct && !refine && mix===1. &&
        restart isa AbstractString && hasmethod(LinkedCore.linked_bdd_causal_step,
        Tuple{LinkedCore.LinkedProblem,Any,Any,Any},(:contour_charge,)) ||
        throw(ArgumentError("incompatible BDD contour charge"))
end

function _bdd_contour_previous(op,want)
    previous = haskey(op,"contour_charge")
    enabled = haskey(want,"contour_charge")
    if previous || enabled
        enabled && want["contour_charge"]===true &&
            (previous || (want["mode"]=="neutral" && op["mode"]=="neutral")) &&
            get(op,"area_order",0)==get(want,"area_order",0)>0 ||
            throw(ArgumentError("changed BDD contour charge"))
    end
end

function _bdd_contour_row(row,enabled)
    haskey(row,"contour")==enabled || throw(ArgumentError("changed BDD contour row"))
    enabled || return
    a=row["contour"]
    fields=("T","B","left","right","side_bound","direct_I","direct_L1")
    a isa AbstractDict && length(a)==length(fields)+1 && get(a,"side_order",0)===8 &&
        all(k->get(a,k,nothing) isa Float64 && isfinite(a[k]),fields) &&
        a["side_bound"]>=0 && a["direct_L1"]>=0 &&
        abs(a["T"]+a["B"]+a["left"]+a["right"]-row["I"])<=1e-10 &&
        abs(a["direct_I"]-row["I"])<=a["direct_L1"]+1e-10 ||
        throw(ArgumentError("invalid BDD contour row"))
end

function _bdd_contour_report(t)
    op=t["causal"]
    enabled=haskey(op,"contour_charge")
    enabled==haskey(t,"contour") && ((get(op,"prepare_metric","") in ("contour","contour_floor"))==
        (enabled && get(op,"mode","")=="neutral")) ||
        throw(ArgumentError("changed BDD contour charge report"))
    enabled || return
    op["contour_charge"]===true && op["mode"] in ("neutral","free") &&
        get(op,"area_order",0)>0 && get(op,"area_rule","")=="midpoint" &&
        !any(k->haskey(op,k),("width_mix","area_refine","thermal_scattering")) ||
        throw(ArgumentError("invalid BDD contour mode"))
    a=t["contour"]
    cfg=t["configuration"]
    z,k=sum(cfg["cells"]),cfg["rings"]
    finite(x)=x isa Float64 && isfinite(x)
    vec_ok(x)=x isa AbstractVector && length(x)==z && all(finite,x)
    columns(x)=x isa AbstractVector && length(x)==k && all(vec_ok,x)
    fields=("Q","side_bound","rP","mean","dU","direct_rP","direct_mean","direct_dU")
    a isa AbstractDict && length(a)==length(fields)+5 && get(a,"side_order",0)===8 &&
        all(key->finite(get(a,key,nothing)),fields) &&
        all(key->a[key]>=0,("side_bound","rP","dU","direct_rP","direct_dU")) &&
        vec_ok(get(a,"profile",nothing)) && vec_ok(get(a,"direct_U",nothing)) &&
        all(key->columns(get(a,key,nothing)),("left","right")) &&
        abs(sum(a["profile"])-a["Q"])<=1e-10 &&
        all(key->a["direct_"*key]===t["metrics"][key],("rP","mean","dU")) &&
        t["metrics"]["roots"]===0 && t["used_mu"]===t["fresh_mu"] ||
        throw(ArgumentError("invalid BDD contour report"))
end
