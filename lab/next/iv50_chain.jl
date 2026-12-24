# Малый диагностический нуль GL2. Единственный аргумент — каталог с
# field.toml и zero/. Результаты остаются в текущем рабочем каталоге.
using Pkg, TOML
import QCLNEGFRunner as R

const DIRECT = last(R._zero_route(0)).options
const LATE = (;DIRECT..., mode=:neutral, prepare_steps=6, prepare_history=0)
const REPLAY_KEYS = ("previous_sha256", "causal_sha256", "metrics", "currents",
                     "transfer", "mode_files", "radial", "nodes", "used_mu", "fresh_mu")

function digest(path)
    isfile(path) && !islink(path) || error("missing or linked input $path")
    return R._linked_file_digest(path)
end

function check_replay(a, b)
    for key in REPLAY_KEYS
        isequal(a[key], b[key]) || error("different replay $key")
    end
end

# Каждый шаг использует собственный каталог. Память освобождается между
# шагами, на диске одновременно остаются поздняя подготовка и шесть выходов.
function resources(card, plan)
    function estimate(name, a)
        causal = (a.subdivisions, a.interpolation, a.area_order, a.area_rule, a.area_stencil,
                  a.thermal_scattering, a.prepare_steps, a.prepare_history, a.packed_area, a.mode===:free)
        row = R._run_equilibrium(card, abspath(name); check=true, causal)
        R._bdd_match_plan(plan, row)
        @assert row["toolchain"]==plan["toolchain"]
        return row["environment"]
    end
    late = estimate("late", LATE)
    free = estimate("free", DIRECT)
    mass = R._zero_mass_storage(plan["configuration"], Dict("storage"=>free["field_storage"]))
    memory = max(late["required_memory_bytes"],
                 Base.checked_add(free["required_memory_bytes"], mass["memory_bytes"]))
    output = Base.checked_add(free["required_disk_bytes"], mass["disk_bytes"])
    disk = Base.checked_add(late["required_disk_bytes"], Base.checked_mul(6, output))
    disk = Base.checked_add(disk, 2^20) # индекс и временная копия при публикации
    R._with_execution_threads() do
        R._admit_execution_resources(; memory_bytes=memory, disk_bytes=disk, directory=pwd())
    end
    return (;late, free, memory, disk)
end

function chain(base)
    for name in ("index.toml", "late", "free", "replay", "free2", "free3", "free4", "free5")
        (ispath(name) || islink(name)) && error("existing chain output $name")
    end
    card, source = joinpath(base, "field.toml"), joinpath(base, "zero")
    seed = joinpath(source, "seed")
    planfile, sourcefile = joinpath(source, "check.toml"), joinpath(source, "summary.toml")
    plan_sha, source_sha = digest(planfile), digest(sourcefile)
    plan, old = TOML.parsefile(planfile), TOML.parsefile(sourcefile)
    v, cfg = plan["versions"], plan["configuration"]
    @assert v["tree_verified"] && R._bdd_versions()==v && digest(card)==plan["input_sha256"]
    for (path, key) in (("tree.rev", "core_git_tree_sha1"), ("core.rev", "core_revision"))
        isfile(path) && readchomp(path)!=v[key] && error("changed $key")
    end
    @assert plan["passport"]["lattice_K"]==300 && plan["passport"]["voltage_per_period_V"]==0
    @assert cfg["bdd_radial_order"]==2 && cfg["bdd_interface"]=="local_product" && cfg["bdd_coordinates"]
    @assert cfg["rank"]==7 && cfg["rings"]==4 && plan["zero"]["prepare_history"]==3
    @assert old["process"]=="completed" && old["replayed"] && old["seed_status"]=="causal_seed"
    @assert old["stage"]=="replay" && old["physical_validation"]=="pending"
    fine = R._bdd_batch_row(source, old, plan, "fine")
    before = R._bdd_batch_row(source, old, plan, "free")
    @assert fine["toolchain"]==before["toolchain"]==plan["toolchain"]
    prior = old["summaries"]
    @assert fine["metrics"]["roots"]>0 && fine["previous_sha256"]==prior["prepared"]
    @assert fine["radial"]["order"]==2 && length(fine["nodes"])==48
    @assert before["metrics"]["roots"]==0 && before["previous_sha256"]==prior["fine"]
    @assert before["radial"]==fine["radial"] && before["nodes"]==fine["nodes"]
    @assert old["first_failure"]==R._zero_failure(before)=="direct_number"
    for name in ("seed", "replay")
        @assert digest(joinpath(source, name, "summary.toml"))==prior[name]
    end
    check_replay(before, TOML.parsefile(joinpath(source, "replay", "summary.toml")))
    for name in ("free", "replay")
        @assert digest(joinpath(source, name, "mass", "summary.toml"))==old["mass_sha256"]
    end
    budget = resources(card, plan)
    @show v budget.memory budget.disk before["metrics"]
    summaries, masses = Dict{String,String}(), Dict{String,String}()
    index = Dict{String,Any}(
        "process"=>"started", "physical_validation"=>"pending", "diagnostic_only"=>true,
        "input_sha256"=>plan["input_sha256"], "source_sha256"=>source_sha,
        "plan_sha256"=>plan_sha, "fine_sha256"=>prior["fine"], "stage"=>"fine",
        "replayed"=>false, "free_steps"=>0, "first_failure"=>"pending",
        "summaries"=>summaries, "mass_sha256"=>masses,
        "required_memory_bytes"=>budget.memory, "required_disk_bytes"=>budget.disk)
    publish() = R._equilibrium_publish(pwd(), index, "index.toml")
    function step(name, restart, previous, mu=nothing)
        GC.gc()
        direct = !isnothing(mu)
        options = direct ? DIRECT : LATE
        env = direct ? budget.free : budget.late
        @assert digest(joinpath(restart, "summary.toml"))==previous
        row = @time R._causal_step(card, seed, abspath(name); restart, mass=direct, options...)
        R._bdd_match_plan(plan, row)
        @assert row["toolchain"]==plan["toolchain"]
        @assert row["versions"]==v && row["previous_sha256"]==previous && row["restart_sha256"]==prior["seed"]
        @assert row["radial"]==fine["radial"] && row["nodes"]==fine["nodes"] && row["rule"]==fine["rule"]
        for key in ("required_memory_bytes", "required_disk_bytes", "field_storage")
            @assert row["environment"][key]==env[key]
        end
        if direct
            @assert row["metrics"]["roots"]==0 && row["used_mu"]==row["fresh_mu"]==mu
            @assert length(row["transfer"]["rows"])==48 && !row["transfer"]["correction"]
            @assert row["transfer"]["stride"]==0 && !haskey(row, "preparation")
            masses[name] = digest(joinpath(name, "mass", "summary.toml"))
            if name!="replay"
                index["free_steps"] += 1
                index["first_failure"] = R._zero_failure(row)
            end
        else
            @assert row["metrics"]["roots"]>0 && row["preparation"]["initial_mu"]==fine["fresh_mu"]
            @assert length(row["preparation"]["log"])==6 && row["causal"]["prepare_history"]==0
        end
        summaries[name] = digest(joinpath(name, "summary.toml"))
        index["stage"] = name
        publish()
        @show name row["metrics"] index["first_failure"] time() Sys.maxrss()
        flush(stdout)
        return row
    end
    publish()
    try
        late = step("late", joinpath(source, "fine"), prior["fine"])
        mu = late["fresh_mu"]
        free = step("free", abspath("late"), summaries["late"], mu)
        replay = step("replay", abspath("late"), summaries["late"], mu)
        check_replay(free, replay)
        @assert masses["free"]==masses["replay"]
        index["replayed"] = true
        publish()
        last_step = "free"
        for j in 2:5
            index["first_failure"]=="pending" || break
            name = "free$j"
            step(name, abspath(last_step), summaries[last_step], mu)
            last_step = name
        end
        @assert digest(planfile)==plan_sha && digest(sourcefile)==source_sha
        @assert digest(card)==index["input_sha256"] && R._bdd_versions()==v
        index["process"] = index["first_failure"]=="pending" ? "completed" : "stopped"
    catch
        index["process"] = "failed"
        rethrow()
    finally
        publish()
    end
    return index
end

@time chain(abspath(only(ARGS)))
