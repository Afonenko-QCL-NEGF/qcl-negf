# Только одна новая позиция на диске. Проверяем каждую записанную полосу
# при закрытии позиции. Обычные хеши файлов считаем в порядке (j,k,E),
# независимо от того, как по энергиям разбит проход Solver.
function _bdd_fresh_position(io,axes,tile;positions=1:48)
    (;r,n,nk)=axes
    0<tile<n && !isempty(positions) && positions isa UnitRange{Int} &&
        1<=first(positions)<=last(positions)<=48 && iszero(filesize(io)) ||
        throw(ArgumentError("invalid BDD output store"))
    offset(t,k,i)=8r^2*((t-1)*nk*n+(k-1)*n+i-1)
    current=Ref(first(positions))
    next=Ref(1)
    finished=Ref(false)
    digests=Array{Vector{UInt8}}(undef,2,nk,cld(n,tile))
    contexts=ntuple(_->SHA.SHA2_256_CTX(),2)
    function packed(t,rows,k)
        seek(io,offset(t,k,first(rows)))
        return read!(io,Array{Float64}(undef,r,r,length(rows)))
    end
    function seal!()
        next[]==n+1 && filesize(io)==16r^2*n*nk || throw(ArgumentError("incomplete BDD position"))
        for t in 1:2, k in 1:nk, (b,i) in enumerate(1:tile:n)
            data=packed(t,i:min(n,i+tile-1),k)
            bytes=reinterpret(UInt8,vec(data))
            SHA.sha256(bytes)==digests[t,k,b] || throw(ArgumentError("changed BDD output strip"))
            SHA.update!(contexts[t],bytes)
        end
    end
    function capture(j,rows,fresh)
        !finished[] && j in positions && (j==current[] || j==current[]+1) ||
            throw(ArgumentError("unexpected BDD output position"))
        if j!=current[]
            seal!()
            current[]=j
            next[]=1
        end
        i=next[]
        i<=n && rows==(i:min(n,i+tile-1)) || throw(ArgumentError("unexpected BDD output strip"))
        for (t,key) in enumerate((:n,:p))
            A=fresh[key]
            size(A)==(r,r,length(rows),nk) || throw(DimensionMismatch("BDD output strip"))
            for k in 1:nk
                x=view(A,:,:,:,k)
                data=LinkedCore.linked_bdd_pack!(similar(x,Float64),x)
                digests[t,k,cld(i,tile)]=SHA.sha256(reinterpret(UInt8,vec(data)))
                seek(io,offset(t,k,i))
                write(io,data)==sizeof(data) || error("incomplete BDD output write")
            end
        end
        flush(io)
        next[]=last(rows)+1
        return nothing
    end
    function reference(j,rows,k)
        !finished[] && j==current[] && 1<=k<=nk && rows isa UnitRange{Int} &&
            1<=first(rows)<=last(rows)<next[] || throw(ArgumentError("unavailable BDD output strip"))
        pair=ntuple(2) do t
            a=packed(t,rows,k)
            LinkedCore.linked_bdd_unpack!(similar(a,ComplexF64),a)
        end
        return (;n=pair[1],p=pair[2])
    end
    function finish()
        !finished[] && current[]==last(positions) || throw(ArgumentError("incomplete BDD output"))
        seal!()
        finished[]=true
        return Dict(key=>bytes2hex(SHA.digest!(ctx))
            for (key,ctx) in zip(("bdd_fresh_n","bdd_fresh_p"),contexts))
    end
    return (;capture,reference,finish)
end
