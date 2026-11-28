import QCLNEGF.LinkedTransport as LinkedCore

function _resolve_linked_cold_configuration(path, settings)
    definition = _load_yaml_mapping(path)
    if !isempty(settings.numerical)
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
    configuration = _resolve_configuration(raw,configuration.provenance)
    models = configuration.physical_models
    models.screening === :fixed && models.dispersion === :parabolic &&
        models.lo_population === :thermal && models.electron_electron.mode === :none ||
        throw(ArgumentError("linked cold builder requires fixed screening, parabolic dispersion, thermal LO and no electron-electron channel"))
    return (;plan,point,execution,configuration,raw)
end

function _linked_cold_checkpoint(path, settings)
    (;plan,point,execution,configuration,raw) = _resolve_linked_cold_configuration(path,settings)
    p,n,s = configuration.physical,configuration.numerical,configuration.scales
    grids = build_grids(p,n,s)
    profiles = build_profiles(p,n,s,grids)
    geometry, diagnostics = LinkedCore.linked_reference_geometry(p,n,s,grids,profiles;
        localization=settings.localization,local_rank=settings.local_rank,
        projection_tolerance=settings.projection_tolerance)
    kernels = LinkedCore.linked_reference_kernels(p,s,grids,profiles,geometry.local_frame,
        configuration.scattering;roughness=settings.roughness,
        angular_tolerance=settings.angular_tolerance,angular_depth=settings.angular_depth,
        longitudinal_tolerance=settings.longitudinal_tolerance)
    rank = size(geometry.local_frame,2)
    nk = length(grids.κ)
    anchor = zeros(ComplexF64,rank,rank,nk,length(COLLISION_CHANNELS))
    problem = LinkedCore.linked_reference_problem(geometry,p,s,grids,kernels.kernel,anchor)
    seed_broadening = QCLNumerics.effective_seed_parameters(n,s).effective_scaled
    thermal_energy = ustrip(u"eV",QCLDomain.CODATA.kᴮₑᵥ*p.Tᴸ)/s.E₀_eV
    cold = LinkedCore.linked_fermi_seed(problem;broadening=seed_broadening,thermal_energy)
    length_nm = s.L₀_m*1e9
    cuts = [0.; cumsum(grids.wˣ)] .* length_nm
    interfaces = Float64[ustrip(u"nm", z) for z in p.interfaces]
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
    tolerance_nm = 16eps(Float64)*max(maximum(abs,cuts),last(cuts)-first(cuts))
    fitted = all(interface -> count(cut -> abs(cut-interface)<=tolerance_nm,cuts)==1,interfaces)
    spatial = fitted ? (;model=geometry_model_id,faces=cuts,interfaces) : nothing
    origin = Dict(
        "physics"=>physics,"numerical"=>raw["numerical"],"construction"=>parameters,
        "seed_broadening_eV"=>seed_broadening*s.E₀_eV,
        "seed_chemical_potential_eV"=>cold.chemical_potential*s.E₀_eV,
        "seed_sheet_density_cm2"=>cold.sheet_density_cm2,
        "geometry_diagnostics"=>diagnostics,"longitudinal_quadrature"=>kernels.longitudinal,
        "core"=>_package_revision(QCLNEGF),"runner"=>_package_revision(@__MODULE__),
    )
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
        "seed_chemical_potential_eV"=>cold.chemical_potential*s.E₀_eV,
        "angular_estimated_relative_error"=>isnothing(kernels.angular_relative_errors) ?
            nothing : maximum(kernels.angular_relative_errors),
    )
    return (;problem,seed=cold.seed,identity,current_midpoints=cuts,radial_nodes,spatial,
        interface_sites=kernels.interface_sites)
end
