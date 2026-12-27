# Старт принадлежит только тому вызову, где он измерен. При продолжении
# plan задаёт размеры совместимых массивов, а поле, группы и бюджет
# восстанавливаются по записанной родительской точке.
function _modular_group_start_plan(t,plan)
    r,it,op,source = t["request"],t["iteration"],t["operator"],t["plan"]
    axes,env = t["axes"],t["environment"]
    (;nz,ne,nk,step,periods) = plan
    shift = t["shift"]
    id = r["model"]
    accelerator = get(it,"accelerator","none")
    prepare = it["prepare"]
    id in ("M3","M4","M5","M6","M7","M8") && !haskey(r,"representation") &&
        op["backend"]==get(r,"backend","band")=="band" &&
        op["dispersion"]==get(r,"dispersion","causal")=="causal" &&
        op["quadrature"]==get(r,"quadrature","centres")=="centres" &&
        accelerator==get(r,"accelerator","none") && accelerator in ("none","diagonal") &&
        prepare==get(r,"prepare","none") && prepare in ("none","damped","charge","transfer") &&
        it["check_pairs"]===get(r,"check_pairs",true)===true &&
        !any(k->haskey(t,k),("cell_files","radial_files","history_window","fill_start","mass","offset","newton")) &&
        !any(k->haskey(source,k),("cell","radial","history_window","mass_near")) &&
        _modular_requested_shift(t) && -ne<shift<ne && !iszero(shift) ||
        throw(ArgumentError("incompatible group start options or field"))
    model = LinkedCore.linked_modular_model(id)
    isequal(t["model"],_equilibrium_plain(model)) ||
        throw(ArgumentError("group start requires the unmodified BDD model"))
    options = _modular_group_options(r,model,:band,:causal,Symbol(accelerator),
        Symbol(prepare),:centres,true,shift)

    h = abs(shift)
    sizes = unique([fld(ne,h),cld(ne,h)])
    source["nz"]===axes["nz"]===nz && source["ne"]===axes["ne"]===ne &&
        source["nk"]===axes["nk"]===nk && source["step"]===axes["step"]===step &&
        source["periods"]===op["periods"]===periods && source["modes"]===op["tails"]===0 &&
        source["shift"]===shift && source["voltage"]===t["voltage"]===shift*step &&
        source["pad"]===(periods÷2)*h && source["classes"]===h &&
        source["lengths"] isa AbstractVector && all(x->x isa Int,source["lengths"]) &&
        source["lengths"]==sizes && source["matrix"]===plan.matrix===t["storage"]["matrix"] &&
        source["matrix"]==16big(nz)^2*ne*nk &&
        _modular_cell_vector(axes["wk"],nk) && all(>(0.),axes["wk"]) &&
        all(k->_modular_cell_real(axes[k]) && axes[k]>0,("kT","spin","target_dimless","step")) &&
        isequal(axes["faces_nm"],t["passport"]["faces_nm"]) ||
        throw(ArgumentError("inconsistent group start axes or boundaries"))

    steps,free,save = it["steps"],it["free"],get(r,"save_free",false)
    steps isa Int && 0<=steps<=1049 && steps===get(r,"steps",0) &&
        free isa Int && 1<=free<=1050-steps && free===get(r,"free",1) && save isa Bool &&
        t["preparation"] isa AbstractVector && length(t["preparation"])<=steps &&
        iszero(steps)==(prepare=="none")==isempty(t["preparation"]) &&
        t["checks"] isa AbstractVector && length(t["checks"])==free &&
        t["steps"]===length(t["preparation"])+free &&
        all(i->t["checks"][i]["step"]===length(t["preparation"])+i &&
            t["checks"][i]["mode"]=="free",1:free) ||
        throw(ArgumentError("inconsistent group start iteration history"))

    cost = source["group_start"]
    extra = LinkedCore.linked_modular_fill_group_bytes(nz,ne,nk)
    data = 2big(plan.matrix)+8big(nz)+2^17+1024big(ne)
    disk = _modular_base_disk(source,steps,free,save)+data
    haskey(source,"anderson") && (disk += 2big(source["anderson"]["log_bytes"]))
    cost isa AbstractDict && keys(cost)==Set(("extra_bytes","disk_bytes")) &&
        cost["extra_bytes"]===extra && cost["disk_bytes"] isa Int && cost["disk_bytes"]==data &&
        source["required_bytes"] isa Int && source["required_bytes"]>=t["storage"]["required_bytes"]>0 &&
        env["required_memory_bytes"] isa Int &&
        big(source["required_bytes"])+extra==env["required_memory_bytes"]<=env["additional_safe_bytes"] &&
        env["required_disk_bytes"] isa Int && disk==env["required_disk_bytes"] ||
        throw(ArgumentError("incorrect group start resource plan"))
    return (;options,model,extra,free,save,steps)
end

function _modular_group_start_info(info,options,extra,ne)
    ints = (:a,:b,:sign,:groups,:extra_bytes)
    values = (:fraction,:I_before,:I_base,:I_start,:t,:amount,:capacity,:gamma_error,:group_error)
    arrays = (:H,:before,:base,:start)
    info isa AbstractDict && keys(info)==Set(String.((ints...,values...,arrays...,:labels))) &&
        all(k->info[String(k)] isa Int,ints) && info["extra_bytes"]===extra &&
        all(k->info[String(k)]===options[k],keys(options)) ||
        throw(ArgumentError("invalid group start fields or request"))
    (;a,b,sign,fraction) = options
    groups,labels = info["groups"],info["labels"]
    max(a,b)<=groups<=ne && labels isa AbstractVector && length(labels)==ne &&
        all(j->j isa Int && 1<=j<=groups,labels) &&
        all(k->_modular_cell_vector(info[String(k)],groups) &&
            all(>=(0.),info[String(k)]),arrays) ||
        throw(ArgumentError("invalid group start labels or charge vectors"))
    H,before,base,start = map(k->info[String(k)],arrays)
    (;I_before,I_base,I_start,t,amount,capacity,gamma_error,group_error) = _modular_cell_numbers(info,values)
    for (number,charges) in ((I_before,before),(I_base,base),(I_start,start))
        number>=0 && abs(number-sum(charges))<=1.e-10*max(1.,number) ||
            throw(ArgumentError("inconsistent total charge in group start"))
    end
    # Как в Solver, одна общая коррекция числа предшествует обоим
    # направлениям переноса. При знаке 0 сохраняется сама общая опора.
    corrected = if abs(I_before-1.)<=1.e-14
        iszero(capacity) && iszero(amount) && I_before===I_base && before==base
    elseif I_before>1.
        iszero(capacity) && amount===(I_before-1.)/I_before
    else
        capacity>0 && 1. - I_before<=capacity*(1+1.e-12) &&
            amount===-min(1.,(1. - I_before)/capacity)
    end
    corrected &&
        abs(I_base-1.)<=1.e-10 && abs(I_start-1.)<=1.e-10 &&
        0<=gamma_error<=8eps(Float64) && t===fraction*min(H[a],H[b]) && t>0 &&
        base[a]+t>base[a] && base[b]+t>base[b] ||
        throw(ArgumentError("invalid common group charge correction or transfer"))
    error = maximum(abs(start[g]-base[g]-(g==a ? sign*t : g==b ? -sign*t : 0.)) for g in 1:groups)
    error===group_error && error<=1.e-10 &&
        (iszero(sign) ? (I_base===I_start && base==start) :
            (sign*(start[a]-base[a])>0 && sign*(base[b]-start[b])>0)) ||
        throw(ArgumentError("group start does not reproduce the requested signed transfer"))
    return (;groups,labels,start,I_start)
end

function _modular_group_start_file(path,meta,T,dims)
    meta isa AbstractDict && keys(meta)==Set(("element","shape","sha256")) &&
        meta["shape"] isa AbstractVector && all(x->x isa Int,meta["shape"]) &&
        meta["shape"]==collect(dims) && meta["element"]==string(T) &&
        isfile(path) && !islink(path) && filesize(path)==sizeof(T)*prod(big,dims) ||
        throw(ArgumentError("incorrect group start array $path"))
    return path
end

function _modular_group_start_read(path,meta,T,dims)
    _modular_group_start_file(path,meta,T,dims)
    a = read!(path,Array{T}(undef,dims))
    all(isfinite,a) && bytes2hex(sha256(reinterpret(UInt8,vec(a))))==meta["sha256"] ||
        throw(ArgumentError("corrupt group start array $path"))
    return a
end

# При проверке двух полных инжекций сохраняем только диагонали.
# Контрольная сумма берётся на том же потоке байтов, что и сами числа.
function _modular_group_start_diagonal(path,meta,plan;injection=true)
    (;nz,ne,nk) = plan
    _modular_group_start_file(path,meta,ComplexF64,(nz,nz,ne,nk))
    data = Array{Float64}(undef,nz,ne,nk)
    bytes = Vector{UInt8}(undef,16nz^2)
    block = reshape(reinterpret(ComplexF64,bytes),nz,nz)
    digest = SHA.SHA2_256_CTX()
    open(path,"r") do io
        for k in 1:nk, e in 1:ne
            read!(io,bytes)
            SHA.update!(digest,bytes)
            for j in 1:nz,i in 1:nz
                v = block[i,j]
                isfinite(v) && (!injection || (i==j ? isreal(v) && real(v)>=0 : iszero(v))) ||
                    throw(ArgumentError("invalid group start matrix $path"))
                i==j && (data[i,e,k]=real(v))
            end
        end
        eof(io) || throw(ArgumentError("trailing bytes in group start matrix"))
    end
    bytes2hex(SHA.digest!(digest))==meta["sha256"] ||
        throw(ArgumentError("modified group start matrix $path"))
    return data
end

# Восстанавливаем реальные связи по ковариациям, включая разные пары
# колец LO. Один лишь НОД сдвигов не учитывает края конечного окна.
function _modular_group_start_kernels(directory,t,model,plan)
    kernel = t["kernel_witness"]
    area = joinpath(directory,"kernels")
    axes = t["axes"]
    (;nz,ne,nk,step) = plan
    factor = get(t["request"],"offgrid",1)
    wk = collect(Float64,axes["wk"])
    options = LinkedCore._modular_choice(model,nk).options
    channels = [:LO,:acoustic]
    model.impurity && push!(channels,:impurity)
    model.ifr && push!(channels,:IFR)
    model.alloy && push!(channels,:alloy)
    names = String.(channels)
    isdir(area) && !islink(area) && keys(kernel)==keys(t["channels"])==Set(names) &&
        Set(readdir(area))==Set(s*"_covariance.bin" for s in names) ||
        throw(ArgumentError("invalid group start channel set"))
    terms = LinkedCore._ModularTerm[]
    offsets = Int[]
    bytes = big(0)
    for channel in channels
        item = kernel[String(channel)]
        item isa AbstractDict && keys(item)==Set(("group","shifts","emission","absorption","covariance")) ||
            throw(ArgumentError("invalid group start kernel fields"))
        nr = channel===:LO ? options.lo_groups : options.other_groups
        rings = LinkedCore._ModularRings(wk,nr)
        group,shifts = item["group"],item["shifts"]
        inelastic = channel===:acoustic && model.la===:inelastic_paired
        last = inelastic ? t["passport"]["acoustic"]["shifts"] : 0
        lo = t["passport"]["lo_steps"]
        group isa AbstractVector && all(x->x isa Int,group) && group==rings.group &&
            shifts isa AbstractVector && all(x->x isa Int,shifts) &&
            last isa Int && last>=0 && lo isa Int && lo>0 && length(shifts)==big(last)+1 &&
            all(i->shifts[i]==big(factor)*(channel===:LO ? lo : i-1),eachindex(shifts)) &&
            all(key->_modular_cell_vector(item[key],length(shifts)) && all(>=(0.),item[key]),
                ("emission","absorption")) ||
            throw(ArgumentError("invalid group start $channel shifts, weights or ring labels"))
        shape = (nz,1,length(shifts),LinkedCore._modular_pairs(nr))
        bytes += 8prod(big,shape)
        bytes<=t["plan"]["kernel_bytes"] ||
            throw(ArgumentError("group start kernels exceed the recorded budget"))
        file = joinpath(area,String(channel)*"_covariance.bin")
        C = _modular_group_start_read(file,item["covariance"],Float64,shape)
        all(>=(0.),C) || throw(ArgumentError("negative diagonal covariance in group start"))
        for (i,m) in enumerate(shifts)
            iszero(view(C,:,:,i,:)) || push!(offsets,m)
        end
        push!(terms,LinkedCore._ModularTerm(channel,rings,collect(Int,shifts),
            collect(Float64,item["emission"]),collect(Float64,item["absorption"]),C,nothing))
    end
    return (;nz,ne,nk,step,wk,kT=axes["kT"],shifts=sort!(unique!(offsets)),terms)
end

function _modular_group_start_graph(directory,t,state,model,plan)
    (;labels,groups) = state
    op = _modular_group_start_kernels(directory,t,model,plan)
    shift = t["shift"]
    base = LinkedCore._field_energy_groups(op.ne,shift,op.shifts,trues(length(op.shifts)))
    graph,support = LinkedCore._modular_group_graph(op,shift,base)
    g = t["groups"]
    graph.plan_matches && !graph.rings.split && graph.groups==groups &&
        all(s->!s.active || s.mutual,support) &&
        keys(g["rings"])==Set(("groups","split","labels")) &&
        g["rings"]["split"]===false && g["rings"]["groups"]===groups &&
        g["rings"]["labels"] isa AbstractVector && isempty(g["rings"]["labels"]) ||
        throw(ArgumentError("group start requires mutual transitions and connected rings"))
    for (key,x) in pairs(graph)
        key===:rings && continue
        saved = g[String(key)]
        ok = x isa AbstractVector ? (saved isa AbstractVector &&
            all(v->v isa eltype(x),saved) && saved==x) : saved===x
        ok || throw(ArgumentError("incorrect group start graph $key"))
    end
    sizes = zeros(Int,groups)
    for (e,j) in pairs(labels)
        j===LinkedCore._modular_group_at(graph,e) ||
            throw(ArgumentError("incorrect group start energy label"))
        sizes[j] += 1
    end
    g["sizes"] isa AbstractVector && all(x->x isa Int,g["sizes"]) && g["sizes"]==sizes &&
        all(m->all(e->labels[e]==labels[e+m],1:op.ne-m),graph.offsets) ||
        throw(ArgumentError("group start mismatch at a seam or scattering transition"))
    rows = g["transfers"]
    rows isa AbstractVector && length(rows)==length(support) ||
        throw(ArgumentError("incomplete group start transfers"))
    for (row,s) in zip(rows,support)
        for (key,v) in pairs(s)
            observed = row[String(key)]
            valid = if v isa Float64
                _modular_cell_real(observed) && isapprox(observed,v;
                    rtol=128eps(Float64)*(op.nz+op.nk^2),
                    atol=key===:thermal_error ? 128eps(Float64) : 0.)
            else
                typeof(observed)===typeof(v) && observed==v
            end
            valid || throw(ArgumentError("incorrect group start transfer $key"))
        end
        edges = s.active && s.shift>0 ? op.ne-s.shift : 0
        row["edges"]===edges && row["observed_edges"] isa Int && 0<=row["observed_edges"]<=edges ||
            throw(ArgumentError("invalid number of observed group start transitions"))
    end
    errors = g["errors"]
    _modular_cell_vector(g["charge"],groups) && _modular_cell_real(t["metrics"]["I"]) &&
        errors["I"]===sum(g["charge"])-t["metrics"]["I"] ||
        throw(ArgumentError("inconsistent final group charge"))
    for name in ("used_rows","fresh_rows","pair_rows")
        peak = errors[name]
        e = peak["energy_index"]
        e isa Int && 1<=e<=op.ne && peak["group"]===labels[e] ||
            throw(ArgumentError("inconsistent group start collision peak"))
    end
    return op
end

function _modular_group_start_states(directory,t,state,request,op,plan)
    root = joinpath(directory,"group_start")
    files = t["group_start"]["files"]
    fields = ("n","p","U")
    files isa AbstractDict && keys(files)==Set(fields) && isdir(root) && !islink(root) &&
        Set(readdir(root))==Set(k*".bin" for k in fields) ||
        throw(ArgumentError("invalid group start file set"))
    _modular_group_start_read(joinpath(root,"U.bin"),files["U"],Float64,(plan.nz,))
    n = _modular_group_start_diagonal(joinpath(root,"n.bin"),files["n"],plan)
    p = _modular_group_start_diagonal(joinpath(root,"p.bin"),files["p"],plan)
    all(i->isfinite(n[i]+p[i]),eachindex(n,p)) ||
        throw(ArgumentError("nonfinite group start width"))

    # Только без подготовки первый свободный шаг имеет этот самый вход.
    # При нескольких шагах его массивы могут отсутствовать в описи.
    iszero(request.steps) || return nothing
    initial = first(t["checks"])["metrics"]["I"]
    _modular_cell_real(initial) && abs(initial-state.I_start)<=1.e-10 ||
        throw(ArgumentError("first free step does not reproduce group start charge"))
    single = isone(request.free)
    single || request.save || return nothing
    firstfiles = single ? t["mode_files"] : first(t["free_files"])
    all(k->isequal(files[k],firstfiles["used_"*k]),fields) ||
        throw(ArgumentError("group start differs from the first free input"))
    area = single ? directory : joinpath(directory,"free_1")
    isdir(area) && !islink(area) || throw(ArgumentError("missing first group start response"))
    L = _modular_group_start_diagonal(joinpath(area,"L.bin"),firstfiles["L"],plan;injection=false)
    a = t["axes"]
    units = (;spin=a["spin"],target_dimless=a["target_dimless"])
    charge = LinkedCore._modular_fill_group_charge((;op,units,groups=(;state.groups)),state.labels,L)
    maximum(abs,charge-state.start)<=1.e-10 &&
        (!single || maximum(abs,charge-t["groups"]["charge"])<=1.e-10) ||
        throw(ArgumentError("first free populations differ from group start"))
    return nothing
end

function _modular_check_group_start(directory,t,plan)
    try
        name = "group_start"
        root = joinpath(directory,name)
        !haskey(t["operator"],name) && !haskey(t["iteration"],name) ||
            throw(ArgumentError("group start leaked into the persistent operator or iteration"))
        if !haskey(t["request"],name)
            !haskey(t,name) && !haskey(t["plan"],name) && !ispath(root) && !islink(root) ||
                throw(ArgumentError("unexpected group start files or report"))
            return nothing
        end
        record = t[name]
        record isa AbstractDict && keys(record)==Set(("files","info")) &&
            t["process"]=="completed" && t["diagnostic_only"]===true &&
            t["physical_validation"]=="pending" && t["restart_mode"]=="fresh" &&
            t["previous_sha256"] isa String && occursin(r"^[0-9a-f]{64}$",t["previous_sha256"]) ||
            throw(ArgumentError("invalid group start provenance or status"))
        request = _modular_group_start_plan(t,plan)
        state = _modular_group_start_info(record["info"],request.options,request.extra,plan.ne)
        op = _modular_group_start_graph(directory,t,state,request.model,plan)
        return _modular_group_start_states(directory,t,state,request,op,plan)
    catch e
        e isa Union{KeyError,BoundsError,DimensionMismatch,InexactError,TypeError,
            MethodError,OverflowError,EOFError} || rethrow()
        throw(ArgumentError("incomplete or malformed group start"))
    end
end
