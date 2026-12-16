using TOML
using QCLNEGF.LinkedTransport: COLLISION_CHANNELS, LinkedProblem, LocalCollisionKernels

_linked_file_digest(path) = open(io->bytes2hex(sha256(io)),path)

# Формат v1 хранит только локальную упругую вершину. Общий порядок
# каналов сам по себе не доказывает совместимость двух моделей LA.
function _require_linked_archive_model(problem)
    if hasproperty(problem,:v) && hasproperty(problem.v,:la) && !isnothing(problem.v.la)
        throw(ArgumentError("linked v1 cannot store, resume or replace inelastic LA"))
    end
    return nothing
end

function _check_linked_archive_model(metadata::AbstractDict,checked=Base.IdSet{Any}())
    metadata in checked && return nothing
    push!(checked,metadata)
    for (name,value) in metadata
        key = string(name)
        if key in ("la","inelastic_la") || startswith(key,"la_") ||
                (key == "acoustic_model" && value != "elastic") ||
                (key == "acoustic" && value isa AbstractDict &&
                    (get(value,"model","elastic") != "elastic" || get(value,"elastic",true) !== true))
            throw(ArgumentError("linked v1 cannot represent inelastic LA"))
        end
        _check_linked_metadata_child(value,checked)
    end
    return nothing
end

function _check_linked_metadata_child(value,checked)
    if value isa AbstractDict
        _check_linked_archive_model(value,checked)
    elseif value isa AbstractVector && !(value in checked)
        push!(checked,value)
        for item in value
            _check_linked_metadata_child(item,checked)
        end
    end
    return nothing
end

function _linked_manifest(directory)
    path = joinpath(directory,"files.sha256")
    isfile(path) || return nothing
    bytes = read(path)
    digest = bytes2hex(sha256(bytes))
    expected = Dict{String,String}()
    for line in eachline(IOBuffer(bytes))
        isempty(strip(line)) && continue
        record = match(r"^([0-9a-fA-F]{64}) [ *](.+)$",line)
        isnothing(record) && error("Malformed SHA-256 entry in $path")
        filename = normpath(record.captures[2])
        haskey(expected,filename) && error("Duplicate SHA-256 entry for $filename in $path")
        expected[filename] = lowercase(record.captures[1])
    end
    return (;expected,digest)
end

function _verify_linked_asset(manifest, filename, digest)
    isnothing(manifest) && return nothing
    get(manifest.expected,filename,nothing) == digest ||
        error("SHA-256 mismatch or absent manifest entry for $filename")
    return nothing
end

function _linked_input_id(spec_digest, assets)
    pairs = [filename * " " * assets[filename] for filename in sort!(collect(keys(assets)))]
    return bytes2hex(sha256(join(["qcl-negf-linked-input/v1"; "spec.toml " * spec_digest; pairs], '\n')))
end

function _read_linked_array(directory, name, ::Type{T}, dims...) where T
    path = joinpath(directory,name*".bin")
    filesize(path) == prod(dims)*sizeof(T) || error("Wrong size for $path")
    return open(io->read!(io,Array{T}(undef,dims...)),path)
end

function _linked_current_cuts(spec)
    cuts = Float64.(spec["coordinates_of_current_midpoints_nm"])
    length(cuts) == spec["nz"]+1 && all(isfinite,cuts) && all(>(0),diff(cuts)) ||
        throw(ArgumentError("Archive current cut coordinates must match the linked geometry and be strictly increasing"))
    return cuts
end

function _linked_packed_units(spec,cuts,energy,we,wk)
    if !haskey(spec,"cold_origin_json")
        # The original packed format used a fixed 0.1 eV energy unit.
        scale = get(spec,"energy_scale_eV",0.1)
        _is_historical_number(scale) && scale > 0 ||
            throw(ArgumentError("invalid linked energy scale"))
        return Dict{String,Any}("energy_scale_eV"=>Float64(scale),
            "energy_scale_source"=>haskey(spec,"energy_scale_eV") ? "declared" : "legacy packed convention")
    end
    origin = YAML.load(spec["cold_origin_json"];dicttype=Dict{String,Any})
    _check_linked_archive_model(origin)
    physics = origin["physics"]
    p = _parse_physical(physics["physical"])
    s = _parse_scales(physics["scales"])
    scattering = _parse_scattering(physics["scattering"],p)
    n = _fitted_spatial_numerical(p,_parse_numerical(origin["numerical"]),s)
    (n.N_z,n.N_k,n.N_E,n.N_b,n.P_basis) ==
        (spec["nz"],spec["nk"],spec["ne"],spec["nb"],length(spec["periods"])÷2) ||
        throw(ArgumentError("packed dimensions differ from the cold input"))
    grids = build_grids(p,n,s)
    faces = _spatial_grid_faces_nm(grids,s)
    _check_spatial_interfaces(faces,_required_spatial_interfaces(p))
    all(abs.(faces .- cuts) .<= _spatial_face_tolerance(last(faces))) ||
        throw(ArgumentError("packed coordinates differ from the declared cold mesh"))
    units = _linked_cold_units(p,s,scattering)
    declared = ((spec["physical_T_K"],units["temperature_K"]),
        (get(spec,"energy_scale_eV",s.E₀_eV),s.E₀_eV),
        (spec["bose"],units["lo_bose"]), (spec["J0"],ustrip(u"A/cm^2",s.J₀)),
        (spec["density_scale"],inv(s.L₀_m^2*1e4)),
        (spec["voltage"],ustrip(u"V",p.F_bias*period_length(p))/s.E₀_eV),
        (energy,grids.ε),(we,grids.wᴱ),(wk,grids.wᵏ),
        (spec["radial_nodes_per_nm"],grids.κ ./ units["length_scale_nm"]))
    all(isapprox(a,b;rtol=64eps(Float64)) for (a,b) in declared) ||
        throw(ArgumentError("packed physical point, LO thermostat or measures differ from the cold input"))
    spec["n_interfaces"] == (scattering.IFR ? length(p.interfaces) : 0) ||
        throw(ArgumentError("packed IFR rows differ from the declared physical interfaces"))
    relative_mu = origin["seed_chemical_potential_eV"]
    return merge(units,Dict{String,Any}(
        "cold_origin"=>origin,"input_kind"=>"declared_cold",
        "scientific_fingerprint"=>spec["scientific_fingerprint"],
        "seed_chemical_potential_eV"=>relative_mu,
        "seed_chemical_potential_relative_eV"=>relative_mu,
        "seed_chemical_potential_absolute_eV"=>relative_mu + units["energy_reference_eV"]))
end

function _linked_cold_spatial(spatial,identity;legacy)
    isnothing(spatial) && throw(ArgumentError("cold linked input lacks its spatial description"))
    origin = identity["cold_origin"]["physics"]["physical"]
    geometry = _physical_layer_specification(origin)
    interfaces = geometry.interfaces
    expected = _required_spatial_interfaces(geometry.widths,interfaces)
    tol = _spatial_face_tolerance(last(expected))
    matches(axis) = length(axis)==length(spatial.interfaces) && all(abs.(axis.-spatial.interfaces) .<= tol)
    # Older cold writers labelled the entire layer partition, including the
    # right endpoint and changes of doping, as heterointerfaces.
    matches(interfaces) || (legacy && matches(expected)) ||
        throw(ArgumentError("linked heterointerfaces differ from the declared cold model"))
    return merge(spatial,(;interfaces))
end

"""
Read a sealed legacy linked-map checkpoint into arrays for the in-memory Core
map. Keep archive identity and device labels with the Runner.
"""
function _read_linked_checkpoint(directory;header_only=false,load_seed=true)
    return _with_execution_threads() do
        _read_linked_packed_data(directory,header_only,load_seed)
    end
end

function _read_linked_packed_data(directory,header_only,load_seed)
    Base.ENDIAN_BOM == 0x04030201 || error("The packed archive requires a little-endian host")
    manifest = _linked_manifest(directory)
    spec_path = joinpath(directory,"spec.toml")
    spec_bytes = read(spec_path)
    spec_digest = bytes2hex(sha256(spec_bytes))
    _verify_linked_asset(manifest,"spec.toml",spec_digest)
    spec = TOML.parse(String(spec_bytes))
    _check_linked_archive_model(spec)
    current_midpoints = _linked_current_cuts(spec)
    spatial = _linked_spatial_metadata(spec, current_midpoints)
    Tuple(Symbol.(spec["channels"])) == COLLISION_CHANNELS ||
        error("Channel order differs from the packed archive format")
    ne,nk,r,nb,nz,m,nfaces = (spec[key] for key in
        ("ne","nk","r","nb","nz","n_modes","n_interfaces"))
    offsets = spec["periods"]
    storage = _linked_storage(ne,nk,nz,r,nb,length(offsets);nfaces)
    _admit_execution_resources(;memory_bytes=storage.input,blas_threads=1)
    asset_digests = Dict{String,String}()
    function field(name,T,dims...;load=true)
        filename = name*".bin"
        if load
            values = _read_linked_array(directory,name,T,dims...)
            digest = bytes2hex(sha256(reinterpret(UInt8,vec(values))))
        else
            # При рестарте и переносе сетки исходный seed нужен только для проверки архива.
            path = joinpath(directory,filename)
            filesize(path) == prod(big,dims)*sizeof(T) || error("Wrong size for $path")
            digest = _linked_file_digest(path)
            values = nothing
        end
        _verify_linked_asset(manifest,filename,digest)
        asset_digests[filename] = digest
        return values
    end
    energy = field("energy",Float64,ne)
    we = field("weights_E",Float64,ne)
    wk = field("weights_k",Float64,nk)
    units = _linked_packed_units(spec,current_midpoints,energy,we,wk)
    if haskey(units,"cold_origin")
        spatial = _linked_cold_spatial(spatial,units;legacy=!haskey(spec,"energy_scale_eV"))
    end
    lo_plus,lo_minus = field("LO_plus",Float64,ne,ne),field("LO_minus",Float64,ne,ne)
    m == nb*length(offsets) || throw(ArgumentError("linked mode count differs from the period layout"))
    asset(name,T,dims...) = field(name,T,dims...;load=!header_only)
    q = asset("Q",ComplexF64,nz,r)
    modes = asset("W",ComplexF64,nz*length(offsets),m)
    h = asset("H",ComplexF64,m,m,nk)
    hops = asset("hop",Float64,nz+1,nk)
    anchor = asset("anchor_by_channel",ComplexF64,r,r,nk,length(COLLISION_CHANNELS))
    acoustic,alloy = asset("acoustic",Float64,nz),asset("alloy",Float64,nz)
    sites,pair = asset("ifr_sites",Float64,nfaces,nz),asset("ifr_pair",Float64,nk,nk)
    lo = asset("lo_covariance",ComplexF64,nz,nz,nk,nk)
    impurity = asset("impurity_covariance",Float64,nz,nz,nk,nk)
    problem = if header_only
        (;ne,nk,nz,r,nb,nfaces,en=energy,we,v=(;lo_plus,lo_minus),geo=(;offsets,voltage=spec["voltage"]))
    else
        kernels = LocalCollisionKernels(q,wk,acoustic,alloy,sites,pair,lo,impurity,lo_plus,lo_minus,spec["bose"])
        LinkedProblem(energy,we,wk,modes,nb,offsets,spec["voltage"],spec["reach"],
            h,hops,anchor,kernels;spin_degeneracy=spec["g_s"],current_scale=spec["J0"],
            density_scale=spec["density_scale"],target_dimless=spec["target_dimless"],
            energy_scale_eV=units["energy_scale_eV"])
    end
    seed = field("seed_packed_LG",Float64,r^2,2,ne,nk,length(COLLISION_CHANNELS);
        load=!header_only && load_seed)
    seed_digest = asset_digests["seed_packed_LG.bin"]
    expected_digest = get(get(spec,"restart",Dict()),"new_seed_sha256",seed_digest)
    seed_digest == expected_digest || error("Packed seed SHA-256 differs from the checkpoint")
    radial_nodes = if haskey(spec,"radial_nodes_per_nm")
        nodes = Float64.(spec["radial_nodes_per_nm"])
        length(nodes)==nk && all(x->isfinite(x) && x>=0,nodes) && all(>(0),diff(nodes)) ||
            throw(ArgumentError("Linked radial nodes differ from their declared measure"))
        nodes
    else
        nothing
    end
    identity = Dict{String,Any}("device"=>spec["device"],"temperature_K"=>spec["physical_T_K"],
        "input_spec_sha256"=>spec_digest,"input_seed_sha256"=>seed_digest,
        "source_geometry_model_sha256"=>spec["source_model_sha"],
        "id"=>_linked_input_id(spec_digest,asset_digests),"asset_sha256"=>asset_digests)
    haskey(spec,"device_sha256") && (identity["device_sha256"] =
        _historical_required(spec,"device_sha256",_is_historical_digest))
    merge!(identity,units)
    local_source = spec["source_fresh_sha"]
    if occursin(r"^[0-9a-fA-F]{64}$",local_source)
        identity["input_local_archive_sha256"] = lowercase(local_source)
    else
        identity["input_local_source"] = local_source
    end
    if !isnothing(manifest)
        identity["input_manifest_sha256"] = manifest.digest
    end
    restart_path = joinpath(directory,"restart.json")
    if isfile(restart_path)
        restart_bytes = read(restart_path)
        identity["input_restart_sha256"] = bytes2hex(sha256(restart_bytes))
        restart = YAML.load(String(restart_bytes))
        _check_linked_archive_model(restart)
        get(restart,"next_spec_sha256",spec_digest) == spec_digest ||
            error("Specification SHA-256 differs from the archived restart")
        get(restart,"next_seed_sha256",seed_digest) == seed_digest ||
            error("Packed seed SHA-256 differs from the archived restart")
    end
    return (;problem,seed,identity,current_midpoints,radial_nodes,spatial)
end

function _linked_spatial_metadata(spec, cuts)
    spatial = _linked_spatial_metadata(spec)
    isnothing(spatial) && return nothing
    tolerance = _spatial_face_tolerance(last(cuts)-first(cuts))
    length(spatial.faces) == length(cuts) && all(abs.(spatial.faces .- cuts) .<= tolerance) ||
        throw(ArgumentError("Linked physical faces must equal the archived current cuts"))
    return merge(spatial,(;faces=cuts))
end

function _linked_spatial_metadata(spec)
    keys = ("physical_model_id","spatial_faces_nm","heterointerfaces_nm")
    any(k->haskey(spec,k),keys) || return nothing
    all(k->haskey(spec,k),keys) ||
        throw(ArgumentError("Linked spatial metadata requires model identity, faces and interfaces"))
    model = spec["physical_model_id"]
    model isa String && !isempty(model) || throw(ArgumentError("Linked spatial model identity is missing"))
    faces = Float64.(spec["spatial_faces_nm"])
    interfaces = Float64.(spec["heterointerfaces_nm"])
    length(faces) >= 3 && all(isfinite,faces) && all(>(0),diff(faces)) ||
        throw(ArgumentError("Linked spatial faces must be strictly increasing"))
    atol = _spatial_face_tolerance(last(faces)-first(faces))
    all(x->count(y->abs(x-y)<=atol,faces)==1,interfaces) && all(>(0),diff(interfaces)) ||
        throw(ArgumentError("Linked heterointerfaces must be strictly increasing physical faces"))
    return (;model,faces,interfaces)
end

function _read_linked_layer_passport(path)
    isnothing(path) && return nothing
    content = read(path)
    digest = bytes2hex(sha256(content))
    passport = TOML.parse(String(content))
    get(passport, "schema", nothing) == "qcl-negf-linked-layer-passport/v1" ||
        throw(ArgumentError("Unsupported linked layer passport schema"))
    entries = get(passport, "inputs", nothing)
    entries isa Vector && all(entry -> entry isa AbstractDict, entries) ||
        throw(ArgumentError("Linked layer passport requires an [[inputs]] table for each archived input"))
    return (;entries, digest, directory=dirname(abspath(path)))
end

function _physical_layer_specification(physical)
    widths = [ustrip(u"nm",_length_configuration(layer["thickness"],"physical.layers.thickness"))
              for layer in physical["layers"]]
    interfaces = [ustrip(u"nm",_length_configuration(z,"physical.interfaces")) for z in physical["interfaces"]]
    return (;widths,interfaces)
end

function _archived_device_layers(entry, input, directory)
    file = get(entry,"device_file",nothing)
    expected = get(entry,"device_sha256",nothing)
    file isa String && _is_historical_digest(expected) ||
        throw(ArgumentError("Linked layer passport requires an independent device_file and device_sha256"))
    bytes = read(abspath(directory,file))
    digest = bytes2hex(sha256(bytes))
    digest == lowercase(expected) && lowercase(get(input.identity,"device_sha256",digest)) == digest ||
        throw(ArgumentError("Linked device file SHA-256 differs from the passport or archived device"))
    if endswith(lowercase(file),".toml")
        spec = TOML.parse(String(bytes))
        widths = get(spec,"layer_thickness_nm",get(spec,"thickness_nm",get(spec,"layer_widths_nm",nothing)))
        interfaces = get(spec,"interface_positions_nm",get(spec,"heterointerfaces_nm",Float64[]))
        _is_historical_axis(widths) && _is_historical_axis(interfaces) ||
            throw(ArgumentError("Device TOML must declare its physical layer widths and numeric interface positions in nm"))
        declared_period = get(spec,"period_nm",sum(widths))
        _is_historical_number(declared_period) &&
            abs(declared_period-sum(widths)) <= _spatial_face_tolerance(declared_period) ||
            throw(ArgumentError("Declared device period disagrees with its layer widths"))
        return (;widths=Float64.(widths),interfaces=Float64.(interfaces),digest)
    elseif endswith(lowercase(file),".yaml") || endswith(lowercase(file),".yml")
        geometry = _physical_layer_specification(YAML.load(String(bytes))["physical"])
        return (;geometry...,digest)
    end
    throw(ArgumentError("Linked layer passport expects a device TOML or physical YAML"))
end

"""
Validate the growth-axis mesh before a physical map. Historical readers may
still inspect an input that has no layer passport. For a packed input without
the original layer specification, a separate TOML passport binds each exact
input id to a device file by SHA-256, its origin and additional interfaces.
"""
function _linked_layer_evidence(input, passport)
    cold = get(input.identity, "cold_origin", nothing)
    physics = isnothing(cold) ? nothing : get(cold,"physics",nothing)
    physical = isnothing(physics) ? nothing : get(physics,"physical",nothing)
    geometry = if !isnothing(physical) && haskey(physical,"layers") && haskey(physical,"interfaces")
        _physical_layer_specification(physical)
    end
    matches = isnothing(passport) ? [] :
        filter(entry -> get(entry, "input_id", nothing) == input.identity["id"], passport.entries)
    if !isnothing(geometry) && isempty(matches)
        required = _check_linked_layer_faces(input,0.0,geometry.widths,geometry.interfaces)
        return (;passport_sha=nothing, required, device_binding="declared cold configuration")
    end
    isnothing(passport) && throw(ArgumentError(
        "Linked input $(input.identity["id"]) lacks the full layer specification; supply --layer-passport with this input_id and its device file"))
    length(matches) == 1 || throw(ArgumentError("Linked layer passport must identify the exact archive once"))
    entry = only(matches)
    origin = get(entry, "origin_nm", nothing)
    interfaces = get(entry, "heterointerfaces_nm", nothing)
    _is_historical_number(origin) && _is_historical_axis(interfaces) ||
        throw(ArgumentError("Linked layer passport requires origin_nm and heterointerfaces_nm"))
    device = _archived_device_layers(entry,input,passport.directory)
    _check_linked_heterointerfaces(interfaces,origin,sum(device.widths))
    _check_linked_heterointerfaces(device.interfaces,0.,sum(device.widths))
    all_interfaces = sort!(unique([Float64.(interfaces); origin .+ device.interfaces]))
    if !isnothing(geometry)
        tolerance = _spatial_face_tolerance(sum(geometry.widths))
        abs(origin) <= tolerance && length(device.widths) == length(geometry.widths) &&
            all(abs.(device.widths .- geometry.widths) .<= tolerance) ||
            throw(ArgumentError("Linked layer passport differs from the declared cold layer geometry"))
        all_interfaces = sort!(unique([all_interfaces; geometry.interfaces]))
    end
    required = _check_linked_layer_faces(input, Float64(origin), device.widths, all_interfaces)
    # Bind this checkpoint to its own geometry independently of other entries and file paths.
    record = Dict("device_sha256"=>device.digest,"input_id"=>input.identity["id"],
        "origin_nm"=>Float64(origin),"heterointerfaces_nm"=>all_interfaces)
    passport_sha = bytes2hex(sha256(QCLApplicationRuntime.canonical_bytes(record)))
    device_binding = haskey(input.identity,"device_sha256") ?
        "matched archived device SHA-256" : "externally attested device-to-input association"
    return (;passport_sha, required, device_binding)
end

_validate_linked_layers(input, passport=nothing) = _linked_layer_evidence(input,passport).passport_sha

function _check_linked_heterointerfaces(interfaces,origin,period)
    tolerance = _spatial_face_tolerance(period)
    positions = sort(collect(interfaces))
    all(>(tolerance),diff(positions)) &&
        !(length(positions)>1 && abs(first(positions)-origin)<=tolerance &&
          abs(last(positions)-origin-period)<=tolerance) ||
        throw(ArgumentError("linked layer passport repeats a physical heterointerface"))
end

function _check_linked_layer_faces(input, origin, widths, interfaces)
    cuts = input.current_midpoints
    !isempty(widths) && all(x -> isfinite(x) && x > 0, widths) &&
        length(cuts) == input.problem.nz + 1 && all(isfinite, cuts) && all(>(0), diff(cuts)) ||
        throw(ArgumentError("Linked layer widths and physical faces must be finite and increasing"))
    archived_interfaces = isnothing(input.spatial) ?
        get(input.identity, "historical_heterointerfaces_nm", Float64[]) : input.spatial.interfaces
    _check_linked_heterointerfaces(archived_interfaces,origin,sum(widths))
    required = _required_spatial_interfaces(widths, sort!(unique([interfaces; archived_interfaces])) .- origin)
    _check_spatial_interfaces(cuts .- origin, required)
    return required .+ origin
end

function _admit_linked_input(input, passport)
    _require_linked_archive_model(input.problem)
    evidence = _linked_layer_evidence(input,passport)
    return merge(input,(;layer_passport_sha=evidence.passport_sha,
        required_spatial_faces=evidence.required, layer_device_binding=evidence.device_binding))
end

function _linked_packed_reference_errors(reference_file, source, problem)
    r,ne,nk = problem.r,problem.ne,problem.nk
    filesize(reference_file) == sizeof(Float64)*length(source) ||
        error("Packed reference length differs from the candidate")
    packed = Array{Float64}(undef,r^2,2,ne)
    frobenius_weights = [ones(r); fill(2.0,r^2-r)]
    errors = Dict{String,Vector{Float64}}()
    open(reference_file,"r") do io
        for (c,channel) in enumerate(COLLISION_CHANNELS)
            diff,base = zeros(2),zeros(2)
            for k in 1:nk
                read!(io,packed)
                @inbounds for e in 1:ne, part in 1:2, i in 1:r^2
                    reference = packed[i,part,e]
                    w = problem.weights[e,k]*frobenius_weights[i]
                    diff[part] += w*abs2(source[i,part,e,k,c]-reference)
                    base[part] += w*abs2(reference)
                end
            end
            errors[String(channel)] = sqrt.(diff./max.(base,1e-300))
        end
    end
    return errors
end

function _linked_observations(reference, candidate)
    profile = candidate["raw_profile_A_cm2"]-reference["raw_profile_A_cm2"]
    seams = candidate["raw_outward_left_right_A_cm2"]-reference["raw_outward_left_right_A_cm2"]
    result = Dict{String,Any}(
        "relative_raw_charge"=>candidate["raw_sheet_cm2"]/reference["raw_sheet_cm2"]-1,
        "raw_lambda_reference_and_candidate"=>[reference["raw_lambda"],candidate["raw_lambda"]],
        "max_absolute_current_profile_A_cm2"=>maximum(abs,profile),
        "seams_difference_A_cm2"=>seams,
        "maximum_spectral_defect"=>[maximum(report["spectral_weight_relative_by_ring"])
            for report in (reference,candidate)])
    ring_charge = "per_ring_raw_sheet_cm2"
    if haskey(reference,ring_charge)
        result["ring_charge_difference_cm2"] = candidate[ring_charge]-reference[ring_charge]
        result["samples_reference_and_candidate"] = [sum(report["sample_count_by_ring"])
            for report in (reference,candidate)]
    end
    return result
end

function _linked_relative_difference(current, old)
    return maximum(abs.(current.-old)./max.(1.,abs.(old)))
end

function _linked_compare_archive(directory, result, problem, identity)
    _require_linked_archive_model(problem)
    summary = result.summary
    reference_file = joinpath(directory,"fresh_source_LG_packed.bin")
    summary_path = joinpath(directory,"summary.toml")
    reference = TOML.parsefile(summary_path)
    _check_linked_archive_model(reference)
    identity["input_spec_sha256"] == reference["input_spec_sha256"] ||
        error("Candidate and archive differ in input_spec_sha256")
    for key in ("collision_occupation","physical_radial_measure","physical_E_measure_meV")
        summary[key] == reference[key] || error("Candidate and archive differ in $key")
    end
    source_errors = _linked_packed_reference_errors(reference_file, result.source, problem)
    stage_comparisons = Dict(stage=>_linked_observations(reference[stage],summary[stage])
        for stage in ("input","fresh","projected_input","projected_fresh"))
    norm_old,norm_new = (x["input_pair_projection"] for x in (reference,summary))
    normalization = Dict(key=>norm_new[key]-norm_old[key] for key in
        ("a","c","physical_sheet_cm2","profile_A_cm2","outward_left_right_A_cm2"))
    rK_change = abs(summary["weighted_rK"]-reference["weighted_rK"])
    residual_differences = Dict(key=>Dict(part=>_linked_relative_difference(value,reference[key][part])
        for (part,value) in summary[key])
        for key in ("weighted_rSigma_channels_RLG","weighted_rSigma_boundaries_RLG",
            "fresh_channel_balance"))
    # The archived transfer gate uses resolved projections. Nodal and normalized
    # profiles are recorded separately because the raw nodal spectrum can be underresolved.
    gate = all(
        abs(arm["relative_raw_charge"]) <= 5e-9 &&
        arm["max_absolute_current_profile_A_cm2"] <= 1e-3 &&
        maximum(abs,arm["seams_difference_A_cm2"]) <= 1e-3 &&
        maximum(arm["maximum_spectral_defect"]) < 1e-3
        for (stage,arm) in stage_comparisons if startswith(stage,"projected"))
    gate &= maximum(maximum,values(source_errors)) <= 1e-7
    gate &= rK_change <= 1e-8 && abs(normalization["a"]) <= 1e-8 && abs(normalization["c"]) <= 1e-8
    return Dict(
        "archive"=>abspath(directory),"transfer_gate_passed"=>gate,
        "archive_summary_sha256"=>_linked_file_digest(summary_path),
        "archive_fresh_LG_sha256"=>_linked_file_digest(reference_file),
        "observations"=>stage_comparisons,"weighted_source_LG_relative"=>source_errors,
        "normalization_candidate_minus_reference"=>normalization,
        "normalization_relative_charge"=>norm_new["physical_sheet_cm2"]/norm_old["physical_sheet_cm2"]-1,
        "rK_reference_and_candidate"=>[reference["weighted_rK"],summary["weighted_rK"]],
        "scaled_residual_differences"=>residual_differences)
end

function _write_linked_cold_archive(directory, input)
    _require_linked_archive_model(input.problem)
    _check_linked_archive_model(input.identity["cold_origin"])
    Base.ENDIAN_BOM == 0x04030201 || error("The packed archive requires a little-endian host")
    destination = abspath(directory)
    (ispath(destination) || islink(destination)) &&
        throw(ArgumentError("linked input archive already exists: $destination"))
    mkpath(dirname(destination))
    stage = mktempdir(dirname(destination))
    try
        p,ker = input.problem,input.problem.v
        assets = (
            energy=p.en, weights_E=p.we, weights_k=p.wk,
            Q=ker.coordinate_frame, W=p.geo.modes, H=p.h, hop=p.hops,
            anchor_by_channel=p.const_by_channel, acoustic=ker.acoustic, alloy=ker.alloy,
            ifr_sites=input.interface_sites, ifr_pair=ker.interface_pair,
            lo_covariance=ker.lo_covariance, impurity_covariance=ker.impurity_covariance,
            LO_plus=Matrix(ker.lo_plus), LO_minus=Matrix(ker.lo_minus), seed_packed_LG=input.seed,
        )
        manifest = Dict{String,String}()
        for (name,array) in pairs(assets)
            filename = string(name,".bin")
            bytes = reinterpret(UInt8,vec(array))
            open(io->write(io,bytes),joinpath(stage,filename),"w")
            manifest[filename] = bytes2hex(sha256(bytes))
        end
        spec = Dict(
            "device"=>input.identity["device"],"physical_T_K"=>input.identity["temperature_K"],
            "source_model_sha"=>input.identity["source_geometry_model_sha256"],
            "source_fresh_sha"=>"declared_cold","scientific_fingerprint"=>input.identity["scientific_fingerprint"],
            "cold_origin_json"=>sprint(_light_json,input.identity["cold_origin"]),
            "channels"=>string.(collect(COLLISION_CHANNELS)),
            "ne"=>p.ne,"nk"=>p.nk,"r"=>p.r,"nb"=>p.nb,"nz"=>p.nz,
            "n_modes"=>size(p.geo.modes,2),"n_interfaces"=>size(assets.ifr_sites,1),
            "periods"=>p.geo.offsets,"voltage"=>p.geo.voltage,"reach"=>p.geo.reach,
            "bose"=>ker.bose,"g_s"=>p.spin_degeneracy,"J0"=>p.current_scale,
            "energy_scale_eV"=>p.energy_scale_eV,
            "density_scale"=>p.density_scale,"target_dimless"=>p.target_dimless,
            "coordinates_of_current_midpoints_nm"=>input.current_midpoints,
            "radial_nodes_per_nm"=>input.radial_nodes,
        )
        if !isnothing(input.spatial)
            spec["physical_model_id"] = input.spatial.model
            spec["spatial_faces_nm"] = input.spatial.faces
            spec["heterointerfaces_nm"] = input.spatial.interfaces
        end
        spec_path = joinpath(stage,"spec.toml")
        open(io->TOML.print(io,spec;sorted=true),spec_path,"w")
        manifest["spec.toml"] = _linked_file_digest(spec_path)
        open(joinpath(stage,"files.sha256"),"w") do io
            for name in sort!(collect(keys(manifest)))
                println(io,manifest[name],"  ",name)
            end
        end
        mv(stage,destination;force=false)
    finally
        isdir(stage) && rm(stage;recursive=true)
    end
    return destination
end
