"""Два знака переноса между фазами при +1. Только диагностика на возврате v1."""
module SignedLA

using LinearAlgebra, Pkg, QCLNEGF, SHA, TOML, YAML
import QCLNEGFRunner as R
const LT = QCLNEGF.LinkedTransport
const APP = "62590be6162050834244c2ec678e0caddcbf90b1"
const CORE = "ea22401e21bcd7fdb825a01f3be2cf962602e84d"
const TREE = "a783c7ea602608ecb8e14255152469766d7a6e35"
const TRIALS = ("base"=>0., "plus"=>1e-4, "minus"=>-1e-4, "halfplus"=>5e-5, "halfminus"=>-5e-5)
const STAGES = ("Z","Zr","p01-F","p01-Fr","p01-D2","p01-C0","p01-H","p01-Hr","p01-C","p01-Cr")
const sha = R._linked_file_digest
digest(A) = bytes2hex(sha256(reinterpret(UInt8,vec(A))))

function checked(file,h)
    isfile(file) && !islink(file) && !islink(dirname(file)) && sha(file)==h ||
        error("Нет подписанного файла $file")
    return file
end

function source(batch,point,point_hash,receipt_hash,model,mode)
    @assert model in ("S3","M6") && mode in ("pilot","preview","fine")
    preview = mode!="fine"
    @assert readchomp("app.rev")==APP && readchomp("core.rev")==CORE
    @assert R.LinkedCore===LT && Base.ENDIAN_BOM==0x04030201
    R._require_phase_solver(LT)
    versions = R._bdd_versions()
    pkg = Pkg.dependencies()[Base.PkgId(QCLNEGF).uuid]
    @assert versions["tree_verified"] && versions["core_revision"]==pkg.git_revision==CORE
    @assert versions["core_git_tree_sha1"]==pkg.tree_hash==TREE
    audit = YAML.load_file(checked(point,point_hash))
    @assert audit["schema"]=="qcl-shift28-point/v1" && audit["verified"]===true
    @assert audit["diagnostic_only"]===true && audit["accepted"]===false
    @assert audit["h"]==1 && audit["mV"]==.5734375 && audit["identity"]["model"]==model
    @assert audit["identity"]["versions"]==versions && Set(keys(audit["summaries"]))==Set(STAGES)
    receipt = checked(joinpath(batch,"receipt.sha256"),receipt_hash)
    entries = Dict{String,String}()
    for line in eachline(receipt)
        h,rel = split(line,"  ";limit=2)
        @assert !haskey(entries,rel)
        entries[rel]=h
    end
    file(rel) = checked(joinpath(batch,rel),entries[rel])
    meta = TOML.parsefile(file("metrics.toml"))
    @assert meta["process"]=="completed" && meta["app"]==APP && meta["versions"]==versions
    @assert meta["model"]==model && meta["preview"]===preview && meta["mode"]==mode
    @assert meta["phase_la"] in ("aligned","overlap")
    @assert sha(file("summaries.sha256"))==audit["manifest_sha256"]
    path = "cards/$model/examples/v843-spectrum"
    index = file("$path/index.toml")
    @assert sha(index)==audit["index_sha256"]
    idx = TOML.parsefile(index)
    @assert idx["model"]==model && idx["preview"]===preview
    @assert sha(file("$path/profile.toml"))==idx["profile_sha256"]==audit["identity"]["profile_sha256"]
    @assert sha(file("$path/expanded.toml"))==idx["base_sha256"]==audit["identity"]["base_sha256"]
    s = idx["settings"]
    @assert meta["settings"]==s && meta["index_sha256"]==sha(index)
    @assert s["phase_la"]==meta["phase_la"] && s["charge_method"]=="legacy" && s["balance_flux"]===true
    @assert s["positive_flux_steps"]==16 && s["thermal_history"]==10
    expected = preview ? (64,2,224,mode=="pilot" ? 17 : 1040) :
        (model=="S3" ? (192,12,224,1040) : (256,9,256,1040))
    @assert (s["lo_steps"],s["midpoints"],s["thermal_steps"],s["transfer_steps"])==expected
    for stage in STAGES
        h = audit["summaries"][stage]
        @assert h==meta["stages"][stage]["sha256"]==sha(file("$stage/summary.toml"))
        @assert sha(file("$path/$stage.toml"))==idx["cards"][stage]["sha256"]
        @assert sha(file("plans/$stage.toml"))==meta["stages"][stage]["plan_sha256"]
    end
    return (;batch,cards=dirname(index),versions,idx,hashes=audit["summaries"],model,preview)
end

# Исходный вход берём только из проверенной карточки повтора последнего
# used. Второй оператор строится на той же сетке и тех же параметрах.
function restore(src,arm,area,cap)
    stage = "p01-"*arm
    root = joinpath(src.batch,stage)
    restart = (root,src.hashes[stage])
    card = joinpath(src.cards,stage*"r.toml")
    target = joinpath(area,"check")
    planned = R.run_modular_phase_card(card,target;restart,from=:used,replay=:last,check=true)
    rep = TOML.parsefile(checked(root*"r/summary.toml",src.hashes[stage*"r"]))
    @assert rep["process"]=="completed" && rep["replay"]==planned["replay"]
    for k in ("versions","source_identity","input_sha256","request","operator","passport",
            "model","measure","units","execution_route","previous_sha256","restart_mode")
        @assert isequal(rep[k],planned[k]) k
    end
    req = R._modular_request(card;phase_card=true)
    rule = R._modular_phase_settings(req.r)
    @assert rule.transfer===:resolved && rule.degree==7 && rule.grouped_free_la
    (;nodes,weights,transfer,degree,phase_la) = rule
    @assert String(phase_la)==src.idx["settings"]["phase_la"]
    adm,t = R._phase_admission(req,target,nodes,weights,transfer,degree;repeating=true,phase_la)
    t["operator"]["grouped_free_la"] = rule.grouped_free_la
    @assert t["operator"]==planned["operator"]
    parent = R._phase_parent(restart,t,:used)
    o = parent.old
    @assert o["request"]["series_stage"]==stage && o["previous_sha256"]==src.hashes[arm=="H" ? "p01-F" : "p01-C0"]
    @assert o["execution_route"]["start"]=="used" && o["execution_route"]["phase_la"]==String(phase_la)
    @assert o["execution_route"]["charge_method"]=="legacy" && o["execution_route"]["free_transfer"]=="resolved"
    @assert o["method_usage"]["phase"]["operator_counts"]=="recorded" && o["method_usage"]["free_steps"]==8
    @assert o["method_usage"]["requested_steps"]==src.idx["settings"]["transfer_steps"]
    @assert o["method_usage"]["flux_steps"]==16 && o["method_usage"]["phase"]["common_la_calls"]>0
    @assert t["passport"]["device_sha256"]=="b38eead7c664ac861e483fa300512caa7a71f4028478cb0f1b5614a24a629725"
    @assert isequal(only(rep["checks"]),merge(last(o["checks"]),Dict("i"=>1)))
    (;plan,point) = adm
    (;p,n,s,g,profiles) = point
    (;options,model) = req
    @assert plan.nz==11 && plan.nk==4 && plan.offgrid.factor==3
    @assert plan.ne==3*(44src.idx["settings"]["lo_steps"]+1)
    cutoff = LT._la_parameters(p,s,plan.step,options.la_options.cutoff).cap
    ext = LT.linked_modular_phase_overlap_plan(plan,nodes,weights,cutoff)
    bytes = 8plan.nz*plan.ne*plan.nk*length(nodes)
    # Дополнительные состояния сверх свободного шага и восемь пар n,p,L,P.
    memory = t["environment"]["required_memory_bytes"]+(phase_la===:aligned ? ext.extra_bytes : 0)+12bytes
    disk = (arm=="H" ? 32 : 16)*bytes+ext.disk_bytes+2^26
    env = R._admit_execution_resources(directory=area,memory_bytes=memory,disk_bytes=disk)
    max_bytes = min(adm.max_bytes,cap,env["additional_safe_bytes"])
    @assert memory<=max_bytes
    base = LT.linked_modular_problem(p,n,s,g,profiles,model;options...,history=0,max_bytes)
    inner = LT.linked_modular_offgrid(base,plan.offgrid.factor)
    q = LT.linked_modular_resolved_la(inner,p;options.la_options)
    R._modular_axes!(t,q,plan)
    @assert Set(q.op.channels)==Set((:acoustic,:LO,:impurity))
    @assert isapprox(t["voltage"]*t["axes"]["energy_scale_eV"]*1e3,.5734375;rtol=1e-12)
    original = R._modular_kernel_witness(mkdir(joinpath(area,"aligned")),q.op)
    overlap = LT.linked_modular_phase_overlap(q,p,nodes,weights;options.la_options)
    @assert ext==overlap.plan
    witness = R._modular_kernel_witness(mkdir(joinpath(area,"overlap")),overlap.op)
    if phase_la===:overlap
        t["groups"] = R._equilibrium_plain(overlap.groups)
        @assert R._equilibrium_plain(ext)==t["operator"]["rule"]["phase_la_plan"]
    end
    for k in ("axes","projector_re","projector_im","groups","voltage","shift")
        @assert isequal(t[k],o[k]) k
    end
    t["kernel_witness"] = phase_la===:aligned ? original : witness
    x = R._phase_resume(parent,t)
    R._modular_unchanged(req,t,parent)
    LT._modular_phase_input(q,x)
    ref = only(R._phase_replay([(root,parent.digest,8)],parent,t))
    detail = Dict{String,Any}("stage"=>stage,"parent_sha256"=>parent.digest,
        "used_step"=>8,"overlap_plan"=>R._equilibrium_plain(ext),"overlap_witness"=>witness,
        "aligned_witness"=>original,"required_bytes"=>memory,
        "trials"=>Dict{String,Any}())
    return (;q,x,overlap,ref,detail)
end

# При δΓ=δU=0 фазы до рассеяния независимы. Отклик Дайсона линеен
# по правым частям при фиксированной Σᴿ. Пересчёт Пуассона не нужен.
function sensitivity(q,x)
    v = LT._modular_phase_filling(x)
    d = LT._modular_phase_response(q,(;x...,v.n,v.p),LT.linked_modular_phase_sigma(q,x))
    a = [w*sum(LT._modular_charge(q,selectdim(d.L,4,j))) for (j,w) in enumerate(x.weights)]
    @assert all(t->isfinite(t) && t>0,a)
    return v.n,a
end

function shifted(x,d,a,amount)
    m = length(a)÷2
    rates = (amount/sum(a[1:m]),-amount/sum(a[m+1:end]))
    maximum(abs,rates)<.01 || error("Амплитуда вне линейной пробы")
    n,p = similar(x.n),similar(x.p)
    for j in eachindex(a)
        r = rates[j<=m ? 1 : 2]
        for k in axes(n,3), e in axes(n,2), i in axes(n,1)
            l,h = x.n[i,e,k,j],x.p[i,e,k,j]
            b = r*d[i,e,k,j]
            n[i,e,k,j],p[i,e,k,j] = LT._modular_exchange_pair(l,h,b<0 ? -b/l : 0.,b>0 ? b/h : 0.)
        end
    end
    @assert all(i->x.n[i]+x.p[i]==n[i]+p[i],eachindex(n))
    return (;x...,n,p)
end

function evaluate(q,z,overlap,ref,area,source_la)
    coupled = !isnothing(overlap)
    step = LT.linked_modular_phase_step(q,z;transfer=:resolved,check_pairs=true,overlap,grouped_la=true)
    @assert hasproperty(step,:la_variant)==coupled
    coupled && @assert step.la_variant===:phase_overlap_v1
    if coupled==(source_la=="overlap") && !isnothing(ref)
        R._phase_save_step(area,1,step;ref)
    end
    data = (;used_n=z.n,used_p=z.p,used_U=z.U,step.kinetics.L,step.kinetics.P)
    if !coupled && isnothing(ref)
        files = Dict(String(k)=>R._equilibrium_binary(area,String(k),v) for (k,v) in pairs(data))
        R._equilibrium_publish(area,files,"files.toml")
    end
    hashes = Dict(String(k)=>digest(v) for (k,v) in pairs(data))
    hashes["sigma"] = digest(step.kinetics.sigma)
    num = [r.weight*sum(r.profile) for r in step.rows]
    @assert abs(sum(num)-step.metrics.I)<1e-10
    ions = Dict(String(k)=>[r.weight*r.collisions[k] for r in step.rows] for k in q.op.channels)
    for (name,flow) in ions
        @assert abs(sum(flow))<=1e-6
        if !coupled || name!="acoustic"
            @assert maximum(abs,flow)<=1e-6
        end
    end
    return Dict("hashes"=>hashes,"numbers"=>num,"incoming_A_cm2"=>ions,
                "failures"=>String.(step.failures),"I"=>step.metrics.I)
end

function probe(src,arm,area,report,cap)
    (;q,x,overlap,ref,detail) = restore(src,arm,area,cap)
    report["arms"][arm] = detail
    d,a = sensitivity(q,x)
    detail["dI"] = a
    detail["first_group"] = length(a)÷2
    trials = detail["trials"]
    for (key,amount) in TRIALS
        GC.gc(true)
        here = mkdir(joinpath(area,key))
        z = iszero(amount) ? x : shifted(x,d,a,amount)
        sub = trials[key] = Dict{String,Any}("transfer_ND"=>amount)
        la = src.idx["settings"]["phase_la"]
        sub["aligned"] = evaluate(q,z,nothing,iszero(amount) ? ref : nothing,here,la)
        GC.gc(true)
        sub["overlap"] = evaluate(q,z,overlap,iszero(amount) ? ref : nothing,here,la)
        @assert sub["aligned"]["hashes"]==sub["overlap"]["hashes"]
        @assert sub["aligned"]["hashes"]["sigma"]==ref.files["sigma"]["sha256"]
        @assert sub["aligned"]["numbers"]==sub["overlap"]["numbers"]
        delta = sub["aligned"]["numbers"]-trials["base"]["aligned"]["numbers"]
        @assert abs(sum(delta))<1e-10 && abs(sum(delta[1:detail["first_group"]])-amount)<1e-10
        @assert Sys.maxrss()<cap
        println("QCL_PROBE ",arm," ",key," delta_N=",sum(delta)," RSS=",Sys.maxrss())
        flush(stdout)
    end
end

function main(args)
    length(args)==7 || error("BATCH POINT1_JSON POINT_SHA256 RECEIPT_SHA256 MODEL pilot|preview|fine OUT")
    Threads.nthreads(:default)==parse(Int,ENV["QCL_SLOT_CPUS"]) || error("CPU")
    cap = parse(Int,ENV["QCL_SLOT_MEMORY_BYTES"])
    @assert parse(Int,ENV["QCL_SLOT_DISK_BYTES"])>0
    out = mkdir(abspath(args[7]))
    report = Dict{String,Any}("schema"=>"qcl-iv29-signed-la/v1","diagnostic_only"=>true,
        "physical_validation"=>"pending","app"=>APP,"process"=>"started","script_sha256"=>sha(@__FILE__),
        "point_sha256"=>args[3],"receipt_sha256"=>args[4],"mode"=>args[6],"arms"=>Dict{String,Any}())
    start,cpu = time(),R._bdd_cpu_seconds()
    try
        src = source(args[1:6]...)
        report["versions"],report["model"],report["preview"] = src.versions,src.model,src.preview
        report["settings"] = src.idx["settings"]
        R._with_execution_threads() do
            for arm in ("H","C")
                GC.gc(true)
                probe(src,arm,mkdir(joinpath(out,arm)),report,cap)
                R._equilibrium_publish(out,report)
            end
        end
        @assert sha(args[2])==args[3] && sha(joinpath(args[1],"receipt.sha256"))==args[4]
        report["process"] = "completed"
    catch err
        report["process"] = "stopped"
        report["reason"] = sprint(showerror,err)
        rethrow()
    finally
        report["rss"],report["seconds"],report["cpu"] = Int(Sys.maxrss()),time()-start,R._bdd_cpu_seconds()-cpu
        R._equilibrium_publish(out,report)
        println("QCL_SIGNED_SHA256 ",sha(joinpath(out,"summary.toml")))
    end
end

if abspath(PROGRAM_FILE)==@__FILE__
    main(ARGS)
end
end
