# По одному полному файлу на поле. Кольцо непрерывно, позиция содержит
# все кольца. Чтение возвращает независимый массив даже при повторе.
const _BDD_AREA_NAMES = (:r,:n,:p,:h,:fresh_n,:fresh_p)
_bdd_area_file(name) = name in (:fresh_n,:fresh_p) ? "bdd_$name" : "bdd_used_$name"

function _bdd_area_store(root,shape;previous=false,mixed=false)
    r,c,n,nk,q = shape
    r==c && all(>(0),shape) && 16prod(big,shape)<=typemax(Int) ||
        throw(ArgumentError("invalid BDD area dimensions"))
    bytes = 16prod(shape)
    block = 16r^2*n
    readable = mixed ? (:n,:p,:fresh_n,:fresh_p) : (:fresh_n,:fresh_p)
    names = previous ? readable : _BDD_AREA_NAMES
    written = Dict(name=>fill(previous,nk,q) for name in names)
    path(name) = joinpath(root,_bdd_area_file(name)*".bin")
    if !previous
        for name in names
            file = path(name)
            (ispath(file) || islink(file)) && throw(ArgumentError("existing BDD area file"))
            open(io->truncate(io,bytes),file,"w")
        end
    end
    function locate(name,j,k)
        name in names && j isa Int && 1<=j<=q && k isa Int && 0<=k<=nk ||
            throw(ArgumentError("invalid BDD area block"))
        file = path(name)
        isfile(file) && !islink(file) && filesize(file)==bytes ||
            throw(ArgumentError("malformed BDD area file $name"))
        span = iszero(k) ? (1:nk) : (k:k)
        dims = iszero(k) ? (r,c,n,nk) : (r,c,n)
        offset = ((j-1)*nk+first(span)-1)*block
        return file,dims,offset,view(written[name],span,j)
    end
    function readblock(name,j,k)
        file,dims,offset,seen = locate(name,j,k)
        all(seen) || throw(ArgumentError("incomplete BDD area position"))
        a = open(file) do io
            seek(io,offset)
            read!(io,Array{ComplexF64}(undef,dims))
        end
        all(isfinite,a) || throw(ArgumentError("nonfinite BDD area block"))
        return a
    end
    previous && return readblock
    function put(name,j,k,a)
        file,dims,offset,seen = locate(name,j,k)
        eltype(a)==ComplexF64 && size(a)==dims && all(isfinite,a) ||
            throw(ArgumentError("invalid BDD area values"))
        open(file,"r+") do io
            seek(io,offset)
            write(io,a)==16prod(dims) || error("incomplete BDD area write")
        end
        fill!(seen,true)
        return nothing
    end
    function records()
        files = Dict{String,Any}()
        for name in names
            file,_,_,_ = locate(name,1,0)
            all(written[name]) || throw(ArgumentError("missing BDD area block $name"))
            files[_bdd_area_file(name)] = Dict("sha256"=>_linked_file_digest(file),
                "shape"=>collect(shape),"element"=>"ComplexF64")
        end
        return files
    end
    return (;put,get=readblock,records)
end

function _bdd_area_previous(t,report)
    op,want = t["causal"],report["causal"]
    order,target = get(op,"area_order",0),get(want,"area_order",0)
    for item in (op,want)
        if haskey(item,"area_refine")
            item["area_refine"]===true && get(item,"area_rule","")=="midpoint" &&
                item["mode"]=="neutral" && !haskey(item,"width_mix") &&
                get(item,"area_order",0) in (4,8,12,16,24) ||
                throw(ArgumentError("invalid BDD area refinement"))
        end
        if haskey(item,"width_mix")
            α = item["width_mix"]
            α isa Float64 && 0<α<1 && item["mode"]=="neutral" && order>0 && target>0 ||
                throw(ArgumentError("mixing requires a repeated neutral BDD quadrature"))
        end
    end
    refine=haskey(want,"area_refine")
    if order===0
        refine && throw(ArgumentError("BDD refinement requires previous midpoint quadrature"))
        !haskey(op,"area_order") && !haskey(op,"area_rule") && !haskey(op,"area_stencil") &&
            !haskey(t,"nodes") &&
            (target===0 || want["mode"]=="neutral") ||
            throw(ArgumentError("BDD area starts at neutral centres"))
    else
        if refine
            nodes(n)=_equilibrium_plain(LinkedCore.linked_bdd_causal_nodes(n;area_rule=:midpoint))
            order isa Int && target isa Int && target==2order &&
                isequal(nodes(order),get(t,"nodes",nothing)) && isequal(nodes(target),report["nodes"]) ||
                throw(ArgumentError("expected double BDD midpoint quadrature"))
        end
        (refine || order===target) && op["interpolation"]=="hermite5" && haskey(t,"previous_sha256") &&
            haskey(op,"area_rule")==haskey(op,"area_stencil")==haskey(want,"area_rule")==haskey(want,"area_stencil") &&
            get(op,"area_rule","gauss")==get(want,"area_rule","gauss") &&
            get(op,"area_stencil",5)===get(want,"area_stencil",5) &&
            (refine || isequal(get(t,"nodes",nothing),report["nodes"])) ||
            throw(ArgumentError("changed BDD area quadrature"))
    end
    return order
end
