# julia --startup-file=no -O0 scan.jl (запуск из корня приложения)
const outdir=@__DIR__
const out=open(joinpath(outdir,"arguments.tsv"),"w")
const graph=open(joinpath(outdir,"calls.tsv"),"w")
const exports=open(joinpath(outdir,"public.tsv"),"w")
const fields=open(joinpath(outdir,"fields.tsv"),"w")
const files=open(joinpath(outdir,"files.tsv"),"w")
const assignments=open(joinpath(outdir,"overrides.tsv"),"w")
function checkover(expr,kw,path,line,owner)
    expr isa Expr || return
    a=expr.args
    expr.head in (:function,:->) && return
    if expr.head in (:(=),:kw) && length(a)==2 && a[1] isa Symbol && a[1] in kw
        r = sprint(show,a[2],context=:limit=>true)
        if !occursin(string(a[1]),r)
            row(assignments,path,line,owner,expr.head,a[1],replace(first(r,90),'\n'=>" ",'\t'=>" "))
        end
    end
    for z in a
        z isa LineNumberNode && (line=z.line)
        checkover(z,kw,path,line,owner)
    end
end
const roots=("runner/src",".build/next/QCLNEGF.jl/src")
row(io,args...)=println(io,join(args,'\t'))
function head(x)
    while x isa Expr && x.head in (:where,:(::),:curly,:kw,:(...),:(=))
        x=x.args[1]
    end
    x
end
function nameofexpr(x)
    x=head(x)
    x isa Symbol && return x
    x isa QuoteNode && return x.value
    x isa Expr && x.head===:. && return nameofexpr(x.args[end])
    return Symbol("?")
end
function readexpr!(x,refs,calls,guard=false)
    if x isa Symbol
        w=get!(refs,x,zeros(Int,2)); w[1+guard]+=1
    end
    x isa Expr || return
    a=x.args
    if x.head in (:kw,:(=)) && length(a)==2 && a[1] isa Symbol
        readexpr!(a[2],refs,calls,guard)
        return
    end
    if x.head===:call && !isempty(a)
        fname=nameofexpr(a[1])
        guard |= fname in (:throw,:error,:ArgumentError,:DimensionMismatch,:BoundsError)
        push!(calls,fname)
    elseif x.head in (:||,:&&) && length(a)==2
        y=a[end]
        if y isa Expr && y.head===:call && nameofexpr(y.args[1]) in (:throw,:error)
            guard=true
        end
    end
    for z in a
        readexpr!(z,refs,calls,guard)
    end
end
function checkfn(sig,body,path,line,owner)
    sig=head(sig)
    sig isa Expr && sig.head===:call || return
    name=nameofexpr(first(sig.args))
    fn=owner=="" ? string(name) : owner*"/"*string(name)
    refs=Dict{Symbol,Vector{Int}}()
    calls=Set{Symbol}()
    readexpr!(body,refs,calls)
    params=Tuple{Symbol,String}[]
    function take(z,kind)
        if z isa Expr && z.head==:parameters
            for b in z.args
                take(b,"kw")
            end
        else
            z isa Expr && z.head==:(::) && length(z.args)==1 && return
            a=head(z)
            if a isa Symbol && !startswith(string(a),"_")
                d=z isa Expr && z.head in (:kw,:(=))
                if d
                    readexpr!(z.args[2],refs,calls)
                end
                push!(params,(a,kind*(d ? "d" : "")))
            end
        end
    end
    for z in sig.args[2:end]
        take(z,"pos")
    end
    checkover(body,Set(a for (a,k) in params if k!="pos"),path,line,fn)
    for (a,k) in params
        row(out,path,line,fn,k,a,get(refs,a,[0,0])...)
    end
    row(graph,path,line,fn,join(sort!(string.(collect(calls)))," "))
    walk(body,path,line,fn)
end
function walk(x,path,ln,owner="")
    x isa Expr || return
    h=x.head
    h in (:error,:incomplete) && error("parse issue at $path $ln")
    if h in (:export,:public)
        for k in x.args
            row(exports,path,ln,h,nameofexpr(k))
        end
    elseif h==:struct
        st=string(nameofexpr(x.args[2]))
        for z in x.args[3].args
            z isa LineNumberNode && (ln=z.line)
            z isa Expr && z.head in (:(::),:(=)) && head(z) isa Symbol &&
                row(fields,path,ln,st,head(z))
        end
    elseif h==:function && length(x.args)==2
        return checkfn(x.args...,path,ln,owner)
    elseif h==:(=) && length(x.args)==2 && head(x.args[1]) isa Expr && head(x.args[1]).head==:call
        return checkfn(x.args...,path,ln,owner)
    end
    for z in x.args
        z isa LineNumberNode && (ln=z.line)
        walk(z,path,ln,owner)
    end
end
for base in roots
    for (dir,_,names) in walkdir(base), name in sort(names)
        endswith(name,".jl") || continue
        path=joinpath(dir,name)
        src=read(path,String)
        walk(Meta.parseall(src;filename=path),path,1)
        row(files,path,count(==('\n'),src))
    end
end
foreach(close,(out,graph,exports,fields,files,assignments))
