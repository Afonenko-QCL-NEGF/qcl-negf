# Одноразовый файл принадлежит вызывающему mktemp. Хранится только текущий
# пакет. Индекс и контрольные суммы намеренно не служат точкой рестарта.
function _bdd_disk_batch(io,axes,hashes,fill_batch!)
    (;r,n,nk,batch)=axes
    names=(:n,:p,:r,:h)
    current=Ref(1:0)
    seals=Dict{Tuple{Symbol,Int,Int},Vector{UInt8}}()
    seen=Set{Tuple{Symbol,Int}}()
    ring=8r^2*n
    function locate(key,j,k,positions)
        index=findfirst(==(key),names)
        !isnothing(index) && j in positions && 1<=k<=nk ||
            throw(ArgumentError("invalid BDD scratch offset"))
        base=5nk*(j-first(positions))+(index-1)*nk
        return ring*(base+(key===:h ? 2 : 1)*(k-1))
    end
    function load!(positions)
        length(seen)==4length(current[]) || throw(ArgumentError("unread BDD scratch input"))
        empty!(seen)
        empty!(seals)
        truncate(io,0)
        function save!(key,j,k,x)
            offset=locate(key,j,k,positions)
            !haskey(seals,(key,j,k)) && size(x)==(r,r,n) && eltype(x)===ComplexF64 ||
                throw(ArgumentError("invalid BDD scratch ring"))
            payload=if key===:h
                all(isfinite,x) || throw(ArgumentError("nonfinite upper line"))
                Array(x)
            else
                LinkedCore.linked_bdd_pack!(similar(x,Float64),x)
            end
            bytes=reinterpret(UInt8,vec(payload))
            seek(io,offset)
            write(io,bytes)==length(bytes) || error("short BDD scratch write")
            seals[key,j,k]=SHA.sha256(bytes)
        end
        fill_batch!(save!,positions)
        flush(io)
        length(seals)==4nk*length(positions) && filesize(io)==5ring*nk*length(positions) ||
            throw(ArgumentError("incomplete BDD scratch batch"))
        current[]=positions
    end
    function readblock(key,j,k)
        key in names && 1<=j<=48 && k==0 || throw(ArgumentError("invalid BDD scratch read"))
        if !(j in current[])
            j==last(current[])+1 || throw(ArgumentError("skipped BDD scratch batch"))
            load!(j:min(j+batch-1,48))
        end
        y=Array{ComplexF64}(undef,r,r,n,nk)
        buf=Array{key===:h ? ComplexF64 : Float64}(undef,r,r,n)
        for t in 1:nk
            seek(io,locate(key,j,t,current[]))
            read!(io,buf)
            SHA.sha256(reinterpret(UInt8,vec(buf)))==seals[key,j,t] ||
                throw(ArgumentError("changed BDD scratch ring"))
            dest=view(y,:,:,:,t)
            key===:h ? copyto!(dest,buf) : LinkedCore.linked_bdd_unpack!(dest,buf)
        end
        if !((key,j) in seen)
            hashes.add!(key,j,0,y)
            push!(seen,(key,j))
        end
        return y
    end
    return (;get=readblock,put=hashes.add!)
end
