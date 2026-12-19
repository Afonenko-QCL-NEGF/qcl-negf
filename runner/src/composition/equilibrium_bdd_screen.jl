# Вердикт одного дискретного расчёта до независимого чтения.
# Ошибка измеренного профиля уже опровергает приёмку данной сетки.
# Малая ошибка сама по себе не доказывает разрешение пиков и хвостов.
const _BDD_SCREEN_RULE = "bdd-physical-v1"

function _bdd_screen(b)
    failed = String[]
    missing = String[]
    metrics = Dict{String,Any}()
    status = b["status"]
    bridge = get(b,"bridge",nothing)
    z = isnothing(bridge) ? nothing : get(bridge,"free_zero",nothing)
    if isnothing(bridge)
        push!(missing,"zero_bridge")
    elseif !bridge["passed"]
        push!(failed,"zero_bridge")
    end
    if isnothing(z) || z["measured_count"]!=5
        push!(missing,"zero_free")
    else
        z["numerical_passed"] || push!(failed,"zero_free")
        z["charge_passed"] || push!(failed,"zero_charge")
        z["spectral_window_passed"] || push!(missing,"zero_mass")
    end
    rows = [r for r in get(b,"history",()) if r["mode"]=="free"]
    if status=="drift"
        push!(failed,"free_drift")
    elseif !(status in ("stationary","unbalanced")) || length(rows)<8
        push!(missing,"free_field")
    end
    # Учитываем худший шаг без подгонки. История replay начинается
    # с прежней подготовленной точки и сама в проверку не входит.
    function record(key,unit,limit,value)
        worst,i = findmax(value.(rows))
        isfinite(worst) || error("нечисловая проверка БДД")
        metrics[key] = Dict("step"=>rows[i]["step"],"value"=>worst,"unit"=>unit,"limit"=>limit)
        worst<=limit || push!(failed,key)
    end
    if !isempty(rows)
        record("number","N0",1.e-10,r->abs(r["number"]-1))
        record("direct_number","N0",1.e-10,r->abs(r["direct_number"]-1))
        record("number_difference","N0",1.e-10,r->abs(r["number"]-r["direct_number"]))
        record("profile_L1","N0",1.e-10,r->r["direct_difference"])
        record("poisson","relative",1.e-9,r->r["r_P"])
        record("jump","relative",1.e-10,r->r["jump_error"])
        record("minimum_psd_defect","relative",1.e-10,r->max(0.,-minimum(r["check"]["minimum_psd"])))
        # Эта сумма не включает внешние полюса. Проверяется полнота
        # вместе с хвостами, по одному окну положительного решения нет.
        value,i = findmax([maximum(r["check"]["spectral_error_by_ring"]) for r in rows])
        metrics["sampled_mass_error"] = Dict("value"=>value,"unit"=>"relative","step"=>rows[i]["step"])
    end
    w = get(b,"vertex_window",nothing)
    if isnothing(w) || w["status"]=="unknown"
        push!(missing,"current_power")
    elseif !w["passed"]
        push!(failed,"current_power")
    end
    # Обязательные внешние проверки нельзя получить из одного summary.
    append!(missing,["spectral_mass_and_occupation","resolved_integrals",
        "independent_read","restart","second_start","refinement"])
    return Dict("verdict"=>isempty(failed) ? "unknown" : "rejected",
        "scope"=>"single_discretization","failed"=>failed,"missing"=>missing,
        "measured_free_steps"=>length(rows),"metrics"=>metrics)
end
