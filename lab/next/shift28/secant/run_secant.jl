module SecantArchive
using QCLNEGF,TOML,SHA,LinearAlgebra
import QCLNEGFRunner as R
const LT=QCLNEGF.LinkedTransport
const src=TOML.parsefile("parents.toml")
const cap=parse(Int,ENV["QCL_SLOT_MEMORY_BYTES"])
const out=mkdir("batch")
const result=Dict{String,Any}("diagnostic_only"=>true,"source"=>src["revision"],
   "pin"=>readchomp("core.rev"),"cases"=>Dict{String,Any}())
const layers=[0.,4.4,10.65,11.74,18.39,20.67,29.15,30.06,36.16]
const versions=R._bdd_versions()
@assert versions["tree_verified"] && versions["core_revision"]==readchomp("core.rev")=="2b7c2ae2b7e6bab07a5eb4a435c6b4fcc5029c84"
@assert versions["core_git_tree_sha1"]==readchomp("tree.rev")
@assert BLAS.get_num_threads()==1 && Threads.nthreads()==parse(Int,ENV["QCL_SLOT_CPUS"])
result["versions"]=versions
result["app"]=readchomp("app.rev")
result["schema"]="qcl-v843-secants/v1"
result["physical_validation"]="pending"
result["step"]=8
result["threads"]=Threads.nthreads()
result["cap"]=cap
result["process"]="started"
const start=time()
const cpu0=R._bdd_cpu_seconds()
function logstep(args...)
    @assert Sys.maxrss()<cap
    println("SECANT wall=",round(time()-start,digits=2)," cpu=",round(R._bdd_cpu_seconds()-cpu0,digits=2)," rss=",Sys.maxrss()," ",join(args," "))
    flush(stdout)
end
sha(f)=bytes2hex(open(sha256,f))
function check(f,h)
    @assert isfile(f) && !islink(f) && sha(f)==h
    f
end
function row(c,j)
    p=joinpath(c["root"],c["key"]*j)
    @assert !islink(p) && !islink(c["root"])
    t=TOML.parsefile(check(joinpath(p,"summary.toml"),c["sha"*j]))
    @assert t["diagnostic_only"] && t["process"]=="completed" && t["versions"]["core_revision"]==src["revision"]
    @assert t["passport"]["error_nm"]<=t["passport"]["tolerance_nm"]
    @assert t["passport"]["lattice_K"]==140. && t["passport"]["device_sha256"]=="b38eead7c664ac861e483fa300512caa7a71f4028478cb0f1b5614a24a629725"
    @assert abs(1000*t["voltage"]*t["axes"]["energy_scale_eV"]-.5734375)<1.e-12
    pass,cfg=t["passport"],t["configuration"]
    @assert t["physical_validation"]=="pending" && t["mode_endian"]=="little" && Base.ENDIAN_BOM==0x04030201
    @assert pass["spin"]==2 && pass["sheet_cm2"]==3.25e10 && pass["donor_center_nm"]==2.20 && pass["lo_meV"]==36.7
    @assert cfg["eta_meV"]==0 && cfg["bdd_coordinates"] && cfg["rank"]==sum(cfg["cells"])==11
    for (x,y) in ((pass["faces_nm"][1 .+ [0;cumsum(cfg["cells"])]],layers),
                  (pass["required_faces_nm"],layers),(pass["interfaces_nm"],layers[1:8]))
        @assert maximum(abs,x-y)<=pass["tolerance_nm"]
    end
    @assert length(t["checks"])==parse(Int,j)
    return (;p,t,files=last(t["checks"])["files"],j)
end
function readfield(r,name)
    a=r.files[name]
    T=name=="sigma" ? ComplexF64 : Float64
    @assert a["element"]==string(T)
    path=check(joinpath(r.p,"step_"*r.j,name*".bin"),a["sha256"])
    @assert !islink(dirname(path)) && sizeof(T)*prod(big,a["shape"])==filesize(path)
    val=read!(path,Array{T}(undef,Tuple(a["shape"])))
    @assert all(isfinite,val)
    val
end
function equivalent(a,b)
    isequal(a,b) && return true
    if a isa AbstractDict && b isa AbstractDict
        return keys(a)==keys(b) && all(k->equivalent(a[k],b[k]),keys(a))
    elseif a isa AbstractVector && b isa AbstractVector
        return length(a)==length(b) && all(i->equivalent(a[i],b[i]),eachindex(a))
    elseif a isa Float64 && b isa Float64
        return abs(a-b)<=128eps()*max(1.,abs(a),abs(b))
    end
    return false
end
function validate(ref,t)
    for k in ("input_sha256","base_sha256","request","operator","passport","configuration","units","model","axes","shift","measure","voltage","mode_endian","groups","projector_re","projector_im")
        if k=="operator"
            # Старый Runner добавил эту метку при выборе свёртки после L,P.
            # При _phase_admission метка ещё не добавлена. Проверяем
            # метку, затем сравниваем все поля _phase_admission без неё.
            before=copy(ref[k])
            @assert pop!(before,"grouped_free_la")===true && before["la_sampling"]=="resolved"
            @assert equivalent(before,t[k])
        else
            if !equivalent(ref[k],t[k])
                if ref[k] isa AbstractDict
                    @show [i for i in union(keys(ref[k]),keys(t[k])) if !equivalent(get(ref[k],i,nothing),get(t[k],i,nothing))]
                end
                error("changed "*k)
            end
        end
    end
end
function problem(c,ref)
    card=abspath(joinpath(c["root"],"examples","v843-spectrum",c["key"]*"1.toml"))
    req=R._modular_request(check(card,ref["input_sha256"]))
    (;model,options)=req
    rule=ref["operator"]["rule"]
    @assert !haskey(rule,"phase_la") && rule["gamma_degree"]==7 && rule["transfer"]=="resolved"
    # Допуск для одного ответа без истории, без продолжения итераций и без рестарта.
    req=(;req...,iteration=(;req.iteration...,steps=0,free=1))
    adm,t=R._phase_admission(req,abspath(out,"probe-"*c["id"]),rule["nodes"],rule["weights"],:resolved,7)
    (;point,plan)=adm
    (;p,n,s,g,profiles)=point
    max_bytes=min(adm.max_bytes,cap-4*2^30)
    logstep(c["id"],"admitted",t["phase_budget"]["free_bytes"],max_bytes)
    base=LT.linked_modular_problem(p,n,s,g,profiles,model;options...,history=0,max_bytes)
    inner=LT.linked_modular_offgrid(base,plan.offgrid.factor)
    q=LT.linked_modular_resolved_la(inner,p;options.la_options)
    R._modular_axes!(t,q,plan)
    validate(ref,t)
    @assert t["passport"]["error_nm"]<=t["passport"]["tolerance_nm"]
    @assert t["environment"]["required_memory_bytes"]<cap
    logstep(c["id"],"axes verified")
    return q
end
function chain(c)
    a,b=row(c,"1"),row(c,"7")
    @assert b.t["previous_sha256"]==c["sha1"] && b.t["restart_mode"]=="fresh"
    @assert all(a.t[k]==b.t[k] for k in ("operator","axes","passport","model","voltage","mu","configuration","units","measure"))
    prev=a.files
    for (j,check) in enumerate(b.t["checks"])
        @assert check["i"]==j
        files=check["files"]
        @assert all(files["used_"*k]==prev["fresh_"*k] for k in ("n","p","U"))
        prev=files
    end
    return a,b
end

# Каждая исходная инжекция уже приведена к E₀. Используем (1) из drift28
# и средний квадрат U по длине периода. Нормы этих блоков сохраняем отдельно.
function measure(t)
    a=t["axes"]
    r=t["operator"]["rule"]
    wk=a["wk"] .* (a["spin"]*a["step"]/(2π*a["target_dimless"]))
    du=diff(a["faces_nm"])
    @assert all(>(0),du) && all(>(0),wk) && all(>(0),r["weights"])
    (;wk,w=r["weights"],phi=r["nodes"],u=du./sum(du))
end
function phase_dot(m,A,B)
    @assert size(A)==size(B) && size(A,3)==length(m.wk) && size(A,4)==length(m.w)
    val=zeros(length(m.w))
    for j in eachindex(m.w), k in eachindex(m.wk)
        val[j]+=m.wk[k]*dot(view(A,:,:,k,j),view(B,:,:,k,j))
    end
    val
end
inj_dot(m,a,b)=phase_dot(m,a.n,b.n)+phase_dot(m,a.p,b.p)
potential_dot(m,a,b)=dot(m.u,a.U.*b.U)
inner(m,a,b)=dot(m.w,inj_dot(m,a,b))+potential_dot(m,a,b)
length_state(m,a)=sqrt(inner(m,a,a))
difference(a,b)=(;n=a.n-b.n,p=a.p-b.p,U=a.U-b.U)
function addto!(s,d)
    for k in (:n,:p,:U)
        s[k] .+= d[k]
    end
end
zero_state(a)=(;n=zero(a.n),p=zero(a.p),U=zero(a.U))
kinetics(f)=(;L=f.L,P=f.P)
function linesub(f,g)
    (;L=f.L-g.L,P=f.P-g.P)
end
phase_row(m,f,d)=phase_dot(m,f.P,d.n)-phase_dot(m,f.L,d.p)
dual2(m,f)=phase_dot(m,f.P,f.P)+phase_dot(m,f.L,f.L)
function moments(m,b)
    mean=dot(m.w,b)
    slope=dot(m.w.*m.phi,b.-mean)/dot(m.w,m.phi.^2)
    rms(v)=sqrt(dot(m.w,v.^2))
    Dict("by_phase"=>b,"mean"=>mean,"slope"=>slope,"rms"=>rms(b),"nonlinear_rms"=>rms(b.-mean.-slope.*m.phi))
end
function observation(m,d,f)
    b=phase_row(m,f,d)
    denom=dual2(m,f)
    @assert all(>(0),denom)
    coeff=reshape(b./denom,1,1,1,:)
    # Дополнение к пространству ВСЕХ строк, а не только линейному моменту.
    perp=(;n=d.n .- coeff.*f.P,p=d.p .+ coeff.*f.L,U=d.U)
    n=dot(m.w,phase_dot(m,d.n,d.n))
    p=dot(m.w,phase_dot(m,d.p,d.p))
    u=potential_dot(m,d,d)
    Dict("n"=>sqrt(n),"p"=>sqrt(p),"U"=>sqrt(u),"norm"=>sqrt(n+p+u),
        "projection"=>sqrt(dot(m.w,b.^2 ./ denom)),"perp"=>length_state(m,perp),
        "moment"=>moments(m,b))
end

function loadinput(q,a)
    r=a.t["operator"]["rule"]
    x=(;n=readfield(a,"used_n"),p=readfield(a,"used_p"),U=readfield(a,"used_U"),mu=a.t["mu"],
        nodes=r["nodes"],weights=r["weights"],bounds=r["bounds"],degree=r["gamma_degree"])
    LT._modular_phase_input(q,x)
    x
end
function forward(q,x,a,tag)
    # Полная свободная подстановка, та же группировка LA, те же пары.
    GC.gc(true)
    z=LT.linked_modular_phase_step(q,x;transfer=:resolved,check_pairs=true,grouped_la=true)
    logstep(tag,"direct",z.metrics.I)
    f=(;z.fresh.n,z.fresh.p,z.fresh.U,z.kinetics.L,z.kinetics.P)
    old=(;n=readfield(a,"fresh_n"),p=readfield(a,"fresh_p"),U=readfield(a,"fresh_U"),
          L=readfield(a,"L"),P=readfield(a,"P"))
    rel(A,B)=norm(A-B)/max(norm(B),floatmin(Float64))
    errors=Dict(String(k)=>rel(f[k],old[k]) for k in keys(old))
    errors["sigma"]=rel(z.kinetics.sigma,readfield(a,"sigma"))
    delta=sum(LT._modular_phase_profile(q,f.L-old.L,x.weights))
    checks=a.t["checks"]
    meta=Dict("relative"=>errors,"charge_error"=>delta,
        "verified"=>maximum(values(errors))<1e-10 && abs(delta)<5e-14,
        "archive_I"=>last(checks)["metrics"]["I"],"I"=>z.metrics.I,
        "archive_J"=>last(checks)["metrics"]["current_mean"],"J"=>z.metrics.current_mean,
        "archive_failures"=>last(checks)["failures"])
    return (;f,old,meta)
end

# r=F-Id. Метрики вычисляются по разностям массивов, число также по ΔL.
function direct_pair(m,x,y,F,G)
    v=difference(y,x)
    dv=difference(G,F)
    r=difference(F,x)
    s=difference(G,y)
    dr=difference(s,r)
    dlines=linesub(F,G)
    dual=sqrt.(dual2(m,dlines))
    lhs=phase_row(m,F,dr)
    rhs=phase_row(m,dlines,s)
    bound=dual.*sqrt.(inj_dot(m,s,s))
    ell_x=phase_row(m,F,r)
    ell_y=phase_row(m,G,s)
    checked=lhs-rhs-(ell_y-ell_x)
    @assert length_state(m,v)>0
    a=Dict{String,Any}(
        "v"=>observation(m,v,F),"after"=>observation(m,dv,F),
        "rx"=>observation(m,r,F),"ry"=>observation(m,s,F),
        "dr"=>observation(m,dr,F),"ell_y_ry"=>ell_y,
        "lhs13"=>lhs,"rhs13"=>rhs,"bound13"=>bound,"closure13"=>lhs-rhs,
        "roundoff13"=>checked,"gain"=>length_state(m,dv)/length_state(m,v),
        "dr_to_v"=>length_state(m,dr)/length_state(m,v),
        "v_rayleigh"=>inner(m,dv,v)/inner(m,v,v))
    return a,dr
end
function signs(x,v)
    forward=backward=Inf
    for (a,b) in ((x.n,v.n),(x.p,v.p)),i in eachindex(a,b)
        b[i]<0 && (forward=min(forward,-a[i]/b[i]))
        b[i]>0 && (backward=min(backward,a[i]/b[i]))
    end
    return forward,backward
end
function differential!(m,q,x,v,r,F,dr,sumA,sumv,tag)
    GC.gc(true)
    d=LT.linked_modular_phase_tangent(q,x,v)
    if tag!="width" && tag!="combined"
        @assert iszero(d.sigma)
    end
    A=difference(d,v)
    if tag!="combined"
        addto!(sumA,A)
        addto!(sumv,v)
    end
    l=phase_row(m,F,A)
    h=phase_row(m,d,r)
    # Масштаб слагаемых теста Solver с общей мерой (1).
    scale=phase_dot(m,abs.(F.P),abs.(v.n))+phase_dot(m,abs.(F.L),abs.(v.p))+
          phase_dot(m,abs.(d.P),x.n)+phase_dot(m,abs.(d.L),x.p)
    forward,backward=signs(x,v)
    report=Dict{String,Any}("input"=>observation(m,v,F),"A"=>observation(m,A,F),
        "D_I"=>d.I,"D_profile"=>d.profile,"branch_radius"=>d.limiter.radius,
        "active"=>d.limiter.active,"sign_forward"=>forward,"sign_backward"=>backward,
        "lhs11"=>l,"term_row11"=>h,"scale11"=>scale,
        "err11_relative"=>norm(l+h)/max(norm(scale),floatmin(Float64)),
        "dot_dr"=>inner(m,A,dr),"dot_v"=>inner(m,A,v))
    logstep(tag,"DI",d.I,"norm A",report["A"]["norm"],"err11",report["err11_relative"])
    return (;A,I=d.I,report)
end
function oriented(m,q,x,y,B,C,tag)
    logstep(tag,"begin")
    v=difference(y,x)
    F,G=B.f,C.f
    a,dr=direct_pair(m,x,y,F,G)
    archive,old_dr=direct_pair(m,x,y,B.old,C.old)
    DI(z)=sum(LT._modular_phase_profile(q,z,m.w))
    actual=DI(G.L-F.L)
    old_I=DI(C.old.L-B.old.L)
    r=difference(F,x)
    parts=LT.linked_modular_phase_directions(q,x,v)
    total_A=zero_state(x)
    total_v=zero_state(x)
    dI=0.
    columns=Dict{String,Any}()
    for (name,t) in pairs(parts)
        d=differential!(m,q,x,t,r,F,dr,total_A,total_v,String(name))
        columns[String(name)]=d.report
        dI+=d.I
    end
    c=differential!(m,q,x,v,r,F,dr,total_A,total_v,"combined")
    columns["combined"]=c.report
    cnorm(z)=length_state(m,z)
    secant_error=difference(c.A,dr)
    report=Dict{String,Any}(
        "direct"=>a,"archive"=>archive,"terms"=>columns,
        "dr_reproduction"=>cnorm(difference(dr,old_dr)),
        "dI"=>actual,"archive_dI"=>old_I,"dI_reproduction"=>actual-old_I,
        "v_additivity"=>cnorm(difference(total_v,v)),"A_additivity"=>cnorm(difference(total_A,c.A)),
        "DI_additivity"=>dI-c.I,"DI_error"=>c.I-actual,
        "A_error"=>observation(m,secant_error,F),
        "A_error_relative"=>cnorm(secant_error)/max(cnorm(dr),floatmin(Float64)),
        "A_error_per_v"=>cnorm(secant_error)/cnorm(v),
        "A_per_v"=>cnorm(c.A)/cnorm(v),
        "within_branch"=>c.report["branch_radius"]>1 && c.report["active"]==0)
    logstep(tag,"A error",report["A_error_relative"],"A/v",report["A_per_v"])
    return (;report,c.A,c.I,dr,actual)
end
function analyze(id,h,c)
    @assert h["key"]=="TH" && c["key"]=="TC"
    h1,h8=chain(h)
    c1,c8=chain(c)
    for (a,b) in ((h1,c1),(h8,c8))
        for k in ("versions","model","configuration","base_sha256","operator","axes","mu","shift","passport",
                  "kernel_witness","source_identity","units","measure","mode_endian","request","iteration")
            @assert a.t[k]==b.t[k] k
        end
    end
    @assert h8.t["model"]["id"]==id
    @assert h8.t["shift"]==(id=="M6" ? 12 : 9)
    @assert h8.t["axes"]["ne"]==(id=="M6" ? 33795 : 25347)
    @assert h8.t["configuration"]["lo_steps"]==(id=="M6" ? 256 : 192)
    m=measure(h8.t)
    @assert length(m.w)==(id=="M6" ? 9 : 12)
    @assert all(>(0),m.w) && abs(sum(m.w)-1)<1e-13
    q=problem(h,h1.t)
    x=loadinput(q,h8)
    y=loadinput(q,c8)
    need=LT._modular_phase_tangent_budget(q,x,nothing)
    @assert need+10*2^30<cap
    logstep(id,"tangent budget",need,"max",q.max_bytes)
    B=forward(q,x,h8,id*" H")
    C=forward(q,y,c8,id*" C")
    GC.gc(true)
    a=oriented(m,q,x,y,B,C,id*" H->C")
    GC.gc(true)
    b=oriented(m,q,y,x,C,B,id*" C->H")
    # Оба конца в ориентации C-H. Трапеция интегрирует производную вдоль хорды.
    average=(;n=(a.A.n-b.A.n)/2,p=(a.A.p-b.A.p)/2,U=(a.A.U-b.A.U)/2)
    err=difference(average,a.dr)
    @assert row(h,"7").files==h8.files && row(c,"7").files==c8.files
    Dict{String,Any}(
        "model"=>id,"jobs"=>[h["job"],c["job"]],"parent_sha256"=>[h["sha7"],c["sha7"]],
        "H"=>B.meta,"C"=>C.meta,"verified"=>B.meta["verified"] && C.meta["verified"],
        "phase_weights"=>m.w,"phase_nodes"=>m.phi,"qk"=>m.wk,"U_weights"=>m.u,
        "H_to_C"=>a.report,"C_to_H"=>b.report,"need"=>need,"max_bytes"=>q.max_bytes,
        "average_A_error"=>observation(m,err,B.f),
        "average_A_error_relative"=>length_state(m,err)/max(length_state(m,a.dr),floatmin(Float64)),
        "average_DI_error"=>(a.I-b.I)/2-a.actual)
end
function save()
    result["rss"]=Int(Sys.maxrss())
    result["seconds"]=time()-start
    result["cpu"]=R._bdd_cpu_seconds()-cpu0
    open(io->TOML.print(io,result;sorted=true),joinpath(out,"metrics.toml"),"w")
    write(joinpath(out,"receipt.sha256"),sha(joinpath(out,"metrics.toml"))*"  metrics.toml\n")
end
function main()
    result["script_sha256"]=sha(@__FILE__)
    result["parents_sha256"]=sha("parents.toml")
    try
        for (id,prefix) in (("M6","d22"),("S3","d23"))
            result["current"]=id
            save()
            GC.gc(true)
            getarm(name)=only(filter(z->z["id"]==prefix*name,src["case"]))
            result["cases"][id]=analyze(id,getarm("h"),getarm("c"))
            logstep(id,"done")
        end
        result["process"]="completed"
    catch e
        result["process"]="stopped"
        result["reason"]=sprint(showerror,e)
        rethrow()
    finally
        save()
    end
end
main()
end
