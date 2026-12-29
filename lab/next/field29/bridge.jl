"""Перенос проверенного used как отдельный прямой опыт, без рестарта между версиями."""
module WarmBridge
using QCLNEGF, TOML, LinearAlgebra, SHA
import QCLNEGFRunner as R
import ..V843Shift as V
const LT = QCLNEGF.LinkedTransport
const sha = V.sha
const cap = parse(Int,ENV["QCL_SLOT_MEMORY_BYTES"])

function same(a,b)
    isequal(a,b) && return true
    if a isa AbstractDict && b isa AbstractDict
        return keys(a)==keys(b) && all(k->same(a[k],b[k]),keys(a))
    elseif a isa AbstractVector && b isa AbstractVector
        return length(a)==length(b) && all(i->same(a[i],b[i]),eachindex(a))
    end
    return a isa Float64 && b isa Float64 && abs(a-b)<=128eps()*max(1.,abs(a),abs(b))
end

function archive(dir,files,key)
    meta=files[key]
    file=joinpath(dir,key*".bin")
    T=key in ("mass","sigma") ? ComplexF64 : Float64
    @assert !islink(file) && sha(file)==meta["sha256"] && string(T)==meta["element"]
    @assert filesize(file)==sizeof(T)*prod(big,meta["shape"])
    return read!(file,Array{T}(undef,Tuple(meta["shape"])))
end

function run(id,la,mode,arm,seed)
    id in ("S3","M6") && la=="aligned" && mode=="bridge" && arm in ("H","C") ||
        throw(ArgumentError("expected S3 or M6, aligned bridge, H or C and source"))
    work=mkdir(abspath("batch"))
    stage="warm"*arm
    link=TOML.parsefile("origin/link.toml")
    @assert link["source"]==seed && link["stage"]==stage && arm in ("H","C")
    @assert link["sha256"]==sha("origin/summary.toml")
    old=TOML.parsefile("origin/summary.toml")
    @assert old["versions"]["core_revision"]=="d6f221b1c41e153e31cabce500851b50d9295f39"
    @assert old["versions"]["tree_verified"] && old["process"]=="completed"
    @assert old["iteration"]["steps"]==length(old["preparation"])==960 && old["flux_steps"]==16
    @assert old["restart_mode"]=="used" && old["previous_sha256"]==link["start"]
    versions=R._bdd_versions()
    meta=Dict{String,Any}("schema"=>"qcl-field29-import/v1","seed"=>link,"app"=>readchomp("app.rev"),
        "versions"=>versions,"archive_versions"=>old["versions"],"archive_identity"=>old["source_identity"],
        "stages"=>Dict{String,Any}(),"model"=>id,"arm"=>arm,"process"=>"started",
        "diagnostic_only"=>true,"physical_validation"=>"pending")
    try
        root=V.V843PhaseInputs.inputs(abspath("examples/v843-spectrum/phases-140K.toml"),joinpath(work,"cards");
            models=[id],points=[0,1],phase_la=la,balance_flux=false,charge_method="legacy")
        folder=joinpath(root,id,"examples","v843-spectrum")
        card=joinpath(folder,"p01-F.toml")
        spec=TOML.parsefile(joinpath(folder,"index.toml"))["cards"]["p01-F"]
        @assert sha(card)==spec["sha256"]
        # Отдельный импорт архивного used. Обычный F требует рестарт Z.fresh.
        imported=TOML.parsefile(card)
        @assert pop!(imported,"series_stage")=="p01-F"
        card=joinpath(folder,"import-"*stage*".toml")
        spec["sha256"]=V.V843PhaseInputs.publish(card,imported)
        req=R._modular_request(card;phase_card=true)
        rule=R._modular_phase_settings(req.r)
        @assert rule.degree==7 && rule.grouped_free_la && rule.transfer===:resolved
        dest=joinpath(work,stage)
        adm,t=R._phase_admission(req,dest,rule.nodes,rule.weights,:resolved,7)
        t["operator"]["grouped_free_la"]=true
        V.check(t,id,"aligned",spec,versions,cap)
        (;p,n,s,g,profiles)=adm.point
        (;model,options)=req
        base=LT.linked_modular_problem(p,n,s,g,profiles,model;options...,history=0,max_bytes=adm.max_bytes)
        inner=LT.linked_modular_offgrid(base,adm.plan.offgrid.factor)
        q=LT.linked_modular_resolved_la(inner,p;options.la_options)
        R._modular_axes!(t,q,adm.plan)
        mkdir(dest)
        t["kernel_witness"]=R._modular_kernel_witness(dest,q.op)
        for key in ("base_sha256","model","configuration","passport","measure","units","operator",
                    "axes","mode_endian","shift","voltage","energy_origin","projector_re","projector_im","groups")
            same(t[key],old[key]) || error("changed operator $key")
        end
        rel(A,B)=norm(A-B)/max(norm(B),floatmin(Float64))
        errors=meta["relative"]=Dict{String,Float64}()
        @assert keys(t["kernel_witness"])==keys(old["kernel_witness"])
        for (k,w) in t["kernel_witness"]
            before=old["kernel_witness"][k]
            @assert keys(w)==keys(before)
            for name in keys(w)
                if name=="covariance"
                    f=k*"_covariance.bin"
                    a=archive(joinpath(dest,"kernels"),Dict(k*"_covariance"=>w[name]),k*"_covariance")
                    b=archive("origin/kernels",Dict(k*"_covariance"=>before[name]),k*"_covariance")
                    @assert (errors[f]=rel(a,b))<1.e-12
                else
                    @assert same(w[name],before[name]) name
                end
            end
        end
        row=only(old["checks"])
        load(k)=archive("origin/step_1",row["files"],k)
        x=(;n=load("used_n"),p=load("used_p"),U=load("used_U"),mu=old["mu"],
            nodes=rule.nodes,weights=rule.weights,bounds=t["operator"]["rule"]["bounds"],degree=7)
        LT._modular_phase_input(q,x)
        z=LT.linked_modular_phase_step(q,x;transfer=:resolved,check_pairs=true,grouped_la=true)
        now=R._phase_save_step(dest,1,z)
        @assert keys(now["files"])==keys(row["files"])
        for (k,f) in now["files"]
            if startswith(k,"used_")
                @assert f==row["files"][k]
            else
                A=archive(joinpath(dest,"step_1"),now["files"],k)
                B=load(k)
                @assert (errors[k]=rel(A,B))<1.e-10
                if k=="L"
                    meta["charge_error"]=sum(LT._modular_phase_profile(q,A-B,x.weights))
                    @assert abs(meta["charge_error"])<5.e-14
                end
            end
        end
        @assert now["failures"]==row["failures"]
        @assert abs(z.metrics.I-row["metrics"]["I"])<1.e-12
        @assert abs(z.metrics.current_mean-row["metrics"]["current_mean"])<1.e-7
        @assert abs(z.metrics.field_plus_fresh-row["metrics"]["field_plus_fresh"])<1.e-9
        @assert abs(z.energy.balance.field_plus_fresh-row["energy"]["balance"]["field_plus_fresh"])<1.e-9
        @assert norm(z.profile-row["profile"],1)<1.e-12
        @assert Sys.maxrss()<cap && sha("origin/summary.toml")==link["sha256"]
        t["checks"]=[now]
        t["mu"]=x.mu
        t["process"]="completed"
        t["method_usage"]=R._modular_method_usage(t)
        R._equilibrium_publish(dest,t)
        meta["stages"][stage]=Dict("card"=>basename(card),"sha256"=>sha(joinpath(dest,"summary.toml")))
        meta["process"]="completed"
    catch err
        meta["process"]="stopped"
        meta["reason"]=sprint(showerror,err)
        rethrow()
    finally
        R._equilibrium_publish(work,meta,"metrics.toml")
        V.seal(work,meta)
    end
end
end
