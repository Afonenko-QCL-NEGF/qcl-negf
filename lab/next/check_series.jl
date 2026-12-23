# Только подготовка. Один процесс проверяет все карточки до публикации плана.
using Pkg, TOML, QCLNEGFRunner

function freeze(specification, root, default_evidence=nothing)
    spec = TOML.parsefile(specification)
    fallback = isnothing(default_evidence) ? !haskey(spec,"card") : parse(Bool,default_evidence)
    evidence = get(spec,"evidence",fallback)
    for variant in spec["variants"]
        directory = joinpath(root,variant["name"])
        card = joinpath(directory,"inputs","v843","case.toml")
        changes = get(variant,"set",Dict())
        if !isempty(changes)
            config = merge(TOML.parsefile(card),changes)
            open(io->TOML.print(io,config;sorted=true),card,"w")
        end
        job = merge(spec["resources"],get(variant,"resources",Dict()))
        cpus = job["cpus"]=="rings" ? TOML.parsefile(card)["rings"] : job["cpus"]
        plan = plan_equilibrium_pair(card;cpus,
            memory_bytes=Base.checked_mul(job["memory_mib"],2^20),
            disk_bytes=Base.checked_mul(job["disk_mib"],2^20),
            evidence=get(variant,"evidence",evidence))
        plan["passport"]["device"]=="dupont-v843" || error("expected Dupont V843")
        open(io->TOML.print(io,plan;sorted=true),joinpath(directory,"check.toml"),"w")
    end
end

freeze(ARGS...)
