"""Одна стадия V843, родитель содержит только сводку и три массива рестарта."""
module DriftField
using TOML
import ..V843Shift as V
import QCLNEGFRunner as R
const cards = V.V843PhaseInputs

function run(id,la,mode,arm,seed)
    @assert arm in ("H","C","both") && id in ("S3","M6") && la in ("aligned","overlap")
    @assert mode in ("starts","baseline","warm","anderson","metric","constrained","krylov","drift_krylov","filling")
    method = mode in ("starts","baseline","warm") ? "legacy" : mode
    @assert (mode=="starts") == (arm=="both")
    @assert la=="aligned" || mode in ("starts","baseline")
    work = mkdir(abspath("batch"))
    limit = parse(Int,ENV["QCL_SLOT_MEMORY_BYTES"])
    versions = R._bdd_versions()
    @assert versions["tree_verified"] && versions["core_revision"]==readchomp("core.rev")
    opts = method=="legacy" ? (;) : (;charge_method=method)
    root = cards.inputs(abspath("examples/v843-spectrum/phases-140K.toml"),joinpath(work,"cards");
        models=[id],points=[0,1],phase_la=la,balance_flux=method=="legacy",opts...)
    folder = joinpath(root,id,"examples","v843-spectrum")
    idx = TOML.parsefile(joinpath(folder,"index.toml"))
    cfg = TOML.parsefile(joinpath(folder,"expanded.toml"))
    @assert cfg["lo_steps"]==(id=="S3" ? 192 : 256)
    parent = TOML.parsefile("origin/link.toml")
    @assert parent["source"]==seed && parent["stage"]==(mode=="starts" ? "Z" :
        method=="legacy" ? (arm=="H" ? "F" : "C0") : "warm"*arm)
    @assert cards.digest("origin/summary.toml")==parent["sha256"]
    meta = Dict{String,Any}("schema"=>"qcl-drift29/v1","versions"=>versions,
        "app"=>readchomp("app.rev"),"model"=>id,"la"=>la,"mode"=>mode,"arm"=>arm,
        "script_sha256"=>cards.digest(@__FILE__),"seed"=>parent,"stages"=>Dict{String,Any}(),
        "diagnostic_only"=>true,"physical_validation"=>"pending","process"=>"started")
    save() = R._equilibrium_publish(work,meta,"metrics.toml")
    function stage(name,key,previous="",repeat=false)
        spec = copy(idx["cards"]["p01-"*key])
        src = joinpath(folder,"p01-"*key*".toml")
        @assert cards.digest(src)==spec["sha256"]
        input = TOML.parsefile(src)
        if !(mode in ("starts","baseline"))
            # Разрез 960+80 и его повтор имеют собственную цепочку origin/link.toml.
            # Не выдавать их за этапы стандартного индекса с 1040 шагами.
            @assert pop!(input,"series_stage")=="p01-"*key
            @assert (key==arm && !repeat) || (key==arm*"r" && repeat && previous==arm)
            if !repeat
                @assert input["prepare"]=="transfer" && input["steps"]==1040 && input["free"]==8
                input["steps"] = mode=="warm" ? 960 : 80
                input["free"] = mode=="warm" ? 1 : 8
            end
            src = joinpath(folder,name*".toml")
            spec["sha256"] = cards.publish(src,input)
        end
        origin = isempty(previous) ? abspath("origin") : joinpath(work,previous)
        hash = isempty(previous) ? parent["sha256"] : meta["stages"][previous]["sha256"]
        from = name=="F" ? :fresh : :used
        args = (;restart=(origin,hash),from,replay=repeat ? :last : nothing)
        output = joinpath(work,name)
        GC.gc(true)
        pl = R.run_modular_phase_card(src,output;args...,check=true)
        V.check(pl,id,la,spec,versions,limit)
        preparing = input["prepare"]=="transfer"
        @assert get(pl,"charge_method","legacy")==(preparing ? method : "legacy")
        @assert get(pl,"flux_steps",0)==(preparing && method=="legacy" ? 16 : 0)
        @assert length(pl["operator"]["rule"]["nodes"])==(id=="S3" ? 12 : 9)
        @assert pl["operator"]["rule"]["transfer"]=="resolved" && input["offgrid"]==3
        @assert input["blend"]==.5 && input["check_pairs"]
        @assert get(input["phase_rule"],"exchange",nothing)==(name=="C0" ? .01 : nothing)
        meta["current"]=name
        save()
        println("QCL_STAGE ",name," ",time()," ",pl["environment"]["required_memory_bytes"])
        flush(stdout)
        function watch(r)
            if r.step==1 || r.step%16==0 || r.mode==:free
                println("QCL_STEP ",name," ",r.step," ",r.mode," ",time()," ",Sys.maxrss(),
                        " ",R._bdd_cpu_seconds()," ",r.metrics)
                flush(stdout)
            end
        end
        t = R.run_modular_phase_card(src,output;args...,observe=watch)
        V.check(t,id,la,spec,versions,limit)
        @assert t["previous_sha256"]==hash && t["process"]=="completed"
        @assert length(t["checks"])==input["free"] && t["request"]==input
        @assert abs(t["voltage"]*t["axes"]["energy_scale_eV"]*1000-.5734375)<1.e-12
        @assert cards.digest(src)==spec["sha256"] && Sys.maxrss()<limit
        meta["stages"][name]=Dict("card"=>basename(src),"input"=>spec["sha256"],
            "sha256"=>cards.digest(joinpath(output,"summary.toml")),"parent"=>previous,
            "first"=>first(t["checks"])["failures"],"repeat"=>repeat)
        save()
    end
    cpu,t0 = R._bdd_cpu_seconds(),time()
    try
        if mode=="starts"
            stage("F","F")
            stage("Fr","Fr","F",true)
            stage("C0","C0","F")
        elseif mode=="warm"
            stage("warm"*arm,arm)
        else
            stage(arm,arm)
            stage(arm*"r",arm*"r",arm,true)
        end
        meta["process"]="completed"
    catch err
        meta["reason"]=sprint(showerror,err)
        meta["process"]="stopped"
        rethrow()
    finally
        meta["cpu"]=R._bdd_cpu_seconds()-cpu
        meta["seconds"]=time()-t0
        meta["rss"]=Int(Sys.maxrss())
        save()
        V.seal(work,meta)
    end
end
end
