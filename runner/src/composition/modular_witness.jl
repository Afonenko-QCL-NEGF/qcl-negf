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
