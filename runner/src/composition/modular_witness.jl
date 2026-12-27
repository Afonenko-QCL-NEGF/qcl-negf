# Все массивы пишутся в собственной физической мере Solver. В Analysis
# восстановление пар использует эти данные и обе независимые кинетики.
function _modular_kernel_witness(output,op)
    area = joinpath(output,"kernels")
    mkdir(area)
    witness = Dict{String,Any}()
    for t in op.terms
        name = String(t.channel)
        covariance = _equilibrium_binary(area,name*"_covariance",t.covariance)
        probes = isnothing(t.probes) ? nothing : _equilibrium_binary(area,name*"_probes",t.probes)
        witness[name] = _equilibrium_plain((;t.rings.group,t.shifts,t.emission,t.absorption,covariance,probes))
    end
    return witness
end

function _modular_check_witness(directory,t)
    area = joinpath(directory,"kernels")
    isdir(area) && !islink(area) || throw(ArgumentError("missing modular kernels"))
    witness = get(t,"kernel_witness",nothing)
    witness isa AbstractDict && keys(witness)==keys(t["channels"]) ||
        throw(ArgumentError("modular kernel list changed"))
    names = Set{String}()
    for (name,t) in witness
        occursin(r"^[A-Za-z_]+$",name) && haskey(t,"covariance") ||
            throw(ArgumentError("invalid modular kernel"))
        for key in ("covariance","probes")
            haskey(t,key) || continue
            meta = t[key]
            file = name*"_"*key*".bin"
            path = joinpath(area,file)
            push!(names,file)
            meta["element"]=="Float64" && isfile(path) && !islink(path) &&
                all(x->x isa Int && x>0,meta["shape"]) && 8prod(big,meta["shape"])==filesize(path) &&
                _linked_file_digest(path)==meta["sha256"] || throw(ArgumentError("modified modular $file"))
        end
    end
    names==Set(readdir(area)) || throw(ArgumentError("modular kernel file set"))
end

function _modular_arrays(r)
    (;used,fresh,data,profile) = r
    return (;used_n=used.n,used_p=used.p,used_U=used.U,fresh_n=fresh.n,fresh_p=fresh.p,
        fresh_U=fresh.U,data.G,data.L,data.P,data.face_current,profile,r.moments.current)
end

function _modular_write_arrays(directory,r,plan)
    files = Dict{String,Any}()
    shapes = _modular_shapes(plan)
    for (key,a) in pairs(_modular_arrays(r))
        name = String(key)
        (eltype(a),size(a))==shapes[name] && all(isfinite,a) || error("invalid modular array $name")
        files[name] = _equilibrium_binary(directory,name,a)
    end
    return files
end

function _modular_check_steps(directory,t,plan)
    free = t["iteration"]["free"]
    rows = get(t,"free_files",nothing)
    required = get(t["request"],"save_free",false)
    if !required
        isnothing(rows) || throw(ArgumentError("unexpected modular free files"))
        return
    end
    rows isa AbstractVector && length(rows)==free-1 ||
        throw(ArgumentError("incomplete modular free steps"))
    prev = nothing
    for i in 1:free
        files = i==free ? t["mode_files"] : rows[i]
        if i<free
            area = joinpath(directory,"free_"*string(i))
            isdir(area) && !islink(area) || throw(ArgumentError("missing modular free step"))
            _modular_check_arrays(area,files,plan)
        end
        if !isnothing(prev)
            for k in ("n","p","U")
                files["used_"*k]==prev["fresh_"*k] || throw(ArgumentError("broken modular free chain"))
            end
        end
        prev = files
    end
end

const _MODULAR_MASSES = ("node","inner","left","right","projector")
include("modular_field_mass.jl")

function _modular_mass_witness(directory,q,r,order;near=false)
    root = mkdir(joinpath(directory,"mass"))
    !iszero(q.line.shift) && return _modular_field_mass_witness(root,q,r,order;near)
    near && throw(ArgumentError("near strips require a field"))
    function integrate(name,n,bound=nothing)
        area = mkdir(joinpath(root,name))
        data = LinkedCore.linked_modular_mass(q,r;inside=n,outside=n,bound)
        fileset = Dict{String,Any}()
        for key in _MODULAR_MASSES
            a = data[Symbol(key)]
            all(isfinite,a) || error("nonfinite modular mass $key")
            fileset[key] = _equilibrium_binary(area,key,a isa Array{ComplexF64} ? a : ComplexF64.(a))
        end
        return _equilibrium_plain((;data.metrics,data.by_ring,fileset))
    end
    low = integrate("low",order)
    high = integrate("high",2order,low["metrics"]["bound"])
    return Dict("low"=>low,"high"=>high)
end

function _modular_check_mass(directory,t,plan)
    root = joinpath(directory,"mass")
    order = get(t["request"],"mass_order",0)
    order isa Int || throw(ArgumentError("invalid modular mass order"))
    near = haskey(t["request"],"mass_near")
    near==haskey(t["plan"],"mass_near") &&
        (!near || (t["request"]["mass_near"]===true && order>0 && !iszero(t["shift"]))) ||
        throw(ArgumentError("inconsistent near-strip request"))
    if iszero(order)
        !haskey(t,"mass") && !ispath(root) && !islink(root) ||
            throw(ArgumentError("unexpected modular mass"))
        return
    end
    levels = get(t,"mass",nothing)
    2<=order<=64 && levels isa AbstractDict &&
        isdir(root) && !islink(root) && keys(levels)==Set(readdir(root))==Set(("low","high")) ||
        throw(ArgumentError("missing modular mass"))
    !iszero(t["shift"]) && return _modular_check_field_mass(root,t,plan,levels,order)
    for (name,n) in (("low",order),("high",2order))
        area = joinpath(root,name)
        level = levels[name]
        files = level["fileset"]
        metrics = level["metrics"]
        isdir(area) && !islink(area) && Set(readdir(area))==Set(k*".bin" for k in _MODULAR_MASSES) &&
            keys(files)==Set(_MODULAR_MASSES) && length(level["by_ring"])==plan.nk &&
            metrics["inside"]==metrics["outside"]==n && metrics["bound"]==levels["low"]["metrics"]["bound"] ||
            throw(ArgumentError("invalid modular mass level $name"))
        for k in _MODULAR_MASSES
            meta = files[k]
            dims = k=="projector" ? [plan.nz,plan.nz] : [plan.nz,plan.nz,plan.nk]
            path = joinpath(area,k*".bin")
            meta["shape"]==dims && meta["element"]=="ComplexF64" && isfile(path) && !islink(path) &&
                filesize(path)==16prod(big,dims) && _linked_file_digest(path)==meta["sha256"] ||
                throw(ArgumentError("modified modular mass $name/$k"))
        end
    end
end
