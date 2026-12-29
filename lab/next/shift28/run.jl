"""Последовательность V843 в одном слоте. Все подстановки выполняет штатный Runner."""
module V843Shift
using Pkg, TOML, SHA, LinearAlgebra
import QCLNEGFRunner as R
include(joinpath(@__DIR__, "../../../runner/examples/13_v843_phase_inputs.jl"))

const sha = V843PhaseInputs.digest
const periods = [0.,4.4,10.65,11.74,18.39,20.67,29.15,30.06,36.16]

function check(t,id,la,spec,versions,cap)
    p,c=t["passport"],t["configuration"]
    @assert c["eta_meV"]==0 && p["voltage_per_period_V"]==0
    @assert c["bdd_coordinates"] && c["rank"]==sum(c["cells"])==11
    @assert p["spin"]==2 && p["lattice_K"]==p["lo_K"]==140
    @assert p["sheet_cm2"]==3.25e10 && p["donor_center_nm"]==2.20 && p["lo_meV"]==36.7
    @assert p["device_sha256"]=="b38eead7c664ac861e483fa300512caa7a71f4028478cb0f1b5614a24a629725"
    @assert p["error_nm"]<=p["tolerance_nm"]
    for (x,y) in ((p["faces_nm"][1 .+ [0;cumsum(c["cells"])]],periods),
                  (p["required_faces_nm"],periods),(p["interfaces_nm"],periods[1:8]))
        @assert maximum(abs,x-y)<=p["tolerance_nm"]
    end
    @assert t["versions"]==versions && t["diagnostic_only"] && t["physical_validation"]=="pending"
    @assert t["environment"]["required_memory_bytes"]<cap
    @assert get(t["operator"]["rule"],"gamma_degree",0)==7
    @assert t["operator"]["grouped_free_la"] === true
    @assert get(t["operator"]["rule"],"variant_id",id) == (la=="overlap" ? id*"+LA-overlap-v1" : id)
    @assert t["input_sha256"]==spec["sha256"]
    @assert t["model"]["id"]==id && t["shift"]==3*spec["shift"]
    @assert t["plan"]["ne"]==(44*c["lo_steps"]+1)*3 && t["plan"]["nk"]==4 && c["bdd_periods"]==9
end

function seal(work,meta)
    open(joinpath(work,"summaries.sha256"),"w") do io
        for (k,v) in sort!(collect(meta["stages"]);by=first)
            println(io,v["sha256"],"  ",k,"/summary.toml")
        end
    end
    lines = String[]
    disk = 0
    for (folder,subs,files) in walkdir(work)
        @assert all(x->!islink(joinpath(folder,x)),[subs;files])
        for name in files
            f = joinpath(folder,name)
            disk += filesize(f)
            push!(lines,sha(f)*"  "*join(splitpath(relpath(f,work)),"/"))
        end
    end
    write(joinpath(work,"receipt.sha256"),join(sort!(lines),"\n")*"\n")
    @assert disk+2^25<parse(Int,ENV["QCL_SLOT_DISK_BYTES"])
end

# Родитель нуля уже проверен при возврате. Сверяем локальную копию до рестарта.
function inherit(work,seed,meta,cards)
    src = joinpath(seed,"result","batch")
    suite = TOML.parsefile(joinpath(seed,"result","suite.toml"))
    receipt = joinpath(src,"receipt.sha256")
    @assert suite["receipt"]==sha(receipt)
    old = TOML.parsefile(joinpath(src,"metrics.toml"))
    @assert old["process"]=="completed"
    for k in ("versions","app","model","phase_la","preview","script_sha256")
        @assert old[k]==meta[k]
    end
    for k in ("Z","Zr")
        cp(joinpath(src,k),joinpath(work,k))
        @assert sha(joinpath(src,"cards",meta["model"],"examples","v843-spectrum",k*".toml"))==sha(joinpath(cards,k*".toml"))
        @assert sha(joinpath(work,k,"summary.toml"))==old["stages"][k]["sha256"]
        meta["stages"][k]=old["stages"][k]
    end
    for line in eachline(receipt)
        h,file = split(line,"  ";limit=2)
        @assert !isabspath(file) && !(".." in splitpath(file))
        if file=="metrics.toml"
            @assert sha(joinpath(src,file))==h
        elseif startswith(file,"Z/") || startswith(file,"Zr/")
            @assert sha(joinpath(work,file))==h
        end
    end
    meta["seed_receipt"]=suite["receipt"]
end

function run(id,points;preview::Bool,la=nothing,seed=nothing,balance_flux=nothing,
             charge_method=nothing,preview_midpoints=nothing)
    work = abspath("batch")
    mkdir(work)
    cap = parse(Int,ENV["QCL_SLOT_MEMORY_BYTES"])
    versions = R._bdd_versions()
    @assert versions["tree_verified"] && versions["core_revision"]==readchomp("core.rev")
    @assert Threads.nthreads()==parse(Int,ENV["QCL_SLOT_CPUS"]) && BLAS.get_num_threads()==1
    base = V843PhaseInputs.inputs(abspath("examples/v843-spectrum/phases-140K.toml"),
        joinpath(work,"cards");models=[id],points=[0;points],phase_la=la,preview,balance_flux,
        charge_method,preview_midpoints)
    cards = joinpath(base,id,"examples","v843-spectrum")
    idx = TOML.parsefile(joinpath(cards,"index.toml"))
    @assert idx["preview"]===preview
    settings = idx["settings"]
    la,balance_flux,charge_method = settings["phase_la"],settings["balance_flux"],settings["charge_method"]
    meta = Dict{String,Any}("schema"=>"qcl-v843-shift/v1","versions"=>versions,
        "app"=>readchomp("app.rev"),"phase_la"=>la,"preview"=>preview,"indices"=>points,
        "balance_flux"=>balance_flux,"charge_method"=>charge_method,"model"=>id,
        "process"=>"started","diagnostic_only"=>true,"physical_validation"=>"pending",
        "script_sha256"=>sha(@__FILE__),"stages"=>Dict{String,Any}())
    nodes = TOML.parsefile(joinpath(cards,"Z.toml"))["phase_rule"]["nodes"]
    meta["midpoints"] = length(nodes)
    save() = R._equilibrium_publish(work,meta,"metrics.toml")
    folder(k) = joinpath(work,k)
    function stage(k)
        spec = idx["cards"][k]
        src = joinpath(cards,k*".toml")
        @assert sha(src)==spec["sha256"]
        parent = spec["parent"]
        restart = isempty(parent) ? nothing : (folder(parent),meta["stages"][parent]["sha256"])
        opts = (;restart,from=Symbol(spec["from"]),replay=spec["repeat"] ? :last : nothing)
        GC.gc(true)
        pl = R.run_modular_phase_card(src,folder(k);opts...,check=true)
        check(pl,id,la,spec,versions,cap)
        @assert pl["operator"]["rule"]["nodes"]==nodes
        flux = balance_flux && pl["request"]["prepare"]=="transfer" && 0<spec["index"]<=64
        @assert get(pl,"flux_steps",0)==(flux ? settings["positive_flux_steps"] : 0)
        @assert get(pl,"charge_method","legacy")==(pl["request"]["prepare"]=="transfer" ? charge_method : "legacy")
        meta["current"]=k
        save()
        println("QCL_STAGE ",k," ",time()," ",pl["environment"]["required_memory_bytes"])
        flush(stdout)
        function watch(r)
            if r.step==1 || r.step%16==0 || r.mode==:free
                println("QCL_STEP ",k," ",r.step," ",r.mode," ",time()," ",Sys.maxrss()," ",r.metrics)
                flush(stdout)
            end
        end
        t = R.run_modular_phase_card(src,folder(k);opts...,observe=watch)
        check(t,id,la,spec,versions,cap)
        @assert t["operator"]["rule"]==pl["operator"]["rule"]
        @assert get(t,"flux_steps",0)==get(pl,"flux_steps",0)
        @assert t["process"]=="completed" && length(t["checks"])==t["request"]["free"]
        @assert sha(src)==spec["sha256"] && Sys.maxrss()<cap
        @assert abs(t["voltage"]*t["axes"]["energy_scale_eV"]*1000-spec["mV"])<1e-12
        meta["stages"][k] = Dict("sha256"=>sha(joinpath(folder(k),"summary.toml")),
            "parent"=>parent,"first_failures"=>first(t["checks"])["failures"],
            "last"=>last(t["checks"])["metrics"])
        save()
    end
    cpu = R._bdd_cpu_seconds()
    t0 = time()
    try
        if isnothing(seed)
            stage("Z")
            stage("Zr")
        else
            inherit(work,seed,meta,cards)
        end
        for h in points, name in ("F","Fr","D2","C0","H","Hr","C","Cr")
            stage((h<0 ? "m" : "p")*lpad(string(abs(h)),2,'0')*"-"*name)
        end
        meta["process"]="completed"
    catch e
        meta["reason"]=sprint(showerror,e)
        meta["process"]="stopped"
        rethrow()
    finally
        meta["rss"]=Int(Sys.maxrss())
        meta["seconds"]=time()-t0
        meta["cpu"]=R._bdd_cpu_seconds()-cpu
        save()
        seal(work,meta)
    end
end
end
