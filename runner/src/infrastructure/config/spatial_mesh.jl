_spatial_face_tolerance(period_nm) = 16eps(Float64) * period_nm

function _required_spatial_interfaces(layer_widths_nm, interfaces_nm)
    !isempty(layer_widths_nm) && all(w -> isfinite(w) && w > 0, layer_widths_nm) ||
        throw(ArgumentError("physical layer widths must be positive finite lengths"))
    layer_faces = [0.; cumsum(layer_widths_nm)]
    tolerance = _spatial_face_tolerance(last(layer_faces))
    required = copy(layer_faces)
    for z in sort(collect(interfaces_nm))
        isfinite(z) && -tolerance <= z <= last(layer_faces) + tolerance ||
            throw(ArgumentError("physical interface $z nm is outside the period"))
        any(face -> abs(face-z) <= tolerance, required) || push!(required, z)
    end
    return sort!(required)
end

_layer_widths_nm(p) = [ustrip(u"nm", layer.d) for layer in p.layers]
function _required_spatial_interfaces(p)
    widths = _layer_widths_nm(p)
    faces = [0.; cumsum(widths)]
    expected = [faces[i] for i in eachindex(p.layers)
        if p.layers[i].Eᶜ != p.layers[mod1(i-1,length(p.layers))].Eᶜ]
    declared = sort(ustrip.(u"nm", p.interfaces))
    tolerance = _spatial_face_tolerance(last(faces))
    length(declared)==length(expected) && all(abs.(declared.-expected) .<= tolerance) &&
        (isempty(expected) || !iszero(first(expected)) || iszero(first(declared))) ||
        throw(ArgumentError("declare each band-edge jump once, including a seam at z=0 when present. Expected $expected nm, got $declared nm"))
    return _required_spatial_interfaces(widths, declared)
end

function _check_spatial_interfaces(faces_nm, required_nm)
    length(faces_nm) >= 2 && all(isfinite, faces_nm) && all(>(0), diff(faces_nm)) ||
        throw(ArgumentError("spatial faces must be finite and strictly increasing"))
    tolerance = _spatial_face_tolerance(last(required_nm))
    abs(first(faces_nm)) <= tolerance && abs(last(faces_nm)-last(required_nm)) <= tolerance ||
        throw(ArgumentError("spatial faces must cover exactly one physical period"))
    previous = 0
    for interface in required_nm
        first_match = searchsortedfirst(faces_nm, interface-tolerance)
        last_match = searchsortedlast(faces_nm, interface+tolerance)
        previous < first_match == last_match <= length(faces_nm) ||
            throw(ArgumentError("physical interface at $interface nm requires one distinct spatial face"))
        previous = first_match
    end
    return nothing
end

function _authored_spatial_faces(p, n)
    layer_faces = [0.; cumsum(_layer_widths_nm(p))]
    isnothing(n.spatial_layer_cells) && return range(0., last(layer_faces); length=n.N_z+1)
    length(n.spatial_layer_cells) == length(p.layers) ||
        throw(ArgumentError("spatial layer counts must match the physical layers"))
    faces = [0.]
    for (i,cells) in enumerate(n.spatial_layer_cells)
        append!(faces, Iterators.drop(range(layer_faces[i], layer_faces[i+1]; length=cells+1), 1))
    end
    return faces
end

function _with_spatial_layer_cells(n, cells)
    parameters = (; (key => getproperty(n,key) for key in fieldnames(NumericalParameters))...)
    return NumericalParameters(; parameters..., spatial_layer_cells=cells)
end

function _fitted_spatial_numerical(p, n, s)
    required = _required_spatial_interfaces(p)
    n.N_z >= length(required)-1 ||
        throw(ArgumentError("$(n.N_z) spatial cells cannot resolve $(length(required)-1) physical intervals"))
    if isdefined(QCLNEGF, :spatial_layer_counts)
        QCLNEGF.spatial_layer_counts(p,n,s)
        return n
    end
    # Core 2baa6f4 supports a cell count per original layer. Keep its uniform
    # arithmetic whenever it already resolves every physical interface.
    original = _authored_spatial_faces(p,n)
    tolerance = _spatial_face_tolerance(last(required))
    if isnothing(n.spatial_layer_cells) && any(z -> abs(z-round(z/step(original))*step(original)) > tolerance, required)
        layer_faces = [0.; cumsum(_layer_widths_nm(p))]
        N = n.N_z
        indices = [0]
        for i in 2:length(layer_faces)
            desired = round(Int, N*layer_faces[i]/last(layer_faces))
            push!(indices, clamp(desired, last(indices)+1, N-(length(layer_faces)-i)))
        end
        n = _with_spatial_layer_cells(n, diff(indices))
    end
    try
        _check_spatial_interfaces(_authored_spatial_faces(p,n), required)
    catch error
        error isa ArgumentError || rethrow()
        throw(ArgumentError("$(error.msg). This Core uses equal-width cells within each layer; choose compatible spatial_layer_cells or use a Core with interior-interface fitting."))
    end
    return n
end

function _spatial_grid_faces_nm(grids, scales)
    # Recover faces from each cell centre to avoid accumulating hundreds of
    # rounding errors in a prefix sum of widths.
    length(grids.x)==length(grids.wˣ)>0 ||
        throw(ArgumentError("spatial centres and widths must have the same nonzero length"))
    scale_nm = scales.L₀_m*1e9
    left = (grids.x .- grids.wˣ./2) .* scale_nm
    right = (grids.x .+ grids.wˣ./2) .* scale_nm
    tolerance = _spatial_face_tolerance(last(right))
    all(>(0), right .- left) && all(abs.(left[2:end] .- right[1:end-1]) .<= tolerance) ||
        throw(ArgumentError("spatial cell edges must be contiguous and have positive widths"))
    return [left; last(right)]
end

function _effective_spatial_mesh(configuration)
    p, n, s = configuration.physical, configuration.numerical, configuration.scales
    faces = _spatial_grid_faces_nm(build_grids(p,n,s), s)
    interfaces = _required_spatial_interfaces(p)
    _check_spatial_interfaces(faces, interfaces)
    return Dict("faces_nm"=>faces, "required_interfaces_nm"=>interfaces)
end

function _check_legacy_spatial_mesh(configuration)
    cells = get(configuration.raw["numerical"], "spatial_layer_cells", nothing)
    original = _with_spatial_layer_cells(configuration.numerical, cells)
    _check_spatial_interfaces(_authored_spatial_faces(configuration.physical,original),
        _required_spatial_interfaces(configuration.physical))
end
