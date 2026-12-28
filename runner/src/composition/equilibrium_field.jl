# Продолжение тепловой точки в поле на том же конечном окне мод.
# Удерживаем U_H и не подгоняем ни заряд, ни μ на полевых шагах.
const _EQUILIBRIUM_FIELD_FIELDS =
    ("field_steps","field_stride","field_kinetics","field_audit_period","field_phase_check","field_quadrature")
const _FIELD_GL_RULES = ((12,4),(18,3))
const _FIELD_DIRECT_TAIL = 8
const _FIELD_AUDIT_RTOL = 2e-12

_equilibrium_field_guard_available() = isdefined(LinkedCore,:field_la_workspace) &&
    isdefined(LinkedCore,:field_la_storage) && isdefined(LinkedCore,:linked_field_step) &&
    hasmethod(LinkedCore.linked_field_step,Tuple{LinkedCore.LinkedProblem,Array{Float64,5}},
        (:kinetic_plan,:la_workspace,:la_audit))

function _equilibrium_field_options!(cfg,ne)
    any(k->haskey(cfg,k),_EQUILIBRIUM_FIELD_FIELDS) || return
    steps = get(cfg,"field_steps",nothing)
    stride = get(cfg,"field_stride",nothing)
    kinetics = get!(cfg,"field_kinetics","direct")
    period = get!(cfg,"field_audit_period",_is_matsubara(cfg) ? 1 : 24)
    steps isa Int && steps>0 || throw(ArgumentError("field_steps must be a positive integer"))
    stride isa Int && 0<abs(big(stride))<ne ||
        throw(ArgumentError("field_stride must be a nonzero signed integer with overlapping energy windows"))
    period isa Int && 1<=period<=24 ||
        throw(ArgumentError("field_audit_period must be an integer in 1:24"))
    iszero(cfg["eta_meV"]) || throw(ArgumentError("field handover requires eta_meV = 0"))
    phase = get(cfg,"field_phase_check",false)
    phase isa Bool || throw(ArgumentError("field_phase_check must be Boolean"))
    if phase
        cfg["dump_sources"] || throw(ArgumentError("field_phase_check requires dump_modes and dump_sources"))
        isdefined(LinkedCore,:linked_field_phase) ||
            throw(ArgumentError("the loaded Core lacks the shifted field check"))
    end
    if haskey(cfg,"field_quadrature")
        cfg["field_quadrature"]=="paired" && phase ||
            throw(ArgumentError("field_quadrature requires \"paired\" and field_phase_check = true"))
        isdefined(LinkedCore,:linked_field_quadrature) ||
            throw(ArgumentError("the loaded Core lacks paired field quadrature"))
    end
    kinetics in ("direct","packed","guarded_local_fft") ||
        throw(ArgumentError("unknown field_kinetics"))
    isdefined(LinkedCore,:linked_field_step) && isdefined(LinkedCore,:linked_field_from_equilibrium) ||
        throw(ArgumentError("the loaded Core lacks the thermal field continuation"))
    kinetics=="direct" || isdefined(LinkedCore,:LinkedKineticPlan) ||
        throw(ArgumentError("the loaded Core lacks packed field kinetics"))
    if kinetics=="guarded_local_fft"
        get(cfg,"acoustic_model","elastic")=="inelastic" && cfg["rank"]>=2 ||
            throw(ArgumentError("guarded field kinetics require inelastic LA and rank >= 2"))
        _equilibrium_field_guard_available() ||
            throw(ArgumentError("the loaded Core lacks the guarded LA field step"))
    end
    return nothing
end

function _field_acceleration(cfg)
    cfg["field_kinetics"]=="direct" && return :direct_requested
    cfg["field_steps"]<=2+_FIELD_DIRECT_TAIL && return :short_trajectory
    cfg["field_audit_period"]==1 && return :audit_every_step
    return :eligible
end
_field_accelerated(cfg) = _field_acceleration(cfg)===:eligible

function _equilibrium_field_storage(input,la_storage)
    (;cfg,nz,ne) = input
    haskey(cfg,"field_steps") || return (;memory=0,disk=0)
    r,k,b,n = big.((cfg["rank"],cfg["rings"],cfg["modes"],cfg["periods"]))
    m = b*n
    workers = Threads.nthreads(:default)
    w = min(workers,k)
    rows = ne+2abs(big(cfg["field_stride"]))*(n÷2)
    occupation = 16r^2*ne*k
    source = length(COLLISION_CHANNELS)*occupation
    # ΔH, план с запасом на сдвиг крайних периодов, суммарные источники,
    # рабочие буферы и новый результат. Сравнение удерживает оба выхода.
    arrays = 16*(2m^2*k + nz*n*m + m^2) + 8*(2rows*ne+4ne*n) +
        w*8*(16r^2*rows+64m^2+64nz+4ne) + 4occupation + 2source
    fast = _field_accelerated(cfg)
    build = min(workers,k*(k+1)÷2)
    vertices = fast ? 8r^4*k*(k+1) + 16*(nz*r^2+build*(nz^2+nz*r^2+2r^4)) +
        16nz^2*k^2 + 16nz*r + 8(ne+k) : 0
    guard = 0
    if fast && cfg["field_kinetics"]=="guarded_local_fft" && !isnothing(la_storage)
        # la_storage.kernel содержит ровно один блок на неупорядоченную
        # пару колец и сдвиг, включая нулевой сдвиг. Сверяем с Core при сборке.
        groups,rem = divrem(la_storage.kernel,8nz^2*(k*(k+1)÷2))
        iszero(rem) && 1<groups<=ne || error("inconsistent LA kernel budget")
        base = LinkedCore.la_guard_storage(nz,r,k,ne,groups-1,min(w,ne))
        fixed = la_storage.kernel + 8*(k+ne+2groups) + 16nz*r
        guard = base.peak+fixed+8*(4ne*k+k^2+k)
    end
    # В памяти повторно используем уже записанные матрицы последнего шага нуля.
    dump = cfg["dump_modes"] ? 16m^2*k*(4ne+2) : 0
    cfg["dump_sources"] && (dump += 2source+2occupation)
    # При несовпадении вход отказа уходит на диск, а непринятый участок
    # воспроизводится от сохранённой прямой пары. Учитываем обе истории.
    checkpoint = fast ? source+occupation : 0
    rejection = fast ? source : 0
    extra = fast ? min(cfg["field_steps"]-_FIELD_DIRECT_TAIL,cfg["field_audit_period"]) : 0
    phase = get(cfg,"field_phase_check",false)
    # Две сетки считаем последовательно. Учитываем смещённое главное
    # значение, перенос обеих долей, пять каналов и предыдущий результат.
    phase_memory = phase ? 12occupation + 8rows*ne +
        w*8*(16r^2*rows+64m^2+64nz+4ne+4r^2*ne) : 0
    phase_dump = phase ? 2occupation : 0
    probe_count = 2phase
    if haskey(cfg,"field_quadrature")
        # Один набор рабочих матриц на все фазы. Отдельно сохраняем каждую
        # свежую пару и матрицы интеграла спектра по всем кольцам для каждого правила.
        n_rules = length(_FIELD_GL_RULES)
        n_samples = 2sum(first,_FIELD_GL_RULES)
        phase_memory += 16k*(r*m+r^2) + 8*(2ne+3nz+64k+256)
        phase_dump += n_samples*occupation + n_rules*16r^2*k
        probe_count += n_samples+n_rules
    end
    history = (big(cfg["field_steps"])+extra+probe_count)*(32768+2048nz+256ne+2048k)
    memory = arrays + vertices + guard + 2history + checkpoint + phase_memory
    disk = dump + 2history + rejection + phase_dump
    max(memory,disk)<=typemax(Int) || throw(ArgumentError("field storage exceeds address space"))
    return (;memory=Int(memory),disk=Int(disk),vertices=Int(vertices),guard=Int(guard),
        history=Int(history),dump=Int(dump),checkpoint=Int(checkpoint),rejection=Int(rejection),
        phase_memory=Int(phase_memory),phase_dump=Int(phase_dump))
end

function _equilibrium_field_problem(point,geo,p,stride,phonon_energy)
    (;s,g,witness) = point
    iszero(point.p.F_bias) && iszero(p.geo.voltage) ||
        throw(ArgumentError("a zero-field thermal point is required"))
    faces = _spatial_grid_faces_nm(g,s)
    _check_spatial_interfaces(faces,_required_spatial_interfaces(point.p))
    tol = _spatial_face_tolerance(last(faces))
    maximum(abs,faces-witness["faces_nm"])<=tol &&
        maximum(abs,faces-_authored_spatial_faces(point.p,point.n))<=tol ||
        throw(ArgumentError("field mesh differs from the thermal layer passport"))
    length0 = scaled_value(QCLNEGF.period_length(point.p),s,:length)
    z0 = scaled_value(point.p.z₀,s,:length)
    v = stride*first(p.we)
    W = p.geo.modes
    geo.modes==W && geo.local_frame==p.v.coordinate_frame && geo.hamiltonian==p.h ||
        throw(ArgumentError("the field must retain the thermal frame and Hamiltonian"))
    position = (g.x .- z0)./length0
    field = LinkedCore.linked_field_from_equilibrium(p,position,stride;phonon_energy)
    field.weights==p.weights && field.geo.modes==W && field.v===p.v &&
        field.hops==p.hops && field.support==p.support && field.geo.voltage==v ||
        error("field assembly changed thermal inputs")
    return field
end

_field_digest(x) = bytes2hex(sha256(reinterpret(UInt8,vec(x))))

function _field_change(p,old,current)
    fro = LinkedCore.pack_fro_weights(p.r)
    return map(1:2) do c
        num = den = 0.
        @inbounds for k in 1:p.nk, e in 1:p.ne
            a = b = 0.
            @simd for i in eachindex(fro)
                a += fro[i]*abs2(current[i,c,e,k]-old[i,c,e,k])
                b += fro[i]*abs2(current[i,c,e,k])
            end
            num += p.weights[e,k]*a
            den += p.weights[e,k]*b
        end
        sqrt(num)/sqrt(max(den,floatmin(Float64)))
    end
end

# Общая сумма и даже максимум ошибок могут не измениться при переходе
# другого канала через допуск. Учитываем обе оценки по всем пяти каналам.
const _FIELD_COLLISION_LIMIT = .05
_field_collision_decisions(x) = ntuple(i->abs(x.collision_A_cm2[i])<=_FIELD_COLLISION_LIMIT,
    length(COLLISION_CHANNELS))
_field_decisions(r) = (r.r_K<=1e-8,maximum(r.r_sigma_R_L_U)<=1e-8,
    abs(r.balance.field_plus_fresh_W_cm2)<=5e-5,
    _field_collision_decisions(r.used),_field_collision_decisions(r.fresh))

function _field_channel_screen(history)
    result = Dict{String,Any}("limit_A_cm2"=>_FIELD_COLLISION_LIMIT)
    for key in ("used","fresh")
        first_violation = violating_steps = 0
        peak = 0.
        index = step = 1
        for (i,row) in enumerate(history)
            values = row[key]["collision_A_cm2"]
            length(values)==length(COLLISION_CHANNELS) && all(isfinite,values) ||
                error("invalid field channel moments")
            j = argmax(abs.(values))
            if abs(values[j])>_FIELD_COLLISION_LIMIT
                first_violation==0 && (first_violation=i)
                violating_steps += 1
            end
            if i==1 || abs(values[j])>abs(peak)
                index,step,peak = j,i,values[j]
            end
        end
        result[key] = Dict("channel"=>String(COLLISION_CHANNELS[index]),"step"=>step,
            "signed_peak_A_cm2"=>peak,"first_violation"=>first_violation,
            "violating_steps"=>violating_steps)
    end
    return result
end

# Сверяем каждый блок по отдельности. Общая норма не обнаруживает потери
# малого Sⁿ в присутствии большого Sᵖ или потери края окна рядом с пиком.
function _field_source_errors(x,y)
    size(x)==size(y) || throw(DimensionMismatch("field comparison"))
    r = isqrt(size(x,1))
    r^2==size(x,1) || throw(DimensionMismatch("expected a packed Hermitian matrix"))
    fro = LinkedCore.pack_fro_weights(r)
    relative = zeros(size(x,2),size(x,5))
    count_zero = zeros(Int,size(relative))
    count_small = zeros(Int,size(relative))
    @inbounds for j in axes(x,5), k in axes(x,4), e in axes(x,3), c in axes(x,2)
        scale = 0.
        @simd for i in eachindex(fro)
            scale = max(scale,abs(x[i,c,e,k,j]))
        end
        count_small[c,j] += scale<1e-28
        if iszero(scale)
            count_zero[c,j] += 1
            all(iszero,view(y,:,c,e,k,j)) || (relative[c,j] = floatmax(Float64))
            continue
        end
        diff = den = 0.
        @simd for i in eachindex(fro)
            a = x[i,c,e,k,j]/scale
            b = (x[i,c,e,k,j]-y[i,c,e,k,j])/scale
            diff += fro[i]*abs2(b)
            den += fro[i]*abs2(a)
        end
        error = sqrt(diff/den)
        relative[c,j] = isfinite(error) ? max(relative[c,j],error) : floatmax(Float64)
    end
    return (;relative,count_zero,count_small,source_relative=maximum(relative))
end

# Свежие моменты — разность встречных потоков. Их относительная погрешность
# при почти точной компенсации измеряется на сумме модулей прямых слагаемых.
# Невязки и физические решения по-прежнему проверяем в исходных единицах.
function _field_moment_scales(p,direct)
    fro = LinkedCore.pack_fro_weights(p.r)
    collision = zeros(length(COLLISION_CHANNELS))
    power = zeros(length(COLLISION_CHANNELS))
    @inbounds for j in eachindex(collision), k in 1:p.nk, e in 1:p.ne
        gain = loss = 0.
        @simd for i in eachindex(fro)
            gain += fro[i]*direct.source[i,1,e,k,j]*direct.occupation[i,2,e,k]
            loss += fro[i]*direct.source[i,2,e,k,j]*direct.occupation[i,1,e,k]
        end
        term = p.weights[e,k]*(abs(gain)+abs(loss))*p.current_scale
        collision[j] += term
        power[j] += abs(p.en[e])*p.energy_scale_eV*term
    end
    return collision,power
end

function _field_comparison(p,direct,trial)
    x,y = direct.report,trial.report
    errors = _field_source_errors(direct.source,trial.source)
    collision_scale_A_cm2,power_scale_W_cm2 = _field_moment_scales(p,direct)
    collision_gap_A_cm2 = abs.(x.fresh.collision_A_cm2.-y.fresh.collision_A_cm2)
    power_gap_W_cm2 = abs.(x.fresh.power_to_electrons_W_cm2.-y.fresh.power_to_electrons_W_cm2)
    gap(a,b) = maximum(abs,(a.-b)./max.(1.,abs.(a),abs.(b)))
    report_error = maximum((gap(x.current_A_cm2,y.current_A_cm2),gap(x.profile,y.profile),
        gap(x.energy_flux_W_cm2,y.energy_flux_W_cm2),gap(x.r_sigma_R_L_U,y.r_sigma_R_L_U),
        maximum(collision_gap_A_cm2./max.(floatmin(Float64),collision_scale_A_cm2)),
        maximum(power_gap_W_cm2./max.(floatmin(Float64),power_scale_W_cm2)),
        abs(x.r_K-y.r_K)/max(1.,x.r_K,y.r_K)))
    same_occupation = direct.occupation==trial.occupation
    same_decisions = _field_decisions(x)==_field_decisions(y)
    agreement = same_occupation && same_decisions &&
        max(errors.source_relative,report_error)<=_FIELD_AUDIT_RTOL
    return (;errors...,report_error,agreement,same_occupation,same_decisions,
        collision_gap_A_cm2,power_gap_W_cm2,collision_scale_A_cm2,power_scale_W_cm2)
end

function _field_kinetics(p,phonon_energy,cfg,storage)
    _field_accelerated(cfg) || return nothing,nothing
    plan = LinkedCore.LinkedKineticPlan(p;phonon_energy)
    cfg["field_kinetics"]=="guarded_local_fft" || return plan,nothing
    budget = storage["guard"]
    LinkedCore.field_la_storage(p).total==budget || error("field LA differs from admission")
    ws = LinkedCore.field_la_workspace(p;max_bytes=budget,audit_period=cfg["field_audit_period"])
    return plan,ws
end

function _field_files(directory,cfg,p,field,dumped,src,previous,result)
    files = Dict{String,Any}()
    for (name,array) in zip(("field_R","field_L","field_U","field_A","field_H0","field_hamiltonian"),
            (dumped...,p.h,field.h))
        files[name] = _equilibrium_binary(directory,name,array)
    end
    if cfg["dump_sources"]
        for (name,array) in (("field_source_used",src),("field_source_fresh",result.source),
                ("field_previous",previous),("field_occupation",result.occupation))
            files[name] = _equilibrium_binary(directory,name,array)
        end
    end
    return files
end

function _field_phase_sample!(files,directory,key,phase,probe,seconds)
    if probe.status===:ok
        probe.report.phase==phase || error("wrong phase in shifted field result")
        haskey(files,key) && error("duplicate field sample")
        files[key] = _equilibrium_binary(directory,key,probe.fresh)
        return (;probe.report...,status=:ok,seconds)
    elseif probe.status===:unresolved
        return (;phase,probe.status,probe.reason,probe.ring,probe.index,seconds)
    end
    error("unknown phase check status")
end

# Не подменять вход свежим источником этого же шага. Оба смещения
# проверяют последнюю принятую пару даже после прямого повтора.
function _field_phase_check(data,field,src,thermal,potential,directory,observe)
    digest = last(data["history"])["input_sha256"]
    _field_digest(src)==digest || error("field phase input differs from final applied source")
    kT = thermal.thermal_energy
    files = Dict{String,Any}()
    samples = Dict{String,Any}[]
    for (phase,key) in ((-0.25,"field_phase_minus_fresh"),(0.25,"field_phase_plus_fresh"))
        seconds = @elapsed probe = LinkedCore.linked_field_phase(field,src,phase;
            phonon_energy=thermal.phonon_energy,kT,potential)
        row = _field_phase_sample!(files,directory,key,phase,probe,seconds)
        if row.status===:ok
            observe((;stage=:field_phase,phase,status=:ok,r_number=row.r_number,
                r_source_n_p_gamma=row.r_source_n_p_gamma,
                field_plus_fresh_W_cm2=row.balance.field_plus_fresh_W_cm2))
        else
            observe((;stage=:field_phase,row...))
        end
        push!(samples,_equilibrium_plain(row))
    end
    _field_digest(src)==digest || error("shifted field check modified the applied source")
    return Dict{String,Any}("rule"=>"quarter_steps","transport"=>"cubic_fermi",
        "input_sha256"=>digest,"physical_validation"=>"pending","measure"=>data["measure"],
        "kT"=>kT,"samples"=>samples,"files"=>files)
end

function _field_quadrature_check(data,field,src,thermal,potential,directory,observe)
    digest = last(data["history"])["input_sha256"]
    _field_digest(src)==digest || error("field quadrature input differs from final applied source")
    kT = thermal.thermal_energy
    files = Dict{String,Any}()
    rules = Dict{String,Any}[]
    for (order,power) in _FIELD_GL_RULES
        samples = Dict{String,Any}[]
        previous = time_ns()
        function sink(j,phase,weight,probe)
            j==length(samples)+1 || error("field quadrature sample out of order")
            key = "field_gl$(order)_$(lpad(j,2,'0'))_fresh"
            row = _field_phase_sample!(files,directory,key,phase,probe,(time_ns()-previous)*1e-9)
            push!(samples,_equilibrium_plain((;row...,weight)))
            observe((;stage=:field_integrand,order,power,j,phase,weight,row.status))
            previous = time_ns()
            return nothing
        end
        result = LinkedCore.linked_field_quadrature(field,src,order,power;
            phonon_energy=thermal.phonon_energy,kT,potential,sink)
        _field_digest(src)==digest || error("field quadrature modified the applied source")
        if result.status===:ok
            r = result.report
            length(samples)==r.count==2order && r.order==order && r.power==power ||
                error("incomplete field quadrature")
            key = "field_gl$(order)_spectrum"
            files[key] = _equilibrium_binary(directory,key,result.spectrum)
            rule = (;order,power,status=:ok,report=r)
            observe((;stage=:field_integral,order,power,status=:ok,r.r_number,
                r.r_source_n_p_gamma,r.balance.field_plus_fresh_W_cm2))
        elseif result.status===:unresolved
            length(samples)==result.j && last(samples)["status"]=="unresolved" ||
                error("missing unresolved field sample")
            rule = (;order,power,result.status,result.reason,result.ring,result.index,
                result.j,result.phase,result.weight)
            observe((;stage=:field_integral,rule...))
        else
            error("unknown field quadrature status")
        end
        saved = _equilibrium_plain(rule)
        saved["samples"] = samples
        push!(rules,saved)
    end
    return Dict{String,Any}("transport"=>"cubic_fermi","input_sha256"=>digest,
        "physical_validation"=>"pending","measure"=>data["measure"],"kT"=>kT,
        "rules"=>rules,"files"=>files)
end

function _equilibrium_field!(report,point,geo,thermal,out,directory,observe,dumped)
    cfg = report["configuration"]
    haskey(cfg,"field_steps") || return
    start = time()
    steps,stride = cfg["field_steps"],cfg["field_stride"]
    kinetics,period = cfg["field_kinetics"],cfg["field_audit_period"]
    p = thermal.problem
    phonon_energy = thermal.phonon_energy
    field = _equilibrium_field_problem(point,geo,p,stride,phonon_energy)
    plan_seconds = @elapsed begin
        plan,ws = _field_kinetics(field,phonon_energy,cfg,report["environment"]["field_storage"])
    end
    src,previous = out.source,out.occupation
    initial_hash_seconds = @elapsed digest = _field_digest(src)
    if cfg["dump_sources"]
        digest==report["mode_files"]["source_fresh"]["sha256"] || error("field source handover")
    end
    data = Dict{String,Any}("stride"=>stride,"voltage_V"=>field.geo.voltage*p.energy_scale_eV,
        "steps"=>steps,"kinetics"=>kinetics,"audit_period"=>period,"geometry"=>"fixed_equilibrium_modes",
        "hartree"=>"held","hartree_meV"=>report["hartree_meV"],"z0_nm"=>ustrip(u"nm",point.p.z₀),
        "initial_sha256"=>digest,"initial_hash_seconds"=>initial_hash_seconds,"plan_seconds"=>plan_seconds,
        "measure"=>report["measure"],"direct_fallback"=>false,
        "physical_validation"=>"pending","trajectory_verified"=>false,"history"=>Dict{String,Any}[])
    report["field"] = data
    function mode_sink(e,k,R,L,U,A)
        for (dst,matrix) in zip(dumped,(R,L,U,A))
            dst[:,:,e,k] .= matrix
        end
    end
    function advance(src,final;options...)
        sink = final && !isnothing(dumped) ? mode_sink : nothing
        return LinkedCore.linked_field_step(field,src;phonon_energy,potential=out.potential,
            cell_balance=true,mode_sink=sink,options...)
    end
    last_step = _field_continue!(advance,data,p,src,previous,plan,ws,observe,directory)
    data["channel_screen"] = _field_channel_screen(data["history"])
    if !isnothing(dumped)
        files = _field_files(directory,cfg,p,field,dumped,last_step.src,last_step.previous,last_step.result)
        if cfg["dump_sources"]
            row = last(data["history"])
            files["field_source_used"]["sha256"]==row["input_sha256"] &&
                files["field_source_fresh"]["sha256"]==row["output_sha256"] ||
                error("field source differs from the recorded trajectory")
        end
        data["files"] = files
    end
    if get(cfg,"field_phase_check",false)
        data["phase_check"] = _field_phase_check(data,field,last_step.src,thermal,out.potential,
            directory,observe)
        if haskey(cfg,"field_quadrature")
            data["quadrature_check"] = _field_quadrature_check(data,field,last_step.src,thermal,
                out.potential,directory,observe)
        end
    end
    data["seconds"] = time()-start
    return nothing
end

# Прямая сверка проверяет один аргумент. Она не доказывает совпадение
# накопленной траектории с независимым прогоном целиком прямым методом.
function _field_continue!(advance,data,p,src,previous,plan,ws,observe,directory)
    steps,stride,kinetics,period = (data[k] for k in ("steps","stride","kinetics","audit_period"))
    history = data["history"]
    digest = data["initial_sha256"]
    checkpoint = (;step=0,src,previous,digest)
    fallback = false
    prior = nothing
    step = 1
    while true
        final = step==steps
        final_check = step==steps-_FIELD_DIRECT_TAIL
        audit = step==1 || iszero(step%period) || final_check
        trial = guard = comparison = nothing
        trial_seconds = direct_seconds = comparison_seconds = 0.
        if !isnothing(plan) && step<=steps-_FIELD_DIRECT_TAIL && !fallback
            options = isnothing(ws) ? (;kinetic_plan=plan) :
                (;kinetic_plan=plan,la_workspace=ws,la_audit=audit)
            trial_seconds = @elapsed trial = advance(src,false;options...)
            if !isnothing(ws)
                stats = trial.report.la_guard
                guard = (;stats...,audit=stats.last.audit,final_check)
                fallback |= guard.disabled
            end
            audit |= fallback || prior!=_field_decisions(trial.report)
        end
        direct = isnothing(trial) || audit
        result = trial
        if direct
            direct_seconds = @elapsed result = advance(src,final)
        end
        if direct && !isnothing(trial)
            comparison_seconds = @elapsed comparison = (;_field_comparison(p,result,trial)...,final_check)
            fallback |= !comparison.agreement
        end
        prior = _field_decisions(result.report)
        hash_seconds = @elapsed output_sha256 = _field_digest(result.source)
        change_L_U = _field_change(p,previous,result.occupation)
        method = direct ? "direct" : kinetics
        row = _equilibrium_plain((;result.report...,step,free=true,method,audited=direct,fallback,
            trial_seconds,direct_seconds,comparison_seconds,hash_seconds,
            input_sha256=digest,output_sha256,change_L_U,comparison,la_guard=guard))
        push!(history,row)
        if fallback && !isnothing(trial)
            # На вход текущего шага могли уже повлиять предыдущие ускоренные
            # шаги. Отделяем их записи от единственной публикуемой траектории.
            file = _equilibrium_binary(directory,"field_rejected_source",src)
            file["sha256"]==digest || error("rejected field source changed")
            file["endian"] = Base.ENDIAN_BOM == 0x04030201 ? "little" : "big"
            replay = Dict{String,Any}("checkpoint_step"=>checkpoint.step,"detected_step"=>step,
                "input_sha256"=>digest,"trial_output_sha256"=>_field_digest(trial.source),
                "discarded"=>history[checkpoint.step+1:end],"source_file"=>file)
            data["replay"] = replay
            data["direct_fallback"] = true
            resize!(history,checkpoint.step)
            observe((;stage=:field_replay,step,from_step=checkpoint.step+1,input_sha256=digest))
            src,previous,digest = checkpoint.src,checkpoint.previous,checkpoint.digest
            step = checkpoint.step+1
            continue
        end
        observe((;stage=:field,step,stride,method,r_number=result.report.r_number,
            r_sigma=maximum(result.report.r_sigma_R_L_U),r_K=result.report.r_K,
            field_plus_fresh_W_cm2=result.report.balance.field_plus_fresh_W_cm2))
        final && return (;src,previous,result)
        digest = output_sha256
        src,previous = result.source,result.occupation
        if direct && !isnothing(trial)
            checkpoint = (;step,src,previous,digest)
        end
        step += 1
    end
end
