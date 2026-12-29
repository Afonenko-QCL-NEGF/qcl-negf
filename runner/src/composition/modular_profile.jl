# При --check повторяем выбор до чтения матриц родительской точки.
function _modular_diagonal_channels(model)
    channels = model.lo===:off ? [:acoustic] : [:LO,:acoustic]
    model.impurity && push!(channels,:impurity)
    model.ifr && push!(channels,:IFR)
    model.alloy && push!(channels,:alloy)
    return channels
end

# Число колец и число радиальных групп различаются. Метки задаются
# разбиением Solver по числу узлов, реальные веса берутся при свёртке.
function _modular_expected_groups(model,name,nk)
    options = LinkedCore._modular_choice(model,nk).options
    # Белый беспорядок сплава локален на любой сетке, в том числе у M10.
    n = name=="LO" ? options.lo_groups : name=="alloy" ? 1 :
        name=="impurity" ? get(options,:impurity_groups,options.other_groups) :
        options.other_groups
    return LinkedCore._ModularRings(ones(nk),n).group
end

function _modular_check_profile_kernels(t,witness,model,nz,nk,ne;
        la_shifts=nothing,phase_count=1)
    names = Set(String.(_modular_diagonal_channels(model)))
    factor = get(t["request"],"offgrid",1)
    factor isa Int && (factor==1 || factor in 3:2:15) &&
        witness isa AbstractDict && keys(witness)==names ||
        throw(ArgumentError("unexpected modular kernel set"))
    acoustic = model.la===:elastic_cutoff ? 0 :
        something(la_shifts,t["passport"]["acoustic"]["shifts"])
    acoustic isa Int && 0<=acoustic<ne*phase_count &&
        (model.la===:elastic_cutoff || acoustic>0) ||
        throw(ArgumentError("invalid modular acoustic grid"))
    for name in names
        k = witness[name]
        lo = name=="LO"
        s = !isnothing(la_shifts) && name=="acoustic" ? 1 : factor*phase_count
        m = lo ? t["passport"]["lo_steps"] : 0
        n = name=="acoustic" ? acoustic+1 : 1
        groups = _modular_expected_groups(model,name,nk)
        pairs = LinkedCore._modular_pairs(last(groups))
        width = model.covariance===:D || name=="alloy" ? 1 : nz
        k isa AbstractDict && keys(k)==Set(("group","shifts","emission","absorption","covariance")) &&
            _modular_pair_identical(k["group"],groups) &&
            k["covariance"] isa AbstractDict &&
            _modular_pair_identical(get(k["covariance"],"shape",nothing),[nz,width,n,pairs]) &&
            m isa Int && (!lo || m>0) && k["shifts"] isa AbstractVector && length(k["shifts"])==n &&
            all(i->k["shifts"][i] isa Int && k["shifts"][i]==big(s)*(m+i-1),1:n) &&
            all(a->_modular_cell_vector(k[a],n) && all(>=(0.),k[a]),("emission","absorption")) ||
            throw(ArgumentError("inconsistent modular radial group, shape or partners for $name"))
    end
    return nothing
end

function _modular_check_profile(t,plan)
    r = t["request"]
    model = _modular_model(r)
    _modular_pair_identical(t["model"],_equilibrium_plain(model)) ||
        throw(ArgumentError("modular model differs from saved request"))
    (;nz,ne,nk,modes) = plan
    p,a,op = t["plan"],t["axes"],t["operator"]
    p["modes"]===modes===LinkedCore._modular_choice(model,nk).modes &&
        p["nz"]===a["nz"]===nz && p["ne"]===a["ne"]===ne && p["nk"]===a["nk"]===nk &&
        p["periods"]===op["periods"]===plan.periods &&
        get(r,"phases",17)===op["phases"] && get(r,"tails",iszero(modes) ? 0 : 1)===op["tails"] &&
        get(r,"backend","band")==op["backend"] && p["shift"]===t["shift"] &&
        p["voltage"]===t["voltage"] && p["step"]===a["step"]===plan.step &&
        t["storage"]["matrix"]===p["matrix"]===plan.matrix ||
        throw(ArgumentError("modular geometry or representation changed"))
    re,im = get(t,"projector_re",nothing),get(t,"projector_im",nothing)
    _modular_cell_vector(re,nz*nz) && _modular_cell_vector(im,nz*nz) &&
        (!iszero(modes) || (all(iszero,im) &&
            all(i->re[i]==Float64((i-1)%(nz+1)==0),eachindex(re)))) ||
        throw(ArgumentError("invalid modular projector"))
    names = Set(String.(_modular_diagonal_channels(model)))
    groups = get(t,"groups",nothing)
    groups isa AbstractDict && get(groups,"channels",nothing) isa AbstractDict &&
        keys(groups["channels"])==keys(t["channels"])==names &&
        all(k->haskey(groups,k),("rings","transfers","charge","errors")) ||
        throw(ArgumentError("incomplete modular transport groups"))
    shifts = hasproperty(plan,:la_sampling) ? plan.la_sampling.fine_shifts : nothing
    _modular_check_profile_kernels(t,t["kernel_witness"],model,nz,nk,ne;la_shifts=shifts)
    isnothing(shifts) || _modular_check_profile_kernels(t,t["inherited_kernels"],model,nz,nk,ne)
    return nothing
end
