# Исходная сетка материала и дискретизация электронной пары раздельны.
# Новая акустика входит в рабочую задачу, наследуемая нужна для опоры.
function _modular_la_sampling(r,model)
    haskey(r,"la_sampling") || return nothing
    r["la_sampling"]=="resolved" && LinkedCore._modular_la_profile(model) &&
        get(r,"offgrid",nothing) isa Int &&
        r["offgrid"] in (3,5) && get(r,"backend","band")=="band" &&
        get(r,"dispersion","causal")=="causal" && get(r,"quadrature","centres") in ("centres","adaptive") &&
        get(r,"accelerator","none") in ("none","diagonal") && get(r,"check_pairs",true)===true &&
        get(r,"prepare","none") in ("none","thermal","damped","charge","transfer") &&
        get(r,"mass_order",0)===0 && get(r,"offset",false)===false &&
        !any(k->haskey(r,k),("phase_start","phase_power","group_start","start_fraction",
            "anderson","save_history","radial_rule","mass_near")) ||
        throw(ArgumentError("resolved LA needs paired M5…M8 or S0…S5 on 3 or 5 subcells in the causal BDD band path"))
    return nothing
end

function _modular_la_kernel(t,kernel,count,step,stride)
    a = t["axes"]
    count isa Int && 0<count<a["ne"] && count*big(stride)<a["ne"] &&
        keys(kernel)==Set(("group","shifts","emission","absorption","covariance")) &&
        isequal(kernel["group"],ones(Int,a["nk"])) && all(x->x isa Int,kernel["group"]) &&
        kernel["covariance"]["shape"]==[a["nz"],1,count+1,1] &&
        kernel["shifts"]==collect(0:stride:count*stride) &&
        all(x->x isa Int,kernel["shifts"]) ||
        throw(ArgumentError("invalid acoustic group, sampling or covariance dimensions"))
    # Для обеих мер заново получить встречные коэффициенты из одного Solver.
    emission,absorption = LinkedCore._la_bose((;step,shifts=count,kT=a["kT"]))
    for (name,values) in (("emission",emission),("absorption",absorption))
        v = kernel[name]
        length(v)==length(values) &&
            all(i->v[i] isa Float64 && isfinite(v[i]) && v[i]>=0 &&
                isapprox(v[i],values[i];rtol=128eps(Float64),atol=0.),eachindex(v)) ||
            throw(ArgumentError("unexpected LA $name weights"))
    end
    return nothing
end

function _modular_check_la_sampling(directory,t,plan,la_input)
    root = joinpath(directory,"inherited")
    req,op,p = t["request"],t["operator"],t["plan"]
    ringdir = joinpath(directory,"la_pairs")
    active = hasproperty(plan,:la_sampling)
    active==haskey(req,"la_sampling")==haskey(op,"la_sampling")==haskey(p,"la_sampling")==
        haskey(t,"inherited_kernels")==ispath(root)==haskey(t,"la_pairs")==ispath(ringdir)==
        !isnothing(la_input) && !islink(root) && !islink(ringdir) &&
        !haskey(t["iteration"],"la_sampling") || throw(ArgumentError("inconsistent LA witness"))
    joint = active && get(op,"quadrature","centres")=="adaptive"
    hasproperty(plan,:joint_la)==haskey(p,"joint_la")==joint &&
        all(x->!haskey(x,"joint_la"),(op,req,t,t["iteration"],t["storage"])) ||
        throw(ArgumentError("inconsistent joint LA witness"))
    active || return false
    model = _modular_model(req)
    _modular_la_sampling(req,model)
    cost,a,env = plan.la_sampling,t["axes"],t["environment"]
    it = t["iteration"]
    disk = _modular_base_disk(p,it["steps"],it["free"],get(req,"save_free",false))+
        2*_modular_record_bytes(p)+cost.disk_bytes
    exchange = _modular_exchange_cost(t)
    additional = big(cost.extra_bytes)+exchange.extra_bytes
    disk += exchange.disk_bytes
    if joint
        actual = LinkedCore.linked_modular_joint_plan(plan)
        actual==plan.joint_la && _modular_pair_identical(p["joint_la"],_equilibrium_plain(actual)) ||
            throw(ArgumentError("changed joint LA resource plan"))
        additional += actual.extra_bytes
        cell_cost = _modular_cell_cost(p,plan.cell,it["steps"],it["free"],get(req,"save_free",false))
        disk += cell_cost.disk+_modular_record_bytes(p)+2^20
    end
    ac = t["passport"]["acoustic"]
    op["la_sampling"]=="resolved" && op["backend"]=="band" &&
        isequal(_equilibrium_plain(model),t["model"]) &&
        cost.pair_version===1 && _modular_pair_identical(p["la_sampling"],_equilibrium_plain(cost)) &&
        cost.coarse_shifts===ac["shifts"] && cost.step===a["step"] &&
        ac["step"]===plan.offgrid.step && ac["kT"]===a["kT"] &&
        get(it,"accelerator","none")==get(req,"accelerator","none") &&
        get(req,"prepare","none")==it["prepare"] && it["steps"]===get(req,"steps",0) &&
        it["free"]===get(req,"free",1) && it["check_pairs"]===true &&
        env["required_memory_bytes"] isa Int && p["required_bytes"] isa Int &&
        big(p["required_bytes"])+additional==env["required_memory_bytes"]<=env["additional_safe_bytes"] &&
        env["required_disk_bytes"] isa Int && env["required_disk_bytes"]==disk ||
        throw(ArgumentError("changed resolved LA plan, budget or material"))
    prior,current = t["inherited_kernels"],t["kernel_witness"]
    isdir(root) && readdir(root)==["kernels"] && keys(prior)==keys(current)==keys(t["channels"]) &&
        all(name->name=="acoustic" || isequal(prior[name],current[name]),keys(prior)) ||
        throw(ArgumentError("inherited and resolved non-acoustic kernels differ"))
    _modular_check_witness(root,Dict("kernel_witness"=>prior,"channels"=>t["channels"]))
    _modular_la_kernel(t,prior["acoustic"],cost.coarse_shifts,plan.offgrid.step,plan.offgrid.factor)
    _modular_la_kernel(t,current["acoustic"],cost.fine_shifts,cost.step,1)
    _modular_check_la_pairs(directory,t,plan,la_input)
    return true
end

function _modular_pair_witness(directory,r)
    root = mkdir(joinpath(directory,"la_pairs"))
    out = _equilibrium_plain((;r.hv,r.original_support,r.fine_support))
    for k in (:original_rings,:fine_rings)
        dir = mkdir(joinpath(root,String(k)))
        out[String(k)] = _modular_kernel_witness(dir,(;terms=(r[k],)))["acoustic"]
    end
    return out
end

# Не принимать 1.0 или true вместо номера кольца, числа пар либо версии.
function _modular_pair_identical(a,b)
    if b isa AbstractDict
        return a isa AbstractDict && keys(a)==keys(b) &&
            all(k->_modular_pair_identical(a[k],b[k]),keys(b))
    elseif b isa AbstractVector
        return a isa AbstractVector && length(a)==length(b) &&
            all(i->_modular_pair_identical(a[i],b[i]),eachindex(b))
    end
    return typeof(a)===typeof(b) && isequal(a,b)
end

function _modular_la_diagonals(dir,row,dims)
    rec = row["covariance"]
    file = joinpath(dir,"kernels","acoustic_covariance.bin")
    rec["element"]=="Float64" && _modular_pair_identical(rec["shape"],collect(dims)) &&
        isdir(joinpath(dir,"kernels")) && !islink(joinpath(dir,"kernels")) &&
        isfile(file) && !islink(file) && filesize(file)==8prod(big,dims) ||
        throw(ArgumentError("invalid LA covariance shape or file"))
    data = read!(file,Array{Float64}(undef,dims))
    bytes2hex(sha256(reinterpret(UInt8,vec(data))))==rec["sha256"] ||
        throw(ArgumentError("modified LA covariance"))
    return data
end

function _modular_check_la_pairs(directory,t,plan,la_input)
    (;p,s,g,la_options) = la_input
    (;nz,nk,la_sampling,offgrid) = plan
    root = joinpath(directory,"la_pairs")
    r = t["la_pairs"]
    keys(r)==Set(("original_rings","fine_rings","original_support","fine_support","hv")) &&
        isdir(root) && readdir(root)==["fine_rings","original_rings"] &&
        t["axes"]["nk"]===nk && t["axes"]["nz"]===nz &&
        _modular_pair_identical(t["axes"]["wk"],g.wᵏ) ||
        throw(ArgumentError("changed LA pair witness, axes or weights"))
    for (name,src,base,step,n,stride) in
            (("original",t["inherited_kernels"],joinpath(directory,"inherited"),offgrid.step,
                la_sampling.coarse_shifts,offgrid.factor),
             ("fine",t["kernel_witness"],directory,la_sampling.step,la_sampling.fine_shifts,1))
        k = name*"_rings"
        dir = joinpath(root,k)
        raw,mean = r[k],src["acoustic"]
        keys(raw)==keys(mean) && isdir(dir) && !islink(dir) && readdir(dir)==["kernels"] &&
            _modular_pair_identical(raw["group"],collect(1:nk)) &&
            all(j->_modular_pair_identical(raw[j],mean[j]),("shifts","emission","absorption")) ||
            throw(ArgumentError("changed LA ring groups or shell factors"))
        acoustic = Dict("acoustic"=>raw)
        _modular_check_witness(dir,Dict("kernel_witness"=>acoustic,"channels"=>acoustic))
        C = _modular_la_diagonals(dir,raw,(nz,1,n+1,LinkedCore._modular_pairs(nk)))
        A = _modular_la_diagonals(base,mean,(nz,1,n+1,1))
        checked = LinkedCore.linked_modular_la_replay(p,s,g,step,C,A;
            la_options.cutoff,la_options.nangle,stride)
        checked.hv===r["hv"] &&
            _modular_pair_identical(r[name*"_support"],_equilibrium_plain(checked.support)) ||
            throw(ArgumentError("changed LA kinematic thresholds, zeros or opened pairs"))
    end
    return nothing
end

# На каждом из двух входов меняется только рассеяние. Расхождение в
# свежей паре независимо восстанавливается по L, P и ядрам в Analysis.
function _modular_check_la_gaps(t)
    files,controls = t["offgrid_files"],t["offgrid_controls"]
    info = t["offgrid"]
    joint = haskey(t["plan"],"joint_la")
    direct = joint ? last(t["cell_files"]) : t
    function matched(left,right,old,new,name)
        for key in ("used_n","used_p","used_U","G","L","P","profile","face_current","current","fresh_U")
            _modular_pair_identical(left[key],right[key]) ||
                throw(ArgumentError("LA comparison changed $key"))
        end
        all(k->k=="acoustic" || isequal(old["channels"][k],new["channels"][k]),keys(t["channels"])) &&
            isequal(old["window"],new["window"]) && old["metrics"]["I"]===new["metrics"]["I"] &&
            all(k->iszero(info[name][k]),("number","profile","current","potential","G","L","P","used_n","used_p")) &&
            info[name]["power"]===abs(new["metrics"]["fresh"]-old["metrics"]["fresh"]) ||
            throw(ArgumentError("incorrect LA comparison on common electron data"))
    end
    matched(files["transfer"],files["rebuilt"],controls["transfer"],controls["rebuilt"],"exchange")
    matched(files["retained"],direct["mode_files"],controls["retained"],direct,"exchange_actual")
    if joint
        matched(files["held"],t["mode_files"],controls["held"],t,"exchange_integrated")
        a,b = info["within"],info["within_inherited"]
        all(k->k in ("power","fresh_n","fresh_p") || a[k]===b[k],keys(a)) ||
            throw(ArgumentError("inconsistent integration on shared electron data"))
    end
    a,b = info["sources"],info["sources_inherited"]
    all(k->k in ("power","fresh_n","fresh_p") || a[k]===b[k],keys(a)) ||
        throw(ArgumentError("inconsistent electron comparison on X and Y"))
    return nothing
end
