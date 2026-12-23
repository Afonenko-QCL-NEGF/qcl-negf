# Независимый от порядка обхода колец буфер одного пакета. Для хешей
# полный файл обходится в том же порядке, что при записи _bdd_area_store.
function _bdd_gamma_ring(readblock,r,n,q,k)
    gamma = Matrix{Float64}(undef,r^2,n*q)
    for j in 1:q
        a,b = readblock(:fresh_n,j,k),readblock(:fresh_p,j,k)
        size(a)==size(b)==(r,r,n) || throw(DimensionMismatch("BDD injection ring"))
        dest = reshape(view(gamma,:,j:q:n*q),r,r,n)
        LinkedCore.linked_bdd_pack_width!(dest,a,b)
    end
    return gamma
end

function _bdd_batch_hashes(shape;inputs_only=false)
    r,_,n,k,q = shape
    names = inputs_only ? (:n,:p,:r,:h) : _BDD_AREA_NAMES
    contexts = Dict(name=>SHA.SHA2_256_CTX() for name in names)
    seen = Dict(name=>0 for name in names)
    function add!(name,j,ring,A)
        ring==0 && size(A)==(r,r,n,k) && haskey(seen,name) && j==seen[name]+1 && j<=q ||
            throw(ArgumentError("unexpected BDD batch block"))
        payload = if name===:h
            all(isfinite,A) || throw(ArgumentError("nonfinite upper line"))
            A
        else
            LinkedCore.linked_bdd_pack!(similar(A,Float64),A)
        end
        SHA.update!(contexts[name],reinterpret(UInt8,vec(payload)))
        seen[name]=j
        return nothing
    end
    function finish()
        all(==(q),values(seen)) || throw(ArgumentError("incomplete BDD batch"))
        return Dict(_bdd_area_file(key)=>bytes2hex(SHA.digest!(hash)) for (key,hash) in contexts)
    end
    return (;add!,finish)
end

function _bdd_batch_store(directory,prior,axes,parameters,hashes,anchors;scratch=nothing)
    (;r,n,nk,batch,workers,block) = axes
    (;rule,kT,mu,refine) = parameters
    q = refine ? 24 : 48
    names=(:n,:p,:r,:h)
    function fill_batch!(save!,positions)
        for k in 1:nk
            W = if refine
                path = joinpath(directory,"gamma-24-$k.bin")
                _bdd_width_source(path,r,n*q,anchors[k])
            else
                gamma = _bdd_gamma_ring(prior.get,r,n,q,k)
                _bdd_width_source(gamma,r,n*q)
            end
            injections = refine ? nothing : (name,j)->prior.get(name,j,k)
            X = LinkedCore.linked_bdd_width_batch(W,rule,positions;kT,mu,previous_mu=prior.mu,
                refine,injections,workers,block)
            for key in names,(i,j) in enumerate(positions)
                save!(key,j,k,view(X[key],:,:,:,i))
            end
        end
    end
    isnothing(scratch) || return _bdd_disk_batch(scratch,axes,hashes,fill_batch!)
    data = Dict(key=>Array{ComplexF64}(undef,r,r,n,nk,batch) for key in names)
    current = Ref(1:0)
    function load!(positions)
        function save!(key,j,k,x)
            copyto!(view(data[key],:,:,:,k,j-first(positions)+1),x)
        end
        fill_batch!(save!,positions)
        for (local_j,j) in enumerate(positions),name in names
            hashes.add!(name,j,0,view(data[name],:,:,:,:,local_j))
        end
        current[] = positions
    end
    function readblock(name,j,k)
        haskey(data,name) && k==0 && 1<=j<=48 || throw(ArgumentError("invalid batch read"))
        if !(j in current[])
            j==last(current[])+1 || throw(ArgumentError("skipped batch"))
            load!(j:min(48,j+batch-1))
        end
        # Solver вправе хранить вход до повторного чтения при проверке переноса.
        return data[name][:,:,:,:,j-first(current[])+1]
    end
    return (;get=readblock,put=hashes.add!)
end

# Порядок выдачи полос — позиция, полоса, имя, кольцо, E, j, i.
# Сверяем каждый блок до выдачи квитанции и хешируем оба порядка отдельно.
function _bdd_strip_store(storage,folder,row,axes,tile,stage,observe;output=nothing)
    (;r,n,nk)=axes
    shape=(r,r,n,nk,48)
    names=(:fresh_n,:fresh_p)
    for key in names
        meta=row["mode_files"][_bdd_area_file(key)]
        meta["element"]=="Float64" && meta["shape"]==collect(shape) ||
            throw(ArgumentError("changed reference axes"))
    end
    function reference_path(key)
        name=_bdd_area_file(key)
        file=joinpath(folder,name*".bin")
        meta=row["mode_files"][name]
        isfile(file) && !islink(file) && filesize(file)==8prod(shape) &&
            _linked_file_digest(file)==meta["sha256"] || throw(ArgumentError("changed reference $name"))
        file
    end
    local_pair=!isnothing(output)
    paths=local_pair ? nothing : map(reference_path,names)
    hash=SHA.SHA2_256_CTX()
    count=Ref(0)
    function packed(t,j,rows,k)
        1<=j<=48 && 1<=k<=nk && 1<=first(rows)<=last(rows)<=n ||
            throw(ArgumentError("invalid reference strip"))
        offset=8r^2*(((j-1)*nk+k-1)*n+first(rows)-1)
        return open(paths[t]) do io
            seek(io,offset)
            read!(io,Array{Float64}(undef,r,r,length(rows)))
        end
    end
    function reference(j,rows,k)
        pair=ntuple(2) do t
            a=packed(t,j,rows,k)
            LinkedCore.linked_bdd_unpack!(similar(a,ComplexF64),a)
        end
        return (;n=pair[1],p=pair[2])
    end
    function emit(j,rows,fresh,optical)
        band=mod(count[],cld(n,tile))
        start=1+band*tile
        j==1+count[]÷cld(n,tile) && rows==(start:min(n,start+tile-1)) && j<=48 ||
            throw(ArgumentError("unordered strip"))
        optical.passed || error("BDD optical check failed at $stage $j $rows: $optical")
        for (t,key) in enumerate((:n,:p)), k in 1:nk
            a=view(fresh[key],:,:,:,k)
            bytes=LinkedCore.linked_bdd_pack!(similar(a,Float64),a)
            local_pair || isequal(bytes,packed(t,j,rows,k)) || error("changed packed strip $key $j $rows $k")
            SHA.update!(hash,reinterpret(UInt8,vec(bytes)))
            observe((;stage,j,rows,key,k,optical))
        end
        count[]+=1
    end
    function finish()
        count[]==48cld(n,tile) || error("incomplete strip replay")
        original=local_pair ? output.finish() : Dict{String,String}()
        for (t,name) in enumerate(names)
            key=_bdd_area_file(name)
            digest=local_pair ? original[key] : _linked_file_digest(paths[t])
            digest==row["mode_files"][key]["sha256"] || error("changed strip generation")
            original[key]=digest
        end
        record=Dict("sha256"=>bytes2hex(SHA.digest!(hash)),"count"=>count[],
            "dyson_rows"=>48*(n+2row["rule"]["pad"]))
        return (;original,record)
    end
    local_pair && return (;storage.get,output.capture,output.reference,emit,finish)
    return (;storage.get,reference,emit,finish)
end
