const _LINKED_HISTORICAL_SCHEMA = "v843-reconstruction-linked-sigma-v1"
const _LINKED_HISTORICAL_RECIPE = "qcl-negf-linked-historical-recipe/v1"

function _historical_required(recipe, key, accepts)
    value = get(recipe,key,nothing)
    accepts(value) || throw(ArgumentError("Historical linked recipe has an invalid or absent $key"))
    return value
end

_is_historical_digest(value) = value isa String && occursin(r"^[0-9a-fA-F]{64}$",value)
_is_historical_label(value) = value isa String && !isempty(strip(value))
_is_historical_number(value) = value isa Real && !(value isa Bool) && isfinite(value)
_is_historical_axis(value) = value isa Vector && all(_is_historical_number,value)

function _historical_array(file, name, ::Type{T}, dims; header_only=false) where T
    dataset = file[name]
    size(dataset) == dims && eltype(dataset) == T ||
        throw(ArgumentError("Historical linked dataset /$name has an incompatible type or shape"))
    header_only && return nothing
    values = read(dataset)
    all(isfinite,values) || throw(ArgumentError("Historical linked dataset /$name has nonfinite values"))
    return values
end

function _historical_extent(file,name,ndim)
    dims = size(file[name])
    length(dims)==ndim && all(>(0),dims) ||
        throw(ArgumentError("Historical linked dataset /$name has an invalid extent"))
    return dims
end

function _historical_coordinates(recipe,nz,nk)
    axis(key) = Float64.(_historical_required(recipe,key,_is_historical_axis))
    cuts, radial, interfaces = axis("coordinates_of_current_midpoints_nm"),
        axis("radial_nodes_per_nm"),axis("heterointerfaces_nm")
    length(cuts)==nz+1 && all(>(0),diff(cuts)) ||
        throw(ArgumentError("Historical linked spatial cuts differ from the stored geometry"))
    length(radial)==nk && length(radial)>=2 && first(radial)==0 && all(>(0),diff(radial)) ||
        throw(ArgumentError("Historical linked radial coordinates differ from the stored geometry"))
    all(>(0),diff(interfaces)) && all(x->first(cuts)<=x<=last(cuts),interfaces) ||
        throw(ArgumentError("Historical linked interfaces must be ordered inside the central period"))
    model = _historical_required(recipe,"physical_model_id",_is_historical_label)
    atol = _spatial_face_tolerance(last(cuts)-first(cuts))
    fitted = all(x -> count(y -> abs(x-y)<=atol, cuts)==1, interfaces)
    spatial = fitted ? (;model,faces=cuts,interfaces) : nothing
    return (;cuts,radial,interfaces,model,spatial)
end

function _historical_scales(recipe,radial,wk)
    positive(key) = Float64(_historical_required(recipe,key,v->_is_historical_number(v) && v>0))
    energy_scale_eV, length_scale_nm = positive("energy_scale_eV"),positive("length_scale_nm")
    energy_scale_eV == 0.1 || throw(ArgumentError("Historical linked v1 requires the archived 0.1 eV scale"))
    density_scale,current_scale = positive("density_scale"),positive("J0")
    length_m = length_scale_nm * 1e-9
    # Same fixed SI definitions as the historical writer, with the output
    # per square centimetre and the model energy supplied in eV.
    electron_charge = 1.602176634e-19
    reduced_planck = 6.62607015e-34/(2π)
    expected_density = inv(length_m^2 * 1e4)
    expected_current = electron_charge^2 * energy_scale_eV / (reduced_planck*length_m^2*1e4)
    isapprox(density_scale,expected_density;rtol=1e-12) &&
        isapprox(current_scale,expected_current;rtol=1e-12) ||
        throw(ArgumentError("Historical linked physical scales are inconsistent"))
    scaled_radial = radial .* length_scale_nm
    edges = [0.; (scaled_radial[1:end-1] .+ scaled_radial[2:end]) ./ 2; last(scaled_radial)]
    isapprox(wk,diff(edges.^2)./(4π);rtol=1e-12,atol=0) ||
        throw(ArgumentError("Historical linked radial measure differs from the declared physical nodes"))
    return (;energy_scale_eV,length_scale_nm,density_scale,current_scale,
        spin_degeneracy=positive("g_s"),target_dimless=positive("target_dimless"))
end

function _historical_file_facts(path)
    info = stat(path)
    return (;info.device,info.inode,info.size,info.mtime,info.ctime)
end

"""
    _read_linked_historical_checkpoint(path, recipe_path)

Read the mixed `/next` field and archived operators from a sealed historical
V843 reconstruction checkpoint. The TOML recipe supplies scales and explicit
coordinates missing from the historical file. Its expected file digest seals
the archived arrays. The stored `/next_sha256` is compared with the expected
historical receipt. The input and fresh tensors are not loaded.
"""
function _read_linked_historical_checkpoint(path, recipe_path;header_only=false)
    return _with_execution_threads() do
        _read_linked_historical_data(path,recipe_path,header_only)
    end
end

function _read_linked_historical_data(path,recipe_path,header_only)
    Base.ENDIAN_BOM == 0x04030201 || error("The packed archive requires a little-endian host")
    recipe_bytes = read(recipe_path)
    recipe = TOML.parse(String(copy(recipe_bytes)))
    _check_linked_archive_model(recipe)
    get(recipe,"schema",nothing) == _LINKED_HISTORICAL_RECIPE ||
        throw(ArgumentError("Unsupported historical linked recipe schema"))
    digest = lowercase(_historical_required(recipe,"checkpoint_sha256",_is_historical_digest))
    next_digest = lowercase(_historical_required(recipe,"next_sha256",_is_historical_digest))
    facts = _historical_file_facts(path)
    _linked_file_digest(path) == digest ||
        throw(ArgumentError("Historical linked checkpoint SHA-256 differs from its recipe"))
    _historical_file_facts(path) == facts ||
        throw(ArgumentError("Historical linked checkpoint changed during verification"))
    channels = _historical_required(recipe,"channels",
        v->v isa Vector && all(x->x isa String,v))
    Tuple(Symbol.(channels)) == COLLISION_CHANNELS ||
        throw(ArgumentError("Historical linked channel order differs from the packed format"))
    result = HDF5.h5open(path,"r") do file
        read(file,"schema") == _LINKED_HISTORICAL_SCHEMA ||
            throw(ArgumentError("Unsupported historical linked checkpoint schema"))
        read(file,"next_sha256") == next_digest ||
            throw(ArgumentError("Historical linked /next digest differs from its recipe"))
        ne, = _historical_extent(file,"Measure_energy_axis",1)
        nk, = _historical_extent(file,"Measure_radial_weights",1)
        nz,r = _historical_extent(file,"Q",2)
        nfaces,_ = _historical_extent(file,"IFR_probes",2)
        nb = _historical_required(recipe,"nb",v->v isa Int && v>0)
        periods = _historical_required(recipe,"periods",v->v isa Vector && all(x->x isa Int,v))
        np = length(periods)
        isodd(np) && np>=3 && periods == collect(-(np÷2):(np÷2)) ||
            throw(ArgumentError("Historical linked period offsets must describe a centred open chain"))
        reach = _historical_required(recipe,"reach",v->v isa Int && 1<=v<np)
        voltage = Float64(_historical_required(recipe,"voltage",_is_historical_number))
        m, r2 = Base.checked_mul(nb,np),Base.checked_mul(r,r)
        coords = _historical_coordinates(recipe,nz,nk)
        storage = _linked_storage(ne,nk,nz,r,nb,np;nfaces,voltage)
        _admit_execution_resources(;memory_bytes=storage.input,blas_threads=1)
        field(name,T,dims...) = _historical_array(file,name,T,dims)
        asset(name,T,dims...) = _historical_array(file,name,T,dims;header_only)
        wk = field("Measure_radial_weights",Float64,nk)
        scales = _historical_scales(recipe,coords.radial,wk)
        bose = read(file,"LO_Bose")
        _is_historical_number(bose) && bose>=0 ||
            throw(ArgumentError("Historical linked /LO_Bose must be finite and nonnegative"))
        en = field("Measure_energy_axis",Float64,ne)
        we = field("Measure_energy_weights",Float64,ne)
        lo_plus,lo_minus = field("LO_plus",Float64,ne,ne),field("LO_minus",Float64,ne,ne)
        kernel_fields = (asset("Q",ComplexF64,nz,r),wk,
            asset("Acoustic",Float64,nz),asset("Alloy",Float64,nz),
            asset("IFR_probes",ComplexF64,nfaces,r),asset("IFR_pair",Float64,nk,nk),
            asset("LO_covariance",ComplexF64,nz,nz,nk,nk),
            asset("Impurity_covariance",Float64,nz,nz,nk,nk),lo_plus,lo_minus,bose)
        fields = (asset("W",ComplexF64,Base.checked_mul(nz,np),m),nb,periods,voltage,reach,
            asset("H",ComplexF64,m,m,nk),asset("Hops",Float64,nz+1,nk),
            asset("Const_by_channel",ComplexF64,r,r,nk,length(COLLISION_CHANNELS)))
        problem = if header_only
            (;ne,nk,nz,r,nb,nfaces,en,we,v=(;lo_plus,lo_minus),geo=(;offsets=periods,voltage))
        else
            kernels = LocalCollisionKernels(kernel_fields...;projected_interface_probes=true)
            LinkedProblem(en,we,wk,fields...,kernels;scales.spin_degeneracy,
                scales.current_scale,scales.density_scale,scales.target_dimless,scales.energy_scale_eV)
        end
        seed = asset("next",Float64,r2,2,ne,nk,length(COLLISION_CHANNELS))
        rule = read(file,"rule")
        alpha = read(file,"alpha")
        map_number = read(file,"new_map_number")
        _is_historical_label(rule) && _is_historical_number(alpha) && 0<alpha<=1 &&
            map_number isa Int && map_number>=0 ||
            throw(ArgumentError("Historical linked kernel or map provenance is invalid"))
        recipe_digest = bytes2hex(sha256(recipe_bytes))
        assets = Dict("historical_checkpoint.h5"=>digest)
        identity = Dict{String,Any}(
            "device"=>_historical_required(recipe,"device",_is_historical_label),
            "temperature_K"=>_historical_required(recipe,"physical_T_K",v->_is_historical_number(v) && v>0),
            "input_spec_sha256"=>recipe_digest,"input_seed_sha256"=>next_digest,
            "source_geometry_model_sha256"=>_historical_required(recipe,"source_model_sha",_is_historical_digest),
            "id"=>_linked_input_id(recipe_digest,assets),"asset_sha256"=>assets,
            "input_local_archive_sha256"=>digest,"historical_schema"=>_LINKED_HISTORICAL_SCHEMA,
            "historical_rule"=>rule,"historical_alpha"=>alpha,"historical_map_number"=>map_number,
            "historical_physical_model_id"=>coords.model,
            "historical_heterointerfaces_nm"=>coords.interfaces,
            "historical_spatial_interface_fitted"=>!isnothing(coords.spatial),
            "energy_scale_eV"=>scales.energy_scale_eV,"length_scale_nm"=>scales.length_scale_nm,
            "lo_bose"=>bose,"radial_measure"=>"dimensionless kappa*d(kappa)/(2*pi), kappa=k*L0",
            "historical_energy_scale_eV"=>scales.energy_scale_eV,
            "historical_length_scale_nm"=>scales.length_scale_nm)
        haskey(recipe,"device_sha256") && (identity["device_sha256"] =
            _historical_required(recipe,"device_sha256",_is_historical_digest))
        for key in ("source_core_revision","run_id")
            haskey(recipe,key) || continue
            identity["historical_"*key] = _historical_required(recipe,key,_is_historical_label)
        end
        return (;problem,seed,identity,current_midpoints=coords.cuts,
            radial_nodes=coords.radial,spatial=coords.spatial)
    end
    _historical_file_facts(path) == facts ||
        throw(ArgumentError("Historical linked checkpoint changed while being read"))
    return result
end
