# Дополнительный контроль W5, W8 и полной БДД на одной открытой цепи.
include("edges.jl")

function qualifying_grid(spec, path, nz)
    # Перед запуском отдельно требуется check.py для всех пяти строк и их векторов.
    data = TOML.parsefile(path)
    @assert data["reference_sha256"] == REFERENCE_SHA
    @assert data["script_sha256"] == digest(joinpath(@__DIR__, "edges.jl"))
    @assert all(data[k] == spec[k] for k in ("application", "solver", "tree", "input_sha256"))
    @assert data["operation"] == "build_bdd_hamiltonian/periodic" && isempty(data["active_channels"])
    @assert data["k_nm_inv"] == data["phase_rad"] == data["U_meV"] == 0
    @assert nz in (576, 1152)
    a, b = data["rows"][4:5]
    for (row, factor) in zip((a, b), (4, 8))
        @assert row["cells"] == factor .* spec["fine_cells"]
        @assert maximum(abs, row["edges_meV"] - spec["continuum_meV"]) <= spec["tolerance_meV"]
    end
    @assert maximum(abs, a["edges_meV"] - b["edges_meV"]) <= spec["tolerance_meV"]
    return nz == 576 ? a : b
end

function make_space(chain, modes, phases, scale_meV)
    max_bytes = 2 * 1024^3
    space = Linked.linked_modular_space(chain; modes, periods=9, phases, nested=5,
                                        tails=8, max_bytes)
    d = space.diagnostics
    detail = Dict("modes"=>modes, "rank"=>space.plan.rank, "tails"=>space.plan.tails,
                  "phases"=>space.plan.phases, "nested"=>space.plan.nested,
                  "required_bytes"=>Int(space.plan.required_bytes), "max_bytes"=>max_bytes,
                  "gaps_meV"=>d.bloch_gaps .* scale_meV, "overlap"=>d.minimum_overlap,
                  "singular"=>d.minimum_singular, "lost"=>d.discarded_tail,
                  "orthogonality"=>d.orthogonality)
    return space, detail
end

# Две пробные функции из отдельных диагональных блоков этого H.
# Условные метки для проекции, без приписывания состояний эксперименту.
function probes(H, space)
    nz = space.nz
    probes = zeros(size(H, 1), 2)
    for (j, m) in enumerate((0, 1))
        i = findfirst(==(m), space.offsets)
        r = (i-1)*nz+1:i*nz
        block = SymTridiagonal(H.dv[r], H.ev[first(r):last(r)-1])
        probes[r, j] .= eigen(block, j:j).vectors[:, 1]
    end
    return probes
end

function projections(eig, P, scale_meV)
    # Сохраняем комплексную матрицу перекрытий для независимого выбора пары.
    A = P' * eig.vectors
    return Dict("energy_meV"=>eig.values .* scale_meV,
                "real"=>[real.(A[j, :]) for j in 1:2],
                "imag"=>[imag.(A[j, :]) for j in 1:2])
end

function scan_point(w5, w8, half_index, step_mV, scale_meV)
    voltage_mV = half_index * step_mV / 2
    voltage = voltage_mV / scale_meV
    U = zeros(w5.nz)
    H = Linked._modular_open_hamiltonian(w5, 1, U, voltage)
    @assert H == Linked._modular_open_hamiltonian(w8, 1, U, voltage)
    P = probes(H, w5)
    projected(space) = projections(eigen(Hermitian(Linked.linked_modular_hamiltonian(
        space, 1, U, voltage))), space.W' * P, scale_meV)
    z = [m + v for m in w5.offsets for v in w5.geometry.x]
    return Dict("half_index"=>half_index, "voltage_mV"=>voltage_mV, "scaled_voltage"=>voltage,
                "centroid_periods"=>vec(sum(abs2.(P) .* z; dims=1)),
                "BDD"=>projections(eigen(H, 1:36), P, scale_meV),
                "W5"=>projected(w5), "W8"=>projected(w8))
end

function compare_bases(application, edge_file, output, nz_text, phase_text)
    BLAS.set_num_threads(1)
    spec, base, report = provenance(application)
    nz, phases = parse(Int, nz_text), parse(Int, phase_text)
    @assert phases in (19, 39)
    row = qualifying_grid(spec, edge_file, nz)
    x = point(base, row["cells"]; endpoint=true)
    @assert all(x.witness[k] == row[k] for k in ("faces_nm", "interfaces_nm", "required_faces_nm"))
    (;p, n, s, g, profiles) = x
    scale_meV = s.E₀_eV * 1e3
    geo, _ = Linked.linked_reference_geometry(p, n, s, g, profiles;
        local_rank=nz, projection_tolerance=base["projection_limit"], coordinates=true)
    chain = Linked.linked_bdd_chain(p, n, s, g, profiles, geo; periods=base["bdd_periods"])
    @assert chain.periods == 9 && iszero(chain.radial.nodes[1])
    @assert chain.diagonal[:, 1] == chain.radial.base
    @assert maximum(abs, chain.radial.base .* scale_meV - row["diagonal_meV"]) < 1e-8
    @assert maximum(abs, [chain.links; chain.hop] .* scale_meV - row["links_meV"]) < 1e-8
    w5, d5 = make_space(chain, 5, phases, scale_meV)
    w8, d8 = make_space(chain, 8, phases, scale_meV)
    nested = norm(w5.W - w8.W * (w8.W' * w5.W))
    @assert nested <= 1e-9
    report["nested_error"] = nested
    report["passport"] = passport(x)
    report["frames"] = [d5, d8]
    report["operation"] = "linked_modular_hamiltonian/open"
    report["k_nm_inv"] = report["U_meV"] = 0.0
    report["active_channels"] = String[]
    report["offsets"] = collect(w5.offsets)
    report["edges_sha256"] = digest(edge_file)
    report["wannier_sha256"] = digest(@__FILE__)
    step_mV = TOML.parsefile(joinpath(V843, "phases-140K.toml"))["unit_mV"]
    @assert step_mV == 0.5734375
    report["scan"] = [scan_point(w5, w8, h, step_mV, scale_meV) for h in 44:76]
    publish(output, report)
end

abspath(PROGRAM_FILE) == (@__FILE__) && compare_bases(ARGS...)
