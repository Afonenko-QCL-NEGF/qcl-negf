import QCLNEGF.LinkedTransport as LinkedCore

_linked_continuum_available() = hasmethod(LinkedCore.linked_reference_kernels,
    Tuple{Any,Any,Any,Any,Any,Any},(:lo_longitudinal,))

function _linked_quadrature(raw)
    angular = get(raw,"angular_tolerance",nothing)
    longitudinal = get(raw,"longitudinal_tolerance",nothing)
    haskey(raw,"angular_depth") && isnothing(angular) &&
        throw(ArgumentError("angular_depth requires angular_tolerance"))
    depth = get(raw,"angular_depth",14)
    method = get(raw,"lo_longitudinal","axis")
    for (name,tolerance) in (("angular",angular),("longitudinal",longitudinal))
        isnothing(tolerance) || (tolerance isa Real && !(tolerance isa Bool) && 0 < tolerance < 1) ||
            throw(ArgumentError("invalid linked $name tolerance"))
    end
    depth isa Int && depth >= 1 || throw(ArgumentError("invalid linked angular depth"))
    method in ("axis","continuum") || throw(ArgumentError("invalid LO longitudinal method"))
    if method == "continuum"
        isnothing(longitudinal) || throw(ArgumentError("continuum LO is incompatible with longitudinal_tolerance"))
        _linked_continuum_available() || throw(ArgumentError("the loaded Core does not support continuum LO"))
    end
    return (;angular_tolerance=angular,angular_depth=depth,
        longitudinal_tolerance=longitudinal,lo_longitudinal=Symbol(method))
end

# Разделяем угловую оценку на общей сетке и собственные правила каналов.
# В частности, отсутствие оценки для пар колец не означает нулевую ошибку.
function _linked_kernel_measures(options,scattering;impurity_radial=:node,bdd_quadrature=false)
    adaptive = !isnothing(options.angular_tolerance)
    angular = bdd_quadrature ? "bdd_uniform" : adaptive ? "adaptive" : "uniform"
    paired = impurity_radial===:cell_pair
    axis = options.lo_longitudinal===:axis
    qz = !axis ? "continuum" : bdd_quadrature ? "bdd_finite_axis" :
        isnothing(options.longitudinal_tolerance) ? "axis" : "adaptive_finite_axis"
    return (;
        LO=scattering.LO ? angular : "disabled",
        IFR=scattering.IFR ? angular : "disabled",
        impurity=!scattering.impurity ? "disabled" : paired ? "cell_pair" :
            bdd_quadrature ? "gauss_squared" : angular,
        LO_longitudinal=scattering.LO ? qz : "disabled",
        finite_qz_used=scattering.LO && axis,
        angular_error_channels=[name for (name,enabled) in (("LO",scattering.LO),
            ("IFR",scattering.IFR),("impurity",scattering.impurity && !paired)) if adaptive && enabled])
end

function _linked_quadrature_bytes(nz,r,angles,qz,options;lo=true)
    nz,r,qz = big.((nz,r,qz))
    longitudinal = !isnothing(options.longitudinal_tolerance)
    lo || (!longitudinal && options.lo_longitudinal === :axis) ||
        throw(ArgumentError("longitudinal LO options require LO scattering"))
    !longitudinal || (isodd(qz) && qz >= 5) ||
        throw(ArgumentError("adaptive LO qz requires an odd qz_nodes of at least five"))
    # Matrices for a projected covariance panel, plus the retained form factors.
    panels = longitudinal ? 16(16r^4 + 2qz*r^2) : big(0)
    angular = big(0)
    if !isnothing(options.angular_tolerance)
        depth = options.angular_depth
        # Older Core caches every matrix on the dyadic grid. Newer Core
        # passes shared samples along the recursion and holds only the stack.
        samples = if _linked_continuum_available()
            12big(depth)
        else
            depth < 54 || throw(ArgumentError("angular sample cache exceeds address space"))
            16big(2)^depth+1
        end
        angular = (16nz^2+128)*samples
    end
    bytes = 64nz*qz + 32big(angles) + max(angular,panels)
    bytes <= typemax(Int) || throw(ArgumentError("linked quadrature exceeds address space"))
    return Int(bytes)
end

function _linked_kernels(p,s,grids,profiles,frame,scattering,options;roughness,impurity_radial=:node,interface=:amplitude)
    extra = options.lo_longitudinal === :continuum ? (;lo_longitudinal=:continuum) : (;)
    interface === :amplitude || (extra = (;extra...,interface))
    impurity_radial === :node || (extra = (;extra...,impurity_radial))
    return LinkedCore.linked_reference_kernels(p,s,grids,profiles,frame,scattering;
        roughness,angular_tolerance=options.angular_tolerance,angular_depth=options.angular_depth,
        longitudinal_tolerance=options.longitudinal_tolerance,extra...)
end

function _resolve_linked_cold_configuration(path, settings;
        screening=:fixed, definition=_load_yaml_mapping(path))
    if !isempty(settings.numerical)
        # A caller can reuse a parsed study to prepare independent cases.
        definition = deepcopy(definition)
        configuration = definition["configuration"]
        overrides = get!(Dict{String,Any},configuration,"overrides")
        numerical = get!(Dict{String,Any},overrides,"numerical")
        merge!(numerical,settings.numerical)
    end
    plan = resolve_scientific_plan(definition;base_directory=dirname(abspath(path)),
        maximum_solver_runs=1)
    point = only(plan.points)
    execution = only(plan.executions)
    execution.operation === :stationary && point.initialization === :cold ||
        throw(ArgumentError("linked cold input requires one stationary point with a cold initialization"))
    configuration = execution.configuration
    raw = QCLScientificWorkflow._point_resolved_raw(configuration,point)
    for (key,value) in settings.numerical
        isequal(get(raw["numerical"],key,nothing),value) ||
            throw(ArgumentError("linked numerical override $key differs from the resolved study"))
    end
    configuration = _resolve_configuration(raw,configuration.provenance)
    models = configuration.physical_models
    models.screening === screening && models.dispersion === :parabolic &&
        models.lo_population === :thermal && models.electron_electron.mode === :none ||
        throw(ArgumentError("linked cold builder requires $screening screening, parabolic dispersion, thermal LO and no electron-electron channel"))
    return (;plan,point,execution,configuration,raw)
end

function _linked_cold_units(p,s,scattering)
    energy = ustrip(u"eV",p.ħωᴸᴼ)
    return Dict{String,Any}(
        "energy_scale_eV"=>s.E₀_eV,"length_scale_nm"=>s.L₀_m*1e9,
        "energy_reference_eV"=>ustrip(u"eV",p.E_ref),
        "temperature_K"=>ustrip(u"K",p.Tᴸ),"lo_temperature_K"=>ustrip(u"K",p.Tᴸᴼ),
        "lo_phonon_energy_eV"=>energy,"lo_displacement"=>energy/s.E₀_eV,
        "lo_bose"=>scattering.LO ? inv(expm1(energy/ustrip(u"eV",QCLDomain.CODATA.kᴮₑᵥ*p.Tᴸᴼ))) : 0.,
        "lo_enabled"=>scattering.LO,
        "heterointerfaces_nm"=>ustrip.(u"nm",p.interfaces),
        "energy_axis"=>"(E - energy_reference_eV) / energy_scale_eV",
        "radial_measure"=>"dimensionless kappa*d(kappa)/(2*pi), kappa=k*L0",
    )
end

function _linked_cold_checkpoint(path,settings;cases=(),header_only=false,destination=nothing)
    (;plan,point,execution,configuration,raw) = _resolve_linked_cold_configuration(path,settings)
    p,n,s = configuration.physical,configuration.numerical,configuration.scales
    units = _linked_cold_units(p,s,configuration.scattering)
    measures = _linked_kernel_measures(settings,configuration.scattering)
    !isnothing(settings.angular_tolerance) && isempty(measures.angular_error_channels) &&
        throw(ArgumentError("angular_tolerance requires LO, IFR or ionized impurity scattering"))
    nfaces = configuration.scattering.IFR ? length(p.interfaces) : 0
    storage = _linked_storage(n.N_E,n.N_k,n.N_z,settings.local_rank,n.N_b,2n.P_basis+1;nfaces)
    quadrature = _linked_quadrature_bytes(n.N_z,settings.local_rank,n.N_φ,n.N_qz,settings;
        lo=configuration.scattering.LO)
    quadrature <= typemax(Int)-storage.input || throw(ArgumentError("linked input exceeds address space"))
    dimensions = (;ne=n.N_E,nk=n.N_k,nz=n.N_z,r=settings.local_rank,nb=n.N_b,
        nfaces,geo=(;offsets=-n.P_basis:n.P_basis,voltage=point.voltage_per_period_V/s.E₀_eV))
    for case in cases
        recipe = case.options.recipe
        _linked_lo_displacement(recipe;quantum=units["lo_displacement"])
        get(recipe,"max_nodes",n.N_E) >= n.N_E ||
            throw(ArgumentError("linked energy budget is below the cold input axis size"))
        if !header_only && isnothing(destination) && isnothing(case.condition)
            _linked_map_admission(dimensions,recipe,case.options;before_loading=true)
        end
    end
    if isnothing(destination)
        _admit_execution_resources(;memory_bytes=storage.input+quadrature,blas_threads=1)
    else
        _admit_execution_resources(;memory_bytes=storage.input+quadrature,disk_bytes=storage.input,
            directory=_linked_output_directory(destination))
    end
    grids = build_grids(p,n,s)
    cuts = _spatial_grid_faces_nm(grids, s)
    required = _required_spatial_interfaces(p)
    _check_spatial_interfaces(cuts,required)
    if header_only
        identity = merge(units,Dict("input_kind"=>"declared_cold","kernel_measures"=>measures,
            "scientific_fingerprint"=>scientific_plan_dict(plan)["scientific_fingerprint"]))
        return (;identity,current_midpoints=cuts,required_spatial_faces=required,
            layer_passport_sha=nothing,layer_device_binding="declared cold configuration",
            problem=dimensions)
    end
    profiles = build_profiles(p,n,s,grids)
    geometry, diagnostics = LinkedCore.linked_reference_geometry(p,n,s,grids,profiles;
        localization=settings.localization,local_rank=settings.local_rank,
        projection_tolerance=settings.projection_tolerance)
    kernels = _linked_kernels(p,s,grids,profiles,geometry.local_frame,
        configuration.scattering,settings;roughness=settings.roughness)
    isapprox(kernels.kernel.bose,units["lo_bose"];rtol=64eps(Float64)) ||
        throw(ArgumentError("linked kernel Bose factor differs from the declared LO thermostat"))
    rank = size(geometry.local_frame,2)
    nk = length(grids.κ)
    anchor = zeros(ComplexF64,rank,rank,nk,length(COLLISION_CHANNELS))
    problem = LinkedCore.linked_reference_problem(geometry,p,s,grids,kernels.kernel,anchor)
    seed_broadening = QCLNumerics.effective_seed_parameters(n,s).effective_scaled
    thermal_energy = ustrip(u"eV",QCLDomain.CODATA.kᴮₑᵥ*p.Tᴸ)/s.E₀_eV
    cold = LinkedCore.linked_fermi_seed(problem;broadening=seed_broadening,thermal_energy)
    length_nm = s.L₀_m*1e9
    radial_nodes = grids.κ ./ length_nm
    physics = Dict{String,Any}(key=>raw[key] for key in ("physical","physical_models","scattering","scales"))
    physics["roughness"] = String(settings.roughness)
    physics["causal_anchor"] = "zero"
    physics["hartree_eV"] = 0.0
    geometry_model_id = bytes2hex(sha256(QCLApplicationRuntime.canonical_bytes(physics)))
    device = something(execution.author_device,geometry_model_id)
    physics_id = scientific_plan_dict(plan)["scientific_fingerprint"]
    numerical_identity = Dict(name=>bytes2hex(sha256(reinterpret(UInt8,vec(array))))
        for (name,array) in (
            "energy"=>problem.en,"energy_weights"=>problem.we,"radial_weights"=>problem.wk,
            "modes"=>geometry.modes,"local_frame"=>geometry.local_frame,"hamiltonian"=>geometry.hamiltonian,
            "hops"=>geometry.hops,"seed"=>cold.seed,"anchor"=>anchor,
            "lo_covariance"=>kernels.kernel.lo_covariance,
            "impurity_covariance"=>kernels.kernel.impurity_covariance,
            "acoustic"=>kernels.kernel.acoustic,"alloy"=>kernels.kernel.alloy,
            "interface_pair"=>kernels.kernel.interface_pair,"interface_probes"=>kernels.kernel.interface_probes,
        ))
    parameters = Dict(string(key)=>(value isa Symbol ? String(value) : value)
        for (key,value) in pairs(settings) if value !== nothing)
    recipe = bytes2hex(sha256(sprint(io->TOML.print(io,parameters;sorted=true))))
    input_id = _linked_input_id(physics_id,merge(numerical_identity,Dict("cold_recipe"=>recipe)))
    spatial = (;model=geometry_model_id,faces=cuts,interfaces=units["heterointerfaces_nm"])
    relative_mu = cold.chemical_potential*s.E₀_eV
    units["seed_chemical_potential_relative_eV"] = relative_mu
    units["seed_chemical_potential_absolute_eV"] = relative_mu + units["energy_reference_eV"]
    origin = Dict(
        "physics"=>physics,"numerical"=>raw["numerical"],"construction"=>parameters,
        "seed_broadening_eV"=>seed_broadening*s.E₀_eV,
        "seed_chemical_potential_eV"=>relative_mu,
        "seed_sheet_density_cm2"=>cold.sheet_density_cm2,
        "geometry_diagnostics"=>diagnostics,"longitudinal_quadrature"=>kernels.longitudinal,
        "kernel_measures"=>measures,
        "core"=>_package_revision(QCLNEGF),"runner"=>_package_revision(@__MODULE__),
    )
    merge!(origin,units)
    identity = Dict{String,Any}(
        "cold_origin"=>origin,
        "id"=>input_id, "device"=>device,"temperature_K"=>point.temperature_K,
        "scientific_fingerprint"=>physics_id,"input_spec_sha256"=>recipe,
        "input_seed_sha256"=>numerical_identity["seed"],"source_geometry_model_sha256"=>geometry_model_id,
        "asset_sha256"=>numerical_identity, "input_kind"=>"declared_cold",
        "causal_anchor"=>"zero_explicit", "initial_hartree_eV"=>0.0,
        "execution_scope"=>"fixed-Hartree linked map", "donor_profile"=>"declared layer distribution",
        "reference_geometry"=>diagnostics,
        "seed_sheet_density_cm2"=>cold.sheet_density_cm2,
        "seed_chemical_potential_eV"=>relative_mu,
        "angular_estimated_relative_error"=>isnothing(kernels.angular_relative_errors) ?
            nothing : maximum(kernels.angular_relative_errors),
    )
    merge!(identity,units)
    return (;problem,seed=cold.seed,identity,current_midpoints=cuts,radial_nodes,spatial,
        interface_sites=kernels.interface_sites)
end
