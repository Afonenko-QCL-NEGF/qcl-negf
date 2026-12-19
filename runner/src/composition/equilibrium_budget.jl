# Размеры выводятся по фактическим осям. Проверка дефекта проекции и
# независимости интерфейсных зондов остаётся за решателем при построении Q.
function _bdd_dimensions(input,point)
    cfg = input.cfg
    z,e,k = length(point.g.x),length(point.g.ε),length(point.g.κ)
    z==input.nz && e==input.ne && k==cfg["rings"] ||
        throw(ArgumentError("BDD grid dimensions differ from input"))
    count = cfg["interface_count"]
    periods = cfg["periods"]
    modes = periods * cfg["modes"]
    retained = cfg["rank"] - count
    if count > 0
        count==length(point.p.interfaces) && sum(iszero,point.p.interfaces)==1 &&
            retained<=min(z,big(modes)*periods) ||
            throw(ArgumentError("BDD extension requires all interfaces, the seam and enough mode directions"))
    end
    return Dict("cells"=>z,"energy_nodes"=>e,"rings"=>k,"window_cells"=>z*periods,
        "window_modes"=>modes,"chain_cells"=>z*cfg["bdd_periods"],"rank"=>cfg["rank"],
        "retained_modes"=>retained,"interface_count"=>count)
end

# Предварительная оценка без фиктивной подмены локального HardwareProfile.
# В слоте заново проверяем фактические ресурсы, включая уже занятую память.
function _bdd_slot_estimate(budget,memory,disk)
    margin = _execution_memory_margin(budget.memory_bytes)
    memory <= budget.memory_bytes - margin ||
        throw(ArgumentError("BDD needs $memory bytes plus $margin bytes of headroom"))
    disk <= budget.disk_bytes || throw(ArgumentError("insufficient BDD disk budget"))
    return Dict{String,Any}("source"=>"planned_slot","julia_threads"=>budget.cpus,
        "memory_budget_bytes"=>budget.memory_bytes,"available_disk_bytes"=>budget.disk_bytes,
        "safety_margin_bytes"=>margin,"required_memory_bytes"=>memory,"required_disk_bytes"=>disk)
end

"""
    plan_equilibrium_pair(card; cpus, memory_bytes, disk_bytes, evidence=false)

Проверить геометрию, версии и размеры новой пары БДД для указанной заявки.
Потоки локальной Julia не меняются. Результат служит входом `frozen` для
`run_equilibrium_pair`. Память и диск исполнителя проверяются при старте
и перед повтором. Для проверки дерева Solver предварительно загрузите Pkg.
"""
function plan_equilibrium_pair(card::AbstractString; cpus::Int, memory_bytes::Int,
        disk_bytes::Int, evidence::Bool=false)
    min(cpus,memory_bytes,disk_bytes)>0 || throw(ArgumentError("expected positive BDD resources"))
    budget = (;cpus,memory_bytes,disk_bytes)
    plan = run_equilibrium_pair(card,tempname();check=true,budget,evidence)
    plan["versions"]["tree_verified"] || throw(ArgumentError("load Pkg to verify the Solver tree"))
    return plan
end

function _bdd_match_frozen(frozen,plan)
    env,actual = frozen["environment"],plan["environment"]
    frozen["process"]=="checked" && env["source"]=="planned_slot" ||
        throw(ArgumentError("expected a frozen BDD plan"))
    _bdd_match_plan(frozen,plan)
    for (a,b,fields) in (
            (frozen,plan,("dimensions","pair_disk_bytes","pair_storage","free_evidence","evidence_disk_bytes","measure")),
            (env,actual,("julia_threads","required_memory_bytes","required_disk_bytes")),
            (frozen["versions"],plan["versions"],("core_revision","core_git_tree_sha1","julia")),
            (frozen["toolchain"],plan["toolchain"],("project_sha256","manifest_sha256")))
        for key in fields
            a[key]==b[key] || throw(ArgumentError("frozen BDD plan differs in $key"))
        end
    end
    frozen["versions"]["tree_verified"] && plan["versions"]["tree_verified"] ||
        throw(ArgumentError("unverified Solver in BDD plan"))
    slot = get(actual,"slot",nothing)
    if !isnothing(slot)
        slot["memory_bytes"]==env["memory_budget_bytes"] && slot["disk_bytes"]==env["available_disk_bytes"] ||
            throw(ArgumentError("slot differs from frozen BDD request"))
    end
end
