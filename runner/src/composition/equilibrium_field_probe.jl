# У B и D два родителя. Оба проходят обычную проверку целого каталога.
# В протокол не входят пути к каталогам, так что результат переносим.
function _bdd_probe_control(role,zero,restart,mode,boundary,clean)
    isnothing(role) && isnothing(zero) && return false
    role isa Symbol && role in (:pair,:potential) && zero isa AbstractString &&
        restart isa AbstractString && !isempty(zero) && !isempty(restart) &&
        abspath(zero)!=abspath(restart) && mode===:driven && boundary===:shared_paired && clean ||
        throw(ArgumentError("BDD field probe requires role, zero and first unmodified shared paired step"))
    return true
end

function _bdd_probe_inputs(used,pair,potential)
    for (name,parent) in (("n",pair),("p",pair),("U",potential))
        isequal(used["mode_files"]["bdd_used_"*name],parent["mode_files"]["bdd_fresh_"*name]) ||
            throw(ArgumentError("different BDD field probe input $name"))
    end
    return nothing
end

function _bdd_probe_parents(z,a,op,zero_hash)
    free = copy(op)
    for key in ("drive_shift","drive_boundary","voltage")
        delete!(free,key)
    end
    free["mode"]="free"
    isequal(z["causal"],free) && isequal(a["causal"],op) &&
        get(a,"previous_sha256",nothing)==zero_hash && z["fresh_mu"]===a["used_mu"] &&
        all(t->haskey(t,"transfer") && length(t["mode_files"])==12,(z,a)) ||
        throw(ArgumentError("BDD field probe requires immediate free and driven parents"))
    _bdd_probe_inputs(a,z,z)
end

function _bdd_probe_state(report,zero,first,role,state;verify=false)
    copy_report=copy(report)
    base=_bdd_causal_restart(zero,copy_report)
    zero_hash=copy_report["previous_sha256"]
    first_hash=report["previous_sha256"]
    function summary(path,signature)
        raw=read(joinpath(path,"summary.toml"))
        bytes2hex(sha256(raw))==signature || throw(ArgumentError("changed BDD field probe parent"))
        return TOML.parse(String(raw))
    end
    z,a=summary(zero,zero_hash),summary(first,first_hash)
    _bdd_probe_parents(z,a,report["causal"],zero_hash)
    marker=Dict("role"=>String(role),"zero_sha256"=>zero_hash,"first_sha256"=>first_hash)
    if verify
        isequal(report["field_probe"],marker) || throw(ArgumentError("changed BDD field probe"))
        _bdd_probe_inputs(report,role===:pair ? a : z,role===:pair ? z : a)
        return nothing
    end
    report["field_probe"]=marker
    return LinkedCore.linked_bdd_field_probe(base,state,role)
end
