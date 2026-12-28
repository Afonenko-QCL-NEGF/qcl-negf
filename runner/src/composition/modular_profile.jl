# В S каналы задаются именем, а представление — выбранной рамой.
# При --check повторяем выбор до чтения матриц родительской точки.
function _modular_diagonal_channels(model)
    channels = model.lo===:off ? [:acoustic] : [:LO,:acoustic]
    model.impurity && push!(channels,:impurity)
    model.ifr && push!(channels,:IFR)
    model.alloy && push!(channels,:alloy)
    return channels
end

function _modular_check_s_kernels(t,witness,names,plan,fine)
    (;nz,nk,ne) = plan
    factor = get(t["request"],"offgrid",1)
    factor isa Int && (factor==1 || factor in 3:2:15) &&
        witness isa AbstractDict && keys(witness)==names ||
        throw(ArgumentError("unexpected S kernel set"))
    acoustic = fine ? plan.la_sampling.fine_shifts : t["passport"]["acoustic"]["shifts"]
    acoustic isa Int && 0<acoustic<ne || throw(ArgumentError("invalid S acoustic grid"))
    for name in names
        k = witness[name]
        lo = name=="LO"
        s = fine && name=="acoustic" ? 1 : factor
        m = lo ? t["passport"]["lo_steps"] : 0
        n = name=="acoustic" ? acoustic+1 : 1
        resolved = name=="impurity" && t["model"]["id"]=="S3IIPairs"
        groups = resolved ? collect(1:nk) : ones(Int,nk)
        pairs = resolved ? nk*(nk+1)÷2 : 1
        k isa AbstractDict && keys(k)==Set(("group","shifts","emission","absorption","covariance")) &&
            _modular_pair_identical(k["group"],groups) &&
            _modular_pair_identical(k["covariance"]["shape"],[nz,1,n,pairs]) &&
            m isa Int && (!lo || m>0) && k["shifts"] isa AbstractVector && length(k["shifts"])==n &&
            all(i->k["shifts"][i] isa Int && k["shifts"][i]==big(s)*(m+i-1),1:n) &&
            all(a->_modular_cell_vector(k[a],n) && all(>=(0.),k[a]),("emission","absorption")) ||
            throw(ArgumentError("inconsistent S radial group, shape or partners for $name"))
    end
    return nothing
end

function _modular_check_profile(t,plan)
    r = t["request"]
    model = _modular_model(r)
    _modular_pair_identical(t["model"],_equilibrium_plain(model)) ||
        throw(ArgumentError("modular model differs from saved request"))
    model.id in LinkedCore._MODULAR_S_IDS || return nothing
    (;nz,ne,nk,modes) = plan
    p,a,op = t["plan"],t["axes"],t["operator"]
    p["modes"]===modes===LinkedCore._modular_choice(model,nk).modes &&
        p["nz"]===a["nz"]===nz && p["ne"]===a["ne"]===ne && p["nk"]===a["nk"]===nk &&
        p["periods"]===op["periods"]===plan.periods &&
        get(r,"phases",17)===op["phases"] && get(r,"tails",iszero(modes) ? 0 : 1)===op["tails"] &&
        get(r,"backend","band")==op["backend"] && p["shift"]===t["shift"] &&
        p["voltage"]===t["voltage"] && p["step"]===a["step"]===plan.step &&
        t["storage"]["matrix"]===p["matrix"]===plan.matrix ||
        throw(ArgumentError("S geometry or representation changed"))
    re,im = get(t,"projector_re",nothing),get(t,"projector_im",nothing)
    _modular_cell_vector(re,nz*nz) && _modular_cell_vector(im,nz*nz) &&
        (!iszero(modes) || (all(iszero,im) &&
            all(i->re[i]==Float64((i-1)%(nz+1)==0),eachindex(re)))) ||
        throw(ArgumentError("invalid S projector"))
    names = Set(String.(_modular_diagonal_channels(model)))
    groups = get(t,"groups",nothing)
    groups isa AbstractDict && get(groups,"channels",nothing) isa AbstractDict &&
        keys(groups["channels"])==keys(t["channels"])==names &&
        all(k->haskey(groups,k),("rings","transfers","charge","errors")) ||
        throw(ArgumentError("incomplete S transport groups"))
    resolved = hasproperty(plan,:la_sampling)
    _modular_check_s_kernels(t,t["kernel_witness"],names,plan,resolved)
    resolved && _modular_check_s_kernels(t,t["inherited_kernels"],names,plan,false)
    return nothing
end
