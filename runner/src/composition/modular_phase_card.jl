export run_modular_phase_card

# Из одной прочитанной карточки строятся и оператор, и подписанный запрос.
# Число фаз в старом ключе phases относится к границе цепи, а не к этим узлам.
function _modular_phase_settings(r)
    v = r["phase_rule"]
    flags = ("regularize","reduce_la","real_history","grouped_free_la")
    required = ("nodes","weights","gamma_degree","transfer","phase_la","flux_steps",flags...)
    optional = ("exchange","blocked_la","number_transfer","number_metric","reuse_pairs","spaced_history","charge_method")
    all(k->haskey(v,k),required) && all(k->k in required || k in optional,keys(v)) &&
        get(v,"charge_method","legacy") isa String &&
        get(v,"spaced_history",false) isa Bool &&
        get(v,"number_metric",false) isa Bool && get(v,"reuse_pairs",false) isa Bool &&
        get(v,"blocked_la",false) isa Bool && get(v,"number_transfer","original") in ("original","odds") &&
        all(k->v[k] isa Bool,flags) && v["gamma_degree"] isa Int && v["flux_steps"] isa Int &&
        v["transfer"] in ("resolved","mean","fixed_width") && v["phase_la"] in ("aligned","overlap") &&
        all(k->v[k] isa Vector{Float64} && all(isfinite,v[k]),("nodes","weights")) ||
        throw(ArgumentError("invalid or incomplete phase_rule"))
    exchange = get(v,"exchange",nothing)
    isnothing(exchange) || (exchange isa Float64 && 0<exchange<1) ||
        throw(ArgumentError("phase_rule.exchange must be a fraction in (0,1)"))
    charge_method = Symbol(get(v,"charge_method","legacy"))
    return (;nodes=v["nodes"],weights=v["weights"],degree=v["gamma_degree"],charge_method,
        transfer=Symbol(v["transfer"]),phase_la=Symbol(v["phase_la"]),exchange,
        regularize=v["regularize"],reduce_la=v["reduce_la"],flux_steps=v["flux_steps"],
        real_history=v["real_history"],grouped_free_la=v["grouped_free_la"],
        spaced_history=get(v,"spaced_history",false),
        number_metric=get(v,"number_metric",charge_method===:metric),reuse_pairs=get(v,"reuse_pairs",false),
        blocked_la=get(v,"blocked_la",false),number_transfer=Symbol(get(v,"number_transfer","original")))
end

"""
    run_modular_phase_card(card, output; restart=nothing, from=:fresh, replay=nothing,
                           check=false, observe=identity)

Применить явную меру и параметры подготовки из `qcl-modular-phase-input/v1`.
Обычный `run_modular_phases` с параметрами Julia остаётся прямым контролем.
Для рестарта передайте пару (каталог, SHA-256 сводки). Режим `replay=:last`
из `used` повторяет последний шаг родителя. Можно также передать список
ссылок (каталог, SHA-256, номер шага). Сводка сохраняет всю карточку.
"""
function run_modular_phase_card(card,output;restart=nothing,from=:fresh,replay=nothing,
        check::Bool=false,observe=identity)
    _require_phase_solver(LinkedCore)
    request = _modular_request(abspath(card);phase_card=true)
    options = _modular_phase_settings(request.r)
    spec = _phase_series(abspath(card),request)
    _phase_series_restart(abspath(card),request,restart,from,replay;spec)
    isnothing(spec) || (request = (;request...,series=spec.stamp))
    if replay===:last
        !isnothing(restart) && from===:used && request.iteration.free==1 ||
            throw(ArgumentError("repeating the last step requires one step from used"))
        path,digest = restart
        f = joinpath(path,"summary.toml")
        isdir(path) && !islink(path) && isfile(f) && !islink(f) && _linked_file_digest(f)==digest ||
            throw(ArgumentError("changed phase replay parent"))
        replay = [(path,digest,length(TOML.parsefile(f)["checks"]))]
    end
    return _run_modular_phases(request,output;options...,restart,from,replay,check,observe)
end

function _modular_phases_cli(arguments)
    length(arguments)>=2 || throw(ArgumentError("modular-phases expects CARD OUTPUT"))
    opts = _cli_options(arguments[3:end],("--restart","--sha256","--from","--check","--repeat"))
    all(k->get(opts,k,"true")=="true",("--check","--repeat")) ||
        throw(ArgumentError("--check and --repeat only accept true"))
    parent = haskey(opts,"--restart")
    parent==haskey(opts,"--sha256") &&
        (parent || !any(k->haskey(opts,k),("--from","--repeat"))) ||
        throw(ArgumentError("phase restart requires --restart and --sha256 together"))
    restart = parent ? (opts["--restart"],opts["--sha256"]) : nothing
    from = Symbol(get(opts,"--from","fresh"))
    replay = haskey(opts,"--repeat") ? :last : nothing
    check = haskey(opts,"--check")
    function observe(r)
        println("QCL_STEP ",r.step," ",r.mode," ",r.metrics)
        flush(stdout)
    end
    t = run_modular_phase_card(arguments[1],arguments[2];restart,from,replay,check,observe)
    if check
        TOML.print(stdout,t;sorted=true)
    else
        rule = t["operator"]["rule"]
        println("QCL_PHASES model=",get(rule,"variant_id",t["model"]["id"]),
            " shift=",t["shift"]," steps=",length(t["checks"])," physical_validation=pending")
    end
    return 0
end
