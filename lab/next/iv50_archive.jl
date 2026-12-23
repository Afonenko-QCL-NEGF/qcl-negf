"""Независимое чтение архива iv50_archive.py. В памяти только текущее кольцо."""
module IV50Archive

using SHA, TOML, Zlib_jll

function frame(io,count)
    size=read(io,UInt64)
    0<size<=16count+64 || throw(ArgumentError("pair frame size"))
    data=read!(io,Vector{UInt8}(undef,Int(size)))
    bytes=Vector{UInt8}(undef,8count)
    n=Ref{Culong}(length(bytes))
    ret=ccall((:uncompress,Zlib_jll.libz),Cint,
              (Ptr{UInt8},Ref{Culong},Ptr{UInt8},Culong),bytes,n,data,length(data))
    ret==0 && n[]==length(bytes) || throw(ArgumentError("pair frame contents"))
    return reinterpret(UInt64,vec(permutedims(reshape(bytes,count,8))))
end

function decode(io,offset,position_start,r,n)
    seek(io,position_start)
    f=read!(io,Vector{Float64}(undef,n))
    mask=read!(io,Vector{UInt8}(undef,n))
    all(x->0<=x<=1,f) && all(x->x<=1,mask) || throw(ArgumentError("pair predictor"))
    seek(io,offset)
    x,z=frame(io,r*r*n),frame(io,r*r*n)
    for i in eachindex(x)
        e=cld(i,r*r)
        y=xor(z[i],reinterpret(UInt64,reinterpret(Float64,x[i])*f[e]))
        if iszero(mask[e])
            z[i]=x[i]
            x[i]=y
        else
            z[i]=y
        end
    end
    pair=map((x,z)) do values
        a=reshape(reinterpret(Float64,values),r,r,n)
        all(isfinite,a) || throw(ArgumentError("nonfinite pair"))
        a
    end
    return pair
end

digest(a)=bytes2hex(sha256(reinterpret(UInt8,vec(a))))

"""Сверить сводку и оба поля. Возвращённая функция читает (позиция, кольцо) с единицы."""
function reader(path,checksum,summary,expected)
    Base.ENDIAN_BOM==0x04030201 || throw(ArgumentError("little endian required"))
    raw=read(summary)
    bytes2hex(sha256(raw))==expected || throw(ArgumentError("different source"))
    t=TOML.parse(String(raw))
    r,n,k=t["configuration"]["rank"],t["rule"]["length"],t["configuration"]["rings"]
    q=length(t["nodes"])
    t["mode_endian"]=="little" && t["process"]=="completed" &&
        t["causal"]["area_format"]=="hermitian-v1" &&
        q==2*t["causal"]["area_order"] && all(i->i isa Int && i>0,(r,n,k,q)) &&
        16big(r)*r*n*k*q<=typemax(Int) || throw(ArgumentError("incompatible generation"))
    fields=map(("bdd_fresh_n","bdd_fresh_p")) do name
        meta=t["mode_files"][name]
        meta["shape"]==[r,r,n,k,q] && meta["element"]=="Float64" ||
            throw(ArgumentError("changed axes"))
        meta["sha256"]
    end
    file=abspath(path)
    !islink(file) && bytes2hex(open(sha256,file))==checksum || throw(ArgumentError("archive SHA"))
    starts=Vector{Int64}(undef,q)
    offsets=Matrix{Int64}(undef,k,q)
    digests=Matrix{Tuple{String,String}}(undef,k,q)
    contexts=SHA.SHA2_256_CTX(),SHA.SHA2_256_CTX()
    open(file) do io
        header=[codeunits("QCL-pair-1\0");hex2bytes(expected)]
        read(io,length(header))==header || throw(ArgumentError("different archive generation"))
        for j in 1:q
            starts[j]=position(io)
            skip(io,9n)
            for ring in 1:k
                offsets[ring,j]=position(io)
                pair=decode(io,offsets[ring,j],starts[j],r,n)
                digests[ring,j]=map(digest,pair)
                for (ctx,a) in zip(contexts,pair)
                    SHA.update!(ctx,reinterpret(UInt8,vec(a)))
                end
            end
        end
        eof(io) || throw(ArgumentError("trailing bytes"))
    end
    map(c->bytes2hex(SHA.digest!(c)),contexts)==fields || throw(ArgumentError("pair SHA"))
    function getpair(j,ring)
        j isa Int && ring isa Int && 1<=j<=q && 1<=ring<=k || throw(ArgumentError("pair indices"))
        pair=open(io->decode(io,offsets[ring,j],starts[j],r,n),file)
        map(digest,pair)==digests[ring,j] || throw(ArgumentError("changed ring"))
        return pair
    end
    return getpair
end

end
