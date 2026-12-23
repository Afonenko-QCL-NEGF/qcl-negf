# Серверный контроль при V=0. Модель и численные операции берём из Solver.
# Синтетические инжекции на M72. Нельзя использовать как состояние нуля.
module IV50Strips
include("iv50_zero.jl")
using LinearAlgebra, QCLNEGF
const R=QCLNEGFRunner
const L=QCLNEGF.LinkedTransport
const workers=8
const n=259
const pad=128
const tile=57

function signal(rows,kind)
    # Полноранговая эрмитова кинетика. Значения определены исходным номером.
    v=cis.(0.135.*collect(1:72))
    A=Matrix(Hermitian(I+(v*v')/72))
    B=kind==:n ? A : conj.(A)
    X=Array{ComplexF64}(undef,72,72,length(rows),23)
    for k=1:23,(j,e) in enumerate(rows)
        scale=0.1+0.001k+0.25cos(e/17+k)^2
        @views X[:,:,j,k].=scale.*B
    end
    X
end
# Прямая цепь получает все z и только внутренние инжекции. На коротких
# отрезках дополняем их нулями строго вне общей области источников.
function lines(rows,c;direct=false)
    (;chain,basis,w,U)=c
    active=direct && c.edges ? w.centre : rows
    a,b=signal(active,:n),signal(active,:p)
    if c.edges && !direct
        for (i,e) in enumerate(active)
            e in w.centre && continue
            fill!(view(a,:,:,i,:),0)
            fill!(view(b,:,:,i,:),0)
        end
    end
    σ=L._field_full_sigma((;r=zeros(ComplexF64,1,1,1,1),n=a,p=b))
    sources=(;n=a,p=b,f=w.f[active],fb=w.fb[active])
    lo=L._field_chain(chain,basis,w.lower[rows],σ,U,w.step,0,workers;sources)
    hi=L._field_chain(chain,basis,w.upper[rows],σ,U,w.step,0,workers)
    return (;lo,hi)
end
function storage()
    mat()=Array{ComplexF64}(undef,72,72,n,23)
    di()=Array{ComplexF64}(undef,72,n,23)
    an()=Array{ComplexF64}(undef,71,n,23)
    kinetics=ntuple(i->(;green=mat(),density=Array{Float64}(undef,72,n,23),
        flow=Array{Float64}(undef,73,n,23)),2)
    lo=(;diagonal=di(),anti=an(),kinetics)
    hi=(;diagonal=di(),anti=an())
    return (;lo,hi,fresh=(;n=mat(),p=mat()))
end
function part!(out,first,last,s,c)
    (;lo,hi)=s
    rows=first:last
    sub=pad+1:pad+length(rows)
    for (a,b) in ((out.lo,lo),(out.hi,hi))
        @views a.diagonal[:,rows,:].=b.diagonal[:,sub,:]
        @views a.anti[:,rows,:].=b.anti[:,sub,:]
    end
    for (i,key) in enumerate((:n,:p))
        a,b=out.lo.kinetics[i],lo.kinetics[i]
        @views a.green[:,:,rows,:].=b.green[:,:,sub,:]
        @views a.density[:,rows,:].=b.density[:,sub,:]
        @views a.flow[:,rows,:].=b.flow[:,sub,:]
        rule=(;length=length(rows),pad,step=c.w.step)
        plan=L._field_scatter_plan(c.op,rule,c.w.lower[first:last+2pad],0.,c.kT)
        answer=L._field_scatter(plan,c.op,b.green,nothing,key,workers)
        @views out.fresh[key][:,:,rows,:].=answer
    end
end
function totals(s,c)
    rows=pad+1:pad+n
    (;w,problem,chain)=c
    u=(;w...,centre=1:n,lower=w.lower[rows],upper=w.upper[rows],f=w.f[rows],fb=w.fb[rows],
        F=w.F[rows],Fy=w.Fy[rows],B=w.B[rows],By=w.By[rows])
    used=(;n=signal(rows,:n),p=signal(rows,:p))
    charge=L._field_density(problem,u,s.lo,s.hi)
    flow=L._field_moments(problem,u,chain,s.lo,s.hi,used,s.fresh)
    fields=(;ld=s.lo.diagonal,la=s.lo.anti,hd=s.hi.diagonal,ha=s.hi.anti,
        gn=s.lo.kinetics[1].green,gp=s.lo.kinetics[2].green,
        dn=s.lo.kinetics[1].density,dp=s.lo.kinetics[2].density,
        fn=s.lo.kinetics[1].flow,fp=s.lo.kinetics[2].flow,s.fresh...)
    @assert all(x->all(isfinite,x),fields)
    return (;charge,flow,hashes=Dict(string(k)=>R._field_digest(x) for (k,x) in pairs(fields)))
end
function whole(c)
    out=storage()
    part!(out,1,n,lines(1:n+2pad,c;direct=true),c)
    totals(out,c)
end
# Сдвинуть общую часть в начало, затем вписать только новые строки.
function advance!(s,m,t)
    function add!(x,y,d)
        for i in 1:2pad
            copyto!(selectdim(x,d,i),selectdim(x,d,i+m))
        end
        a=2pad+1:2pad+size(y,d)
        copyto!(selectdim(x,d,a),y)
    end
    for (a,b) in ((s.lo,t.lo),(s.hi,t.hi))
        add!(a.diagonal,b.diagonal,2)
        add!(a.anti,b.anti,2)
    end
    for i=1:2
        a,b=s.lo.kinetics[i],t.lo.kinetics[i]
        add!(a.green,b.green,3)
        add!(a.density,b.density,2)
        add!(a.flow,b.flow,2)
    end
end
function cut(s,m)
    u=1:m+2pad
    kin=map(s.lo.kinetics) do a
        (;green=view(a.green,:,:,u,:),density=view(a.density,:,u,:),flow=view(a.flow,:,u,:))
    end
    d(x)=(;diagonal=view(x.diagonal,:,u,:),anti=view(x.anti,:,u,:))
    return (;lo=(;d(s.lo)...,kinetics=kin),hi=d(s.hi))
end
function stream(c)
    out=storage()
    s=lines(1:tile+2pad,c)
    processed=tile+2pad
    for i=1:tile:n
        j=min(n,i+tile-1)
        if i>1
            r=i+2pad:j+2pad
            @assert first(r)==processed+1
            advance!(s,tile,lines(r,c))
            processed+=length(r)
        end
        part!(out,i,j,cut(s,j-i+1),c)
        @show i j processed Sys.maxrss()
    end
    @assert processed==n+2pad
    totals(out,c)
end
function compare(directory,interface;edges::Bool=true)
    Threads.nthreads(:default)==workers || error("expected eight Julia threads")
    isdir(directory) && !islink(directory) || error("expected an output directory")
    root=joinpath(directory,"plan")
    target=joinpath(directory,"strips.toml")
    !ispath(target) && !islink(target) || error("existing strip comparison")
    v=R._bdd_versions()
    @assert v["tree_verified"]
    BLAS.get_num_threads()==1 && QCLNEGF.FFTW.get_num_threads()==1 || error("BLAS and FFTW threads")
    R._admit_execution_resources(memory_bytes=18*2^30,disk_bytes=256*2^20,directory=directory)
    # Отдельная оценка полной схемы на условном слоте, без её запуска.
    tic=time()
    p=iv50_zero_plan(root;projection="coordinates",interface,measure="M",prepare_history=0,
        cpus=workers,memory_bytes=2^45,disk_bytes=2^47)
    @assert p["passport"]["error_nm"]<=p["passport"]["tolerance_nm"]
    @assert p["configuration"]["rank"]==72 && p["configuration"]["rings"]==23
    @assert p["environment"]["la_storage"]["peak"]<7*2^30
    card=R._equilibrium_card(abspath(joinpath(root,"inputs/v843/case.toml")))
    @assert card.digest==p["input_sha256"]
    point=R._equilibrium_point(card)
    (;chain,thermal,problem)=@time R._equilibrium_operators!(p,point)
    @assert !isnothing(thermal) && problem.r==72 && problem.nk==23 && problem.wk==point.g.wᵏ
    L._bdd_check_geometry(chain,point.g)
    grid=Symbol(p["configuration"]["matsubara_grid"])
    kT,omega=thermal.thermal_energy,thermal.phonon_energy
    op=@time L._matsubara_scattering(problem,omega,kT;grid)
    @assert (op.interface_covariance!==nothing)==(interface=="local_product")
    @assert all(>(0),op.wk) && maximum(op.shifts)==omega
    rule=(;length=n,pad,step=omega/pad,first=-(n÷2),phase=.5,y=0.5,cut=-2kT,tau=kT)
    w=L._field_split_weights(rule,0.,kT,0)
    chain=L._field_centres(chain,point.g)
    basis=L._field_frame(chain)
    @assert isempty(basis.V)
    c=(;w,chain,basis,U=zeros(72),op,kT,problem,edges)
    a=@timed whole(c)
    @show a.time Sys.maxrss()
    GC.gc()
    b=@timed stream(c)
    @show b.time Sys.maxrss()
    same=Dict(key=>a.value.hashes[key]==v for (key,v) in b.value.hashes)
    result=Dict("n"=>n,"pad"=>pad,"tile"=>tile,"tree"=>v["core_git_tree_sha1"],
        "interface"=>interface,"synthetic"=>true,"edges"=>edges,"input"=>card.digest,"hashes"=>a.value.hashes,
        "maxrss"=>Int(Sys.maxrss()),"seconds"=>time()-tic,"whole"=>a.time,"stream"=>b.time,
        "processed"=>n+2pad,"charge"=>isequal(a.value.charge,b.value.charge),
        "flow"=>isequal(a.value.flow,b.value.flow),"same"=>same)
    open(io->TOML.print(io,result;sorted=true),target,"w")
    @assert result["charge"] && result["flow"] && length(same)==12 && all(values(same))
    return result
end
end
