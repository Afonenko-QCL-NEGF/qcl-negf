module Replay10184

using LinearAlgebra, QCLNEGF, SHA, TOML, YAML
import QCLNEGFRunner as R
const LT = QCLNEGF.LinkedTransport

# pin12. Это перенос проверенного входа, а не разрешение продолжить
# итерации из контрольной точки другой версии.
const archive = abspath("../../c28/d23c/result/batch")
const reader = abspath("../../c28/a92v")
const receipt = "b3271e49b978fde3a24c95c5685bee9bcecab8589aec8c560a5bfd86b062e394"
const parent = "45c3b7d4d334fbbf44efb099bd5405e9ace69801e4e1733eaf40fa2ce3545f88"
const pin12 = "9a84776567376646294a81bb4807ef0ff46c9985"
const old_app = "af6efd3a7048b83d8929b2a72df09731db355422"
const evidence = "87ac34b1e40e5c0249a821397bbb7f47187a9316c66fe4e48a8df40c273a2b35"
const out = mkdir("batch")
const cap = parse(Int,ENV["QCL_SLOT_MEMORY_BYTES"])
const report = Dict{String,Any}("schema"=>"qcl-v843-replay/v1","job"=>10184,"stage"=>"TC1",
    "process"=>"started","diagnostic_only"=>true,"physical_validation"=>"pending",
    "archive_app"=>old_app,"archive_core"=>pin12,"archive_receipt"=>receipt,
    "parent_sha256"=>parent,"archive_analysis"=>10237,"analysis_sha256"=>evidence,
    "app"=>readchomp("app.rev"),"core"=>readchomp("core.rev"),"versions"=>R._bdd_versions(),
    "threads"=>Threads.nthreads(),"cap"=>cap,"verified"=>false)
const start = time()
const cpu = R._bdd_cpu_seconds()
sha(path) = bytes2hex(open(sha256,path))
digest(A) = bytes2hex(sha256(reinterpret(UInt8,vec(A))))

function checked(path,h)
    isfile(path) && !islink(path) && !islink(dirname(path)) && sha(path)==h ||
        error("Нарушена опись $path")
    return path
end

function source()
    suite = TOML.parsefile(checked(joinpath(dirname(archive),"suite.toml"),
        "cac6a052fe0f08db4615ce6d8c8f359d23f2246d7d986f83cf3d678e0a7ff22e"))
    @assert suite["app"]==old_app && suite["revision"]==pin12 && suite["receipt"]==receipt
    checked(joinpath(archive,"../../runner/src/composition/modular_phase_run.jl"),
        "2e56553ef81b47292a2dca7db525b19b4a0c9a5e33d583941d4e61275674b985")
    manifest = checked(joinpath(archive,"receipt.sha256"),receipt)
    files = Dict{String,String}()
    for line in eachline(manifest)
        h,f = split(line,"  ";limit=2)
        @assert !haskey(files,f)
        files[f] = h
    end
    file(f) = checked(joinpath(archive,f),files[f])
    @assert files["TC1/summary.toml"]==parent
    metrics = TOML.parsefile(file("metrics.toml"))
    @assert metrics["app"]==old_app && metrics["versions"]==suite["versions"]
    @assert metrics["process"]=="completed" && metrics["source"]["job"]==10062
    @assert metrics["source"]["start"]=="TC" && metrics["stages"]["TC1"]["sha256"]==parent
    c,t,r = map(k->TOML.parsefile(file(k*"/summary.toml")),("C0","TC1","TC"))
    @assert t["schema"]=="qcl-modular-phases/v1" && r["schema"]=="qcl-modular-phase-replay/v1"
    @assert c["exchange"]["fraction"]==.01 && c["previous_sha256"]==metrics["source"]["sha256"]
    @assert t["previous_sha256"]==files["C0/summary.toml"] && t["restart_mode"]=="used"
    @assert r["previous_sha256"]==parent && r["restart_mode"]=="used"
    @assert first(r["replay"])==Dict("step"=>1,"summary_sha256"=>parent)
    @assert only(t["checks"])==first(r["checks"]) && length(r["checks"])==8
    @assert t["versions"]==suite["versions"] && t["versions"]["tree_verified"]
    @assert t["versions"]["core_revision"]==pin12
    @assert t["versions"]["core_git_tree_sha1"]=="adb1d3e0f96de803001968ab4dbdcead8f0516db"
    for k in ("versions","source_identity","configuration","operator","model","mu","axes",
              "passport","measure","units","voltage","shift","kernel_witness")
        @assert c[k]==t[k]==r[k] k
    end
    @assert t["diagnostic_only"] && t["physical_validation"]=="pending" && t["process"]=="completed"
    @assert t["mode_endian"]=="little" && Base.ENDIAN_BOM==0x04030201
    @assert t["input_sha256"]==files["examples/v843-spectrum/TC1.toml"]
    @assert t["base_sha256"]==files["examples/v843-spectrum/expanded.toml"]
    for f in keys(files)
        (startswith(f,"examples/") || startswith(f,"runner/")) && file(f)
    end
    # Число и оба баланса получены исходным читателем на его версии.
    checked(joinpath(reader,"sources.sha256"),"5da794f2793ae1e2b3664b1b2cfc33c53506a8d779cd9272b7e7cc3f229869b8")
    checked(joinpath(reader,"branchread.py"),"a4bc7b48d039344ef59a4790c7201c74639ffe1622c10bd7f570d8079eddfea7")
    checked(joinpath(reader,"parent.json"),"8a08d0d4586c688d6eb22889474b06b3dc5084046d72a5bb6ef7930811ffa593")
    proof = YAML.load_file(checked(joinpath(reader,"output.json"),evidence))
    @assert proof["repeat"] && !proof["accepted"] && proof["source"]==metrics["source"]
    observation = first(proof["stages"]["TC"]["steps"])
    @assert observation["failures"]==only(t["checks"])["failures"]
    @assert first(observation["failures"])=="direct_number"
    report["parent_identity"] = t["source_identity"]
    report["archive_observation"] = R._equilibrium_plain(observation)
    report["origin"] = metrics["source"]
    return (;t,files,observation,card=file("examples/v843-spectrum/TC1.toml"))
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
    req = R._modular_request(src.card)
    req = (;req...,iteration=(;req.iteration...,steps=0,free=1,prepare=:none))
    adm,t = R._phase_admission(req,abspath(out,"probe"),rule["nodes"],rule["weights"],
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
        f = "TC1/kernels/$(name)_covariance.bin"
        @assert isnothing(term.probes) && w["covariance"]["sha256"]==src.files[f]==digest(term.covariance)
        checked(joinpath(archive,f),src.files[f])
        for key in (:shifts,:emission,:absorption)
            @assert same(w[String(key)],getproperty(term,key))
        end
        @assert w["group"]==term.rings.group
    end
    report["memory_bytes"] = t["environment"]["required_memory_bytes"]
    report["source_identity"] = t["source_identity"]
    return q
end

function field(src,name)
    meta = only(src.t["checks"])["files"][name]
    T = name in ("sigma","mass") ? ComplexF64 : Float64
    f = "TC1/step_1/$name.bin"
    @assert meta["sha256"]==src.files[f] && meta["element"]==string(T)
    path = checked(joinpath(archive,f),meta["sha256"])
    @assert filesize(path)==sizeof(T)*prod(big,meta["shape"])
    A = read!(path,Array{T}(undef,Tuple(meta["shape"])))
    @assert all(isfinite,A)
    return A
end

function run(tag)
    report["pass"] = tag
    src = source()
    q = problem(src)
    old = src.t
    row = only(old["checks"])
    rule = old["operator"]["rule"]
    # На каждом проходе открываем именно старые used, заново проверяем
    # их по описи pin12. Никакой замены versions в старом паспорте.
    x = (;n=field(src,"used_n"),p=field(src,"used_p"),U=field(src,"used_U"),mu=old["mu"],
        nodes=rule["nodes"],weights=rule["weights"],bounds=rule["bounds"],degree=7)
    LT._modular_phase_input(q,x)
    @assert Sys.maxrss()<cap
    z = LT.linked_modular_phase_step(q,x;transfer=:resolved,check_pairs=true,grouped_la=true)
    status = Dict{String,Any}()
    report[tag] = status
    hashes = Dict{String,String}()
    errors = Dict{String,Float64}()
    status["sha256"],status["relative"] = hashes,errors
    arrays = (;used_n=x.n,used_p=x.p,used_U=x.U,fresh_n=z.fresh.n,
        fresh_p=z.fresh.p,fresh_U=z.fresh.U,z.kinetics...,z.mass)
    @assert Set(String.(keys(arrays)))==Set(keys(row["files"]))
    rel(a,b) = norm(a-b)/max(norm(b),floatmin(Float64))
    for (k,A) in pairs(arrays)
        name = String(k)
        hashes[name] = digest(A)
        if startswith(name,"used_")
            @assert hashes[name]==row["files"][name]["sha256"]
            continue
        end
        B = field(src,name)
        errors[name] = rel(A,B)
        errors[name]<1.e-10 || error("Первое отличие $tag, массив $name")
        if k===:L
            status["charge_error"] = sum(LT._modular_phase_profile(q,A-B,x.weights))
            @assert abs(status["charge_error"])<5.e-14
        end
    end
    @assert all(i->-2imag(z.kinetics.sigma[i])==x.n[i]+x.p[i],eachindex(x.n))
    errors["Gamma"] = rel(z.fresh.n+z.fresh.p,field(src,"fresh_n")+field(src,"fresh_p"))
    @assert errors["Gamma"]<1.e-10
    m = z.metrics
    failures = String.(z.failures)
    obs = src.observation
    @assert failures==row["failures"]==obs["failures"]
    @assert abs(m.I-row["metrics"]["I"])<1.e-12 && abs(m.I-obs["number"])<1.e-10
    @assert abs(m.current_mean-obs["current"])<1.e-7
    @assert abs(m.field_plus_fresh-obs["B0"])<1.e-9
    @assert abs(z.energy.balance.field_plus_fresh-obs["Bphi"])<1.e-9
    @assert norm(z.profile-row["profile"],1)<1.e-12
    @assert maximum(abs,z.moments.current-row["current"])<1.e-7
    status["metrics"] = R._equilibrium_plain(m)
    status["phase_balance"] = R._equilibrium_plain(z.energy.balance)
    status["phase_rows"] = R._equilibrium_plain(z.rows)
    status["window"] = R._equilibrium_plain(z.window)
    status["audit"] = R._equilibrium_plain(z.phase_audit)
    status["profile"] = z.profile
    status["current"] = z.moments.current
    status["failures"] = failures
    @assert length(row["rows"])==length(z.rows)==12
    for (before,after) in zip(row["rows"],status["phase_rows"])
        @assert norm(before["profile"]-after["profile"],1)<1.e-12
        @assert maximum(abs,before["current"]-after["current"])<1.e-7
        for key in ("phase","weight","wn","wp","width","dyson","jump")
            @assert isapprox(before[key],after[key];atol=1.e-12,rtol=1.e-10) key
        end
    end
    for (before,after) in ((row["metrics"],status["metrics"]),
                           (row["energy"]["balance"],status["phase_balance"]))
        for (k,v) in before
            atol = k in ("wn","wp","width","rP","dU","I","mean","window","dyson","jump") ? 1.e-12 : 1.e-9
            isapprox(v,after[k];atol,rtol=1.e-10) || error("Отличие $tag, строка $k")
        end
    end
    checked(joinpath(archive,"TC1","summary.toml"),parent)
    @assert Sys.maxrss()<cap
    println(tag," I=",m.I," J=",m.current_mean," RSS=",Sys.maxrss())
    flush(stdout)
    return status
end

try
    v = report["versions"]
    @assert v["tree_verified"] && v["core_revision"]==report["core"]
    @assert v["core_git_tree_sha1"]==readchomp("tree.rev")
    @assert BLAS.get_num_threads()==1 && Threads.nthreads()==parse(Int,ENV["QCL_SLOT_CPUS"])
    report["script_sha256"] = sha(@__FILE__)
    direct = run("direct")
    GC.gc(true)
    replay = run("replay_used")
    for k in keys(direct)
        isequal(direct[k],replay[k]) || error("Повтор из used отличается по $k")
    end
    report["first_failure"] = first(direct["failures"])
    report["verified"] = true
    report["process"] = "completed"
catch err
    report["process"] = "stopped"
    report["reason"] = sprint(showerror,err)
    rethrow()
finally
    report["seconds"] = time()-start
    report["cpu"] = R._bdd_cpu_seconds()-cpu
    report["rss"] = Int(Sys.maxrss())
    file = joinpath(out,"metrics.toml")
    open(io->TOML.print(io,report;sorted=true),file,"w")
    write(joinpath(out,"receipt.sha256"),sha(file)*"  metrics.toml\n")
end
end
