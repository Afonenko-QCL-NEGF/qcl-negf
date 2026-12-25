# Фактический вход первой подстановки до подгонки заряда, отдельно от
# подготовленного рестарта и последующих свободных шагов.
const _BDD_START_RULE = "first-map-v2"
const _BDD_START_SCHEMA = "qcl-bdd-start/v2"
const _BDD_START_SPECTRA = (:occupied,:empty,:upper)

_bdd_start_hashes(x) = Dict(string(k)=>bytes2hex(sha256(reinterpret(UInt8,vec(x[k]))))
    for k in _BDD_STATE_KEYS)

# Вычисляем до выбора следующего состояния, пока доступны оба кандидата.
function _bdd_zero_transfer(q)
    Dict{String,Any}("step"=>q.step,"anchor_sha256"=>_bdd_start_hashes(q.anchor),
        "used_sha256"=>_bdd_start_hashes(q.used),"fresh_sha256"=>_bdd_start_hashes(q.fresh))
end

function _bdd_checked_transfer(b)
    z = b["zero_transfer"]
    free = b["bridge"]["free_zero"]
    z["step"] isa Int && z["step"] in (0,5) && z["step"]==length(free["history"]) &&
        (!free["passed"] || z["step"]==5) &&
        (z["step"]!=0 || z["used_sha256"]==z["anchor_sha256"]) ||
        throw(ArgumentError("inconsistent BDD zero transfer"))
    for source in ("anchor_sha256","used_sha256","fresh_sha256")
        hashes = z[source]
        length(hashes)==length(_BDD_STATE_KEYS) &&
            all(k->occursin(r"^[0-9a-f]{64}$",hashes[string(k)]),_BDD_STATE_KEYS) ||
            throw(ArgumentError("incomplete BDD zero transfer"))
    end
    return z
end

function _bdd_start_shape(cfg,n)
    r,k,z = cfg["rank"],cfg["rings"],sum(cfg["cells"])
    d = Dict{String,Tuple}("bdd_start_U"=>(Float64,(z,)))
    for key in (:r,:n,:p,:h)
        d["bdd_start_$key"] = (ComplexF64,(r,r,n,k))
    end
    for key in _BDD_START_SPECTRA
        d["bdd_start_$key"] = (key===:upper ? ComplexF64 : Float64,(z,n,k))
    end
    return d
end

function _bdd_start_header(report)
    b = report["matsubara"]["continuation"]
    free = b["bridge"]["free_zero"]
    source = free["passed"] ? "fresh" : "anchor"
    b["bridge"]["passed"] && free["field_start"]==source ||
        throw(ArgumentError("inconsistent BDD zero handoff"))
    data = Dict{String,Any}(
        "schema"=>_BDD_START_SCHEMA,"source"=>b["resume"] ? "prepared" : source,
        "resume"=>b["resume"],"mode"=>b["resume"] ? "replay" : "prepare","step"=>1,
        "input_sha256"=>report["input_sha256"],"source_identity"=>report["source_identity"],
        "identities"=>report["identities"],"frame_sha256"=>report["mode_files"]["bdd_frame"]["sha256"],
        "endian"=>report["mode_endian"],"order"=>"F","axes"=>"rank,rank,energy,ring",
        "density_axes"=>"cell,energy,ring","density_units"=>"E0^-1","profile_units"=>"N0",
        "energy_eV"=>report["passport"]["E0_eV"],"mu"=>b["mu"],
        "rule"=>b["rule"],"shift"=>b["shift"],"zero_transfer"=>_bdd_checked_transfer(b))
    b["resume"] && (data["restart_sha256"]=report["restart_sha256"])
    return data
end

function _bdd_start!(directory,report,q)
    b = report["matsubara"]["continuation"]
    !haskey(b,"start_sha256") || error("repeated first BDD substitution")
    b["rule"] = _equilibrium_plain(q.rule)
    b["shift"] = q.shift
    data = _bdd_start_header(report)
    q.step==1 && string(q.source)==data["source"] && string(q.mode)==data["mode"] ||
        throw(ArgumentError("wrong BDD first substitution"))
    if !b["resume"]
        _bdd_start_hashes(q.input)==data["zero_transfer"][string(q.source)*"_sha256"] ||
            throw(ArgumentError("changed input after BDD zero transfer"))
    end
    spec = _bdd_start_shape(report["configuration"],q.rule.length)
    files = Dict{String,Any}()
    any(ispath(joinpath(directory,k*".bin")) for k in keys(spec)) &&
        throw(ArgumentError("existing BDD start file"))
    ispath(joinpath(directory,"bdd_start.toml")) && throw(ArgumentError("existing BDD start index"))
    for key in (_BDD_STATE_KEYS...,_BDD_START_SPECTRA...)
        name = "bdd_start_$key"
        value = key in _BDD_STATE_KEYS ? q.input[key] : q[key]
        T,shape = spec[name]
        eltype(value)===T && size(value)==shape && all(isfinite,value) ||
            throw(ArgumentError("invalid BDD entry $key"))
        files[name] = _equilibrium_binary(directory,name,value)
    end
    data["files"] = files
    data["used_sha256"] = _bdd_start_hashes(q.state.used)
    data["fresh_sha256"] = _bdd_start_hashes(q.state.fresh)
    data["transfer"] = _equilibrium_plain(q.state.transfer)
    data["errors"] = _equilibrium_plain(q.state.errors)
    merge!(data,_equilibrium_plain(q.raw))
    _equilibrium_publish(directory,data,"bdd_start.toml")
    b["start_sha256"] = _linked_file_digest(joinpath(directory,"bdd_start.toml"))
    b["resume"] || (b["start_origin_sha256"]=b["start_sha256"])
    return nothing
end

function _bdd_check_transfer_row(row)
    if haskey(row,"occupied_transfer")
        q = row["occupied_transfer"]
        row["mode"]=="prepare" && q isa AbstractDict &&
            Set(keys(q))==Set(["response","thermal_response"]) &&
            all(a->a isa Float64 && isfinite(a),values(q)) &&
            row["before"]>1e-14 && -1<=row["amount"]<0 &&
            q["thermal_response"]>=-1e-10 &&
            (q["thermal_response"]<=1e-12 || q["thermal_response"]<row["before"]) &&
            q["response"]>1e-12 && q["response"]>=row["before"] &&
            abs(row["before"]+row["amount"]*q["response"])<=1e-11 ||
            throw(ArgumentError("invalid BDD occupied transfer"))
    end
    if haskey(row,"halving")
        h = row["halving"]
        row["mode"]=="prepare" && row["step"]>1 && h isa AbstractDict &&
            Set(keys(h))==Set(["fraction","rejected"]) && h["rejected"] isa AbstractVector &&
            1<=length(h["rejected"])<=8 && h["fraction"]===ldexp(1.,-length(h["rejected"])) ||
            throw(ArgumentError("invalid BDD trial halving"))
        for item in h["rejected"]
            item isa AbstractDict && Set(keys(item))==Set(["before","thermal_response","occupied"]) &&
                all(a->a isa Float64 && isfinite(a),values(item)) ||
                throw(ArgumentError("invalid BDD trial record"))
            err,a,n = item["before"],item["thermal_response"],item["occupied"]
            abs(err)>1e-14 && min(a,n)>=-1e-10 && (a<=1e-12 || abs(err)>a) &&
                (err<0 || n<=1e-12 || err>n) ||
                throw(ArgumentError("rejected feasible BDD trial"))
        end
    end
    return nothing
end

function _bdd_verify_start(root,t)
    b = t["matsubara"]["continuation"]
    index = joinpath(root,"bdd_start.toml")
    get(b,"start_rule",nothing)==_BDD_START_RULE && isfile(index) && !islink(index) &&
        _linked_file_digest(index)==get(b,"start_sha256",nothing) &&
        (b["resume"] || b["start_sha256"]==get(b,"start_origin_sha256",nothing)) ||
        throw(ArgumentError("invalid BDD start index"))
    d = TOML.parsefile(index)
    all(get(d,k,nothing)==v for (k,v) in _bdd_start_header(t)) ||
        throw(ArgumentError("altered BDD start source"))
    spec = _bdd_start_shape(t["configuration"],b["rule"]["length"])
    keys(d["files"])==keys(spec) || throw(ArgumentError("incomplete BDD start"))
    for (name,(T,shape)) in spec
        v = d["files"][name]
        file = joinpath(root,name*".bin")
        v["element"]==string(T) && v["shape"]==collect(shape) &&
            isfile(file) && !islink(file) && filesize(file)==sizeof(T)*prod(big,shape) &&
            _linked_file_digest(file)==v["sha256"] || throw(ArgumentError("invalid $name"))
    end
    for k in _BDD_STATE_KEYS
        raw = d["files"]["bdd_start_$k"]["sha256"]
        if b["resume"]
            raw==t["mode_files"]["bdd_prepared_$k"]["sha256"] ||
                throw(ArgumentError("different prepared input"))
        else
            raw==d["zero_transfer"][d["source"]*"_sha256"][string(k)] ||
                throw(ArgumentError("wrong candidate from BDD zero transfer"))
        end
        if b["resume"] || k in (:r,:h,:U) || iszero(d["transfer"]["amount"])
            raw==d["used_sha256"][string(k)] || throw(ArgumentError("changed first BDD input"))
        end
    end
    if !isempty(get(b,"history",[]))
        row = first(b["history"])
        foreach(_bdd_check_transfer_row,b["history"])
        transfer = d["transfer"]
        haskey(row,"occupied_transfer")==haskey(transfer,"thermal_response") ||
            throw(ArgumentError("changed BDD initial transfer direction"))
        if haskey(row,"occupied_transfer")
            !b["resume"] && transfer["response"]==d["direct_number"] &&
                all(transfer[k]==v for (k,v) in row["occupied_transfer"]) ||
                throw(ArgumentError("changed BDD initial occupied response"))
        end
        row["step"]==1 && row["mode"]==d["mode"] &&
            all(row[k]==v for (k,v) in d["errors"]) &&
            all(row[k]==d["transfer"][k] for k in ("before","amount")) ||
            throw(ArgumentError("changed first BDD substitution"))
    end
    return d
end
