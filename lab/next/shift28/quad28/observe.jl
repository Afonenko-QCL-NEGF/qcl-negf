# Исполнять только в отдельном слоте, на исходном пакете возврата.
# Аргументы: каталог Solver-прототипа, путь к batch, модель, каталог
# результатов и пары (этап, SHA-256 summary.toml) из проверенного манифеста.
module FixedObservation
using Pkg, SHA, TOML, LinearAlgebra, QCLNEGF
import QCLNEGFRunner as R
const LT = QCLNEGF.LinkedTransport
const core = "cacf444802ec12aedd0c25dd65e458530f77dbf9"
const tree = "d4f2fb8ce63ea0d22ce50201188beb6b1a61948e"
const app = "bc5323abd7d25c694d2ed5efe409e9051ab1beab"
const source,batch,model,dest = abspath(ARGS[1]),abspath(ARGS[2]),ARGS[3],abspath(ARGS[4])
const sha = R._linked_file_digest
const origin = dirname(dirname(batch))
const versions = R._bdd_versions()
@assert versions["core_revision"]==core && versions["core_git_tree_sha1"]==tree
@assert versions["tree_verified"] && VERSION==v"1.13.4"
@assert readchomp(joinpath(origin,"app.rev"))==app && model in ("S3","M6")
@assert realpath(pkgdir(R))==realpath(joinpath(origin,"runner"))
@assert startswith(realpath(pkgdir(QCLNEGF)),realpath(joinpath(origin,"packages","QCLNEGF"))*"/")
@assert Threads.nthreads()==BLAS.get_num_threads()==1 && Base.ENDIAN_BOM==0x04030201
const cap = parse(Int,ENV["QCL_SLOT_MEMORY_BYTES"])
const files = ["modular_fixed_"*name*".jl" for name in ("quadrature","rules","sigma","problem")]
digests() = Dict(f=>sha(joinpath(source,f)) for f in files)
const code = digests()
@show VERSION pathof(QCLNEGF) pathof(R) versions code
Base.include(LT,joinpath(source,first(files)))

function check_geometry(ref)
    p,c = ref["passport"],ref["configuration"]
    edges = [0.,4.4,10.65,11.74,18.39,20.67,29.15,30.06,36.16]
    @assert p["lattice_K"]==p["lo_K"]==140 && p["lo_meV"]==36.7 && p["spin"]==2
    @assert p["device_sha256"]=="b38eead7c664ac861e483fa300512caa7a71f4028478cb0f1b5614a24a629725"
    @assert p["error_nm"]<=p["tolerance_nm"] && p["sheet_cm2"]==3.25e10
    for (x,y) in ((p["faces_nm"][1 .+ [0;cumsum(c["cells"])]],edges),
            (p["required_faces_nm"],edges),(p["interfaces_nm"],edges[1:8]))
        @assert maximum(abs,x-y)<=p["tolerance_nm"]
    end
    @assert ref["axes"]["faces_nm"]==p["faces_nm"]
end

function load_problem(stage,digest,out)
    root = joinpath(batch,stage)
    @assert stage in ("p38-H","p38-C") && !islink(root)
    summary = joinpath(root,"summary.toml")
    @assert !islink(summary) && sha(summary)==digest
    old = TOML.parsefile(summary)
    @assert old["schema"]=="qcl-modular-phases/v1" && old["process"]=="completed"
    @assert old["mode_endian"]=="little" && old["diagnostic_only"] && old["physical_validation"]=="pending"
    @assert old["versions"]==versions && old["source_identity"]==R._linked_package_identity()
    @assert length(old["checks"])==8 && old["checks"][end]["i"]==8
    check_geometry(old)
    card = joinpath(batch,"cards",model,"examples","v843-spectrum",stage*".toml")
    req = R._modular_request(card;phase_card=true)
    @assert req.digest==old["input_sha256"] && req.r==old["request"]
    opts = R._modular_phase_settings(req.r)
    @assert opts.degree==7 && opts.transfer===:resolved && opts.phase_la===:aligned
    @assert opts.grouped_free_la && opts.nodes==[-.25,.25] && opts.weights==[.5,.5]
    @assert req.r["offgrid"]==3 && req.r["la_sampling"]=="resolved" && req.r["shift"]==38
    @assert req.r["model"]==model && req.options.periods==9
    @assert req.input.digest==old["base_sha256"] && req.input.cfg==old["configuration"]
    GC.gc()
    env = R._admit_execution_resources(directory=out,memory_bytes=2^23,disk_bytes=2^23)
    @assert env["effective_memory_bytes"]<=cap
    @show stage env["additional_safe_bytes"] env["resident_bytes"]
    flush(stdout)
    point = R._equilibrium_point(req.input)
    R._equilibrium_la_passport!(req.input,point)
    (;p,n,s,g,profiles) = point
    max_bytes = Int(env["additional_safe_bytes"])
    base = LT.linked_modular_problem(p,n,s,g,profiles,req.model;req.options...,history=0,max_bytes)
    q = LT._fixed_problem(base,old["axes"]["en"],req.r["offgrid"],p,req.options.la_options)
    @assert (q.op.nz,q.op.ne,q.op.nk,q.op.stride,q.line.shift,q.pad)==(11,8451,4,192,114,456)
    @assert q.line.voltage==old["voltage"] && q.line.shift==old["shift"]
    plan = (;q.op.nz,q.op.ne,q.op.nk,q.line.shift,q.line.voltage,classes=q.line.d,
        q.storage.matrix,q.storage.required_bytes)
    t = R._modular_report(req,(;plan,point,environment=env))
    R._modular_axes!(t,q,plan)
    t["operator"]["grouped_free_la"] = opts.grouped_free_la
    t["operator"]["quadrature"] = "fixed_phases"
    t["operator"]["rule"] = R._equilibrium_plain((;opts.nodes,opts.weights,opts.transfer,
        bounds=LT._modular_phase_bounds(opts.nodes,opts.weights),gamma_degree=opts.degree,
        gamma_interpolation="positive_bernstein_v1"))
    for k in ("versions","source_identity","model","operator","units","measure","axes",
            "groups","projector_re","projector_im","energy_origin")
        isequal(old[k],t[k]) || error("изменилось поле $k")
    end
    check_geometry(t)
    # Отдельное чтение с одним потоком. Не переписываем паспорт для рестарта.
    a,b = old["passport"],t["passport"]
    @assert keys(a)==keys(b) && keys(a["acoustic"])==keys(b["acoustic"])
    @assert all(k->k=="acoustic" || isequal(a[k],b[k]),keys(a))
    @assert all(k->k=="workers" || isequal(a["acoustic"][k],b["acoustic"][k]),keys(a["acoustic"]))
    workers = (;original=a["acoustic"]["workers"],observed=b["acoustic"]["workers"])
    t["kernel_witness"] = R._modular_kernel_witness(out,q.op)
    @assert isequal(old["kernel_witness"],t["kernel_witness"])
    parent = (;root,digest,old,from=:used)
    x = R._phase_resume(parent,t)
    @show stage q.storage.required_bytes max_bytes Sys.maxrss()
    flush(stdout)
    LT._modular_phase_input(q,x;history=0)
    required = q.storage.required_bytes+LT.linked_modular_phase_budget(
        q.op.nz,q.op.ne,q.op.nk,q.pad,q.workers,length(x.nodes);degree=7).extra_bytes
    @assert required<=max_bytes
    @show stage workers required max_bytes Sys.maxrss()
    return (;q,x,parent,workers,required,max_bytes)
end

function archived(parent,name)
    meta = parent.old["checks"][8]["files"][name]
    file = joinpath(parent.root,"step_8",name*".bin")
    T = name in ("sigma","mass") ? ComplexF64 : Float64
    @assert !islink(file) && !islink(dirname(file)) && sha(file)==meta["sha256"]
    @assert string(T)==meta["element"] && filesize(file)==sizeof(T)*prod(big,meta["shape"])
    return read!(file,Array{T}(undef,Tuple(meta["shape"])))
end

function run(stage,digest)
    out = mkdir(joinpath(dest,stage))
    (;q,x,parent,workers,required,max_bytes) = load_problem(stage,digest,out)
    inputs = deepcopy(x)
    checks = Dict{String,Float64}()
    function verify(key,actual,j=nothing)
        ref = archived(parent,key)
        expected = isnothing(j) ? ref : selectdim(ref,4,j)
        @assert size(expected)==size(actual)
        gap = norm(actual-expected)/max(norm(expected),1e-6)
        gap<=2e-8 || error("ошибка исполнения $key $gap")
        checks[key] = max(get(checks,key,0.),gap)
    end
    function observe(ev)
        if ev.kind===:direct
            for key in (:L,:P,:fresh_n,:fresh_p,:face_current)
                verify(String(key),ev.f[key],ev.j)
            end
            verify("sigma",ev.sigma,ev.j)
        else
            ev.key===:direct && verify("mass",ev.mass)
            @assert Sys.maxrss()<cap
            println(stage," ",ev.key," ",ev.calls," ",ev.summary.number," ",
                ev.summary.mean," ",ev.summary.Bphi," ",time()," ",Sys.maxrss())
            flush(stdout)
            R._equilibrium_publish(out,R._equilibrium_plain(ev.summary),string(ev.key,".toml"))
        end
    end
    scale = (;number=1e-10,current=1e-7,mass=1e-8,power=1e-9)
    cpu = R._bdd_cpu_seconds()
    t = @timed LT.linked_modular_fixed_quadrature(q,x;scale,budget=24,observe)
    elapsed = (;seconds=t.time,cpu=R._bdd_cpu_seconds()-cpu,allocated=t.bytes,gc=t.gctime,rss=Sys.maxrss())
    @assert isequal(inputs,x) && digest==sha(joinpath(parent.root,"summary.toml"))
    @assert digests()==code && R._bdd_versions()==versions
    @assert isequal(x,R._phase_resume(parent,parent.old))
    record = (;schema="quad28/v1",app,core,tree,model,stage,step=8,summary_sha256=digest,
        diagnostic_only=true,accepted=false,degree=x.degree,storage_nodes=x.nodes,
        storage_weights=x.weights,x.mu,elapsed,workers,required,max_bytes,checks,code,
        scale,t.value...,solver=pathof(QCLNEGF),runner=pathof(R))
    R._equilibrium_publish(out,R._equilibrium_plain(record),"result.toml")
    @show stage elapsed checks
end

@assert iseven(length(ARGS)) && length(ARGS) in (6,8)
for i in 5:2:length(ARGS)
    run(ARGS[i],ARGS[i+1])
    GC.gc()
end
end
