# Общий вход для диагностического нуля до допуска в поле.
# При передаче сохранять структуру examples и runner с подписанными YAML.
using Pkg, SHA, TOML, QCLNEGFRunner

const IV50_ROOT = normpath(joinpath(@__DIR__,"..",".."))
const IV50_SOURCE = joinpath(IV50_ROOT,"examples","v843-spectrum")

function iv50_zero_config(;projection="coordinates",interface="local_product",measure="M",radial_order=0)
    projection in ("coordinates","Q23") && interface in ("local_product","amplitude") &&
        measure in ("M","F") || throw(ArgumentError("unknown IV50 control"))
    cfg = TOML.parsefile(joinpath(IV50_SOURCE,"iv50-default.toml"))
    cfg["rank"]==23 && cfg["interface_count"]==8 && cfg["rings"]==23 &&
        cfg["gauss_orders"]==ones(Int,23) && length(cfg["gauss_edges"])==24 &&
        cfg["bdd_radial_order"]==2 && cfg["study"]=="zero-50K.yaml" ||
        error("review changed IV50 default")
    # Ноль оставляет прежний узловой контроль. Вариант GL2 использует
    # ровно тот же порядок, что и поле исходной карточки.
    radial_order isa Int && radial_order in (0,cfg["bdd_radial_order"]) ||
        throw(ArgumentError("expected nodal control or the field radial order"))
    iszero(radial_order) && delete!(cfg,"bdd_radial_order")
    cfg["bdd_coordinates"] = projection=="coordinates"
    if cfg["bdd_coordinates"]
        cfg["rank"] = sum(cfg["cells"])
        cfg["interface_count"] = 0
    end
    cfg["bdd_interface"] = interface
    if measure=="F"
        edges = cfg["gauss_edges"]
        cfg["gauss_edges"] = sort(vcat(edges,[(edges[i]+edges[i+1])/2 for i in 7:9]))
        cfg["rings"] = length(cfg["gauss_edges"])-1
        cfg["gauss_orders"] = ones(Int,cfg["rings"])
    end
    return cfg
end

function iv50_zero_plan(root;cpus,memory_bytes,disk_bytes,prepare_history=0,
        projection="coordinates",interface="local_product",measure="M",radial_order=0)
    cfg = iv50_zero_config(;projection,interface,measure,radial_order)
    (ispath(root) || islink(root)) && throw(ArgumentError("expected a new IV50 directory"))
    device = joinpath(root,"inputs","v843")
    mkpath(device)
    input = joinpath(device,"case.toml")
    open(io->TOML.print(io,cfg;sorted=true),input,"w")
    for name in (cfg["study"],"devices.yaml","dupont-v843.yaml")
        cp(joinpath(IV50_SOURCE,name),joinpath(device,name))
    end
    ref = joinpath("runner","examples","config","reference-2019-70k.yaml")
    mkpath(dirname(joinpath(root,ref)))
    cp(joinpath(IV50_ROOT,ref),joinpath(root,ref))
    plan = plan_causal_zero(input;cpus,memory_bytes,disk_bytes,prepare_history)
    axes = plan["bdd_layout"]["axes"]
    plan["passport"]["device"]=="dupont-v843" && axes["k"]==axes["k_prime"] &&
        all(>(0),axes["k"]["weights"]) && plan["versions"]["tree_verified"] ||
        error("unexpected IV50 plan")
    open(io->TOML.print(io,plan;sorted=true),joinpath(root,"check.toml"),"w")
    origin = Dict{String,Any}("profile"=>"v843-iv50-zero","scope"=>"diagnostic",
        "projection"=>projection,"interface"=>interface,"measure"=>measure,
        "prepare_history"=>prepare_history,"radial_order"=>radial_order,
        "lattice_K"=>plan["passport"]["lattice_K"],"voltage_per_period_V"=>plan["passport"]["voltage_per_period_V"],
        "input_sha256"=>plan["input_sha256"],
        "default_sha256"=>bytes2hex(open(sha256,joinpath(IV50_SOURCE,"iv50-default.toml"))),
        "check_sha256"=>bytes2hex(open(sha256,joinpath(root,"check.toml"))))
    open(io->TOML.print(io,origin;sorted=true),joinpath(root,"origin.toml"),"w")
    return plan
end

if abspath(PROGRAM_FILE)==abspath(@__FILE__)
    length(ARGS) in (4,8,9) || error("OUTPUT CPUS MEMORY_MIB DISK_MIB [PROJECTION IFR MEASURE DEPTH [RADIAL_ORDER]]")
    controls = length(ARGS)==4 ? (;) :
        (;projection=ARGS[5],interface=ARGS[6],measure=ARGS[7],prepare_history=parse(Int,ARGS[8]),
          radial_order=length(ARGS)==9 ? parse(Int,ARGS[9]) : 0)
    plan = iv50_zero_plan(ARGS[1];cpus=parse(Int,ARGS[2]),
        memory_bytes=Base.checked_mul(parse(Int,ARGS[3]),2^20),
        disk_bytes=Base.checked_mul(parse(Int,ARGS[4]),2^20),controls...)
    TOML.print(stdout,plan["zero"];sorted=true)
end
