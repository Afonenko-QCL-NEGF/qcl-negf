# Только подготовка. Один процесс проверяет все карточки до публикации плана.
using Pkg, TOML, QCLNEGFRunner

function freeze(specification, root, common)
    spec = TOML.parsefile(specification)
    # Путь card разрешён относительно исходного файла в series.py до переноса.
    # По факту присутствия ключа в копии определить профиль невозможно.
    common in ("true","false") || throw(ArgumentError("expected resolved series kind"))
    standard = common=="true"
    evidence = get(spec,"evidence",standard)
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
        capture = get(variant,"evidence",evidence)
        standard && capture!==true && throw(ArgumentError("IV50 series requires evidence"))
        plan = plan_equilibrium_pair(card;cpus,
            memory_bytes=Base.checked_mul(job["memory_mib"],2^20),
            disk_bytes=Base.checked_mul(job["disk_mib"],2^20),
            evidence=capture)
        plan["passport"]["device"]=="dupont-v843" || error("expected Dupont V843")
        open(io->TOML.print(io,plan;sorted=true),joinpath(directory,"check.toml"),"w")
    end
end

freeze(ARGS...)
