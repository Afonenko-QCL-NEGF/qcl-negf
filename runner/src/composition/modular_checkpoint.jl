_modular_seal(t) = filter(p->first(p) ∉ ("elapsed_seconds","maxrss_bytes","seal_sha256"),t)

function _modular_shapes(plan)
    (;nz,ne,nk) = plan
    shapes = Dict{String,Tuple}(
        k=>(ComplexF64,(nz,nz,ne,nk)) for k in ("G","L","P","used_n","used_p","fresh_n","fresh_p"))
    for name in ("used_U","fresh_U","profile")
        shapes[name] = (Float64,(nz,))
    end
    shapes["face_current"] = (Float64,(nz+1,ne,nk))
    shapes["current"] = (Float64,(nz+1,))
    return shapes
end

function _modular_parent(directory,report,plan,from)
    regular(path) = isfile(path) && !islink(path)
    summary = joinpath(directory,"summary.toml")
    seal = joinpath(directory,"modular.toml")
    isdir(directory) && !islink(directory) && regular(summary) && regular(seal) ||
        throw(ArgumentError("missing modular checkpoint"))
    digest = _linked_file_digest(summary)
    t = TOML.parsefile(summary)
    get(t,"schema","")=="qcl-modular/v1" && get(t,"process","")=="completed" &&
        get(t,"diagnostic_only",nothing)===true && get(t,"physical_validation","")=="pending" &&
        get(t,"mode_endian","")=="little" && get(t,"seal_sha256","")==_linked_file_digest(seal) &&
        isequal(TOML.parsefile(seal),_modular_seal(t)) ||
        throw(ArgumentError("invalid modular checkpoint seal"))
    for key in ("base_sha256","model","configuration","versions","passport","source_identity","operator")
        isequal(get(t,key,nothing),report[key]) || throw(ArgumentError("changed modular $key"))
    end
    t["mu"] isa Float64 && isfinite(t["mu"]) && t["shift"] isa Int && -plan.ne<t["shift"]<plan.ne &&
        t["voltage"]==t["shift"]*plan.step &&
        t["axes"]["faces_nm"]==report["passport"]["faces_nm"] &&
        (t["input_sha256"]!=report["input_sha256"] || t["shift"]==plan.shift) ||
        throw(ArgumentError("invalid modular axes, bias or mu"))
    shapes = _modular_shapes(plan)
    keys(t["mode_files"])==keys(shapes) &&
        Set(filter(f->endswith(f,".bin"),readdir(directory)))==Set(k*".bin" for k in keys(shapes)) ||
        throw(ArgumentError("incorrect modular checkpoint file set"))
    for (name,(T,dims)) in shapes
        meta = t["mode_files"][name]
        file = joinpath(directory,name*".bin")
        meta["shape"]==collect(dims) && meta["element"]==string(T) && regular(file) &&
            filesize(file)==sizeof(T)*prod(dims) && _linked_file_digest(file)==meta["sha256"] ||
            throw(ArgumentError("corrupt modular array $name"))
    end
    _linked_file_digest(summary)==digest || throw(ArgumentError("changed modular parent"))
    report["previous_sha256"] = digest
    report["restart_mode"] = String(from)
    return (;directory,summary,digest,t,shapes,from)
end

function _modular_resume(parent,axes)
    (;t,summary,digest,from,directory,shapes) = parent
    isequal(t["axes"],axes) || throw(ArgumentError("modular axes differ on restart"))
    function load_array(suffix)
        name = String(from)*"_"*suffix
        T,dims = shapes[name]
        file = joinpath(directory,name*".bin")
        a = read!(file,Array{T}(undef,dims))
        bytes2hex(sha256(reinterpret(UInt8,vec(a))))==t["mode_files"][name]["sha256"] &&
            all(isfinite,a) || throw(ArgumentError("invalid restart data for $name"))
        return a
    end
    state = (;n=load_array("n"),p=load_array("p"),U=load_array("U"),mu=t["mu"])
    _linked_file_digest(summary)==digest || throw(ArgumentError("changed restart summary"))
    return state
end

function _modular_save!(directory,report,out,plan)
    r = out.result
    (;used,fresh,data,profile,metrics,channels,window) = r
    used.mu==fresh.mu || error("mu changed during a free step")
    files = Dict{String,Any}()
    arrays = (;used_n=used.n,used_p=used.p,used_U=used.U,fresh_n=fresh.n,fresh_p=fresh.p,
        fresh_U=fresh.U,data.G,data.L,data.P,data.face_current,profile,r.moments.current)
    shapes = _modular_shapes(plan)
    for (key,a) in pairs(arrays)
        name = String(key)
        (eltype(a),size(a))==shapes[name] && all(isfinite,a) || error("invalid modular array $name")
        files[name] = _equilibrium_binary(directory,name,a)
    end
    merge!(report,_equilibrium_plain((;process="completed",mode_files=files,used.mu,
        metrics,channels,window,out.steps,out.tail,out.preparation,out.checks)))
    _equilibrium_publish(directory,report,"modular.toml")
    report["seal_sha256"] = _linked_file_digest(joinpath(directory,"modular.toml"))
    return report
end
