# Отдельный старт с изменённым заполнением. Воспроизведение шага из used
# не должно повторно изменять пару. Сохраняем ровно то, что получил итератор.
function _modular_fill_witness(directory,x,fraction)
    area = mkdir(joinpath(directory,"fill_start"))
    files = Dict(k=>_equilibrium_binary(area,k,x[Symbol(k)]) for k in ("n","p","U"))
    return Dict("fraction"=>fraction,"files"=>files)
end

function _modular_check_fill_start(directory,t,plan)
    root = joinpath(directory,"fill_start")
    if !haskey(t["request"],"start_fraction")
        !haskey(t,"fill_start") && !ispath(root) && !islink(root) ||
            throw(ArgumentError("unexpected modular start"))
        return
    end
    f = t["request"]["start_fraction"]
    rec = get(t,"fill_start",nothing)
    pair = ("n","p","U")
    f isa Union{Int,Float64} && 0<f<=1 && !iszero(t["shift"]) &&
        get(t,"restart_mode","")=="fresh" && haskey(t,"previous_sha256") &&
        rec isa AbstractDict && keys(rec)==Set(("fraction","files")) &&
        rec["fraction"]===Float64(f) && rec["files"] isa AbstractDict &&
        keys(rec["files"])==Set(pair) && isdir(root) && !islink(root) &&
        Set(readdir(root))==Set(k*".bin" for k in pair) ||
        throw(ArgumentError("invalid modular start fraction or file set"))
    shapes = _modular_shapes(plan)
    firstfiles = if t["iteration"]["prepare"]=="none"
        if t["iteration"]["free"]==1
            t["mode_files"]
        elseif get(t["request"],"save_free",false)
            first(t["free_files"])
        end
    end
    for name in pair
        file = joinpath(root,name*".bin")
        tag = "used_"*name
        T,dims = shapes[tag]
        meta = rec["files"][name]
        meta isa AbstractDict && get(meta,"shape",nothing)==collect(dims) &&
            get(meta,"element","")==string(T) && isfile(file) && !islink(file) &&
            filesize(file)==sizeof(T)*prod(dims) && _linked_file_digest(file)==get(meta,"sha256","") &&
            (isnothing(firstfiles) || firstfiles[tag]==meta) ||
            throw(ArgumentError("corrupt modular starting array $name"))
    end
end
