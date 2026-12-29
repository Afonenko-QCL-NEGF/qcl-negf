# Сравнение W и БДД при физических ненулевых k. Вершина LO измеряется
# на собственных состояниях без столкновений. Это не расчёт ВАХ.
module MS30Spectrum
include("../../iv29/spectrum/wannier.jl")

const MODES = (5,8,11,14,17)
const HALF_INDICES = 44:76
const VERTEX_AT = (52,54,70)
const MAX_BYTES = 2 * 1024^3

function scan_input(application)
    occursin(r"^[0-9a-f]{40}$", application) || error("неверная ревизия приложения")
    @assert realpath(dirname(pathof(Runner))) == realpath("runner/src")
    @assert Runner.LinkedCore === Linked
    versions = Runner._bdd_versions()
    @assert versions["tree_verified"]
    @assert get(versions["runner"], "commit", application) == application
    pkg = Pkg.dependencies()[Base.PkgId(QCLNEGF).uuid]
    @assert pkg.git_revision == versions["core_revision"]
    @assert pkg.tree_hash == versions["core_git_tree_sha1"]
    # Старые коммиты описывают только происхождение неизменной физической опоры.
    @assert digest(REFERENCE) == REFERENCE_SHA
    spec = TOML.parsefile(REFERENCE)
    for (path, sha) in spec["input_sha256"]
        digest(path) == sha || error("изменён физический вход $path")
    end
    profile = TOML.parsefile(joinpath(V843,"phases-140K.toml"))
    base = TOML.parsefile(joinpath(V843,profile["base"]))
    @assert base["cells"] == spec["v1_cells"] && base["bdd_periods"] == 9
    @assert base["rings"] == 4 && base["gauss_orders"] == ones(Int,4)
    @assert profile["unit_mV"] == 0.5734375
    files = ("lab/next/iv29/spectrum/edges.jl","lab/next/iv29/spectrum/wannier.jl",
             "lab/next/ms30/spectrum/scan.jl","runner/Project.toml","runner/Manifest.toml")
    report = Dict{String,Any}(
        "schema"=>"ms30-spectrum/v1", "application"=>application, "versions"=>versions,
        "input_sha256"=>spec["input_sha256"], "reference_sha256"=>REFERENCE_SHA,
        "files_sha256"=>Dict(path=>digest(path) for path in files),
        "runner_src_sha256"=>source_digest(Runner), "solver_src_sha256"=>source_digest(QCLNEGF),
        "U_meV"=>0., "active_channels"=>String[], "blas_threads"=>BLAS.get_num_threads())
    return spec,base,profile["unit_mV"],report
end

function frames(chain,phases,tails,scale_meV)
    spaces = map(MODES) do modes
        Linked.linked_modular_space(chain; modes, periods=9, phases, nested=5,
                                    tails, max_bytes=MAX_BYTES)
    end
    # nested=5 фиксирует только общее младшее подпространство. Для расширений
    # W8→W11 и далее измеряем реальную потерю проекции после обрезки.
    details = map(eachindex(spaces)) do i
        space = spaces[i]
        p,d = space.plan,space.diagnostics
        loss(W) = norm(W - space.W*(space.W'*W))
        low = i == 1 ? 0. : loss(first(spaces).W)
        previous = i <= 2 ? low : loss(spaces[i-1].W)
        @assert low <= 1e-9
        Dict("modes"=>p.modes, "rank"=>p.rank, "tails"=>p.tails, "phases"=>p.phases,
             "nested"=>p.nested, "required_bytes"=>Int(p.required_bytes), "max_bytes"=>p.max_bytes,
             "gaps_meV"=>d.bloch_gaps .* scale_meV, "overlap"=>d.minimum_overlap,
             "singular"=>d.minimum_singular, "lost"=>d.discarded_tail,
             "orthogonality"=>d.orthogonality, "W5_loss"=>low, "previous_loss"=>previous)
    end
    return spaces,details
end

function sample_eigenstate(eig,P,scale_meV,source,space=nothing)
    sample = Dict{String,Any}(projections(eig,P,scale_meV))
    isnothing(source) && return sample
    amplitudes = P' * eig.vectors
    weights = vec(sum(abs2,amplitudes;dims=1))
    ids = sort(sortperm(weights;rev=true)[1:2])
    states = eig.vectors[:,ids]
    if !isnothing(space)
        states = space.W * states
    end
    a,b = eachcol(states)
    grid,C = source
    full = Linked.linked_source_transition(grid,C,a,b;covariance=:full)
    diag = Linked.linked_source_transition(grid,C,a,b;covariance=:diagonal)
    @assert full.amplitudes == diag.amplitudes
    sample["vertex"] = Dict("levels"=>ids,"full"=>full.variance,"diagonal"=>diag.variance,
        "real"=>real.(vec(full.amplitudes)), "imag"=>imag.(vec(full.amplitudes)))
    return sample
end

function scan_field(spaces,k,h,step,scale_meV,source)
    voltage_mV = h*step/2
    voltage = voltage_mV / scale_meV
    U = zeros(first(spaces).nz)
    H = Linked._modular_open_hamiltonian(first(spaces),k,U,voltage)
    P = probes(H,first(spaces))
    geometry = first(spaces).geometry
    z = [m+v for m in first(spaces).offsets for v in geometry.x]
    vertex = h in VERTEX_AT ? source : nothing
    row = Dict{String,Any}("half_index"=>h, "voltage_mV"=>voltage_mV, "scaled_voltage"=>voltage,
        "centroid_periods"=>vec(sum(abs2.(P).*z;dims=1)),
        "BDD"=>sample_eigenstate(eigen(H,1:36),P,scale_meV,vertex))
    for space in spaces
        @assert H == Linked._modular_open_hamiltonian(space,k,U,voltage)
        projected = Linked.linked_modular_hamiltonian(space,k,U,voltage)
        row["W$(space.plan.modes)"] = sample_eigenstate(eigen(Hermitian(projected)),
            space.W'*P,scale_meV,vertex,space)
    end
    return row
end

function scan(application,output,nz_text,phase_text,tails_text,panel_text="0")
    nz,phases,tails,panel = parse.(Int,(nz_text,phase_text,tails_text,panel_text))
    @assert nz in (576,1152) && phases in (19,39) && tails in (1,4,8) && panel in 0:4
    @assert !ispath(output)
    BLAS.set_num_threads(Threads.nthreads(:default))
    spec,base,step,report = scan_input(application)
    src = point(base,spec["v1_cells"])
    order = iszero(panel) ? 1 : 4
    base["rings"] = 4order
    base["gauss_orders"] = fill(order,4)
    x = point(base,(nz÷144) .* spec["fine_cells"])
    (;p,n,s,g,profiles) = x
    scale_meV = s.E₀_eV * 1e3
    grid = Linked.linked_source_grid(src.witness["faces_nm"],x.witness["faces_nm"];
        layer_faces_nm=src.witness["required_faces_nm"],interfaces_nm=src.witness["interfaces_nm"])
    lo = Linked.linked_source_lo(grid,p,s,0.1)
    report["source"] = Dict("passport"=>passport(src), "probe"=>"LO", "q_nm_inv"=>0.1,
        "screening_nm_inv"=>lo.screening_nm_inv, "solver_unit"=>"E0^2 L0^2",
        "diagonal"=>real(lo.covariance[1,1]), "half_indices"=>collect(VERTEX_AT))
    geo,_ = Linked.linked_reference_geometry(p,n,s,g,profiles;
        local_rank=nz,projection_tolerance=base["projection_limit"],coordinates=true)
    chain = Linked.linked_bdd_chain(p,n,s,g,profiles,geo;periods=base["bdd_periods"])
    @assert chain.periods == 9 && chain.radial.nodes == g.κ && all(>(0),g.κ)
    spaces,detail = frames(chain,phases,tails,scale_meV)
    report["passport"] = passport(x)
    report["offsets"] = collect(first(spaces).offsets)
    report["frames"] = detail
    report["panel"] = panel
    first_k = panel == 0 ? 1 : (panel-1)*order+1
    report["rings"] = map(first_k:first_k+3) do k
        println("N_z=",nz," k=",k,"/",length(g.κ)," phases=",phases," tails=",tails)
        flush(stdout)
        shift = (chain.diagonal[:,k] - chain.radial.base) .* scale_meV
        rows = [scan_field(spaces,k,h,step,scale_meV,(grid,lo.covariance)) for h in HALF_INDICES]
        Dict("index"=>k, "kinetic_meV"=>shift, "scan"=>rows)
    end
    publish(output,report)
end

abspath(PROGRAM_FILE) == (@__FILE__) && scan(ARGS...)
end
