# Здесь сравниваем то, что записал Solver. Воспроизведение матриц и проверка
# физических критериев по первичным данным остаются задачей Analysis.
const _BDD_PAIR_LIMITS = (relative=1e-10, profile_N0=1e-10, current_A_cm2=1e-6,
    vertex_A_cm2=1e-8, power_W_cm2=1e-9)
const _BDD_BALANCE_AMPS = ("spread","seam_L1","continuity_L1","collision_used","collision_fresh")
const _BDD_BALANCE_POWER = ("energy_continuity","seam_power","field_plus_used","field_plus_fresh")

function _bdd_match_plan(plan,report)
    for k in ("input_sha256","configuration","source_identity","channels","execution_options")
        get(report,k,nothing)==plan[k] || throw(ArgumentError("BDD pair changed $k"))
    end
    if haskey(plan,"bdd_layout")
        for k in ("bdd_layout","identities")
            get(report,k,nothing)==plan[k] || throw(ArgumentError("BDD pair changed $k"))
        end
    end
    p = report["passport"]
    for k in ("faces_nm","interfaces_nm","required_faces_nm","error_nm","tolerance_nm",
            "device_sha256","study_sha256","resolved_physics","donor_cells_cm2","cells",
            "sheet_cm2","k_nm_inv","radial_weights","E0_eV","L0_m","energy_meV",
            "radial_method","angular_method","lo_longitudinal")
        get(p,k,nothing)==plan["passport"][k] || throw(ArgumentError("BDD pair changed passport $k"))
    end
    _check_spatial_interfaces(p["faces_nm"],p["required_faces_nm"])
    length(p["faces_nm"])==1+sum(plan["configuration"]["cells"]) &&
        0<=p["error_nm"]<=p["tolerance_nm"]==_spatial_face_tolerance(last(p["required_faces_nm"])) ||
        throw(ArgumentError("invalid BDD pair geometry"))
    if haskey(plan,"restart_sha256")
        get(report,"restart_sha256",nothing)==plan["restart_sha256"] ||
            throw(ArgumentError("BDD pair changed restart origin"))
    end
end

# Читать решение теми же предикатами ядра. Независимую формулировку
# порогов и вычисление невязок по матрицам проверяет Analysis.
function _bdd_step_decision(row)
    fields(keys,r=row) = (;(Symbol(k)=>r[k] for k in keys)...)
    state = (;errors=fields(("r_sigma","r_n","r_p","r_excess","r_width","r_upper",
            "r_green","r_l","r_u")),transfer=fields(("before","amount")),
        gauss=fields(("r_P","mean","delta_U")),charge=fields(("number",)),
        check=fields(("r_K_n","r_K_p","r_identity","minimum_psd"),row["check"]),
        currents=(;balance=fields((_BDD_BALANCE_AMPS...,_BDD_BALANCE_POWER...))))
    return LinkedCore._field_numerical(state),LinkedCore._field_equations(state)
end

function _bdd_route(report)
    m,cfg = report["matsubara"],report["configuration"]
    b = m["continuation"]
    _bdd_rules_match(b) && b["stride"]==cfg["field_stride"] &&
        b["physical_validation"]==report["physical_validation"]=="pending" &&
        cfg["field_kinetics"]=="direct" && cfg["field_audit_period"]==1 ||
        throw(ArgumentError("unexpected BDD continuation rules"))
    get(cfg,"bdd_radial_order",nothing)===get(b,"radial_order",nothing) ||
        throw(ArgumentError("different BDD radial rule"))
    resume = b["resume"]
    rows = get(b,"history",[])
    counts = Dict("direct"=>0,"compressed"=>0,"fallback"=>0)
    # При рестарте траектория Мацубары перенесена, заново она не вычислялась.
    if !resume
        for row in m["history"]
            mode = row["mode"]
            haskey(counts,mode) && (mode=="direct" || get(cfg,"matsubara_compress",false)) &&
                (row["action"]!="free" || mode=="direct") ||
                throw(ArgumentError("unexpected Matsubara scattering mode"))
            counts[mode] += 1
        end
    end
    joint = refresh = accepted = blocks = 0
    switches = Int[]
    free = balanced = numerical = tail = 0
    for (i,row) in enumerate(rows)
        mode = row["mode"]
        expected = resume && i==1 ? "replay" : !resume && free==0 && mode=="prepare" ? "prepare" : "free"
        row["step"]==i && mode==expected || throw(ArgumentError("unexpected BDD step $i"))
        if mode=="free"
            iszero(row["amount"]) && haskey(row,"check") ||
                throw(ArgumentError("missing uncorrected BDD step $i"))
            passed,ok = _bdd_step_decision(row)
            numerical += passed
            balanced += ok
            tail = ok ? tail+1 : 0
            row["free_count"]==tail || throw(ArgumentError("changed BDD verdict on step $i"))
            free += 1
        end
        q = get(row,"prediction",nothing)
        isnothing(q) && continue
        mode=="prepare" || throw(ArgumentError("prediction on a direct BDD step"))
        refresh += q["refresh"]
        if haskey(q,"entry_peak")
            i>10 && q["entry_peak"]>1 && q["joint"] && q["refresh"] ||
                throw(ArgumentError("invalid BDD entry correction"))
            push!(switches,i)
        end
        if q["joint"]
            local_solve = q["blocks"]
            0<=local_solve["accepted"]<=local_solve["count"] ||
                throw(ArgumentError("invalid BDD block counts"))
            accepted += local_solve["accepted"]
            blocks += local_solve["count"]
            joint += 1
        end
    end
    b["free_count"]==tail && b["screen"]==_bdd_screen(b) ||
        throw(ArgumentError("changed BDD verdict"))
    route = Dict{String,Any}("status"=>b["status"],"resume"=>resume,"stride"=>b["stride"],
        "checkpoint"=>b["checkpoint"],"field_kinetics"=>cfg["field_kinetics"],
        "thermal_status"=>m["status"],"thermal_reused"=>resume,
        "compression_requested"=>get(cfg,"matsubara_compress",false),"thermal_calls"=>counts,
        "prepare_steps"=>count(r->r["mode"]=="prepare",rows),"joint_steps"=>joint,
        "refresh_steps"=>refresh,"entry_steps"=>switches,"blocks"=>blocks,
        "accepted_blocks"=>accepted,"free_steps"=>free,"balanced_tail"=>tail,
        "numerical_steps"=>numerical,"balanced_steps"=>balanced,
        "screen"=>b["screen"]["verdict"],"failed"=>b["screen"]["failed"],
        "missing"=>b["screen"]["missing"],"elapsed_seconds"=>report["elapsed_seconds"],
        "maxrss_bytes"=>report["maxrss_bytes"])
    if haskey(b,"bridge")
        z = b["bridge"]
        route["bridge"] = z["passed"]
        route["optical"] = z["optical"]["passed"]
        route["zero_audit"] = z["zero_audit"]["passed"]
        route["free_zero"] = z["free_zero"]["status"]
    end
    if haskey(b,"radial_order")
        route["radial_order"] = b["radial_order"]
        any(k->haskey(b,k),("mass","vertex","vertex_window","vertex_power")) &&
            throw(ArgumentError("nodal measurements for an integrated BDD state"))
    end
    if b["status"] in ("stationary","unbalanced")
        free==numerical==cfg["free_steps"] && (b["status"]=="stationary")==(tail==free) &&
            route["bridge"] && route["zero_audit"] && route["optical"] && b["flux_rule"]=="complex-energy-v1" ||
            throw(ArgumentError("incomplete BDD free steps"))
        haskey(b,"radial_order") && return route
        w,mass = b["vertex_window"],b["mass"]
        free==w["count"] &&
            mass["kind"]==b["mass_rule"] && mass["source"]=="used" &&
            mass["status"] in ("conditional","unresolved") &&
            all(k->haskey(report["mode_files"],k)==(mass["status"]=="conditional"),
                ("bdd_mass_h","bdd_mass_Y0")) ||
            throw(ArgumentError("incomplete BDD measurements"))
        v,h = b["vertex"],b["vertex_power"]
        b["currents"]["current"]==v["bdd"] && last(v["current"])==last(v["bdd"]) &&
            b["currents"]["flux"]==h["bdd"] && last(h["flux"])==last(h["bdd"]) &&
            0<=v["projection_error"]<=1e-8 && 0<=h["projection_error"]<=1e-8 &&
            isapprox(sum(abs,diff(h["flux"])-h["bath"]),h["continuity_L1"];atol=1e-14) ||
            throw(ArgumentError("inconsistent BDD vertex measurements"))
        route["mass"] = mass["status"]
        route["window"] = w["status"]
        route["window_passed"] = w["passed"]
        route["window_direct_count"] = w["direct_count"]
    end
    return route
end

function _bdd_compare_rows!(errors,a,b;entry=false)
    if entry
        # У подготовленного used нет предыдущей попытки. В replay эти
        # события недопустимы, измерения состояния остаются обязательными.
        a = filter(p->first(p) ∉ ("halving","occupied_transfer"),a)
    end
    keys(a)==keys(b) || throw(ArgumentError("different BDD step fields"))
    for (key,x) in a
        key=="step" && continue
        entry && key in ("mode","before","amount","r_green","r_l","r_u") && continue
        y = b[key]
        if x isa AbstractDict
            _bdd_compare_rows!(errors,x,y)
        elseif key in ("mode","free_count")
            x==y || throw(ArgumentError("different BDD step $key"))
        else
            unit = key in ("current","removed_current",_BDD_BALANCE_AMPS...) ? "current_A_cm2" :
                key in ("flux","field","used","fresh",_BDD_BALANCE_POWER...) ? "power_W_cm2" : "relative"
            size(x)==size(y) || throw(ArgumentError("different BDD $key dimensions"))
            gap = x isa Number ? abs(x-y) : maximum(abs,x-y)
            isfinite(gap) || throw(ArgumentError("nonfinite BDD $key"))
            errors[unit] = max(errors[unit],gap)
        end
    end
end

function _bdd_comparison(a,b)
    !a["resume"] && b["resume"] && a["checkpoint_sha256"]==b["checkpoint_sha256"] &&
        a["rule"]==b["rule"] && a["shift"]==b["shift"] &&
        get(a,"radial_order",nothing)===get(b,"radial_order",nothing) ||
        throw(ArgumentError("BDD replay does not start at the primary checkpoint"))
    rows = a["history"]
    free = filter(r->r["mode"]=="free",rows)
    n = length(free)
    entry = length(rows)-n
    replay = b["history"]
    entry>0 && rows[entry]["mode"]=="prepare" && length(replay)>=n+1 &&
        first(replay)["mode"]=="replay" || throw(ArgumentError("missing BDD replay steps"))
    limits = _equilibrium_plain(_BDD_PAIR_LIMITS)
    errors = Dict(k=>0. for k in keys(limits))
    _bdd_compare_rows!(errors,rows[entry],first(replay);entry=true)
    issues = String[]
    for i in eachindex(free)
        _bdd_compare_rows!(errors,free[i],replay[i+1])
        _bdd_step_decision(free[i])==_bdd_step_decision(replay[i+1]) ||
            push!(issues,"free.$i")
    end
    complete = a["status"] in ("stationary","unbalanced")
    if a["status"]!="budget"
        a["status"]==b["status"] || push!(issues,"status")
        for key in ("failed","missing","verdict")
            a["screen"][key]==b["screen"][key] || push!(issues,"screen.$key")
        end
    end
    if complete && b["status"] in ("stationary","unbalanced")
        for (section,key) in (("mass","status"),("vertex_window","status"),
                ("vertex_window","passed"),("vertex_window","direct_count"))
            haskey(a,"radial_order") && continue
            a[section][key]==b[section][key] || push!(issues,"$section.$key")
        end
        errors["profile_N0"] = sum(abs,a["charge"]["profile"]-b["charge"]["profile"])
        for (section,key,unit) in (("currents","current","current_A_cm2"),
                ("currents","flux","power_W_cm2"),("vertex","current","vertex_A_cm2"),
                ("vertex_power","flux","power_W_cm2"))
            haskey(a,"radial_order") && section!="currents" && continue
            errors[unit] = max(errors[unit],maximum(abs,a[section][key]-b[section][key]))
        end
    end
    append!(issues,sort([k for k in keys(errors) if !(errors[k]<=limits[k])]))
    verdict = !isempty(issues) ? "mismatch" : complete ? "matched" : "incomplete"
    return Dict("verdict"=>verdict,"free_steps_compared"=>n,"issues"=>issues,
        "max_error"=>errors,"limits"=>limits)
end

"""
    compare_equilibrium_pair(directory; primary=joinpath(directory,"primary"))

Прочитать сохранённые check, primary и replay без записи. Сверить входы
контрольной точки, наблюдаемые и решения о допуске свободных шагов.
Для архива нужны исходное ядро и одинаковые деревья обоих расчётов.
Независимое чтение выходных матриц остаётся отдельной проверкой.
"""
function compare_equilibrium_pair(directory::AbstractString;primary=joinpath(directory,"primary"))
    plan = TOML.parsefile(joinpath(directory,"check.toml"))
    plan["process"]=="checked" && plan["source_identity"]["core"]==_package_source_identity(QCLNEGF) ||
        throw(ArgumentError("need a BDD check with the original Solver"))
    reports = Dict{String,Any}()
    result = Dict{String,Any}("source_identity"=>plan["source_identity"],
        "input_sha256"=>plan["input_sha256"],"physical_validation"=>"pending")
    for (name,path) in (("primary",primary),("replay",joinpath(directory,"replay")))
        check = copy(plan)
        report = _bdd_checkpoint(path,check).t
        digest = pop!(check,"restart_sha256")
        report["process"]=="completed" || throw(ArgumentError("incomplete BDD $name"))
        if name=="primary"
            !haskey(report,"restart_sha256") || throw(ArgumentError("expected an original BDD primary"))
        else
            check["restart_sha256"] = result["primary"]["summary_sha256"]
            get(plan,"restart_sha256",check["restart_sha256"])==check["restart_sha256"] ||
                throw(ArgumentError("BDD profile origin changed"))
        end
        _bdd_match_plan(check,report)
        route = result[name] = _bdd_route(report)
        route["summary_sha256"] = digest
        reports[name] = report["matsubara"]["continuation"]
    end
    result["comparison"] = _bdd_comparison(reports["primary"],reports["replay"])
    result["checkpoint_sha256"] = reports["primary"]["checkpoint_sha256"]
    return result
end
