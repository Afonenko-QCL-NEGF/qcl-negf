# Изменяется только правило интегрирования наблюдаемого. Сам шаг, его
# инжекции и родитель остаются неизменными, выход нельзя дать на рестарт.
const _BDD_OBSERVABLE_SCHEMA = "qcl-negf-bdd-thermal-observable-v1"

function _bdd_observable_storage(m,full,z,r,k,q,workers)
    # Solver обрабатывает по одному кольцу. Включены полоса для БПФ,
    # рабочая память потоков и верхняя линия с обоими продолжениями.
    n = big(q)*m
    work = 128big(2)^20 + 16n*(16r^2+160+24workers) + 16big(full)*(8r^2+8z+6(r+2))
    arrays = 8*(n*k+4z*k+4z)+48r^2*k
    disk = arrays+4big(2)^20
    memory = work+disk
    max(memory,disk)<=typemax(Int) || throw(ArgumentError("BDD observable storage overflow"))
    return (;memory=Int(memory),disk=Int(disk),observable_buffers=Int(work),observable_arrays=Int(arrays))
end

function _bdd_observable_input(directory)
    file = joinpath(abspath(directory),"summary.toml")
    isdir(dirname(file)) && !islink(dirname(file)) && isfile(file) && !islink(file) ||
        throw(ArgumentError("missing BDD observable input"))
    raw = read(file)
    digest = bytes2hex(sha256(raw))
    return (;root=dirname(file),t=TOML.parse(String(raw)),digest)
end

function _bdd_observable_files(input)
    t = input.t
    Set(name for name in readdir(input.root) if endswith(name,".bin")) ==
        Set(name*".bin" for name in keys(t["mode_files"])) ||
        throw(ArgumentError("different BDD observable files"))
end

function _bdd_observable_transfer(step,previous,report)
    t,p = step.t,previous.t
    tr = get(t,"transfer",nothing)
    tr isa AbstractDict && all(k->!haskey(tr,k),("charge","kinetic","constrained")) &&
        all(k->!haskey(t,k),("preparation","source_preparation","frozen")) ||
        throw(ArgumentError("unexpected BDD observable preparation"))
    isequal(t["causal"],report["causal"]) && t["previous_sha256"]==previous.digest==report["previous_sha256"] &&
        t["used_mu"]===p["fresh_mu"] && t["metrics"]["roots"]===0 &&
        get(tr,"passed",false)===true && get(tr,"correction",true)===false && get(tr,"stride",nothing)===0 ||
        throw(ArgumentError("BDD observable requires an uncorrected free step"))
    # Рестарт ниже уже проверяет обе контрольные суммы и сами файлы.
    # Здесь нужна побитовая передача n, p и U, включая формат хранения.
    for field in ("n","p","U")
        isequal(t["mode_files"]["bdd_used_"*field],p["mode_files"]["bdd_fresh_"*field]) ||
            throw(ArgumentError("different BDD observable transfer $field"))
    end
    _bdd_observable_files(step)
    _bdd_observable_files(previous)
    return nothing
end

function _bdd_observable_write(root,header,obs)
    mkpath(dirname(root))
    mkdir(root)
    files = Dict{String,Any}()
    for (prefix,arrays) in (("profile",obs.profiles),("potential",obs.potentials),("mass",obs.matrices))
        for (method,array) in pairs(arrays)
            key = "bdd_$(prefix)_$(method)"
            files[key] = _equilibrium_binary(root,key,array)
        end
    end
    files["bdd_factors"] = _equilibrium_binary(root,"bdd_factors",obs.factors)
    header["mode_files"] = files
    header["report"] = _equilibrium_plain(obs.report)
    _equilibrium_publish(root,header)
    return header
end

function _bdd_observable!(root,card,source,restart,step,report,state,point,problem,chain,kT;check)
    previous = _bdd_observable_input(restart)
    current = copy(report)
    _bdd_causal_restart(step.root,current)
    current["previous_sha256"]==step.digest || throw(ArgumentError("changed BDD observable step"))
    _bdd_observable_transfer(step,previous,report)
    t,op = step.t,step.t["causal"]
    header = Dict{String,Any}("schema"=>_BDD_OBSERVABLE_SCHEMA,"physical_validation"=>"pending",
        "input_sha256"=>report["input_sha256"],"source_sha256"=>report["restart_sha256"],
        "previous_sha256"=>previous.digest,"step_sha256"=>step.digest,"causal_sha256"=>t["causal_sha256"],
        "versions"=>report["versions"],"mode_endian"=>report["mode_endian"])
    check && return merge(header,Dict("process"=>"checked","environment"=>report["environment"]))
    rule = (;(Symbol(k)=>v for (k,v) in pairs(report["rule"]))...)
    nodes = LinkedCore.linked_bdd_causal_nodes(state.order;area_rule=:midpoint)
    q = length(nodes)
    packed = haskey(op,"area_format")
    shape = (problem.r,problem.r,rule.length,problem.nk,q)
    getblock = _bdd_area_store(step.root,shape;previous=true,packed,used_only=true)
    # Упакованные блоки пользуются одним буфером распаковки.
    guard = ReentrantLock()
    storage = (;get=(name,j,k)->lock(()->getblock(name,j,k),guard))
    profile = read!(joinpath(step.root,"bdd_I.bin"),Matrix{Float64}(undef,problem.nz,problem.nk))
    data = (;rule,nodes,used=(;U=state.U),used_mu=t["used_mu"],data=(;I=profile),
        metrics=(;roots=t["metrics"]["roots"]),limiter=get(state,:limiter,:dyadic),
        radial=get(state,:radial,nothing))
    obs = LinkedCore.linked_bdd_thermal_measure(problem,chain,data,storage,kT;
        restart=state,area_stencil=op["area_stencil"],coarse=(6,8),fine=(8,2(q+1)),
        electrostatics=(;profiles=point.profiles,grids=point.g,scales=point.s))
    # Повторно сверяем источники до публикации результатов длительного измерения.
    _bdd_checkpoint(source,current;measurement=true)
    current["restart_sha256"]==header["source_sha256"] && !islink(card) &&
        _linked_file_digest(card)==header["input_sha256"] || throw(ArgumentError("changed BDD observable source"))
    for input in (previous,step)
        _bdd_causal_restart(input.root,current)
        current["previous_sha256"]==input.digest || throw(ArgumentError("changed BDD observable input"))
        _bdd_observable_files(input)
    end
    return _bdd_observable_write(root,header,obs)
end

"""
    measure_equilibrium_thermal(card, source, step, directory; restart, check=false)

Измерить свободный шаг в нулевом поле. Требуются исходная нижняя линия
`source`, полный предшественник `restart` и полный `step` на той же сетке.
При `check=true` проверить цепочку и ресурсы без записи и измерения.
"""
function measure_equilibrium_thermal(card::AbstractString,source::AbstractString,
        step::AbstractString,directory::AbstractString;restart::AbstractString,check::Bool=false)
    isfile(card) && !islink(card) || throw(ArgumentError("missing BDD observable card"))
    observable = _bdd_observable_input(step)
    op = get(observable.t,"causal",nothing)
    op isa AbstractDict && get(op,"mode",nothing)=="free" && get(op,"verify_transfer",false)===true &&
        get(op,"area_rule",nothing)=="midpoint" && get(op,"interpolation",nothing)=="hermite5" &&
        get(op,"limiter","dyadic") in ("continuous","dyadic") &&
        all(k->get(op,k,nothing) isa Int,("subdivisions","area_order","area_stencil")) ||
        throw(ArgumentError("BDD observable requires a free midpoint step"))
    return _causal_step(card,source,directory;subdivisions=op["subdivisions"],mode=:free,
        interpolation=:hermite5,area_order=op["area_order"],area_rule=:midpoint,area_stencil=op["area_stencil"],
        thermal_scattering=:direct,limiter=Symbol(get(op,"limiter","dyadic")),area_refine=false,
        prepare_steps=0,prepare_history=0,contour_charge=haskey(op,"contour_charge"),
        packed_area=haskey(op,"area_format"),restart,observable,check)
end

function _equilibrium_observable_cli(args)
    length(args)>=4 || throw(ArgumentError("equilibrium-bdd-observable expects CARD SOURCE STEP OUTPUT"))
    opts = _cli_options(args[5:end],("--restart","--check"))
    haskey(opts,"--restart") || throw(ArgumentError("equilibrium-bdd-observable requires --restart"))
    check = haskey(opts,"--check")
    check && opts["--check"]!="true" && throw(ArgumentError("--check only accepts true"))
    result = measure_equilibrium_thermal(args[1:4]...;restart=opts["--restart"],check)
    TOML.print(stdout,check ? result : result["report"];sorted=true)
    return 0
end
