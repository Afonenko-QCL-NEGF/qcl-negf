# Повтор при фиксированных корнях для сверки с завершённым прямым расчётом.
# Не добавляет шагов, не меняет допуск и не перезаписывает исходные файлы.
function _bdd_batch_plan(plan,row,batch,workers,block;cache=:memory)
    cfg = plan["configuration"]
    r,n,nk = cfg["rank"],row["rule"]["length"],cfg["rings"]
    all(x->x isa Int && x>0,(r,n,nk,batch,workers,block)) &&
        batch<=48 && workers<=Threads.nthreads(:default) && block<=r*(r+1)÷2 ||
        throw(ArgumentError("invalid causal batch dimensions"))
    env = plan["environment"]
    slots = env["julia_threads"]
    slots==Threads.nthreads(:default) || throw(ArgumentError("changed causal batch threads"))
    one = big(16)*r^2*n*nk
    buffers = maximum(LinkedCore.linked_bdd_width_storage(r,n*q;workers,block,
        refine=q==24).buffers for q in (24,48))
    # Кинетика, перенос и контакты не становятся меньше. Вместо полных
    # таблиц дисперсии остаются кольцо Γ, блоки Solver и текущий пакет.
    st = plan["zero"]["stages"]["free"]
    s = st["storage"]
    # Сверяем объёмы с расчётом для реальных осей. Сводка сама
    # по себе не может служить разрешением выделять память.
    reference = _bdd_causal_storage((;nz=sum(cfg["cells"]),cfg),
        (;length=n÷2,pad=row["rule"]["pad"]÷2),slots,
        (;kernel=env["la_storage"]["kernel"]),2,:hermite5,24,:midpoint,7,:direct,0,0,true,true)
    _equilibrium_plain(reference)==s || throw(ArgumentError("changed causal storage"))
    one==s["single_matrix"] || throw(ArgumentError("changed causal batch storage"))
    extra = one*(4batch+2) + (one÷nk)*(24+4batch+6) + buffers
    # При интегрировании по кольцу бюджет затравки разделяет память
    # поля и тепловой задачи, а причинная подстановка сохраняет обе.
    peak = big(env["field_storage"]["memory"])
    if haskey(env,"bdd_field_carry_bytes")
        peak = max(0,peak+env["bdd_field_carry_bytes"]-env["matsubara_storage"]["memory"])
    end
    overhead = big(env["required_memory_bytes"])-peak
    overhead>=0 && overhead+s["memory"]==st["memory_bytes"] ||
        throw(ArgumentError("inconsistent causal batch memory"))
    memory = overhead+s["memory"]-s["kernels"]+extra
    cache in (:memory,:disk) || throw(ArgumentError("invalid BDD batch cache"))
    disk = 12one + 2^20
    # Для дискового пакета оставляем прежний запас памяти до измерения
    # полного прохода. Файл живёт только до завершения одной подстановки.
    if cache===:disk
        scratch=5one*batch÷2
        return (;r,n,nk,batch,workers,block,memory_bytes=Int(memory),
            disk_bytes=Int(disk+scratch),scratch_bytes=Int(scratch))
    end
    return (;r,n,nk,batch,workers,block,memory_bytes=Int(memory),disk_bytes=Int(disk))
end

function _bdd_batch_row(root,index,plan,name)
    directory = joinpath(root,name)
    path = joinpath(directory,"summary.toml")
    isdir(directory) && !islink(directory) && isfile(path) && !islink(path) &&
        _linked_file_digest(path)==index["summaries"][name] ||
        throw(ArgumentError("changed causal batch generation"))
    t = TOML.parsefile(path)
    _bdd_match_plan(plan,t)
    op = t["causal"]
    t["versions"]==plan["versions"] && t["process"]=="completed" &&
        t["physical_validation"]=="pending" && op["area_format"]=="hermitian-v1" &&
        op["subdivisions"]==2 && op["area_rule"]=="midpoint" && op["area_stencil"]==7 &&
        op["interpolation"]=="hermite5" && op["limiter"]=="continuous" &&
        op["mode"]==(name=="free" ? "free" : "neutral") &&
        op["area_order"]==(name=="prepared" ? 12 : 24) &&
        get(op,"area_refine",false)==(name=="fine") && !haskey(op,"width_mix") &&
        !haskey(op,"thermal_scattering") || throw(ArgumentError("different BDD batch measure"))
    seal = joinpath(directory,"causal.toml")
    !islink(seal) && _linked_file_digest(seal)==t["causal_sha256"] &&
        TOML.parsefile(seal)==_bdd_causal_seal(t) ||
        throw(ArgumentError("changed causal batch seal"))
    return t
end

function _bdd_batch_compare(result,row,hashes,free;verified=Dict{String,String}())
    snapshots = merge(hashes.finish(),verified)
    for (name,A) in pairs(result.data)
        snapshots["bdd_$name"] = _field_digest(A)
    end
    snapshots["bdd_used_U"] = _field_digest(result.used.U)
    snapshots["bdd_fresh_U"] = _field_digest(result.fresh.U)
    snapshots==Dict(k=>v["sha256"] for (k,v) in row["mode_files"]) ||
        error("causal batch differs in fields, profiles or potential")
    # Зафиксированный μ исключает поиск корня. Число итераций корня
    # исходной тепловой задачи в этот повтор не переносится.
    metrics = _equilibrium_plain(result.metrics)
    iszero(metrics["roots"]) && row["metrics"]["roots"]>=(free ? 0 : 1) &&
        isequal(metrics,merge(row["metrics"],Dict("roots"=>0))) &&
        isequal(result.used_mu,row["used_mu"]) && isequal(result.fresh.mu,row["fresh_mu"]) &&
        isequal(_equilibrium_plain(result.currents),row["currents"]) &&
        isequal(_equilibrium_plain(result.nodes),row["nodes"]) &&
        isequal(_equilibrium_plain(get(result,:radial,nothing)),get(row,"radial",nothing)) ||
        error("causal batch differs in observables")
    if free
        iszero(row["metrics"]["roots"]) && isequal(_equilibrium_plain(result.transfer),row["transfer"]) ||
            error("causal batch differs in transfer")
    end
    return snapshots
end

function _bdd_batch_return(state,axes,storage,rule,U,mu,free;strip=0)
    (;problem,chain,out,initial,thermal,point,cfg) = state
    return LinkedCore.linked_bdd_width_return(problem,chain,out,initial.lower,storage,rule,U,mu;
        thermal.thermal_energy,thermal.phonon_energy,stride=cfg["field_stride"],
        electrostatics=(;profiles=point.profiles,grids=point.g,scales=point.s),
        grid=Symbol(cfg["matsubara_grid"]),workers=axes.workers,verify_transfer=free,strip,
        _bdd_causal_radial(cfg,24)...)
end

"""
    replay_causal_batches(card, zero, directory; batch=1, workers=Threads.nthreads(:default), block=2, strip=0, cache=:memory, fresh=:reference, observe_strip=identity)

Диагностический повтор сгущения и первого прямого шага завершённого нуля
при сохранённых U, μ. Сверяет все шесть полей с исходными хешами без
их повторной записи. Сохраняет Γ24 по кольцам. Для свободного входа
перечитывает обе проверенные инжекции из `fine` либо `reclosed`. Не запускает новое
самосогласование, физический статус остаётся `pending`.

При `0 < strip < n` размер полосы указан в энергетических ячейках.
По умолчанию инжекции сверяются с закрытым поколением по полосам. На каждом блоке
вызывается `observe_strip((;stage,j,rows,key,k,optical))`. При прерывании
сводка не публикуется. Повторный запуск в новом каталоге восстанавливает
вход из исходного нуля, частичные полосы не используются.

При `fresh=:position` Solver сначала выдаёт каждую новую полосу. Для
проверки записи, норм и переноса читается одна временная позиция.
Обычные хеши обеих инжекций сверяются со сводкой прямого расчёта.
Предыдущее поколение по-прежнему необходимо для следующей подстановки.

При `cache=:disk` текущий пакет из трёх эрмитовых полей и верхней линии
находится во временном файле в выходном каталоге. При каждом чтении
сверяется SHA-256 кольца. Обычный режим `cache=:memory` сохраняет пакет в ОЗУ.
"""
function replay_causal_batches(card,zero,directory;batch=1,workers=Threads.nthreads(:default),
        block=2,strip=0,cache=:memory,fresh=:reference,observe_strip=identity)
    root,dest = abspath(zero),abspath(directory)
    isdir(root) && !islink(root) && !ispath(dest) && !islink(dest) ||
        throw(ArgumentError("invalid causal batch directories"))
    index_file,check_file = joinpath(root,"summary.toml"),joinpath(root,"check.toml")
    index_hash,plan_hash = _linked_file_digest.((index_file,check_file))
    index,plan = TOML.parsefile.((index_file,check_file))
    index["process"]=="completed" && index["replayed"]===true &&
        index["seed_status"]=="causal_seed" && index["physical_validation"]=="pending" &&
        plan["versions"]==_bdd_versions() && plan["versions"]["tree_verified"] ||
        throw(ArgumentError("incomplete or incompatible causal zero"))
    prepared,fine,free = map(k->_bdd_batch_row(root,index,plan,k),("prepared","fine","free"))
    origin = haskey(plan["zero"],"reclose_steps") ? "reclosed" : "fine"
    source = origin=="fine" ? fine : _bdd_batch_row(root,index,plan,origin)
    if origin=="reclosed"
        source["previous_sha256"]==index["summaries"]["fine"] &&
            source["causal"]["prepare_metric"]=="root" &&
            source["causal"]["prepare_steps"]==plan["zero"]["reclose_steps"] &&
            source["nodes"]==fine["nodes"] && source["rule"]==fine["rule"] &&
            get(source,"radial",nothing)==get(fine,"radial",nothing) &&
            _bdd_width_report(source) || throw(ArgumentError("changed BDD batch reclosure"))
    end
    plan["zero"]["stages"]["free"]["previous"]==origin &&
        free["previous_sha256"]==index["summaries"][origin] &&
        free["used_mu"]==free["fresh_mu"]==source["fresh_mu"] &&
        all(k->free["mode_files"]["bdd_used_"*k]==source["mode_files"]["bdd_fresh_"*k],
            ("n","p","U")) || throw(ArgumentError("changed BDD batch free source"))
    axes = _bdd_batch_plan(plan,free,batch,workers,block;cache)
    strip isa Int && 0<=strip<axes.n || throw(ArgumentError("invalid BDD strip width"))
    fresh in (:reference,:position) && (fresh===:reference || strip>0) ||
        throw(ArgumentError("invalid BDD fresh storage"))
    if fresh===:position
        position_bytes=Base.checked_mul(16,axes.r,axes.r,axes.n,axes.nk)
        axes=(;axes...,position_bytes,disk_bytes=Base.checked_add(axes.disk_bytes,position_bytes))
    end
    return _with_execution_threads() do
        env = _admit_execution_resources(;axes.memory_bytes,axes.disk_bytes,
            directory=_linked_output_directory(dest))
        report = _run_equilibrium(card,dest;check=true,lower_only=true)
        for k in ("required_memory_bytes","field_storage","la_storage")
            report["environment"][k]==plan["environment"][k] || error("changed BDD batch budget")
        end
        _bdd_match_plan(plan,report)
        original = _bdd_checkpoint(joinpath(root,"seed"),report;measurement=true)
        report["restart_sha256"]==index["summaries"]["seed"] || error("changed causal seed")
        input = _equilibrium_card(abspath(card))
        input.digest==plan["input_sha256"] || error("changed BDD batch card")
        point = _equilibrium_point(input)
        (;chain,thermal,problem) = _equilibrium_operators!(report,point)
        _bdd_applied!(report,chain,thermal)
        out,initial = _bdd_restore!(report,point,chain,thermal,nothing,original)
        report["passport"]==original.t["passport"] || error("changed BDD batch passport")
        cfg = report["configuration"]
        state = (;problem,chain,out,initial,thermal,point,cfg)
        (;r,n,nk) = axes
        mkpath(dirname(dest))
        mkdir(dest)
        anchors = String[]
        strips = Dict{String,Any}("tile"=>strip)
        rows = Dict{String,Any}()
        for (src,dst,row) in (("prepared","fine",fine),(origin,"free",free))
            _bdd_match_plan(report,row)
            prior = _bdd_causal_restart(joinpath(root,src),deepcopy(row))
            row["previous_sha256"]==index["summaries"][src] || error("changed batch predecessor")
            refine = dst=="fine"
            if refine
                for k in 1:nk
                    gamma = _bdd_gamma_ring(prior.get,r,n,24,k)
                    record = _equilibrium_binary(dest,"gamma-24-$k",gamma)
                    push!(anchors,record["sha256"])
                end
            end
            fields = (:first,:length,:pad,:step,:phase,:y,:cut,:tau)
            rule = NamedTuple{fields}(Tuple(row["rule"][string(k)] for k in fields))
            mu = row["used_mu"]
            U = read!(joinpath(root,dst,"bdd_used_U.bin"),zeros(problem.nz))
            _field_digest(U)==row["mode_files"]["bdd_used_U"]["sha256"] &&
                (refine || (U==prior.U && mu==prior.mu)) || error("changed BDD batch root")
            parameters = (;rule,kT=thermal.thermal_energy,mu,refine)
            hashes = _bdd_batch_hashes((r,r,n,nk,48);inputs_only=strip>0)
            function run_batch(scratch)
                storage = _bdd_batch_store(dest,prior,axes,parameters,hashes,anchors;scratch)
                function execute(output)
                    io = iszero(strip) ? storage : _bdd_strip_store(storage,joinpath(root,dst),
                        row,axes,strip,dst,observe_strip;output)
                    run = @timed _bdd_batch_return(state,axes,io,rule,U,mu,!refine;strip)
                    return run,iszero(strip) ? nothing : io.finish()
                end
                fresh===:reference && return execute(nothing)
                return mktemp(dest) do _,file
                    execute(_bdd_fresh_position(file,axes,strip))
                end
            end
            timed,done = cache===:disk ? mktemp((_,f)->run_batch(f),dest) : run_batch(nothing)
            verified = Dict{String,String}()
            if strip>0
                strips[dst]=done.record
                verified=done.original
            end
            digests = _bdd_batch_compare(timed.value,row,hashes,!refine;verified)
            rows[dst] = Dict("sha256"=>digests,"seconds"=>timed.time,
                "previous_sha256"=>row["previous_sha256"],"summary_sha256"=>index["summaries"][dst])
            for name in ("bdd_fresh_n","bdd_fresh_p")
                t = refine ? prepared : source
                _linked_file_digest(joinpath(root,src,name*".bin"))==t["mode_files"][name]["sha256"] ||
                    error("changed batch source")
            end
        end
        _linked_file_digest(index_file)==index_hash && _linked_file_digest(check_file)==plan_hash ||
            error("changed causal batch index")
        receipt = Dict("process"=>"completed","physical_validation"=>"pending","versions"=>plan["versions"],
            "index_sha256"=>index_hash,"plan_sha256"=>plan_hash,"axes"=>_equilibrium_plain(axes),
            "gamma24"=>anchors,"stages"=>rows,"environment"=>_equilibrium_plain(env),
            "maxrss_bytes"=>Int(Sys.maxrss()))
        strip>0 && (receipt["strips"]=strips)
        _equilibrium_publish(dest,receipt)
        return receipt
    end
end
