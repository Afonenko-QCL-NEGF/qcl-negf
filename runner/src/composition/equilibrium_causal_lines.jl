# Источник для двух проходов Solver. На диске одно кольцо Γ в порядке
# j + q*(e-1). Поле :h и инжекции свободного шага сюда не входят.
# Формат среза тот же, что в linked_bdd_pack!, без копии полного ComplexF64.
function _bdd_width_source(path,rank,count,expected)
    rank isa Int && rank>0 && count isa Int && count>=2 &&
        isfile(path) && !islink(path) && filesize(path)==8big(rank)^2*count ||
        throw(ArgumentError("invalid packed BDD width ring"))
    packed = read!(path,Matrix{Float64}(undef,rank^2,count))
    _field_digest(packed)==expected && all(isfinite,packed) ||
        throw(ArgumentError("changed packed BDD width ring"))
    return _bdd_width_source(packed,rank,count)
end

function _bdd_width_source(packed::Matrix{Float64},rank,count)
    size(packed)==(rank^2,count) || throw(DimensionMismatch("packed BDD ring"))
    entries = [(i,j) for j in 1:rank for i in 1:j]
    function load!(out,energies,columns)
        for (c,a) in enumerate(columns)
            i,j = entries[a]
            if i==j
                for (e,t) in enumerate(energies)
                    out[e,c] = packed[i,t]
                end
            else
                re = rank+(j-1)*(j-2)+2i-1
                for (e,t) in enumerate(energies)
                    out[e,c] = complex(packed[re,t],packed[re+1,t])
                end
            end
        end
        return nothing
    end
    return (;rank,length=count,read! = load!)
end

# Низкоуровневый контроль для уже проверенного поколения. Вызывающая
# сторона отвечает за связь digest с номером кольца и исходным планом.
function _bdd_width_lines(emit,path,digest,rank,rule,q;refine,workers=1,block=2)
    q isa Int && refine isa Bool && q==(refine ? 24 : 48) &&
        rule.length isa Int && rule.length>0 && isfinite(rule.y) && rule.y>0 ||
        throw(ArgumentError("invalid BDD zero width axes"))
    count = Base.checked_mul(rule.length,q)
    source = _bdd_width_source(path,rank,count,digest)
    return LinkedCore.linked_bdd_width_lines(emit,source,q*rule.y;refine,workers,block,
        limiter=:continuous,area_stencil=7)
end
