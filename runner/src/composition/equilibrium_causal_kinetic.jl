# Память одной рабочей позиции и сохранённых векторов на общей мере.
# Связность активных фононов до сборки неизвестна. Для исходной полосы,
# смещений и LU используем наибольшую полуширину nk*n-1.
function _bdd_kinetic_storage(n,pad,k,z,r,groups,shift,positions,threads)
    count = big(n)*k
    full = n+2pad
    depth = fld(n-1,shift)
    vertices = z*(z+1)÷2+z
    band = 8count*(4count-1)
    # Три столбца в базисе и в вершинах рассеяния, веса соседей,
    # источники и функции Грина в исходных и масштабированных единицах.
    columns = 8full*k*(6r^2+6vertices+3+2depth)+8vertices*k^2*groups
    work = 8threads*(depth+2count+6vertices+8z^2)
    positions_live = 8positions*(24count+4z*k+64z)
    log = 8192+positions*(32count+4096)
    buffers = band+columns+work+positions_live+8count*(20r^2+32)+2log
    return (;kinetic_band=band,kinetic_buffers=buffers,kinetic_log=log)
end

function _bdd_kinetic_row(row,j,n,shift)
    fields = ("direct","distance","before","raw_n","raw_p","raw_width",
        "delta_n","delta_p","delta_width","lambda","lambda_x","lambda_z","original",
        "defect","raw_x","raw_z")
    integers = ("j","active","frozen","band","bytes","groups")
    row isa AbstractDict && length(row)==length(fields)+length(integers)+1 &&
        all(k->get(row,k,nothing) isa Float64 && isfinite(row[k]),fields) &&
        all(k->get(row,k,nothing) isa Int,integers) &&
        all(k->k=="direct" || k=="before" || row[k]>=0.,fields) &&
        row["before"]>=-1.e-10 && row["j"]==j && 0<=row["frozen"]<=row["active"]<=n &&
        0<row["band"]<n && 0<row["groups"]<=abs(shift) &&
        maximum(k->row[k],("delta_width","lambda","lambda_x","lambda_z"))<=1.e-10 &&
        maximum(k->row[k],("original","defect","raw_x","raw_z"))<=1.e-6 ||
        throw(ArgumentError("invalid BDD kinetic position $j"))
    b = big(row["band"])
    row["bytes"]==8*((5b+3)*n-b*(b+1)) ||
        throw(ArgumentError("invalid BDD kinetic band $j"))
    x = get(row,"x",nothing)
    x isa AbstractVector && length(x)==n &&
        all(v->v isa Float64 && isfinite(v) && abs(v)<=1. + 1.e-10,x) ||
        throw(ArgumentError("invalid BDD kinetic direction $j"))
    return nothing
end

function _bdd_kinetic_report(t)
    op = t["causal"]
    tr = get(t,"transfer",nothing)
    op["prepare_kinetic"]===true && op["mode"]=="driven" &&
        get(op,"drive_boundary",nothing)=="shared_paired" && get(op,"verify_transfer",false)===true &&
        tr isa AbstractDict && get(tr,"correction",false)===true &&
        get(tr,"stride",nothing)===op["drive_shift"] && !iszero(op["drive_shift"]) &&
        haskey(tr,"kinetic") && !haskey(tr,"charge") ||
        throw(ArgumentError("missing BDD kinetic preparation"))
    q = tr["kinetic"]
    nodes = t["nodes"]
    fields = ("before","H","rP","rhs","signed","max_trace","wn","wp","width",
        "target","direct","free","alpha","distance")
    q isa AbstractDict && length(q)==length(fields)+1 &&
        all(k->get(q,k,nothing) isa Float64 && isfinite(q[k]),fields) &&
        all(k->q[k]>=0,("rP","rhs","max_trace","wn","wp","width","distance")) &&
        0. <=q["free"]<=1. && q["before"]>=-1. - 1.e-10 && q["target"]==-q["before"] &&
        abs(q["direct"]-q["target"])<=1.e-10 && abs(t["metrics"]["I"]-1.)<=1.e-10 &&
        get(q,"positions",nothing) isa AbstractVector && length(q["positions"])==length(nodes)>0 ||
        throw(ArgumentError("invalid BDD kinetic response"))
    n = Base.checked_mul(t["rule"]["length"],t["configuration"]["rings"])
    rows = q["positions"]
    for (j,row) in enumerate(rows)
        _bdd_kinetic_row(row,j,n,op["drive_shift"])
    end
    total(k) = sum(a["weight"]*b[k] for (a,b) in zip(nodes,rows))
    abs(total("before")-1. - q["before"])<=1.e-10 && abs(total("direct")-q["direct"])<=1.e-10 &&
        total("distance")==q["distance"] && q["width"]==maximum(a->a["raw_width"],rows) &&
        q["wn"]==maximum(a->a["raw_n"],rows) &&
        q["wp"]==maximum(a->a["raw_p"],rows) ||
        throw(ArgumentError("inconsistent BDD kinetic preparation"))
    return true
end
