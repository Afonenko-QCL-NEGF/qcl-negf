# По одному полному файлу на поле. Кольцо непрерывно, позиция содержит
# все кольца. Чтение возвращает независимый массив даже при повторе.
const _BDD_AREA_NAMES = (:r,:n,:p,:h,:fresh_n,:fresh_p)
_bdd_area_file(name) = name in (:fresh_n,:fresh_p) ? "bdd_$name" : "bdd_used_$name"

function _bdd_area_store(root,shape;previous=false,mixed=false,packed::Bool=false,used_only=false)
    r,c,n,nk,q = shape
    r==c && all(>(0),shape) && 16prod(big,shape)<=typemax(Int) ||
        throw(ArgumentError("invalid BDD area dimensions"))
    compact(name) = packed && name!==:h
    element(name) = compact(name) ? Float64 : ComplexF64
    bytes(name) = sizeof(element(name))*prod(shape)
    block(name) = sizeof(element(name))*r^2*n
    # В памяти одновременно хранится только один упакованный участок.
    scratch = packed ? Array{Float64}(undef,r,c,min(n,64)) : nothing
    function transfer!(io,a,writing)
        x = reshape(a,r,c,:)
        # При чтении всех колец число строк может превышать n.
        rows = size(scratch,3)
        for start in 1:rows:size(x,3)
            stop=min(size(x,3),start+rows-1)
            part=view(x,:,:,start:stop)
            buffer=view(scratch,:,:,1:stop-start+1)
            if writing
                LinkedCore.linked_bdd_pack!(buffer,part)
                write(io,buffer)==sizeof(Float64)*length(part) || error("incomplete packed write")
            else
                read!(io,buffer)
                LinkedCore.linked_bdd_unpack!(part,buffer)
            end
        end
        return a
    end
    readable = mixed ? (:n,:p,:fresh_n,:fresh_p) : (:fresh_n,:fresh_p)
    used_only && (!previous || mixed) && throw(ArgumentError("BDD used blocks are read-only"))
    names = used_only ? (:n,:p,:r,:h) : previous ? readable : _BDD_AREA_NAMES
    written = Dict(name=>fill(previous,nk,q) for name in names)
    # На QC расширение сразу до полной длины может приводить к записи
    # нулей по всему файлу до первой позиции. Отслеживаем конец записи
    # отдельно от карты покрытия, так как кольца приходят и не по порядку.
    extent = Dict(name=>(previous ? bytes(name) : 0) for name in names)
    path(name) = joinpath(root,_bdd_area_file(name)*".bin")
    if !previous
        for name in names
            file = path(name)
            (ispath(file) || islink(file)) && throw(ArgumentError("existing BDD area file"))
            touch(file)
        end
    end
    function locate(name,j,k)
        name in names && j isa Int && 1<=j<=q && k isa Int && 0<=k<=nk ||
            throw(ArgumentError("invalid BDD area block"))
        file = path(name)
        isfile(file) && !islink(file) && filesize(file)==extent[name] ||
            throw(ArgumentError("malformed BDD area file $name"))
        span = iszero(k) ? (1:nk) : (k:k)
        dims = iszero(k) ? (r,c,n,nk) : (r,c,n)
        offset = ((j-1)*nk+first(span)-1)*block(name)
        return file,dims,offset,view(written[name],span,j)
    end
    function readblock(name,j,k)
        file,dims,offset,seen = locate(name,j,k)
        all(seen) || throw(ArgumentError("incomplete BDD area position"))
        a = open(file) do io
            seek(io,offset)
            dest = Array{ComplexF64}(undef,dims)
            compact(name) ? transfer!(io,dest,false) : read!(io,dest)
        end
        all(isfinite,a) || throw(ArgumentError("nonfinite BDD area block"))
        return a
    end
    previous && return readblock
    function put(name,j,k,a)
        file,dims,offset,seen = locate(name,j,k)
        eltype(a)==ComplexF64 && size(a)==dims && all(isfinite,a) ||
            throw(ArgumentError("invalid BDD area values"))
        fill!(seen,false)
        open(file,"r+") do io
            seek(io,offset)
            if compact(name)
                transfer!(io,a,true)
            else
                write(io,a)==16prod(dims) || error("incomplete BDD area write")
            end
        end
        lastbyte = max(extent[name],offset+sizeof(element(name))*length(a))
        filesize(file)==lastbyte || error("incomplete BDD area block on disk")
        extent[name]=lastbyte
        fill!(seen,true)
        return nothing
    end
    function records()
        files = Dict{String,Any}()
        for name in names
            file,_,_,_ = locate(name,1,0)
            extent[name]==bytes(name) && all(written[name]) ||
                throw(ArgumentError("missing BDD area block $name"))
            files[_bdd_area_file(name)] = Dict("sha256"=>_linked_file_digest(file),
                "shape"=>collect(shape),"element"=>string(element(name)))
        end
        return files
    end
    return (;put,get=readblock,records)
end

function _bdd_area_previous(t,report)
    op,want = t["causal"],report["causal"]
    order,target = get(op,"area_order",0),get(want,"area_order",0)
    for item in (op,want)
        prepare_metric=_bdd_width_metric(item)
        if haskey(item,"prepare_steps") || haskey(item,"prepare_history")
            get(item,"area_rule","")=="midpoint" && item["mode"]=="neutral" &&
                order>0 && !haskey(item,"width_mix") && !haskey(item,"area_refine") ||
                throw(ArgumentError("preparation requires repeated neutral BDD midpoint quadrature"))
            _bdd_width_control(get(item,"prepare_steps",nothing),get(item,"prepare_history",nothing),
                get(item,"area_order",0),:midpoint;prepare_metric)
            item["prepare_steps"]>0 || throw(ArgumentError("unexpected disabled BDD preparation"))
        end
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
