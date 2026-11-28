"""
    scientific_variant_grid(baseline, axes...; comparison_kind="representation")

Build controlled variants from ordered pairs of dotted configuration paths
and labeled values. Baseline maps each changed path to its declared value.
Variants contain only changes, so every controlled path differs from baseline.
"""
function scientific_variant_grid(baseline::AbstractDict, axes::Pair...;
        comparison_kind="representation")
    isempty(axes) && throw(ArgumentError("scientific variant grid requires an axis"))
    paths = String.(first.(axes))
    allunique(paths) && all(haskey(baseline,path) for path in paths) ||
        throw(ArgumentError("variant axes must be distinct baseline paths"))
    parts = split.(paths,'.')
    all(path -> all(!isempty,path), parts) ||
        throw(ArgumentError("variant paths must have nonempty components"))
    for (i, path) in enumerate(paths), (j, other) in enumerate(paths)
        i != j && startswith(other,path * ".") &&
            throw(ArgumentError("variant axes cannot overlap"))
    end
    values_by_axis = last.(axes)
    all(!isempty,values_by_axis) || throw(ArgumentError("variant axes must have values"))
    return vec(map(Iterators.product(values_by_axis...)) do coordinates
        overrides = Dict{String,Any}()
        controlled = String[]
        for (path, keys, (_,value)) in zip(paths,parts,coordinates)
            isequal(value,baseline[path]) && continue
            parent = overrides
            for key in keys[1:end-1]
                parent = get!(Dict{String,Any},parent,key)
            end
            parent[last(keys)] = value
            push!(controlled,path)
        end
        Dict(
            "id"=>join(first.(coordinates),"-"),
            "overrides"=>overrides,
            "controlled_paths"=>controlled,
            "comparison_kind"=>comparison_kind,
        )
    end)
end
