using QCLNEGF.LinkedTransport: regrid_linked_energy, restrict_linked_radial

const _LINKED_RESTART_SCHEMA = "qcl-negf-linked-restart/v1"
const _LINKED_RESTART_ARRAYS = ("energy", "energy_weights", "radial_weights", "next")

_linked_package_identity() = Dict("core"=>_package_source_identity(QCLNEGF),
    "runner"=>_package_source_identity(@__MODULE__))

function _linked_axis_units(p,identity)
    units = Dict{String,Any}("energy_scale_eV"=>p.energy_scale_eV)
    for key in ("length_scale_nm","energy_reference_eV","energy_axis","radial_measure",
            "lo_temperature_K","lo_phonon_energy_eV","lo_displacement","lo_bose","lo_enabled")
        haskey(identity,key) && (units[key]=identity[key])
    end
    return units
end

function _linked_state_digest(payload, arrays)
    context = SHA.SHA2_256_CTX()
    SHA.update!(context,codeunits(payload))
    SHA.update!(context,UInt8[0])
    for values in arrays
        SHA.update!(context,reinterpret(UInt8,vec(values)))
    end
    return bytes2hex(SHA.digest!(context))
end

function _write_linked_restart(path, original, p, next, step, recipe;
        producer_core=_package_revision(QCLNEGF),producer_runner=_package_revision(@__MODULE__),
        source_identity=_linked_package_identity(),
        radial_history=[],radial_nodes=original.radial_nodes,spatial_history=[],strict_build=nothing,
        layer_passport_sha=nothing,required_spatial_faces=nothing)
    _require_linked_archive_model(original.problem)
    _require_linked_archive_model(p)
    _check_linked_archive_model(recipe)
    arrays = (p.en,p.we,p.wk,next)
    binding = Dict(
        "schema"=>_LINKED_RESTART_SCHEMA, "input_id"=>original.identity["id"],
        "step"=>step, "recipe"=>recipe, "taper_edges"=>[first(p.support),last(p.support)],
        "representation"=>"affine-causal-source/finite-volume-LO",
        "julia_next_order"=>["packed_hermitian","kinetic_component","energy","ring","channel"],
        "channels"=>string.(collect(COLLISION_CHANNELS)),
        "kinetic_components"=>["lesser","greater"],
        "current_cuts_nm"=>original.current_midpoints,
        "axis_units"=>_linked_axis_units(p,original.identity),
        "producer"=>Dict("core"=>producer_core, "runner"=>producer_runner),
        "source_identity"=>source_identity,
    )
    if !isnothing(radial_nodes)
        binding["radial_nodes_per_nm"] = radial_nodes
    end
    isempty(radial_history) || (binding["radial_history"] = radial_history)
    isempty(spatial_history) || (binding["spatial_history"] = spatial_history)
    if !isnothing(original.spatial)
        binding["physical_model_id"] = original.spatial.model
        binding["spatial_faces_nm"] = original.spatial.faces
        binding["heterointerfaces_nm"] = original.spatial.interfaces
    end
    isnothing(strict_build) || (binding["strict_build_json"] = sprint(_light_json,strict_build))
    isnothing(layer_passport_sha) || (binding["layer_passport_sha256"] = layer_passport_sha)
    isnothing(required_spatial_faces) || (binding["required_spatial_faces_nm"] = required_spatial_faces)
    payload = sprint(io->TOML.print(io,binding;sorted=true))
    digest = _linked_state_digest(payload,arrays)
    target = abspath(path)
    mkpath(dirname(target))
    temporary,stream = mktemp(dirname(target))
    close(stream)
    try
        HDF5.h5open(temporary,"w") do file
            file["binding_toml"] = payload
            file["state_sha256"] = digest
            file["producer_core_toml"] = sprint(io->TOML.print(io,producer_core;sorted=true))
            for (name,values) in zip(_LINKED_RESTART_ARRAYS,arrays)
                file[name] = values
            end
        end
        chmod(temporary,0o640)
        hardlink(temporary,target)
    finally
        rm(temporary;force=true)
    end
    return (;step,state_sha256=digest)
end

function _restore_linked_restart(path, original; strict_build=nothing, layer_passport_sha=missing,
        required_spatial_faces=nothing)
    _require_linked_archive_model(original.problem)
    return HDF5.h5open(path,"r") do file
        payload = read(file,"binding_toml")
        binding = TOML.parse(payload)
        _check_linked_archive_model(binding)
        binding["schema"] == _LINKED_RESTART_SCHEMA || error("Unsupported linked restart schema")
        binding["input_id"] == original.identity["id"] || error("Linked restart input geometry differs")
        if !ismissing(layer_passport_sha)
            get(binding,"layer_passport_sha256",nothing) == layer_passport_sha ||
                throw(ArgumentError("Linked restart layer passport differs from the admitted input"))
        end
        if !isnothing(required_spatial_faces)
            get(binding,"required_spatial_faces_nm",nothing) == required_spatial_faces ||
                throw(ArgumentError("Linked restart physical faces differ from the admitted layer geometry"))
            cuts = get(binding,"current_cuts_nm",nothing)
            isnothing(cuts) && throw(ArgumentError("Linked restart lacks the actual spatial faces"))
            origin = first(required_spatial_faces)
            _check_spatial_interfaces(cuts .- origin,required_spatial_faces .- origin)
        end
        if haskey(binding,"axis_units")
            binding["axis_units"] == _linked_axis_units(original.problem,original.identity) ||
                throw(ArgumentError("Linked restart units differ from the source"))
        end
        if !isnothing(strict_build)
            stored = get(binding,"strict_build_json",nothing)
            !isnothing(stored) && YAML.load(stored;dicttype=Dict{String,Any}) == strict_build ||
                throw(ArgumentError("strict linked restart requires the same Core, Runner and toolchain"))
        end
        binding["julia_next_order"] == ["packed_hermitian","kinetic_component","energy","ring","channel"] &&
            binding["channels"] == string.(collect(COLLISION_CHANNELS)) ||
            error("Linked restart has incompatible packed axes")
        get(binding,"kinetic_components",["lesser","greater"]) == ["lesser","greater"] ||
            error("Linked restart has incompatible kinetic components")
        get(binding,"current_cuts_nm",original.current_midpoints) == original.current_midpoints ||
            error("Linked restart spatial grid differs")
        spatial = _linked_spatial_metadata(binding)
        if !isnothing(spatial) && haskey(original.identity,"cold_origin")
            spatial = _linked_cold_spatial(spatial,original.identity;legacy=!haskey(binding,"axis_units"))
        end
        (isnothing(required_spatial_faces) && isnothing(spatial)) || spatial == original.spatial ||
            error("Linked restart spatial description differs")
        binding["representation"] == "affine-causal-source/finite-volume-LO" ||
            error("Unsupported linked restart representation")
        recipe = binding["recipe"]
        step = binding["step"]
        step isa Int && 0 < step < typemax(Int) || error("Invalid linked restart step")
        base, displacement = original.problem, get(recipe,"lo_displacement",nothing)
        _check_linked_recipe(base,recipe;quantum=get(original.identity,"lo_displacement",nothing))
        storage = _linked_storage(base.ne,base.nk,base.nz,base.r,base.nb,length(base.geo.offsets);recipe)
        _with_execution_threads() do
            _admit_execution_resources(;memory_bytes=storage.checkpoint,blas_threads=1)
        end
        radial_nodes = get(binding,"radial_nodes_per_nm",original.radial_nodes)
        if radial_nodes != original.radial_nodes
            isnothing(original.radial_nodes) && error("Linked archive has no base radial nodes")
            base = restrict_linked_radial(base,original.radial_nodes,radial_nodes)
        end
        uniform_parts = get(recipe,"storage_subdivisions",1)
        uniform_parts isa Int && 1 <= uniform_parts <= 16 || error("Invalid uniform storage policy")
        node_limit = get(recipe,"max_nodes",(base.ne-1)*uniform_parts+1)
        node_limit isa Int && node_limit >= base.ne || error("Invalid checkpoint node limit")
        length(size(file["energy"])) == 1 && base.ne <= size(file["energy"],1) <= node_limit ||
            error("Linked restart energy axis exceeds its declared study bounds")
        axis = read(file,"energy")
        if axis != base.en && isnothing(displacement)
            error("Changed linked axis has no LO displacement recipe")
        end
        p = axis == base.en ? base : regrid_linked_energy(base,axis,displacement)
        binding["taper_edges"] == [first(p.support),last(p.support)] ||
            error("Linked restart causal taper differs")
        shapes = ((p.ne,),(p.ne,),(p.nk,),(p.r^2,2,p.ne,p.nk,length(COLLISION_CHANNELS)))
        data = map(_LINKED_RESTART_ARRAYS,shapes) do name,shape
            dataset = file[name]
            size(dataset) == shape && eltype(dataset) == Float64 || error("Invalid linked restart dataset $name")
            return name == "energy" ? axis : read(dataset)
        end
        state_sha256 = read(file,"state_sha256")
        _linked_state_digest(payload,data) == state_sha256 ||
            error("Linked restart state failed SHA-256 validation")
        data[2] == p.we && data[3] == p.wk || error("Linked restart measures differ")
        all(isfinite,data[4]) || error("Nonfinite linked restart source")
        radial_history = Dict{String,Any}[get(binding,"radial_history",[])...]
        spatial_history = Dict{String,Any}[get(binding,"spatial_history",[])...]
        producer = get(binding, "producer", nothing)
        return (;p, seed=data[4], step, recipe,radial_history,radial_nodes,spatial_history,producer,state_sha256)
    end
end

function _write_linked_action(path,p,source,input_id;identity=Dict())
    _require_linked_archive_model(p)
    # Include the common axis and both physical measures in the action receipt.
    binding = sprint(io -> TOML.print(io, Dict(
        "schema"=>"qcl-negf-linked-lo-action/v1",
        "input_id"=>input_id,
        "axis_units"=>_linked_axis_units(p,identity),
        "channel"=>"LO",
        "julia_order"=>["packed_hermitian","kinetic_component","energy","ring"],
        "kinetic_components"=>["lesser","greater"],
    );sorted=true))
    # HDF5 читает непрерывный буфер. В плотном массиве канал занимает один блок.
    lo = source isa Array{Float64,5} ? view(source,:,:,:,:,1) : source[:,:,:,:,1]
    arrays = (p.en,p.we,p.wk,lo)
    digest = _linked_state_digest(binding,arrays)
    target = abspath(path)
    mkpath(dirname(target))
    temporary,stream = mktemp(dirname(target))
    close(stream)
    try
        HDF5.h5open(temporary,"w") do file
            file["binding_toml"] = binding
            file["action_sha256"] = digest
            for (name,values) in zip(("energy","energy_weights","radial_weights","lo_action"),arrays)
                file[name] = values
            end
        end
        chmod(temporary,0o640)
        hardlink(temporary,target)
    finally
        rm(temporary;force=true)
    end
    return (;path=target,sha256=digest)
end
