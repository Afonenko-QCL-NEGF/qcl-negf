# Нулевая проверка имеет собственную траекторию. Ссылку на исходный
# summary устанавливаем до первого шага, незавершённый журнал сохраняем.
function _bdd_charge_writer(directory,summary,role,mu,nz,nk)
    Base.ENDIAN_BOM==0x04030201 || throw(ArgumentError("BDD charge requires little-endian arrays"))
    role in ("primary","replay") || throw(ArgumentError("unexpected charge trajectory"))
    mkdir(directory)
    journal = Dict{String,Any}[]
    source = _linked_file_digest(summary)
    function publish(status,reason)
        report = _equilibrium_plain((;schema="bdd-charge-v1",role,mu,nz,nk,source,
            status,reason,journal,implementation=_linked_package_identity()))
        _equilibrium_publish(directory,report,"report.toml")
    end
    publish(:unresolved,:interrupted)
    function binary(name,arrays)
        path = joinpath(directory,name)
        ispath(path) && error("repeated charge measurement")
        open(path,"w") do io
            for x in arrays
                write(io,x)==sizeof(x) || error("incomplete charge measurement")
            end
        end
        return _linked_file_digest(path)
    end
    pending = Ref{Union{Nothing,String}}(nothing)
    function spectrum(q)
        q.step==length(journal) && isnothing(pending[]) || error("out of order charge spectrum")
        pending[] = binary("spectral-$(q.step).bin",(q.G,q.L,q.P,q.A))
    end
    function measure(a)
        return (;a.status,a.reason,a.number,a.profile_L1,a.gauss.r_P,a.gauss.neutrality,
            a.gauss.mean,a.smooth,a.cubic_L1,a.linear_L1,a.least,a.lost,a.negative,
            a.reduced,a.sum_error,a.sigma,a.phase,a.order,delta_U=get(a,:delta_U,-1.))
    end
    function observe_step(row)
        row.step==length(journal) && !isnothing(pending[]) || error("missing charge spectrum")
        (;raw,cell,step,applied,reason) = row
        hasproperty(cell.charge,:first) || return
        a,b = cell.charge.first,cell.charge.second
        (;T,D,I,FA) = raw.integrals
        extra = applied ? (row.original,row.update) : ()
        digest = binary("$step.bin",(a.by_ring,b.by_ring,T,D,I,FA,cell.potential,extra...))
        profile = applied ? row.poisson_profile : nothing
        push!(journal,_equilibrium_plain((;step,applied,reason,raw.amount,sha256=digest,
            spectral_sha256=pending[],first=measure(a),second=measure(b),
            poisson_profile=profile,cell.guard,cell.minimum_psd,cell.jump_error)))
        pending[] = nothing
        publish(:unresolved,:interrupted)
    end
    function finish(trial)
        _linked_file_digest(summary)==source || throw(ArgumentError("changed charge source"))
        trial.status!==:conditional || length(journal)==6 || error("incomplete charge feedback")
        publish(trial.status,trial.reason)
    end
    return (;spectrum,observe_step,finish)
end
