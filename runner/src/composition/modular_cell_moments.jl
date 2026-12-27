const _MODULAR_MOMENT_FIELDS = ("low_m1","low_m2","high_m1","high_m2",
    "low_edge","high_edge","real_L1","real_L2","real_P1","real_P2")

function _modular_moment_layout(name,nz,ne,nk)
    return endswith(name,"_edge") ? (Float64,(ne,nk)) : (ComplexF64,(nz,nz,ne,nk))
end

function _modular_write_moments(area,moments,nz,ne,nk)
    Set(String.(keys(moments)))==Set(_MODULAR_MOMENT_FIELDS) ||
        throw(ArgumentError("missing modular moment"))
    files = Dict{String,Any}()
    for name in _MODULAR_MOMENT_FIELDS
        T,shape = _modular_moment_layout(name,nz,ne,nk)
        x = moments[Symbol(name)]
        x isa Array && eltype(x)===T && size(x)==shape && all(isfinite,x) &&
            (T!==Float64 || all(>=(0.),x)) ||
            throw(ArgumentError("invalid modular moment $name"))
        files[name] = _equilibrium_binary(area,name,x)
    end
    return files
end

function _modular_check_moment_files(area,record,axes,enabled)
    names = Set(("centres","low.bin","high.bin"))
    haskey(record,"moments")==enabled || throw(ArgumentError("incorrect modular moment selection"))
    enabled || return names
    allfiles = record["moments"]
    allfiles isa AbstractDict && keys(allfiles)==Set(_MODULAR_MOMENT_FIELDS) ||
        throw(ArgumentError("incomplete modular moments"))
    for name in _MODULAR_MOMENT_FIELDS
        push!(names,name*".bin")
        T,shape = _modular_moment_layout(name,axes.nz,axes.ne,axes.nk)
        meta = allfiles[name]
        file = joinpath(area,name*".bin")
        meta isa AbstractDict && keys(meta)==Set(("shape","element","sha256")) &&
            meta["shape"] isa AbstractVector && all(x->x isa Int,meta["shape"]) &&
            meta["shape"]==collect(shape) && meta["element"]==string(T) &&
            isfile(file) && !islink(file) && filesize(file)==sizeof(T)*prod(big.(shape)) &&
            _linked_file_digest(file)==meta["sha256"] ||
            throw(ArgumentError("corrupt modular moment $name"))
    end
    return names
end

function _modular_moment_rings(m,axes,label)
    totals = m[label]
    _modular_cell_vector(totals,axes.nk) && all(>=(0.),totals) ||
        throw(ArgumentError("invalid ring totals of spectral moments"))
    return totals
end

function _modular_moment_record(m,axes,edge)
    ring = _modular_moment_rings(m,axes,"rings")
    peak = m["peak"]
    e,k,x = peak["e"],peak["k"],peak["value"]
    e isa Int && 1<=e<=axes.ne && k isa Int && 1<=k<=axes.nk &&
        _modular_cell_real(x) && 0. <= x<=ring[k] &&
        maximum(ring)<=axes.ne*x*(1+4axes.ne*eps(Float64)) ||
        throw(ArgumentError("invalid moment peak"))
    if edge
        a = _modular_cell_numbers(m,(:risk,:low_height,:high_height);positive=true)
        a.risk===maximum(ring) && a.low_height>a.high_height>0 ||
            throw(ArgumentError("invalid indicator on energy cell edges"))
    else
        a = _modular_cell_numbers(m,(:kinetic,:contour);positive=true)
        a.kinetic===maximum(ring) && a.contour===maximum(_modular_moment_rings(m,axes,"guard_rings")) ||
            throw(ArgumentError("inconsistent moment errors"))
    end
    return a
end

function _modular_moment_history!(gates,h,axes,operator)
    enabled = get(operator,"cell_moments",false)
    haskey(h,"moments")==enabled || throw(ArgumentError("inconsistent modular moment history"))
    enabled || return nothing
    m = h["moments"]
    pair(k) = _modular_cell_numbers(m[k],(:L1,:L2,:P1,:P2);positive=true)
    summary = (;m1=_modular_moment_record(m["m1"],axes,false),
        m2=_modular_moment_record(m["m2"],axes,false),
        edge=_modular_moment_record(m["edge"],axes,true),nested=pair("nested"),shifted=pair("shifted"))
    append!(gates,LinkedCore._modular_cell_moment_gates(summary))
    return nothing
end
