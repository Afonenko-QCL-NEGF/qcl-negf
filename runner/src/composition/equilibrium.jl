include("equilibrium_matsubara.jl")
include("equilibrium_bdd_screen.jl")
include("equilibrium_bdd_field.jl")

const _EQUILIBRIUM_SCHEMA = "qcl-negf-equilibrium/v1"
const _EQUILIBRIUM_RESIDUAL_LIMIT = 1e-8
const _EQUILIBRIUM_LA_FIELDS = ("la_cutoff_meV","la_vertex","la_nangle","la_order",
    "la_phase_limit","la_algorithm")

_equilibrium_guard_available() = isdefined(LinkedCore,:la_guard_storage) &&
    hasmethod(LinkedCore.linked_equilibrium,Tuple{LinkedCore.LinkedProblem},(:la_guard,))

function _equilibrium_acoustic(cfg)
    model = get(cfg,"acoustic_model","elastic")
    if model == "elastic"
        any(k->haskey(cfg,k),_EQUILIBRIUM_LA_FIELDS) &&
            throw(ArgumentError("LA options require acoustic_model = \"inelastic\""))
        return nothing
    end
    model == "inelastic" || throw(ArgumentError("unknown acoustic model"))
    all(k->isdefined(LinkedCore,k),(:linked_inelastic_la,:with_inelastic_la,:la_storage)) ||
        throw(ArgumentError("the loaded Core lacks inelastic LA"))
    algorithm = get(cfg,"la_algorithm","direct")
    algorithm in ("direct","guarded_local_fft") || throw(ArgumentError("unknown LA algorithm"))
    if algorithm == "guarded_local_fft"
        get(cfg,"spectral_scatter",false) === true ||
            throw(ArgumentError("guarded_local_fft requires spectral_scatter"))
        _equilibrium_guard_available() ||
            throw(ArgumentError("the loaded Core lacks guarded_local_fft"))
    end
    cutoff = get(cfg,"la_cutoff_meV",nothing)
    vertex = get(cfg,"la_vertex","cell")
    nangle = get(cfg,"la_nangle",32)
    order = get(cfg,"la_order",16)
    phase_limit = get(cfg,"la_phase_limit",8.0)
    positive(x) = x isa Union{Int,Float64} && isfinite(x) && x > 0
    positive(cutoff) || throw(ArgumentError("a positive finite la_cutoff_meV is required"))
    vertex in ("cell","point") && nangle isa Int && 0 < nangle <= typemax(Int)÷2 &&
        order isa Int && 2 <= order <= 128 && positive(phase_limit) ||
        throw(ArgumentError("invalid LA vertex, angular count, Gauss order or phase limit"))
    return (;algorithm,cutoff_meV=Float64(cutoff),vertex,nangle,order,phase_limit=Float64(phase_limit))
end

_equilibrium_acceleration_available() = hasmethod(LinkedCore.linked_equilibrium,
    Tuple{LinkedCore.LinkedProblem},(:spectral_scatter,:packed_vertices,:packed_kinetics,:poisson_interval))

function _equilibrium_options(cfg)
    spectral = get(cfg,"spectral_scatter",false)
    packed = get(cfg,"packed_vertices",false)
    kinetics = get(cfg,"packed_kinetics",false)
    interval = get(cfg,"poisson_interval",0)
    spectral isa Bool && packed isa Bool && kinetics isa Bool ||
        throw(ArgumentError("spectral_scatter, packed_vertices and packed_kinetics must be Boolean"))
    !packed || spectral ||
        throw(ArgumentError("packed_vertices requires spectral_scatter"))
    !kinetics || packed || throw(ArgumentError("packed_kinetics requires packed_vertices"))
    if kinetics && get(cfg,"acoustic_model","elastic") == "inelastic" && !isdefined(LinkedCore,:LinkedKineticPlan)
        throw(ArgumentError("the loaded Core lacks packed kinetics with inelastic LA"))
    end
    interval isa Int && (iszero(interval) ||
        (0 < interval < cfg["max_dress"] && cfg["poisson_steps"] >= 2)) ||
        throw(ArgumentError("poisson_interval must be zero or a positive integer below max_dress with at least two Poisson cycles"))
    if (spectral || interval > 0) && !_equilibrium_acceleration_available()
        throw(ArgumentError("the loaded Core lacks the requested equilibrium acceleration options"))
    end
    return (;spectral_scatter=spectral,packed_vertices=packed,packed_kinetics=kinetics,poisson_interval=interval)
end

# Размерности проверяются в BigInt до разрешения точки и построения осей.
# В карточке задаётся полное нечётное число периодов, в Core — число соседей.
function _equilibrium_card(path)
    isfile(path) || throw(ArgumentError("missing equilibrium card $path"))
    bytes = read(path)
    digest = bytes2hex(sha256(bytes))
    cfg = try
        TOML.parse(String(bytes))
    catch error
        error isa TOML.ParserError || rethrow()
        throw(ArgumentError("invalid equilibrium TOML: $(sprint(showerror,error))"))
    end
    integers = ("modes","periods","rank","rings","angles","qz_nodes",
        "energy_lo_min","energy_lo_max","lo_steps","max_dress","free_steps","poisson_steps")
    reals = ("donor_center_nm","kmax_nm_inv","qmax_nm_inv","phase","projection_limit",
        "eta_meV","seed_meV","mix","tolerance","poisson_mix","poisson_tolerance")
    allowed = ("schema","study","roughness","cells","gauss_edges","gauss_orders",
        "angular_tolerance","angular_depth","longitudinal_tolerance","lo_longitudinal",
        "fft","dump_modes","dump_sources","spectral_scatter","packed_vertices","packed_kinetics","poisson_interval",
        "acoustic_model",_EQUILIBRIUM_LA_FIELDS...,_EQUILIBRIUM_FIELD_FIELDS...,_MATSUBARA_KEYS...,integers...,reals...)
    for key in keys(cfg)
        key in allowed || throw(ArgumentError("unknown equilibrium field $key"))
    end
    get(cfg,"schema",nothing) == _EQUILIBRIUM_SCHEMA ||
        throw(ArgumentError("unsupported equilibrium schema"))
    study = get(cfg,"study",nothing)
    study isa String && !isempty(study) || throw(ArgumentError("missing equilibrium study"))
    get(cfg,"roughness",nothing) in ("gaussian","exponential") ||
        throw(ArgumentError("invalid interface roughness model"))
    for name in ("fft","dump_modes")
        get!(cfg,name,false) isa Bool || throw(ArgumentError("$name must be Boolean"))
    end
    sources = get!(cfg,"dump_sources",cfg["dump_modes"])
    sources isa Bool || throw(ArgumentError("dump_sources must be Boolean"))
    sources && !cfg["dump_modes"] && throw(ArgumentError("dump_sources requires dump_modes"))
    sources && !hasmethod(LinkedCore.linked_equilibrium,Tuple{LinkedCore.LinkedProblem},(:used_sink,)) &&
        throw(ArgumentError("the loaded Core cannot export the applied source"))
    get!(cfg,"poisson_mix",0.5)
    get!(cfg,"poisson_tolerance",1e-7)
    for name in integers
        get(cfg,name,nothing) isa Int || throw(ArgumentError("$name must be an integer"))
    end
    finite_number(x) = x isa Union{Int,Float64} && isfinite(x)
    for name in reals
        finite_number(get(cfg,name,nothing)) || throw(ArgumentError("$name must be finite"))
    end
    cells = get(cfg,"cells",nothing)
    cells isa AbstractVector && !isempty(cells) && all(x->x isa Int && x>0,cells) ||
        throw(ArgumentError("positive cell counts are required for all layers"))
    nz,np,nk,r = sum(big,cells),cfg["periods"],cfg["rings"],cfg["rank"]
    a,b,lo = cfg["energy_lo_min"],cfg["energy_lo_max"],cfg["lo_steps"]
    nz >= 3 && np >= 3 && isodd(np) && 1 <= cfg["modes"] <= r <= nz && nk >= 2 &&
        cfg["angles"] >= 4 && cfg["qz_nodes"] >= 3 && a < 0 < b && big(b)-a > 2 && lo > 0 &&
        cfg["kmax_nm_inv"] > 0 && cfg["qmax_nm_inv"] > 0 ||
        throw(ArgumentError("invalid equilibrium grid dimensions or cutoffs"))
    0 <= cfg["projection_limit"] < 1 && cfg["seed_meV"] > 0 && cfg["eta_meV"] >= 0 &&
        0 < cfg["mix"] <= 1 && 0 < cfg["tolerance"] < 1 &&
        cfg["max_dress"] > 0 && cfg["free_steps"] > 0 && cfg["poisson_steps"] >= 0 &&
        cfg["poisson_tolerance"] > 0 && 0 < cfg["poisson_mix"] <= 1 ||
        throw(ArgumentError("invalid equilibrium iteration controls"))
    if haskey(cfg,"gauss_edges") || haskey(cfg,"gauss_orders")
        edges,orders = get(cfg,"gauss_edges",nothing),get(cfg,"gauss_orders",nothing)
        edges isa AbstractVector && orders isa AbstractVector &&
            all(finite_number,edges) && all(x->x isa Int && x>=2,orders) &&
            length(edges)==length(orders)+1 && !isempty(orders) &&
            sum(big,orders)==nk && first(edges)==0 && last(edges)==1 && all(>(0),diff(edges)) ||
            throw(ArgumentError("Gauss panels must partition [0,1] and their orders must sum to rings"))
    end
    ne = 1 + lo*(big(b)-a)
    _equilibrium_field_options!(cfg,ne)
    quadrature = _linked_quadrature(cfg)
    options = _equilibrium_options(cfg)
    acoustic = _equilibrium_acoustic(cfg)
    _equilibrium_matsubara_options(cfg)
    return (;cfg,nz,ne,digest,study=abspath(dirname(path),study),quadrature,options,acoustic)
end

function _equilibrium_admission(input,destination; la_storage=nothing,la_guard_storage=nothing,
        contour_grid=nothing)
    (;cfg,nz,ne) = input
    r,np,nk,nb = big.((cfg["rank"],cfg["periods"],cfg["rings"],cfg["modes"]))
    modes = nb*np
    # Две пары L/U для каждого канала, суммарные поля, заполнения,
    # ковариации, матрицы PV, базис окна, рабочая память по потокам,
    # оси квадратуры, история и запас на JIT и временные объекты.
    threads = Threads.nthreads(:default)
    # Одна общая H[:,:,k] типа ComplexF64 на каждое кольцо. LinkedProblem
    # сохраняет исходный массив геометрии, рабочие матрицы идут отдельно.
    hamiltonian = sizeof(ComplexF64)*modes^2*nk
    # Чувствительность к шагу. На последнем свободном проходе копятся
    # две знакопеременные суммы по кольцам, без оси энергии в памяти.
    resolution = 2hamiltonian + sizeof(ComplexF64)*(2modes^2 + (nz+2+2r)*modes + 3r^2)
    work = 36r^2*ne*nk + 4ne^2 + 5nz^2*nk^2 + 3nz*ne*nk + 16(nz*np)^2 +
        threads*(16nz^2*nk + 64modes^2 + 12r^2*ne)
    # Половина пар колец для каждой из двух взаимных ковариаций,
    # общий базис произведений и матрицы построения по потокам.
    vertices = input.options.packed_vertices ?
        8r^4*nk*(nk+1) + 16(nz*r^2 + threads*(nz^2+nz*r^2+r^4)) : 0
    quadrature = _linked_quadrature_bytes(nz,r,cfg["angles"],cfg["qz_nodes"],input.quadrature)
    dump = cfg["dump_modes"] ? 64modes^2*ne*nk + 16(nz*np*modes+nz*r+(nz+1)*nk+ne+nk) : 0
    history = big(cfg["max_dress"])*max(1,cfg["poisson_steps"])
    summary = 4big(2)^20 + 1024history + 128(ne+nz+nk+cfg["qz_nodes"]) +
        (16384 + 512nz + 512nk)*cfg["free_steps"]
    # Отдельная запись контроля LA для каждой итерации одевания.
    isnothing(la_guard_storage) || (summary += 512history)
    # Обе матрицы записываются при их использовании, без второй копии
    # по всем энергиям в памяти. В расчёте места на диске нужны обе.
    source_dump = cfg["dump_sources"] ? 2sizeof(Float64)*r^2*2ne*nk*length(COLLISION_CHANNELS) : 0
    # При продолжении в поле та же матрица уже входит в field_H0.
    h0_dump = cfg["dump_sources"] && !haskey(cfg,"field_steps") ? hamiltonian : 0
    matsubara = _is_matsubara(cfg) ? _matsubara_storage(input,la_storage,contour_grid) : nothing
    if !isnothing(matsubara)
        dump,source_dump,h0_dump = matsubara.dump,matsubara.sources,0
        # Здесь max_dress ограничивает все шаги вместе с обновлениями U.
        # Узлы вещественной оси нужны только для построения модели сдвигов.
        summary = 4big(2)^20 + 128(ne+nz+nk+cfg["qz_nodes"]) + matsubara.history
        work = 5nz^2*nk^2 + 16(nz*np)^2 + threads*(16nz^2*nk+64modes^2) + 64ne
        resolution = 0
    end
    disk = dump + source_dump + h0_dump + 2summary
    memory = 512big(2)^20 + hamiltonian + resolution + 8work + dump + 2summary + quadrature + vertices
    if !isnothing(la_storage)
        # Два вектора весов и список активных сдвигов в сводке.
        memory += la_storage.peak + 256ne
        disk += 256ne
    end
    isnothing(la_guard_storage) || (memory += la_guard_storage.peak)
    field = isnothing(matsubara) ? _equilibrium_field_storage(input,la_storage) :
        _bdd_field_storage(input,contour_grid)
    isnothing(matsubara) || (memory += matsubara.memory)
    memory += field.memory
    disk += field.disk
    max(memory,disk) <= typemax(Int) || throw(ArgumentError("equilibrium storage exceeds address space"))
    environment = _admit_execution_resources(;memory_bytes=Int(memory),disk_bytes=Int(disk),
        directory=_linked_output_directory(destination))
    environment["packed_vertices_bytes"] = Int(vertices)
    environment["resolution_bytes"] = Int(resolution)
    environment["source_dump_bytes"] = Int(source_dump)
    environment["thermal_hamiltonian_bytes"] = Int(h0_dump)
    if !isnothing(matsubara)
        environment["matsubara_storage"] = Dict(String(k)=>Int(v) for (k,v) in pairs(matsubara))
    end
    iszero(field.memory) || (environment["field_storage"] = _equilibrium_plain(field))
    for (name,storage) in (("la_storage",la_storage),("la_guard_storage",la_guard_storage))
        isnothing(storage) || (environment[name] = Dict(String(k)=>Int(v) for (k,v) in pairs(storage)))
    end
    return environment
end

# Разрешение устройства и осей уже покрыто первым допуском. До построения
# базиса и любых ковариаций проверяем полный бюджет по фактическому шагу.
function _equilibrium_la_admission!(input,point,destination)
    (;p,n,s,g,witness) = point
    a = input.acoustic
    step,stride = LinkedCore._thermal_spacing(g.ε,scaled_value(p.ħωᴸᴼ,s,:energy))
    tol = 32eps(Float64)*maximum(abs,g.ε)
    stride == input.cfg["lo_steps"] && length(g.ε) == n.N_E &&
        abs(first(g.ε)-scaled_value(n.E_min-p.E_ref,s,:energy)) <= tol &&
        abs(last(g.ε)-scaled_value(n.E_max-p.E_ref,s,:energy)) <= tol ||
        throw(ArgumentError("LA and LO energy axes differ"))
    kmax = input.cfg["kmax_nm_inv"] * (s.L₀_m*1e9)
    length(g.κ) == length(g.wᵏ) == n.N_k && all(isfinite,g.κ) &&
        0 <= first(g.κ) && all(>(0),diff(g.κ)) && last(g.κ) <= kmax*(1+32eps(Float64)) &&
        all(>(0),g.wᵏ) && isapprox(sum(g.wᵏ),kmax^2/(4π);rtol=128eps(Float64)*n.N_k) ||
        throw(ArgumentError("LA requires ordered radii and a positive radial measure"))
    cutoff = ustrip(u"J",a.cutoff_meV*u"meV")/s.E₀_J
    kT = ustrip(u"J",QCLDomain.CODATA.kᴮ*p.Tᴸ)/s.E₀_J
    all(x->isfinite(x) && x>0,(kT,ustrip(p.ρ_m),ustrip(p.v_s),abs(ustrip(p.Ξ)))) ||
        throw(ArgumentError("invalid LA material parameters or temperature"))
    0 < cutoff/step <= n.N_E-1 || throw(ArgumentError("LA cutoff outside represented energy band"))
    shifts = ceil(Int,cutoff/step)
    workers = min(Threads.nthreads(:default),n.N_k)
    axes = (n.N_z,input.cfg["rank"],n.N_k,n.N_E,shifts)
    la_storage = LinkedCore.la_storage(axes...,workers)
    la_guard_storage = a.algorithm == "guarded_local_fft" ?
        LinkedCore.la_guard_storage(axes...,min(workers,n.N_E)) : nothing
    contour_grid = get(input.cfg,"matsubara_contour",false) ?
        LinkedCore.linked_contour_grid(stride,scaled_value(p.ħωᴸᴼ,s,:energy),kT) : nothing
    environment = _equilibrium_admission(input,destination;la_storage,la_guard_storage,contour_grid)
    witness["acoustic"] = _equilibrium_plain((;model="inelastic",elastic=false,
        a...,workers,shifts,step,cutoff,kT,temperature_K=witness["lattice_K"]))
    return environment
end

function _equilibrium_point(input)
    (;cfg,study) = input
    isfile(study) || throw(ArgumentError("missing equilibrium study $study"))
    bytes = read(study)
    study_sha256 = bytes2hex(sha256(bytes))
    definition = _parse_yaml_mapping(bytes,study)
    # От исследования берём только холодную физическую точку. Сетку,
    # состояние и все параметры итераций задаёт одна карточка равновесия.
    config = get(definition,"configuration",nothing)
    overrides = config isa AbstractDict ? get(config,"overrides",Dict{String,Any}()) : nothing
    overrides isa AbstractDict && !haskey(definition,"variants") &&
        all(in(("physical","physical_models","scattering","scales")),keys(overrides)) ||
        throw(ArgumentError("equilibrium study accepts physical overrides only, set numerics in the TOML card"))
    # При разрешении плана проверяется и его пробная сетка. Не допускаем
    # выделений по чужим размерам из шаблона, который поставляет устройство.
    config["overrides"] = overrides
    overrides["run"] = Dict{String,Any}("classification"=>"controlled_numerical")
    numerical = Dict{String,Any}("spatial_nodes"=>Int(input.nz),"spatial_layer_cells"=>cfg["cells"],
        "energy_nodes"=>Int(input.ne),"momentum_nodes"=>cfg["rings"],"angular_nodes"=>cfg["angles"],
        "basis_states"=>cfg["modes"],"basis_periods"=>cfg["periods"]÷2,
        "longitudinal_momentum_nodes"=>cfg["qz_nodes"])
    resolved = _resolve_linked_cold_configuration(study,(;numerical);
        screening=:density_temperature,definition)
    (;configuration,execution,point,raw) = resolved
    models,scatter,s = configuration.physical_models,configuration.scattering,configuration.scales
    p = resolve_physical_models(configuration.physical,models)
    iszero(point.voltage_per_period_V) && iszero(p.F_bias) && p.Tᴸ == p.Tᴸᴼ &&
        models.screening_temperature_K == ustrip(u"K",p.Tᴸ) ||
        throw(ArgumentError("equilibrium requires zero field and one temperature for lattice, LO and screening"))
    scatter.LO && scatter.acoustic && scatter.impurity && scatter.IFR && scatter.alloy ||
        throw(ArgumentError("equilibrium requires the five declared collision channels"))
    length(cfg["cells"]) == length(p.layers) ||
        throw(ArgumentError("cell counts must match the physical layer passport"))
    phase = cfg["phase"]/cfg["lo_steps"]
    energy(index) = p.E_ref + p.ħωᴸᴼ*(index+phase)
    n = NumericalParameters(;N_z=Int(input.nz),N_b=cfg["modes"],P_basis=cfg["periods"]÷2,
        spatial_layer_cells=cfg["cells"],N_E=Int(input.ne),N_k=cfg["rings"],N_φ=cfg["angles"],
        E_min=energy(cfg["energy_lo_min"]),E_max=energy(cfg["energy_lo_max"]),M_E=p.ħωᴸᴼ,
        k_max=cfg["kmax_nm_inv"]*u"nm^-1",qz_max=cfg["qmax_nm_inv"]*u"nm^-1",
        N_qz=cfg["qz_nodes"],η_seed=cfg["seed_meV"]*u"meV")
    g = build_grids(p,n,s)
    if haskey(cfg,"gauss_edges")
        g = LinkedCore.linked_gauss_radial(g,cfg["gauss_edges"],cfg["gauss_orders"])
    end
    faces = _spatial_grid_faces_nm(g,s)
    required = _required_spatial_interfaces(p)
    _check_spatial_interfaces(faces,required)
    edges = [0.; cumsum(_layer_widths_nm(p))]
    err = maximum(abs,faces[[1;1 .+ cumsum(n.spatial_layer_cells)]] .- edges)
    tol = _spatial_face_tolerance(last(edges))
    err <= tol || throw(ArgumentError("spatial mesh differs from declared layer cell counts"))
    maximum(abs,faces .- _authored_spatial_faces(p,n)) <= tol ||
        throw(ArgumentError("spatial faces differ from declared layer mesh"))
    units = _linked_cold_units(p,s,scatter)
    stride = cfg["lo_steps"]
    shift_error = maximum(abs, g.ε[1+stride:end] .- g.ε[1:end-stride] .- units["lo_displacement"])
    shift_error <= 32eps(Float64)*maximum(abs,g.ε) ||
        throw(ArgumentError("energy grid does not resolve the declared exact LO step"))
    profiles = LinkedCore.linked_sheet_profiles(p,n,s,g,cfg["donor_center_nm"]*u"nm")
    physics = Dict(key=>deepcopy(raw[key]) for key in ("physical","physical_models","scattering","scales"))
    q_s,q_lo = ustrip(u"nm^-1",p.q_s),ustrip(u"nm^-1",p.qᴸᴼ_s)
    physics["physical"]["impurity_screening_wavenumber"] = "$q_s nm^-1"
    physics["physical"]["lo_screening_wavenumber"] = "$q_lo nm^-1"
    dose = g.wˣ .* profiles.Nᴰ
    witness = Dict{String,Any}(
        "acoustic"=>Dict{String,Any}("model"=>"elastic","elastic"=>true),
        "device_sha256"=>last(execution.author_inputs)["sha256"],"study_sha256"=>study_sha256,
        "device"=>execution.author_device,"author_inputs"=>execution.author_inputs,
        "resolved_physics"=>physics,"voltage_per_period_V"=>point.voltage_per_period_V,
        "donor_center_nm"=>cfg["donor_center_nm"],"screening_model"=>String(models.screening),
        "donor_centroid_nm"=>dot(g.x,dose)/sum(dose)*s.L₀_m*1e9,
        "donor_cells_cm2"=>dose./(s.L₀_m^2*1e4),
        "lo_longitudinal"=>String(input.quadrature.lo_longitudinal),
        "angular_method"=>isnothing(input.quadrature.angular_tolerance) ? "uniform" : "adaptive",
        "radial_method"=>haskey(cfg,"gauss_edges") ? "gauss_k_squared" : "annular",
        "sheet_cm2"=>ustrip(u"cm^-2",ionized_sheet_density(p)),
        "cells"=>cfg["cells"],"faces_nm"=>faces,"interfaces_nm"=>units["heterointerfaces_nm"],
        "required_faces_nm"=>required,"error_nm"=>err,"tolerance_nm"=>tol,
        "lattice_K"=>units["temperature_K"],"lo_K"=>units["lo_temperature_K"],
        "E0_eV"=>s.E₀_eV,"L0_m"=>s.L₀_m,"Eref_eV"=>units["energy_reference_eV"],
        "spin"=>p.g_s,"bose"=>units["lo_bose"],"roughness"=>cfg["roughness"],
        "q_s_nm_inv"=>q_s,"q_lo_nm_inv"=>q_lo,"causal_anchor"=>"zero",
        "energy_meV"=>g.ε.*s.E₀_eV.*1e3,"lo_meV"=>units["lo_phonon_energy_eV"]*1e3,
        "width_meV"=>units["lo_phonon_energy_eV"]*1e3/stride,"lo_steps"=>stride,
        "k_nm_inv"=>g.κ./(s.L₀_m*1e9),"radial_weights"=>g.wᵏ)
    if haskey(cfg,"impurity_radial")
        witness["impurity_radial"] = cfg["impurity_radial"]
    end
    return (;p,n,s,g,scatter,profiles,witness,input.quadrature,input.options)
end

function _equilibrium_attach_la!(kernel,point,frame,report)
    (;p,s,g) = point
    a = report["passport"]["acoustic"]
    all(iszero,kernel.acoustic) || error("elastic acoustic kernel still enabled")
    la = LinkedCore.linked_inelastic_la(p,s,g,frame;
        max_bytes=report["environment"]["la_storage"]["peak"],
        cutoff=a["cutoff_meV"]*u"meV",vertex=Symbol(a["vertex"]),
        nangle=a["nangle"],order=a["order"],phase_limit=a["phase_limit"],
        workers=a["workers"])
    la.workers == a["workers"] && la.vertex == Symbol(a["vertex"]) &&
        la.nangle == a["nangle"] && la.order == a["order"] && la.phase_limit == a["phase_limit"] &&
        la.physical[4] == a["temperature_K"] &&
        la.step == a["step"] && la.cutoff == a["cutoff"] && la.kT == a["kT"] &&
        la.stride == report["passport"]["lo_steps"] &&
        length(la.emission) == length(la.absorption) == a["shifts"]+1 &&
        all(isfinite,la.covariance) || error("constructed LA differs from admission")
    active = [j-1 for j in eachindex(la.emission) if !all(iszero,view(la.covariance,:,:,j,:))]
    1 in active || error("no active adjacent energy transfer in LA")
    a["active"],a["emission"],a["absorption"] = active,la.emission,la.absorption
    return LinkedCore.with_inelastic_la(kernel,la)
end

# Матрицы в сводке записаны по столбцам. Для токов и невязок первый
# индекс в TOML выбирает канал, второй — грань или компоненту R/L/U.
_equilibrium_plain(x::Union{NamedTuple,AbstractDict}) =
    Dict{String,Any}(String(k)=>_equilibrium_plain(v) for (k,v) in pairs(x) if !isnothing(v))
_equilibrium_plain(x::AbstractMatrix) = [collect(c) for c in eachcol(x)]
_equilibrium_plain(x::AbstractVector) = map(_equilibrium_plain,x)
_equilibrium_plain(x::Tuple) = collect(map(_equilibrium_plain,x))
_equilibrium_plain(x::Symbol) = String(x)
_equilibrium_plain(x) = x

function _equilibrium_publish(directory,result,filename="summary.toml")
    path,io = mktemp(directory)
    try
        TOML.print(io,result;sorted=true)
        close(io)
        _atomic_replace_file(path,joinpath(directory,filename))
    finally
        isopen(io) && close(io)
        isfile(path) && rm(path)
    end
end

function _equilibrium_binary(directory,name,array)
    path = joinpath(directory,name*".bin")
    write(path,array) == sizeof(array) || error("incomplete equilibrium file $name")
    return Dict("sha256"=>_linked_file_digest(path),"shape"=>collect(size(array)),
        "element"=>string(eltype(array)))
end

function _equilibrium_modes(directory,p,dumped)
    files = Dict{String,Any}()
    for (name,array) in zip(("R","L","U","A","modes","Q","hops","we","wk"),
            (dumped...,p.geo.modes,p.v.coordinate_frame,p.hops,p.we,p.wk))
        files[name] = _equilibrium_binary(directory,name,array)
    end
    return files
end

# Разность трапеций с шагом 2h и средних прямоугольников на том же
# отрезке в единицах h. Общие половинки крайних ячеек сокращаются.
# При чётном числе узлов последняя ячейка целиком общая. Среднее
# двух правил точно воспроизводит исходные веса, в том числе по краям.
function _energy_split_weight(e,ne)
    last = isodd(ne) ? ne : ne-1
    e > last && return 0.0
    return e == 1 || e == last ? 1.0 : iseven(e) ? -2.0 : 2.0
end

function _equilibrium_resolution(p,dL,dA,last)
    # В L уже входят спин и мера кольца, в A только dE/(2π).
    phi = @view p.geo.modes[p.geo.monitor,:]
    b = LinkedCore.centered_basis(p.geo)
    scale = norm(LinkedCore.spectral_completeness(p.geo))
    profile = zeros(p.nz)
    current = zeros(p.nz+1)
    spectrum = zeros(p.nk)
    @views for k in 1:p.nk
        x = phi*dL[:,:,k]
        for i in eachindex(profile)
            profile[i] += real(dot(phi[i+1,:],x[i+1,:]))/p.target_dimless
        end
        for i in eachindex(current)
            current[i] -= 2p.current_scale*p.hops[i,k]*imag(dot(phi[i,:],x[i+1,:]))
        end
        spectrum[k] = norm(b*dA[:,:,k]*b')/scale
    end
    all(isfinite,profile) && all(isfinite,current) && all(isfinite,spectrum) ||
        error("nonfinite equilibrium energy split")
    number = abs(sum(profile))
    l1 = sum(abs,profile)
    j = maximum(abs,current)
    reasons = String[]
    number > 1e-10 && push!(reasons,"charge_split")
    l1 > 1e-10 && push!(reasons,"profile_split")
    j > 0.05 && push!(reasons,"current_split")
    maximum(spectrum) > 1e-3 && push!(reasons,"spectral_split")
    maximum(last.spectral_error_by_ring) > 1e-3 && push!(reasons,"spectral_window")
    # Две суммы по старым узлам не видят пик, пропущенный обеими.
    return Dict{String,Any}("method"=>"energy_split_v1","off_grid"=>"unverified",
        "status"=>isempty(reasons) ? "inconclusive" : "refine","reasons"=>reasons,
        "number_fraction"=>number,"profile_L1_fraction"=>l1,
        "max_current_A_cm2"=>j,"spectral_by_ring"=>spectrum)
end

function _equilibrium_solve!(report,point,directory,start,observe,restart=nothing)
    (;p,n,s,g,scatter,profiles) = point
    cfg,witness = report["configuration"],report["passport"]
    rank = cfg["rank"]
    geo,cert = LinkedCore.linked_reference_geometry(p,n,s,g,profiles;
        local_rank=rank,projection_tolerance=cfg["projection_limit"])
    witness["projection_loss"] = cert.maximum_mode_loss
    chain = nothing
    if _is_matsubara(cfg)
        chain = LinkedCore.linked_bdd_chain(p,n,s,g,profiles,geo;
            periods=cfg["bdd_periods"],interface_count=cfg["interface_count"])
        chain.maximum_mode_loss<=cfg["projection_limit"] ||
            throw(ArgumentError("BDD scattering frame misses window modes"))
        witness["projection_loss"] = chain.maximum_mode_loss
        geo = merge(geo,(local_frame=ComplexF64.(chain.frame),))
    end
    # Флаг acoustic_phonon в устройстве означает наличие канала. Неупругая
    # модель полностью заменяет его упругую реализацию в том же слоте.
    elastic = witness["acoustic"]["elastic"]
    base = elastic ? scatter : ScatteringOptions(;LO=scatter.LO,acoustic=false,
        impurity=scatter.impurity,IFR=scatter.IFR,alloy=scatter.alloy)
    kernels = _linked_kernels(p,s,g,profiles,geo.local_frame,base,point.quadrature;
        roughness=Symbol(cfg["roughness"]),impurity_radial=Symbol(get(cfg,"impurity_radial","node")))
    kernel = elastic ? kernels.kernel :
        _equilibrium_attach_la!(kernels.kernel,point,geo.local_frame,report)
    witness["longitudinal_quadrature"] = _equilibrium_plain(kernels.longitudinal)
    witness["qz_unit"] = "1/L0"
    if !isnothing(kernels.angular_relative_errors)
        witness["angular_depth"] = point.quadrature.angular_depth
        witness["angular_estimated_relative_error"] = maximum(kernels.angular_relative_errors)
    end
    anchor = zeros(ComplexF64,rank,rank,n.N_k,length(COLLISION_CHANNELS))
    thermal = LinkedCore.linked_equilibrium_problem(geo,p,s,g,kernel,anchor)
    problem = thermal.problem
    if !elastic
        a = witness["acoustic"]
        problem.en == g.ε && problem.wk == g.wᵏ && problem.v.la === kernel.la &&
            all(iszero,problem.v.acoustic) && all(==(a["step"]),problem.we) &&
            isapprox(thermal.thermal_energy,a["kT"];rtol=64eps(Float64)) ||
            error("LA changed during thermal assembly")
    end
    isapprox(problem.v.bose,witness["bose"];rtol=64eps(Float64)) &&
        isapprox(problem.target_dimless*problem.density_scale,witness["sheet_cm2"];rtol=64eps(Float64)) &&
        isapprox(first(problem.we)*s.E₀_eV*1e3,witness["width_meV"];rtol=64eps(Float64)) ||
        error("thermal measure, donor dose or LO bath differs from the resolved passport")
    witness["width_meV"] = first(problem.we)*s.E₀_eV*1e3
    report["setup_seconds"] = time()-start
    _equilibrium_publish(directory,report)
    if !isnothing(chain)
        return _equilibrium_matsubara!(report,point,chain,thermal,directory,observe,restart)
    end
    electrostatics = iszero(cfg["poisson_steps"]) ? nothing : (;profiles,grids=g,scales=s)
    dumped = cfg["dump_modes"] ?
        ntuple(_->zeros(ComplexF64,size(problem.geo.metric)...,problem.ne,problem.nk),4) : nothing
    dL,dA = ntuple(_->zeros(ComplexF64,size(problem.geo.metric)...,problem.nk),2)
    # Core выдаёт каждое кольцо последнего свободного шага одному потоку.
    function mode_sink(e,k,R,L,U,A)
        weight = _energy_split_weight(e,problem.ne)
        @views dL[:,:,k] .+= (weight*problem.weights[e,k]).*L
        @views dA[:,:,k] .+= (weight*problem.we[e]/(2π)).*A
        if !isnothing(dumped)
            for (dst,matrix) in zip(dumped,(R,L,U,A))
                dst[:,:,e,k] .= matrix
            end
        end
    end
    meV = 1e3*s.E₀_eV
    options = _equilibrium_acceleration_available() ? point.options : (;)
    guard = get(report["environment"],"la_guard_storage",nothing)
    if !isnothing(guard)
        options = (;options...,la_guard=(;max_bytes=guard["peak"]))
    end
    source_files = Dict{String,Any}()
    if cfg["dump_sources"]
        # Core переиспользует буфер после возврата из used_sink. Сохраняем
        # вход прямо здесь, пока он соответствует R,L,U,A последнего шага.
        function used_sink(src,pv,density)
            isempty(source_files) || error("duplicate equilibrium source")
            source_files["source_used"] = _equilibrium_binary(directory,"source_used",src)
            return nothing
        end
        options = (;options...,used_sink)
    end
    timed = @timed LinkedCore.linked_equilibrium(problem;
        thermal_energy=thermal.thermal_energy,phonon_energy=thermal.phonon_energy,
        eta=cfg["eta_meV"]/meV,seed_broadening=cfg["seed_meV"]/meV,mix=cfg["mix"],
        tolerance=cfg["tolerance"],max_dress=cfg["max_dress"],free_steps=cfg["free_steps"],
        poisson_steps=cfg["poisson_steps"],electrostatics,observe,mode_sink,
        fft=cfg["fft"],poisson_mix=cfg["poisson_mix"],poisson_tolerance=cfg["poisson_tolerance"],
        options...)
    out = timed.value
    report["resolution"] = _equilibrium_resolution(problem,dL,dA,last(out.free))
    if !isnothing(guard)
        audit = out.la_guard
        audit.peak_bytes == guard["peak"] && audit.calls == length(out.history) &&
            all(k->getproperty(audit,k) == guard[String(k)],(:nfft,:width,:blocks)) ||
            error("LA guard differs from admission or dressing history")
        report["la_guard"] = _equilibrium_plain(audit)
    end
    if !isnothing(dumped)
        report["mode_files"] = _equilibrium_modes(directory,problem,dumped)
        if cfg["dump_sources"]
            haskey(source_files,"source_used") || error("missing equilibrium source")
            source_files["source_fresh"] = _equilibrium_binary(directory,"source_fresh",out.source)
            shape = [problem.r^2,2,problem.ne,problem.nk,length(COLLISION_CHANNELS)]
            all(m->m["shape"] == shape && m["element"] == "Float64",values(source_files)) ||
                error("invalid packed equilibrium source")
            merge!(report["mode_files"],source_files)
            if !haskey(cfg,"field_steps")
                report["mode_files"]["H0"] = _equilibrium_binary(directory,"H0",problem.h)
            end
            report["source_pair"] = Dict("iteration"=>length(out.free),
                "axes"=>["packed_hermitian","kinetic_component","energy","ring","channel"],
                "components"=>["Sn","Sp"],"unit"=>"E0","packing"=>"diagonal_then_upper_column_re_im")
        end
        report["mode_iteration"] = length(out.free)
        report["mode_order"] = "column-major"
        report["mode_endian"] = Base.ENDIAN_BOM == 0x04030201 ? "little" : "big"
    end
    # Три прохода на разных потенциалах нельзя складывать в одну проверку.
    cycle = last(out.history).cycle
    recent = last(out.history,3)
    dressed = out.dressed_converged && length(recent) == 3 &&
        all(r->r.cycle == cycle && r.r_sigma <= cfg["tolerance"],recent)
    poisson = out.poisson_converged && !isempty(out.outer) &&
        last(out.outer).cycle == cycle && !get(last(out.outer),:early,false)
    report["construction_converged"] = dressed
    report["jump_psd_columns"] = ["relative_min","lambda_min","E_over_E0","spectral_norm_jump","frobenius_norm_R"]
    limit = _EQUILIBRIUM_RESIDUAL_LIMIT
    report["discrete_stationary"] = dressed &&
        (isnothing(electrostatics) || poisson) && length(out.free) >= 3 &&
        all(r->r.r_sigma <= limit,recent) &&
        all(r->maximum((r.r_K,r.r_lesser,r.r_number,maximum(r.r_sigma_R_L_U))) <= limit,
            out.free[end-2:end])
    report["poisson_converged"] = poisson
    report["mu_meV"] = out.last_dressed.μ*meV
    report["mu_absolute_meV"] = report["mu_meV"] + 1e3*witness["Eref_eV"]
    for field in (:history,:initial,:last_dressed,:outer,:construction,:free)
        report[String(field)] = _equilibrium_plain(getproperty(out,field))
    end
    report["hartree_meV"] = out.potential.*meV
    report["solve_seconds"] = timed.time
    report["solve_allocated_bytes"] = timed.bytes
    _equilibrium_field!(report,point,geo,thermal,out,directory,observe,dumped)
end

"""
    run_equilibrium(card, directory; check=false, observe=identity, restart=nothing)

Проверить холодную точку с одним термостатом, точное смещение на квант LO,
геометрию, δ-слой и ресурсы. При `check=true` вернуть паспорт без построения
базиса и ковариаций и без создания каталога. Иначе записать в новый каталог
`summary.toml` со всей историей и отдельными признаками завершения и
стационарности. При заданном `matsubara_grid` решается нуль на мнимой оси
в открытой цепи БДД. Сходимость этой конструкции не устанавливает
стационарности на вещественной оси. Для перехода в поле нужны два
контрольных контура, `field_steps` и `field_stride`. Аргумент `restart`
воспроизводит начало свободной проверки из отдельного каталога на той
же карточке. Физическая проверка остаётся независимой.
"""
function run_equilibrium(card::AbstractString,directory::AbstractString;check::Bool=false,
        observe=identity,restart=nothing)
    return _run_equilibrium(card,directory;check,observe,restart)
end

function _run_equilibrium(card,directory;check=false,observe=identity,restart=nothing,expected=nothing)
    return _with_execution_threads() do
        start = time()
        output = abspath(directory)
        (ispath(output) || islink(output)) && throw(ArgumentError("equilibrium requires a new output directory"))
        input = _equilibrium_card(abspath(card))
        environment = _equilibrium_admission(input,output)
        point = _equilibrium_point(input)
        if !isnothing(input.acoustic)
            environment = _equilibrium_la_admission!(input,point,output)
        end
        report = _equilibrium_plain(Dict{String,Any}(
            "process"=>check ? "checked" : "started","environment"=>environment,
            "toolchain"=>_runtime_toolchain_provenance(),"source_identity"=>_linked_package_identity(),
            "passport"=>point.witness,"configuration"=>input.cfg,
            "execution_options"=>input.options,
            "channels"=>collect(String.(COLLISION_CHANNELS)),"input_sha256"=>input.digest,
            "poisson_enabled"=>input.cfg["poisson_steps"]>0,
            "axis_convention"=>"r_sigma_R_L_U and kms_current_A_cm2 are channel-major",
            "energy_origin"=>"energy_meV and mu_meV relative to Eref_eV, history in E0_eV",
            "measure"=>"g_s ΔE/(2π) times radial k dk/(2π), dimensionless E/E0 and k L0",
            "discrete_residual_limit"=>_EQUILIBRIUM_RESIDUAL_LIMIT,"physical_validation"=>"pending"))
        if _is_matsubara(input.cfg)
            report["measure"] = "g_s times radial k dk/(2π), Matsubara moment, dimensionless E/E0 and k L0"
            report["axis_convention"] = "rank,rank,frequency,ring,channel"
        end
        initial = isnothing(restart) ? nothing : _bdd_checkpoint(restart,report)
        isnothing(expected) || _bdd_match_plan(expected,report)
        check && return report
        mkpath(dirname(output))
        mkdir(output)
        _equilibrium_publish(output,report)
        try
            _equilibrium_solve!(report,point,output,start,observe,initial)
            report["process"] = "completed"
        catch error
            report["process"] = error isa InterruptException ? "cancelled" : "failed"
            report["error"] = sprint(showerror,error)
            rethrow()
        finally
            report["maxrss_bytes"] = Sys.maxrss()
            report["elapsed_seconds"] = time()-start
            _equilibrium_publish(output,report)
        end
        return report
    end
end

function _print_field_integrals(result,field)
    rules = field["quadrature_check"]["rules"]
    ok = filter(r->r["status"]=="ok",rules)
    limit = result["discrete_residual_limit"]
    peak = isempty(ok) ? nothing : maximum(s->maximum(s["report"]["r_source_n_p_gamma"]),ok)
    status = length(ok)!=length(rules) ? "unresolved" : peak>limit ? "mismatch" : "within_limit"
    print("QCL_FIELD_QUADRATURE resolved=",length(ok)," requested=",length(rules),
        " physical_validation=pending source_status=",status," source_limit=",limit,
        " max_source_residual=",peak)
    if length(ok)==2
        a,b = (r["report"] for r in ok)
        p = result["passport"]
        dose = p["sheet_cm2"]*1e4*p["L0_m"]^2
        print(" profile_gap_L1_fraction=",sum(abs,a["profile"]-b["profile"])/dose,
            " max_current_gap_A_cm2=",maximum(abs,a["current_A_cm2"]-b["current_A_cm2"]),
            " fresh_balance_gap_W_cm2=",abs(a["balance"]["field_plus_fresh_W_cm2"]-
                b["balance"]["field_plus_fresh_W_cm2"]))
    end
    println()
end

function _equilibrium_cli(arguments)
    length(arguments) >= 2 || throw(ArgumentError("equilibrium expects CARD OUTPUT [--check true] [--restart RESULT]"))
    options = _cli_options(arguments[3:end],("--check","--restart"))
    check = haskey(options,"--check")
    check && options["--check"] != "true" && throw(ArgumentError("--check only accepts true"))
    observe = function(record)
        println("QCL_STEP ",record)
        flush(stdout)
    end
    result = run_equilibrium(arguments[1],arguments[2];check,observe,restart=get(options,"--restart",nothing))
    if check
        TOML.print(stdout,result;sorted=true)
    else
        if haskey(result,"matsubara")
            row = result["matsubara"]
            println("QCL_MATSUBARA status=",row["status"]," free=",row["free_count"],
                " mu_meV=",result["mu_meV"]," physical_validation=pending")
            if haskey(row,"contour")
                pair = row["contour"]
                println("QCL_CONTOUR passed=",pair["passed"]," profile_L1_fraction=",pair["profile_L1"],
                    " max_charge_error=",maximum(abs(r["number"]-1) for r in pair["rules"]),
                    " max_r_P=",maximum(r["r_P"] for r in pair["rules"])," physical_validation=pending")
            end
            if haskey(row,"continuation")
                c = row["continuation"]
                println("QCL_BDD_FIELD status=",c["status"]," stride=",c["stride"],
                    " free=",c["free_count"]," restart=",c["resume"]," physical_validation=pending")
                s = c["screen"]
                println("QCL_BDD_SCREEN verdict=",s["verdict"]," scope=",s["scope"],
                    " failed=",join(s["failed"],",")," missing=",join(s["missing"],","))
            end
            println("QCL_COMPLETE dwell=",result["solve_seconds"]," mu_meV=",result["mu_meV"],
                " construction_converged=",result["construction_converged"],
                " discrete_stationary=",result["discrete_stationary"])
            return 0
        end
        probe = result["resolution"]
        println("QCL_RESOLUTION status=",probe["status"]," reasons=",join(probe["reasons"],','),
            " off_grid=",probe["off_grid"]," number_fraction=",probe["number_fraction"],
            " profile_L1_fraction=",probe["profile_L1_fraction"],
            " max_current_A_cm2=",probe["max_current_A_cm2"],
            " max_spectral=",maximum(probe["spectral_by_ring"]))
        if haskey(result,"field")
            field = result["field"]
            rows = field["history"]
            row = last(rows)
            if haskey(field,"phase_check")
                samples = field["phase_check"]["samples"]
                ok = filter(x->x["status"]=="ok",samples)
                limit = result["discrete_residual_limit"]
                peak = isempty(ok) ? nothing : maximum(s->maximum(s["r_source_n_p_gamma"]),ok)
                status = length(ok)!=length(samples) ? "unresolved" : peak>limit ? "mismatch" : "within_limit"
                println("QCL_FIELD_PHASE resolved=",length(ok),
                    " requested=",length(samples)," physical_validation=pending",
                    " source_status=",status," source_limit=",limit," max_source_residual=",peak)
            end
            haskey(field,"quadrature_check") && _print_field_integrals(result,field)
            screen = field["channel_screen"]
            for key in ("used","fresh")
                item = screen[key]
                println("QCL_FIELD_CHANNELS limit_A_cm2=",screen["limit_A_cm2"],
                    " source=",key," first_violation=",item["first_violation"],
                    " violating_steps=",item["violating_steps"]," peak_step=",item["step"],
                    " peak_channel=",item["channel"]," signed_peak_A_cm2=",item["signed_peak_A_cm2"])
            end
            println("QCL_FIELD steps=",field["steps"]," stride=",field["stride"],
                " direct_steps=",count(r->r["audited"],rows)," direct_fallback=",field["direct_fallback"],
                " last_node_r_number=",row["r_number"]," last_r_K=",row["r_K"],
                " last_fresh_balance_W_cm2=",row["balance"]["field_plus_fresh_W_cm2"],
                " last_max_spectral=",maximum(row["spectral_error_by_ring"]),
                " trajectory_verified=",field["trajectory_verified"],
                " physical_validation=",field["physical_validation"])
        end
        println("QCL_COMPLETE dwell=",result["solve_seconds"]," mu_meV=",result["mu_meV"],
            " construction_converged=",result["construction_converged"],
            " discrete_stationary=",result["discrete_stationary"])
    end
    return 0
end
