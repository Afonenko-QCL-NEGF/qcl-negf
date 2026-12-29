module Profile29

using LinearAlgebra, QCLNEGF, SHA, TOML
import QCLNEGFRunner as R
include(joinpath(@__DIR__,"phase_profile_probe.jl"))
const LT = QCLNEGF.LinkedTransport
const out = mkdir("batch")
const cap = parse(Int,ENV["QCL_SLOT_MEMORY_BYTES"])
const report = Dict{String,Any}("schema"=>"qcl-profile-check/v1","diagnostic_only"=>true,
    "physical_validation"=>"pending","app"=>readchomp("app.rev"),"versions"=>R._bdd_versions())
const sources = [
    ("H","d23c34a29ef181c09cbafbe3ff0bdcf54a4f003daa28f73c87ccfdb115f8321c",-3.2097768887240363e-11),
    ("C","20318ca80cab245ad15d5a39875779724835bc8106288dd06fb3fb220597da06",-6.0414766522853824e-9)]
const start = time()
sha(path) = bytes2hex(open(sha256,path))
digest(A) = bytes2hex(sha256(reinterpret(UInt8,vec(A))))
function verify(path,h)
    @assert isfile(path) && !islink(path) && !islink(dirname(path)) && sha(path)==h
    return path
end

function guard(tag,i)
    println("PROFILE ",tag," ",i," ",time()," ",Sys.maxrss()," ",R._bdd_cpu_seconds())
    flush(stdout)
    @assert time()<1798546380 && Sys.maxrss()<cap
end

function source(tag,h)
    root = abspath("../exp1sw"*lowercase(tag),"result","batch")
    archive = joinpath(root,"warm"*tag)
    card = joinpath(root,"cards","S3","examples","v843-spectrum","warm"*tag*".toml")
    t = TOML.parsefile(verify(joinpath(archive,"summary.toml"),h))
    @assert t["schema"]=="qcl-modular-phases/v1" && t["versions"]==report["versions"]
    @assert t["diagnostic_only"] && t["physical_validation"]=="pending" && t["process"]=="completed"
    @assert t["mode_endian"]=="little" && Base.ENDIAN_BOM==0x04030201
    @assert t["request"]==TOML.parsefile(verify(card,t["input_sha256"]))
    @assert t["request"]["steps"]==960 && t["request"]["phase_rule"]["phase_la"]=="aligned"
    @assert t["request"]["prepare"]=="transfer" && t["request"]["blend"]==.5
    return (;t,card,archive,tag)
end

function geometry(t)
    p,c = t["passport"],t["configuration"]
    edges = [0.,4.4,10.65,11.74,18.39,20.67,29.15,30.06,36.16]
    @assert p["device_sha256"]=="b38eead7c664ac861e483fa300512caa7a71f4028478cb0f1b5614a24a629725"
    @assert p["lattice_K"]==p["lo_K"]==140 && p["spin"]==2 && p["sheet_cm2"]==3.25e10
    @assert p["lo_meV"]==36.7 && p["donor_center_nm"]==2.20 && p["error_nm"]<=p["tolerance_nm"]
    @assert c["eta_meV"]==0 && c["bdd_coordinates"] && c["rank"]==sum(c["cells"])==11
    @assert c["lo_steps"]==192 && c["bdd_periods"]==9 && t["model"]["id"]=="S3"
    @assert t["axes"]["ne"]==25347 && t["axes"]["nk"]==4 && t["shift"]==9
    @assert abs(1000*t["voltage"]*t["axes"]["energy_scale_eV"]-.5734375)<1.e-12
    for (x,y) in ((t["axes"]["faces_nm"][1 .+ [0;cumsum(c["cells"])]],edges),
                  (p["required_faces_nm"],edges),(p["interfaces_nm"],edges[1:8]))
        @assert maximum(abs,x-y)<=p["tolerance_nm"]
    end
end

function same(a,b)
    isequal(a,b) && return true
    if a isa AbstractDict && b isa AbstractDict
        return keys(a)==keys(b) && all(k->same(a[k],b[k]),keys(a))
    elseif a isa AbstractVector && b isa AbstractVector
        return length(a)==length(b) && all(i->same(a[i],b[i]),eachindex(a))
    end
    return a isa Float64 && b isa Float64 && abs(a-b)<=128eps()*max(1.,abs(a),abs(b))
end

function problem(src)
    old = src.t
    geometry(old)
    op = old["operator"]
    rule = op["rule"]
    @assert op["grouped_free_la"] && op["offgrid"]==3 && op["la_sampling"]=="resolved"
    @assert !haskey(rule,"phase_la") && rule["gamma_degree"]==7 && rule["transfer"]=="resolved"
    @assert length(rule["nodes"])==12 && all(>(0),rule["weights"])
    req = R._modular_request(src.card;phase_card=true)
    req = (;req...,iteration=(;req.iteration...,steps=0,free=1,prepare=:none))
    adm,t = R._phase_admission(req,abspath(out,src.tag),rule["nodes"],rule["weights"],
        :resolved,7;repeating=true)
    t["operator"]["grouped_free_la"] = true
    (;p,n,s,g,profiles) = adm.point
    (;model,options) = req
    @assert t["environment"]["required_memory_bytes"]<cap
    max_bytes = min(adm.max_bytes,cap-2^30)
    base = LT.linked_modular_problem(p,n,s,g,profiles,model;options...,history=0,max_bytes)
    inner = LT.linked_modular_offgrid(base,adm.plan.offgrid.factor)
    q = LT.linked_modular_resolved_la(inner,p;options.la_options)
    R._modular_axes!(t,q,adm.plan)
    geometry(t)
    for k in ("input_sha256","base_sha256","request","operator","passport","configuration",
              "units","model","axes","shift","measure","voltage","mode_endian","groups",
              "energy_origin","projector_re","projector_im")
        same(old[k],t[k]) || error("Различие входа $k")
    end
    @assert Set(keys(old["kernel_witness"]))==Set(String(term.channel) for term in q.op.terms)
    for term in q.op.terms
        name = String(term.channel)
        w = old["kernel_witness"][name]
        f = "kernels/$(name)_covariance.bin"
        @assert isnothing(term.probes) && w["covariance"]["sha256"]==digest(term.covariance)
        verify(joinpath(src.archive,f),w["covariance"]["sha256"])
        for key in (:shifts,:emission,:absorption)
            @assert same(w[String(key)],getproperty(term,key))
        end
        @assert w["group"]==term.rings.group
    end
    report[src.tag]["memory_bytes"] = t["environment"]["required_memory_bytes"]
    report[src.tag]["source_identity"] = t["source_identity"]
    return q
end

function field(src,name)
    meta = only(src.t["checks"])["files"][name]
    T = name in ("sigma","mass") ? ComplexF64 : Float64
    f = "step_1/$name.bin"
    @assert meta["element"]==string(T)
    path = verify(joinpath(src.archive,f),meta["sha256"])
    @assert filesize(path)==sizeof(T)*prod(big,meta["shape"])
    A = read!(path,Array{T}(undef,Tuple(meta["shape"])))
    @assert all(isfinite,A)
    return A
end

function run(tag,h,observed)
    guard(tag,-1)
    src = source(tag,h)
    q = problem(src)
    row = only(src.t["checks"])
    rule = src.t["operator"]["rule"]
    x = (;n=field(src,"used_n"),p=field(src,"used_p"),U=field(src,"used_U"),mu=src.t["mu"],
        nodes=rule["nodes"],weights=rule["weights"],bounds=rule["bounds"],degree=7)
    LT._modular_phase_input(q,x)
    @assert abs(LT._modular_charge_mean(q,x.U))<1.e-12
    guard(tag,0)
    fft = LT._modular_phase_fft(q,x)
    data = LT._modular_phase_response(q,x,LT._modular_phase_sigma(q,x,fft))
    a = LT._modular_phase_profile(q,data.L,x.weights)
    raw = LT._modular_phase_raw(q,x,fft)
    @assert abs(sum(a)-raw.m.I)<1.e-13 && abs(raw.m.I-row["metrics"]["I"])<1.e-12
    @assert abs(raw.Q-observed)<1.e-12
    errors = Dict{String,Float64}()
    for (name,A) in (("L",data.L),("P",data.P),("fresh_n",raw.y.n),("fresh_p",raw.y.p),("fresh_U",raw.y.U))
        b = field(src,name)
        errors[name] = norm(A-b)/norm(b)
        @assert errors[name]<1.e-10 name
    end
    report[tag]["relative"] = errors
    report[tag]["observed"] = observed
    r = PhaseProfileProbe.probe(q,x,raw,a,i->guard(tag,i))
    report[tag]["result"] = R._equilibrium_plain(r)
    report[tag]["status"] = "completed"
end

function save()
    report["seconds"] = time()-start
    report["rss"] = Int(Sys.maxrss())
    f = joinpath(out,"metrics.toml")
    open(io->TOML.print(io,report;sorted=true),f,"w")
    write(joinpath(out,"receipt.sha256"),sha(f)*"  metrics.toml\n")
end

@assert report["app"]=="dadabff95d98d5486666bac0af05ee9932cc533f"
@assert report["versions"]["core_revision"]=="d6f221b1c41e153e31cabce500851b50d9295f39"
report["instrument"] = sha(joinpath(@__DIR__,"phase_profile_probe.jl"))
report["probe"] = sha(@__FILE__)
for (tag,h,obs) in sources
    report[tag] = Dict{String,Any}("summary"=>h,"status"=>"stopped")
    try
        run(tag,h,obs)
    catch e
        report[tag]["reason"] = sprint(showerror,e)
        showerror(stderr,e,catch_backtrace())
        println(stderr)
    finally
        save()
        GC.gc(true)
    end
end
end
