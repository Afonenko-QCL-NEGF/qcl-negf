include("equilibrium_causal_root.jl")

_bdd_width_floored(metric) = metric in (:joint_floor,:contour_floor)

# Подготовка принадлежит одной подстановке. Следующий вызов начинает
# новую историю с обеих fresh-инжекций предыдущего полного шага.
function _bdd_width_control(steps,depth,order,rule,mode=:neutral,mix=1.,refine=false;prepare_metric=:width)
    steps isa Int && depth isa Int && 0<=depth<=steps &&
        (prepare_metric===:width || (prepare_metric===:root && depth==3) ||
            (prepare_metric in (:joint,:guarded,:contour,:joint_floor,:contour_floor) && depth>0)) &&
        (steps==0 || (order>0 && rule===:midpoint && mode===:neutral && mix==1. && !refine)) ||
        throw(ArgumentError("invalid BDD width preparation"))
    !_bdd_width_floored(prepare_metric) || isdefined(LinkedCore,:linked_bdd_width_limits) ||
        throw(ArgumentError("Solver lacks BDD width limits"))
end

# Только новая метрика добавляет ключ. Старый формат соответствует :width.
function _bdd_width_metric(op)
    haskey(op,"prepare_metric") || return :width
    op["prepare_metric"] in ("joint","guarded","root","contour","joint_floor","contour_floor") &&
        get(op,"prepare_history",nothing) isa Int &&
        op["prepare_history"]>0 && haskey(op,"prepare_steps") ||
        throw(ArgumentError("invalid BDD preparation metric"))
    return Symbol(op["prepare_metric"])
end

function _bdd_width_storage(n,q,r,k,z,threads,steps,history,metric=:width)
    h=big(history)
    b=r*(r+1)÷2
    width=8n*q*b*k
    # Γ, пробный выход, кандидат и пары Float32 в скользящей истории.
    # Рабочие матрицы одной позиции и свёртка уже входят в work.
    states=(2+(h>0)+h)*width+8h*(z+4h)
    derivatives=8min(threads,k)*(n*q*(2b+6)+4+r^2)
    transform=8n*q*(z+24)
    # Обе копии журнала содержат таблицу с шестью числами и тремя флагами.
    log=2big(steps)*(4096+128z+64h+(_bdd_width_floored(metric) ? 1024 : 0))
    return (;prepare_triangle=width,prepare_log=log,
        prepare_buffers=states+derivatives+transform+log)
end

function _bdd_width_floor(t,z)
    passport=get(t,"passport",nothing)
    passport isa AbstractDict && z isa Int && z>0 &&
        all(k->get(passport,k,nothing) isa Real && !(passport[k] isa Bool) &&
            isfinite(passport[k]) && passport[k]>0,("lattice_K","E0_eV")) ||
        throw(ArgumentError("invalid BDD width scales"))
    # Как при сборке теплового оператора, переводим kT из эВ в E₀.
    kT=ustrip(u"eV",QCLDomain.CODATA.kᴮₑᵥ*(passport["lattice_K"]*u"K"))/passport["E0_eV"]
    a=LinkedCore.linked_bdd_width_limits(kT,z)
    return (;limits=(a.dU^2,a.profile^2,a.number^2),window=NTuple{3,Float64}[])
end

# U и число до поиска μ известны во всём окне Андерсона. Для невязки
# профиля сохранена только норма L¹, поэтому проверяем обе границы L².
function _bdd_width_floor_row!(audit,row,u,depth)
    a=row["floor"]
    a isa AbstractDict && length(a)==2 && get(a,"denominators",nothing) isa AbstractVector &&
        get(a,"limited",nothing) isa AbstractVector ||
        throw(ArgumentError("malformed BDD width limits"))
    d,flags=a["denominators"],a["limited"]
    length(d)==6 && all(x->x isa Float64 && isfinite(x) && x>=0,d) &&
        length(flags)==3 && all(x->x isa Bool,flags) ||
        throw(ArgumentError("invalid BDD width limits"))
    # В каждом члене окна f² и (1−f)² не превосходят единицу,
    # а их сумма не меньше 1/2. Максимумы могут быть на разных шагах.
    max(d[2],d[3])<=d[1]*(1+1e-10) && d[2]+d[3]>=.5*d[1]*(1-1e-10) ||
        throw(ArgumentError("inconsistent thermal BDD width denominators"))
    (;limits,window)=audit
    length(window)==depth && popfirst!(window)
    du=row["raw_U"]-u
    push!(window,(dot(du,du),row["profile_L1"]^2,(row["Iold"]-1)^2))
    for i in (1,3)
        raw=maximum(x->x[i],window)
        flags[i]==(raw<limits[i]) && isapprox(d[i+3],max(raw,limits[i]);rtol=128eps(Float64)) ||
            throw(ArgumentError("changed BDD width denominator at step $(row["j"])"))
    end
    upper=maximum(x->x[2],window)
    lower=upper/length(u)
    tol=128eps(Float64)*length(u)
    all(i->d[3+i]>=limits[i] && (!flags[i] || d[3+i]==limits[i]),1:3) &&
        lower<=(1+tol)*d[5] && (flags[2] || d[5]<=(1+tol)*upper) ||
        throw(ArgumentError("inconsistent BDD width limits at step $(row["j"])"))
end

# При каждом делении c заменяется на (c+e_m)/2. Проверяем предел нормы
# до первого деления. При отказе сохраняются только веса прямого шага.
function _bdd_width_backtracks(n,c,extra,accepted,compared=false)
    n isa Int && 0<=n<=4 || return false
    n==0 && return true
    extra || return false
    accepted || return compared || n==4
    scale=2^n
    return scale*sum(abs,c[1:end-1])+abs(1+scale*(last(c)-1))<=16+1e-10
end

# Возвращает true только при фактической проверке двух тепловых подстановок.
function _bdd_width_guard(row,guarded=haskey(row,"guard_reference"))
    fields=("guard_reference","guard_proposal")
    all(k->haskey(row,k)==guarded,fields) &&
        all(k->!startswith(k,"guard_") || k in fields,keys(row)) ||
        throw(ArgumentError("unexpected BDD preparation guard fields"))
    guarded || return false
    ref,trial=row["guard_reference"],row["guard_proposal"]
    valid(v)=v isa AbstractVector && all(x->x isa Float64 && isfinite(x) && x>=0,v)
    valid(ref) && valid(trial) && length(ref)==length(trial) &&
        (isempty(ref) ? row["accepted"]===false :
            length(ref)==7 && row["extra"]===true && row["accepted"]===all(trial .<= ref)) ||
        throw(ArgumentError("invalid BDD preparation guard comparison"))
    return !isempty(ref)
end

function _bdd_width_observer(initial)
    rows=Dict{String,Any}[]
    mu=Ref(initial.mu)
    potential=Ref(copy(initial.U))
    function observe(event)
        (;row,previous,state,out)=event
        previous.mu===mu[] && previous.U==potential[] && row.j===length(rows)+1 &&
            row.mu_in===previous.mu && row.mu===state.mu ||
            error("changed BDD preparation input")
        # Буферы Solver изменяются на следующем шаге.
        entry=_equilibrium_plain((;row...,profile=copy(out.profile),raw_U=copy(out.U),U=copy(state.U)))
        # У старого Solver нет счётчика. Отсутствие наблюдения отличается от нуля.
        if hasproperty(event,:backtracks)
            _bdd_width_backtracks(event.backtracks,row.c,row.extra,row.accepted,_bdd_width_guard(entry)) ||
                throw(ArgumentError("invalid BDD preparation backtracks"))
            entry["backtracks"]=event.backtracks
        end
        push!(rows,entry)
        mu[]=state.mu
        potential[]=copy(state.U)
    end
    return (;observe,rows,initial_mu=initial.mu,initial_U=copy(initial.U))
end

function _bdd_width_report(t)
    op=t["causal"]
    metric=_bdd_width_metric(op)
    joint=metric!==:width
    enabled=haskey(op,"prepare_steps")
    enabled==haskey(op,"prepare_history")==haskey(t,"preparation") ||
        throw(ArgumentError("missing or unexpected BDD preparation"))
    enabled || return false
    steps,depth=op["prepare_steps"],op["prepare_history"]
    p=t["preparation"]
    cfg=t["configuration"]
    z=sum(cfg["cells"])
    floored=_bdd_width_floored(metric)
    all(row->haskey(row,"floor")==floored,p["log"]) ||
        throw(ArgumentError("missing or unexpected BDD width limits"))
    audit=floored ? _bdd_width_floor(t,z) : nothing
    metric===:root && return _bdd_root_report(t,steps,depth,z)
    points=t["rule"]["length"]*length(t["nodes"])*cfg["rings"]
    finite(x)=x isa Float64 && isfinite(x)
    values_ok(a,n)=a isa AbstractVector && length(a)==n && all(finite,a)
    mu=p["initial_mu"]
    steps isa Int && depth isa Int && 0<=depth<=steps && steps>0 &&
        length(p["log"])==steps && finite(mu) && values_ok(p["initial_U"],z) ||
        throw(ArgumentError("invalid BDD preparation log"))
    counted=haskey(first(p["log"]),"backtracks")
    diagnostics=("wn_thermal","wp_thermal","dU","profile_L1")
    u=p["initial_U"]
    mixed=Vector{Float64}[]
    for (j,row) in enumerate(p["log"])
        c=row["c"]
        m=max(1,min(j,depth))
        accepted=row["accepted"]
        compared=_bdd_width_guard(row,metric===:guarded)
        _bdd_contour_row(row,metric in (:contour,:contour_floor))
        row["j"]===j && row["mu_in"]===mu &&
            all(k->finite(row[k]),("mu","Iold","I","rP","residual","psd","check")) &&
            abs(row["I"]-1)<=1e-10 && row["psd"]>=-1e-10 && 0<=row["check"]<=1e-10 &&
            row["rP"]>=0 && row["residual"]>=0 && row["limited"] isa Int &&
            0<=row["limited"]<=points && values_ok(row["profile"],z) &&
            abs(sum(row["profile"])-row["I"])<=1e-10 && values_ok(row["raw_U"],z) && values_ok(row["U"],z) &&
            accepted isa Bool && row["extra"] isa Bool && (!row["extra"] || m>1) &&
            values_ok(c,m) && abs(sum(c)-1)<=1e-10 && sum(abs,c)<=16+1e-10 &&
            all(k->haskey(row,k)==joint,diagnostics) &&
            haskey(row,"backtracks")==counted &&
            (!counted || _bdd_width_backtracks(row["backtracks"],c,row["extra"],accepted,compared)) &&
            (accepted ? row["extra"] && any(!iszero,c[1:end-1]) :
                all(iszero,c[1:end-1]) && last(c)==1.) ||
            throw(ArgumentError("invalid BDD preparation step $j"))
        if joint
            counted && all(k->finite(row[k]) && row[k]>=0,diagnostics) &&
                max(row["wn_thermal"],row["wp_thermal"])<=2+1e-10 &&
                row["dU"]==maximum(abs,row["raw_U"]-u) ||
                throw(ArgumentError("invalid joint BDD preparation diagnostics at step $j"))
            floored && _bdd_width_floor_row!(audit,row,u,depth)
            length(mixed)==depth && popfirst!(mixed)
            push!(mixed,u+.5*(row["raw_U"]-u))
            u=row["U"]
            maximum(abs,u-sum(c[i]*mixed[i] for i in 1:m))<=1e-10 ||
                throw(ArgumentError("changed joint BDD preparation potential at step $j"))
        end
        mu=row["mu"]
    end
    return true
end

function _bdd_width_save!(report,root,result,observations)
    enabled=haskey(report["causal"],"prepare_steps")
    enabled==hasproperty(result,:preparation)==!isnothing(observations) ||
        error("different applied BDD preparation")
    enabled || return
    (;state,log)=result.preparation
    (;rows,initial_mu,initial_U)=observations
    length(rows)==length(log) && !isempty(rows) && last(rows)["U"]==state.U &&
        last(rows)["mu"]===state.mu && all(zip(rows,log)) do (row,event)
            all(row[k]==v for (k,v) in _equilibrium_plain(event))
        end || error("different observed BDD preparation")
    report["preparation"]=_equilibrium_plain((;initial_mu,initial_U,log=rows))
    _bdd_width_report(report)
    r=report["configuration"]["rank"]
    size(state.width)==(report["rule"]["length"]*length(report["nodes"]),r*(r+1)÷2,
        report["configuration"]["rings"]) && eltype(state.width)===Float64 && all(isfinite,state.width) ||
        error("invalid BDD prepared width")
    report["mode_files"]["bdd_width"]=_equilibrium_binary(root,"bdd_width",state.width)
end
