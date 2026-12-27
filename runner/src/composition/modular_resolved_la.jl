# Исходная сетка материала и дискретизация электронной пары раздельны.
# Новая акустика входит в рабочую задачу, наследуемая нужна для опоры.
function _modular_la_sampling(r,model)
    haskey(r,"la_sampling") || return nothing
    r["la_sampling"]=="resolved" && model.id in (:M5,:M8) &&
        model.representation===:bdd_coordinates && get(r,"offgrid",nothing) isa Int &&
        r["offgrid"] in (3,5) && get(r,"backend","band")=="band" &&
        get(r,"dispersion","causal")=="causal" && get(r,"quadrature","centres")=="centres" &&
        get(r,"accelerator","none") in ("none","diagonal") && get(r,"check_pairs",true)===true &&
        get(r,"prepare","none") in ("none","thermal","damped","charge","transfer") &&
        get(r,"mass_order",0)===0 && get(r,"offset",false)===false &&
        !any(k->haskey(r,k),("phase_start","phase_power","group_start","start_fraction",
            "anderson","save_history","radial_rule","mass_near")) ||
        throw(ArgumentError("resolved LA needs paired M5/M8 on 3 or 5 subcells in the causal BDD band path"))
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

function _modular_check_la_sampling(directory,t,plan)
    root = joinpath(directory,"inherited")
    req,op,p = t["request"],t["operator"],t["plan"]
    active = hasproperty(plan,:la_sampling)
    active==haskey(req,"la_sampling")==haskey(op,"la_sampling")==haskey(p,"la_sampling")==
        haskey(t,"inherited_kernels")==ispath(root) && !islink(root) &&
        !haskey(t["iteration"],"la_sampling") || throw(ArgumentError("inconsistent LA witness"))
    active || return false
    model = LinkedCore.linked_modular_model(req["model"])
    _modular_la_sampling(req,model)
    cost,a,env = plan.la_sampling,t["axes"],t["environment"]
    it = t["iteration"]
    disk = _modular_base_disk(p,it["steps"],it["free"],get(req,"save_free",false))+
        _modular_record_bytes(p)+cost.disk_bytes
    ac = t["passport"]["acoustic"]
    op["la_sampling"]=="resolved" && op["backend"]=="band" &&
        isequal(_equilibrium_plain(model),t["model"]) && isequal(p["la_sampling"],_equilibrium_plain(cost)) &&
        cost.coarse_shifts===ac["shifts"] && cost.step===a["step"] &&
        ac["step"]===plan.offgrid.step && ac["kT"]===a["kT"] &&
        get(it,"accelerator","none")==get(req,"accelerator","none") &&
        get(req,"prepare","none")==it["prepare"] && it["steps"]===get(req,"steps",0) &&
        it["free"]===get(req,"free",1) && it["check_pairs"]===true &&
        env["required_memory_bytes"] isa Int && p["required_bytes"] isa Int &&
        big(p["required_bytes"])+cost.extra_bytes==env["required_memory_bytes"]<=env["additional_safe_bytes"] &&
        env["required_disk_bytes"] isa Int && env["required_disk_bytes"]==disk ||
        throw(ArgumentError("changed resolved LA plan, budget or material"))
    prior,current = t["inherited_kernels"],t["kernel_witness"]
    isdir(root) && readdir(root)==["kernels"] && keys(prior)==keys(current)==keys(t["channels"]) &&
        all(name->name=="acoustic" || isequal(prior[name],current[name]),keys(prior)) ||
        throw(ArgumentError("inherited and resolved non-acoustic kernels differ"))
    _modular_check_witness(root,Dict("kernel_witness"=>prior,"channels"=>t["channels"]))
    _modular_la_kernel(t,prior["acoustic"],cost.coarse_shifts,plan.offgrid.step,plan.offgrid.factor)
    _modular_la_kernel(t,current["acoustic"],cost.fine_shifts,cost.step,1)
    # При одном входе в Дайсон сначала меняется только рассеяние.
    files = t["offgrid_files"]
    left,right = files["transfer"],files["rebuilt"]
    for key in ("used_n","used_p","used_U","G","L","P","profile","face_current","current","fresh_U")
        isequal(left[key],right[key]) || throw(ArgumentError("LA comparison changed $key"))
    end
    return true
end
