# Для рестарта доступны сводка до отсечки, первые восемь отметок и
# все выбранные. Исходные матрицы моментов у кратких записей отсутствуют.
function _modular_panel_point(t,ne,nk)
    t isa AbstractDict && keys(t)==Set(("phase","spread","score","e","k","kind")) ||
        throw(ArgumentError("invalid resonance candidate fields"))
    phase,spread,score = t["phase"],t["spread"],t["score"]
    e,k,label = t["e"],t["k"],t["kind"]
    all(_modular_cell_real,(phase,spread,score)) && -.5<phase<.5 && !isequal(phase,-0.) &&
        0<spread<=.5 && score>0 && e isa Int && 1<=e<=ne && k isa Int && 1<=k<=nk &&
        label isa String && label in ("line","split","edge") ||
        throw(ArgumentError("invalid resonance candidate position, spread, score or index"))
    if label=="edge"
        abs(phase)==.5-spread && spread>=eps(.5) && 2score>1.e-3/ne ||
            throw(ArgumentError("invalid resonance edge candidate"))
    else
        spread>=.5sqrt(128eps(Float64)) ||
            throw(ArgumentError("invalid resonance direction uncertainty"))
    end
    return (;phase,spread,score,e,k,kind=Symbol(label))
end

function _modular_panel_summary(t,capacity,ne,nk,nz)
    counts = (:status,:cells,:count,:retained,:dropped,:edge,:ambiguous,:invalid)
    floats = (:excluded_mass,:arc_difference,:score_sum,:score_max)
    t isa AbstractDict && keys(t)==Set(String.((counts...,floats...,:top))) &&
        all(k->t[String(k)] isa Int && t[String(k)]>=0,counts) ||
        throw(ArgumentError("invalid resonance candidate summary"))
    sizes = NamedTuple{counts}(Tuple(t[String(k)] for k in counts))
    values = _modular_cell_numbers(t,floats;positive=true)
    (;cells,count,retained,dropped,edge,ambiguous,invalid) = sizes
    cells==ne*nk && edge<=cells && invalid<=cells && ambiguous<=cells-invalid &&
        2edge<=count<=2edge+big(nz)*(cells-invalid+2ambiguous) &&
        retained==min(count,capacity) && dropped==count-retained &&
        (invalid<cells || iszero(values.excluded_mass)) ||
        throw(ArgumentError("inconsistent resonance candidate totals"))
    flags = (invalid>0)+2*(ambiguous>0)+4*(edge>0)+8*(dropped>0)+16*(values.arc_difference>1.e-5)
    sizes.status==flags || throw(ArgumentError("inconsistent resonance status flags"))
    records = t["top"]
    records isa AbstractVector && length(records)==min(retained,8) ||
        throw(ArgumentError("invalid resonance candidate prefix length"))
    top = LinkedCore._ModularCellCandidate[_modular_panel_point(c,ne,nk) for c in records]
    issorted(top;by=LinkedCore._modular_candidate_key) &&
        values.score_max===(isempty(top) ? 0. : first(top).score) &&
        values.score_sum>=values.score_max ||
        throw(ArgumentError("invalid resonance priority or maximal score"))
    return (;sizes...,values...,top)
end

function _modular_panel_known(summary,items,ne,nk,nz)
    (;top,retained,count,score_sum,edge,ambiguous,invalid,cells) = summary
    items isa AbstractVector && length(items)<=min(8,retained) ||
        throw(ArgumentError("invalid number of selected resonance candidates"))
    chosen = LinkedCore._ModularCellCandidate[_modular_panel_point(c,ne,nk) for c in items]
    all(i->chosen[i-1].phase<chosen[i].phase,2:length(chosen)) ||
        throw(ArgumentError("repeated or disordered resonance candidates"))
    key = LinkedCore._modular_candidate_key
    known = copy(top)
    for c in chosen
        c in top && continue
        length(known)<retained && !isless(key(c),key(last(top))) ||
            throw(ArgumentError("selected resonance candidate contradicts the priority list"))
        push!(known,c)
    end
    sort!(known;by=key)
    # Суммирование в Solver идёт до сортировки. Все скрытые отметки,
    # в том числе отброшенные, не сильнее последней отметки префикса.
    total = sum(c->c.score,known;init=0.)
    upper = isempty(top) ? 0. : total+(count-length(known))*last(top).score
    factor = 1+4eps(Float64)*count
    isfinite(total) && total<=score_sum*factor && score_sum<=upper*factor ||
        throw(ArgumentError("inconsistent sum of resonance candidate scores"))
    edges = filter(c->c.kind===:edge,known)
    directions = filter(c->c.kind!==:edge,known)
    axis(c) = (c.e,c.k)
    length(edges)<=2edge && length(directions)<=count-2edge &&
        length(unique(axis.(edges)))<=edge && length(unique(axis.(directions)))<=cells-invalid &&
        length(unique([axis(c) for c in directions if c.kind===:split]))<=ambiguous &&
        all(c->c.spread==first(edges).spread,edges) ||
        throw(ArgumentError("candidate kinds contradict resonance counts"))
    for ij in unique(axis.(known))
        pair = filter(c->axis(c)==ij,edges)
        length(pair)<=2 && (length(pair)!=2 ||
            (pair[1].phase == -pair[2].phase && pair[1].score==pair[2].score)) ||
            throw(ArgumentError("inconsistent mirrored resonance candidates"))
        lines = sum(c->axis(c)==ij && c.kind===:line,directions;init=0)
        splits = sum(c->axis(c)==ij && c.kind===:split,directions;init=0)
        lines<=nz && splits<=2nz && (length(known)<count || splits<=2lines) ||
            throw(ArgumentError("too many resonance directions in one cell"))
    end
    return (;chosen,known,edges)
end

function _modular_panel_contours(info,h,summary,edges,ne,nk,step)
    moments = h["moments"]
    values = (info["guard"]["guard_error"],moments["m1"]["contour"],moments["m2"]["contour"])
    all(x->_modular_cell_real(x) && x>=0,values) ||
        throw(ArgumentError("invalid contour totals in resonance history"))
    # Для трёх разностей дуг дан максимум по ячейкам и три максимума
    # сумм по кольцам. Сравнение проводится до агрегации в один статус.
    peak = summary.arc_difference
    peak<=maximum(values)*(1+4eps(Float64)) && maximum(values)<=ne*peak*(1+4ne*eps(Float64)) ||
        throw(ArgumentError("inconsistent maximal contour difference in resonance history"))
    edge = moments["edge"]
    if !isnothing(step)
        height = edge["high_height"]
        _modular_cell_real(step) && step>0 && _modular_cell_real(height) && height>0 &&
            all(c->c.spread===clamp(height/step,eps(.5),.5),edges) ||
            throw(ArgumentError("inconsistent resonance edge height or energy step"))
    end
    p = edge["peak"]
    v,e,k = p["value"],p["e"],p["k"]
    _modular_cell_real(v) && v>=0 && e isa Int && 1<=e<=ne && k isa Int && 1<=k<=nk &&
        (v>1.e-3/ne)==(summary.edge>0) &&
        all(c->2c.score<=v && ((c.e,c.k)!=(e,k) || 2c.score==v),edges) ||
        throw(ArgumentError("inconsistent edge risk in resonance history"))
    if summary.edge>0
        # Обе отметки максимума должны попасть в список, если видны
        # все краевые отметки или оценка строго больше последней в top.
        visible = length(edges)==2summary.edge || v/2>last(summary.top).score
        (!visible || count(c->(c.e,c.k)==(e,k),edges)==2) ||
            throw(ArgumentError("missing maximal resonance edge pair"))
    end
    return nothing
end

function _modular_panel_record(info,plan,ne,nk,nz,step)
    all(x->x isa Int && x>0,(ne,nk,nz)) && nz>=2 && ne>=2 &&
        info isa AbstractDict && plan isa NamedTuple &&
        get(plan,:candidate_capacity,nothing) isa Int && plan.candidate_capacity>0 ||
        throw(ArgumentError("invalid resonance record or axes"))
    limit = LinkedCore.linked_modular_cell_candidates_plan(nz,ne,nk;
        cell_candidate_limit=plan.candidate_capacity)
    level = get(plan,:level,nothing)
    level isa Int && 5<=level<=8 && get(plan,:rule,nothing)===:resonance &&
        get(plan,:cell_moments,nothing)===true && get(plan,:check,nothing)===:split_gauss_7_16 &&
        get(plan,:candidate_capacity,nothing)===limit.capacity &&
        get(plan,:candidate_bytes,nothing)===limit.extra_bytes &&
        get(plan,:max_nodes,nothing)===(1<<level)-1 &&
        get(plan,:max_real,nothing)===1+5*(1<<(level-1)) ||
        throw(ArgumentError("invalid resonance panel plan"))
    data = info["panels"]
    data isa AbstractDict && keys(data)==Set(("summary","bounds","orders","chosen",
        "omitted","unresolved","reason","distinct")) ||
        throw(ArgumentError("invalid resonance panel fields"))
    summary = _modular_panel_summary(data["summary"],limit.capacity,ne,nk,nz)
    (;chosen,known,edges) = _modular_panel_known(summary,data["chosen"],ne,nk,nz)
    bounds,orders = data["bounds"],data["orders"]
    orders isa AbstractVector && 1<=length(orders)<=(plan.max_nodes+1)÷4 &&
        all(o->o isa Int,orders) && _modular_cell_vector(bounds,length(orders)+1) ||
        throw(ArgumentError("invalid resonance panel geometry"))
    p = LinkedCore._modular_cell_panels(bounds,orders;max_nodes=plan.max_nodes)
    # Геометрия определяется выбранными отметками. Добавление префикса
    # проверяет их приоритет и даёт нижнюю границу числа пропусков.
    replay = LinkedCore._modular_cell_panels(known;max_nodes=plan.max_nodes)
    isequal(p.bounds,replay.bounds) && p.orders==replay.orders &&
        isequal(chosen,known[replay.chosen]) && p.count===data["distinct"] &&
        p.max_real<=plan.max_real ||
        throw(ArgumentError("resonance panel geometry contradicts selected candidates"))
    hidden = summary.retained-length(known)
    for key in (:omitted,:unresolved)
        n = data[String(key)]
        found = length(getproperty(replay,key))
        n isa Int && found<=n<=found+hidden ||
            throw(ArgumentError("invalid resonance panel $key count"))
    end
    reason = iszero(summary.retained) ? "no_candidates" : iszero(data["unresolved"]) ?
        "planned" : iszero(data["omitted"]) ? "resolution" : "budget"
    data["reason"]==reason || throw(ArgumentError("inconsistent resonance panel reason"))
    history = info["history"]
    info["coverage_verified"]===false && info["level"]===level && info["count"]===p.max_real &&
        history isa AbstractVector && length(history)==1 && only(history) isa AbstractDict ||
        throw(ArgumentError("invalid resonance witness or phase count"))
    h = only(history)
    failed = h["failures"]
    bad = !iszero(summary.status) || reason!="planned"
    # Проверка достижимости массы следует за проверкой панелей.
    # Полный список и порядок воспроизводятся в _modular_cell_history.
    last_panel = hasproperty(plan,:cell_support) ?
        findlast(k->!(k in ("support_invalid","support_gap","support_mass","pilot_resolution")),failed) : lastindex(failed)
    h["level"]===level && h["count"]===p.max_real && failed isa AbstractVector &&
        all(x->x isa String,failed) && allunique(failed) &&
        ("panel_resolution" in failed)==bad &&
        (!bad || (!isnothing(last_panel) && failed[last_panel]=="panel_resolution")) &&
        info["reason"]==(isempty(failed) ? "consistent" : "level_limit") ||
        throw(ArgumentError("inconsistent resonance panel gate"))
    _modular_panel_contours(info,h,summary,edges,ne,nk,step)
    return p
end

function _check_modular_cell_panels(info,plan,ne,nk,nz,step=nothing)
    try
        return _modular_panel_record(info,plan,ne,nk,nz,step)
    catch e
        e isa Union{KeyError,BoundsError,DimensionMismatch,InexactError,TypeError,MethodError} || rethrow()
        throw(ArgumentError("incomplete or malformed resonance panel record"))
    end
end
