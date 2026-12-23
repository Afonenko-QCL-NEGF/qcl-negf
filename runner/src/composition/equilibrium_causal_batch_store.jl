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

function _bdd_batch_hashes(shape)
    r,_,n,k,q = shape
    contexts = Dict(name=>SHA.SHA2_256_CTX() for name in _BDD_AREA_NAMES)
    seen = Dict(name=>0 for name in _BDD_AREA_NAMES)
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

function _bdd_batch_store(directory,prior,axes,parameters,hashes,anchors)
    (;r,n,nk,batch,workers,block) = axes
    (;rule,kT,mu,refine) = parameters
    q = refine ? 24 : 48
    data = Dict(key=>Array{ComplexF64}(undef,r,r,n,nk,batch) for key in (:n,:p,:r,:h))
    current = Ref(1:0)
    function load!(positions)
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
            for key in keys(data)
                @views data[key][:,:,:,k,1:length(positions)] .= X[key]
            end
        end
        for (local_j,j) in enumerate(positions),name in keys(data)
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
