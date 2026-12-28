# Параметры карточки сохраняют смысл и при рестарте. Отдельно показываем
# область действия метода и, после исполнения, счётчики принятых шагов.
function _equilibrium_methods(cfg,point;resume=false,lower_only=false,causal=false)
    kernels = _linked_kernel_measures(point.quadrature,point.scatter;
        impurity_radial=Symbol(get(cfg,"impurity_radial","node")),
        bdd_quadrature=haskey(cfg,"bdd_quadrature"))
    usage = _equilibrium_plain((;kernels))
    causal && return usage
    if _is_matsubara(cfg)
        limits = LinkedCore.linked_matsubara_tolerances(cfg["tolerance"],cfg["poisson_tolerance"])
        usage["thermal"] = _equilibrium_plain((;history_source=resume ? :checkpoint : :solver,
            compression_requested=get(cfg,"matsubara_compress",false),
            mix_scope=:large_charge_error,poisson_update=:inverse_secant,limits...))
        if haskey(cfg,"field_steps")
            radial = lower_only ? 0 : get(cfg,"bdd_radial_order",0)
            usage["field"] = _equilibrium_plain((;stage=lower_only ? :lower_only : :field,
                lower=resume ? :checkpoint : :solver,zero_radial_order=0,
                field_radial_order=radial,vertex_radius=:grid_node,
                vertex_window_available=!lower_only && radial==0,
                extended_mass_available=!lower_only && radial==0))
        end
    elseif haskey(cfg,"field_steps")
        # На первом и последнем шаге пробной серии и на каждом кратном
        # периоду берётся прямой результат. Изменение решения о допуске
        # может ещё уменьшить число использованных ускоренных шагов.
        n = cfg["field_steps"]-_FIELD_DIRECT_TAIL
        available = _field_accelerated(cfg) ? n-2-div(n-1,cfg["field_audit_period"]) : 0
        usage["field"] = _equilibrium_plain((;requested=cfg["field_kinetics"],
            acceleration=_field_acceleration(cfg),max_accelerated_steps=available,
            direct_tail=min(cfg["field_steps"],_FIELD_DIRECT_TAIL),
            paired_quadrature=haskey(cfg,"field_quadrature") ? :last_input_check : :disabled))
    end
    return usage
end

function _equilibrium_observed_methods!(report)
    usage = report["method_usage"]
    if haskey(report,"field")
        rows = report["field"]["history"]
        method = usage["field"]
        enabled = method["acceleration"]=="eligible"
        all(r->r["method"]=="direct" || (enabled && r["method"]==method["requested"]),rows) ||
            error("unexpected field kinetics in accepted trajectory")
        method["direct_steps"] = count(r->r["method"]=="direct",rows)
        method["accelerated_steps"] = length(rows)-method["direct_steps"]
        method["accelerated_steps"]<=method["max_accelerated_steps"] ||
            error("field acceleration exceeded the direct audit schedule")
        method["comparison_steps"] = count(r->haskey(r,"comparison"),rows)
    elseif haskey(report,"matsubara")
        m = report["matsubara"]
        rows = m["history"]
        thermal = usage["thermal"]
        if !isempty(rows)
            for mode in ("direct","compressed","fallback")
                thermal[mode*"_steps"] = count(r->r["mode"]==mode,rows)
            end
            thermal["direct_steps"]+thermal["compressed_steps"]+thermal["fallback_steps"]==length(rows) &&
                (thermal["compression_requested"] || thermal["direct_steps"]==length(rows)) ||
                error("unexpected Matsubara scattering method")
        end
        if haskey(m,"continuation")
            b = m["continuation"]
            f = usage["field"]
            f["field_steps"] = length(get(b,"history",()))
            f["vertex_window_recorded"] = haskey(b,"vertex_window")
            f["extended_mass_recorded"] = haskey(b,"mass")
        end
    end
    return nothing
end

# Первая подстановка использует исходные шапки. Переход на площадь
# строит сплайн по пяти центрам до появления сохранённой меры.
function _bdd_causal_methods(op,input::Symbol,radial_order)
    order = get(op,"area_order",0)
    interpolation = input===:seed ? "linear" : op["interpolation"]
    return _equilibrium_plain((;input,interpolation,
        limiter=interpolation=="hermite5" ? get(op,"limiter","dyadic") : "unused",
        area_stencil=order==0 ? nothing : input===:centres ? 5 : get(op,"area_stencil",5),
        radial_order,charge=get(op,"contour_charge",false) ? :contour : :direct))
end

function _bdd_replay_methods(mode,radial_order,state_source)
    usage = _equilibrium_plain((;radial_order,state_source))
    if mode===:tails
        usage["energy_panels"] = "sampled_mass_check"
        usage["response"] = "pole_sum"
    end
    return usage
end
