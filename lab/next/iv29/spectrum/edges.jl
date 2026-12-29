# Независимый от транспорта тест БДД. Уравнения и сетки берём у Solver.
using LinearAlgebra, Pkg, SHA, TOML
import QCLNEGF, QCLNEGFRunner

const Runner = QCLNEGFRunner
const Linked = QCLNEGF.LinkedTransport
const REFERENCE = joinpath(@__DIR__, "reference.toml")
const REFERENCE_SHA = "e26704691c4a7df3e7425fe02f23f7aed0a7e8c22ed4a78225f2001afdc5d7d2"
const V843 = joinpath("examples", "v843-spectrum")

digest(path) = bytes2hex(open(sha256, path))

function source_digest(mod)
    root = dirname(pathof(mod))
    entries = String[]
    for (dir, _, files) in walkdir(root), name in files
        path = joinpath(dir, name)
        rel = replace(relpath(path, root), '\\' => '/')
        push!(entries, string(rel, " ", digest(path), "\n"))
    end
    return bytes2hex(sha256(join(sort!(entries))))
end

function provenance(application)
    digest(REFERENCE) == REFERENCE_SHA || error("Изменён эталон БДД")
    spec = TOML.parsefile(REFERENCE)
    pkg = Pkg.dependencies()[Base.PkgId(QCLNEGF).uuid]
    @assert Runner.LinkedCore === Linked
    @assert realpath(dirname(pathof(Runner))) == realpath("runner/src")
    @assert application == spec["application"]
    @assert pkg.git_revision == spec["solver"] && pkg.tree_hash == spec["tree"]
    @assert source_digest(Runner) == spec["runner_src_sha256"]
    @assert source_digest(QCLNEGF) == spec["solver_src_sha256"]
    for (path, sha) in spec["input_sha256"]
        digest(path) == sha || error("Изменён вход $path")
    end
    profile = TOML.parsefile(joinpath(V843, "phases-140K.toml"))
    @assert profile["base"] == "modular-140K.toml"
    base = TOML.parsefile(joinpath(V843, profile["base"]))
    @assert base["cells"] == spec["v1_cells"] && base["rank"] == sum(base["cells"])
    fields = ("schema", "application", "solver", "tree", "runner_src_sha256", "solver_src_sha256",
              "input_sha256", "archive_sha256", "tolerance_meV", "crosscheck_meV")
    report = Dict{String,Any}(key => spec[key] for key in fields)
    report["reference_sha256"] = REFERENCE_SHA
    report["script_sha256"] = digest(@__FILE__)
    report["julia"] = string(VERSION)
    return spec, base, report
end

# Применяем разбиение и соответствующий полный ранг до парсера.
# Для открытой проекции нужен физический узел k=0, отсутствующий в GL4.
function point(base, cells; endpoint=false)
    cfg = deepcopy(base)
    cfg["study"] = abspath(V843, cfg["study"])
    cfg["cells"] = cells
    cfg["rank"] = sum(cells)
    if endpoint
        delete!(cfg, "gauss_orders")
        delete!(cfg, "gauss_edges")
    end
    input = mktempdir() do tmp
        path = joinpath(tmp, "input.toml")
        open(io -> TOML.print(io, cfg; sorted=true), path, "w")
        Runner._equilibrium_card(path)
    end
    x = Runner._equilibrium_point(input)
    w = x.witness
    @assert w["cells"] == cells && w["bdd_coordinates"] && input.cfg["rank"] == x.n.N_z
    @assert w["lattice_K"] == w["lo_K"] == 140 && w["lo_meV"] == 36.7
    @assert w["sheet_cm2"] == 3.25e10 && w["spin"] == 2 && w["donor_center_nm"] == 2.2
    @assert w["voltage_per_period_V"] == w["Eref_eV"] == 0
    @assert iszero(first(x.g.κ)) == endpoint
    return x
end

function passport(x)
    keys = ("cells", "lattice_K", "lo_K", "lo_meV", "spin", "sheet_cm2", "donor_center_nm",
            "donor_centroid_nm", "Eref_eV", "voltage_per_period_V", "faces_nm", "interfaces_nm",
            "required_faces_nm", "tolerance_nm", "error_nm", "E0_eV", "L0_m", "k_nm_inv",
            "radial_method", "radial_weights", "device_sha256", "study_sha256")
    w = Dict{String,Any}(key => x.witness[key] for key in keys)
    w["centres_nm"] = x.g.x .* (x.s.L₀_m * 1e9)
    w["widths_nm"] = x.g.wˣ .* (x.s.L₀_m * 1e9)
    w["band_meV"] = x.profiles.Eᶜ .* (x.s.E₀_eV * 1e3)
    w["mass_z"] = x.profiles.mᶻᵣ
    w["mass_parallel"] = x.profiles.m_parallelᵣ
    return w
end

function edges(x)
    # build_bdd_hamiltonian не использует радиальные узлы.
    # θ=0 задаёт периодическая граница, U=0 задан явно, операторов рассеяния нет.
    h = QCLNEGF.build_bdd_hamiltonian(x.profiles, x.g, x.s;
        U=zeros(x.n.N_z), boundary=:periodic)
    @assert issymmetric(h)
    h .*= x.s.E₀_eV * 1e3
    eig = eigen(Symmetric(h), 1:4)
    row = passport(x)
    row["edges_meV"] = eig.values
    row["vectors"] = [eig.vectors[:, j] for j in 1:4]
    row["diagonal_meV"] = diag(h)
    row["links_meV"] = [diag(h, 1); h[end, 1]]
    return row
end

function publish(path, report)
    mkpath(dirname(abspath(path)))
    ispath(path) && error("Результат уже существует")
    open(io -> TOML.print(io, report; sorted=true), path, "w")
    println("SHA-256 ", digest(path), "  ", path)
end

function main(application, output)
    BLAS.set_num_threads(1)
    spec, base, report = provenance(application)
    report["operation"] = "build_bdd_hamiltonian/periodic"
    report["k_nm_inv"] = report["phase_rad"] = report["U_meV"] = 0.0
    report["active_channels"] = String[]
    grids = [spec["v1_cells"], (n .* spec["fine_cells"] for n in spec["factors"])...]
    report["rows"] = map(grids) do cells
        row = edges(point(base, cells))
        println("N_z=", sum(cells), " E[1:4] (meV) ", row["edges_meV"])
        flush(stdout)
        row
    end
    publish(output, report)
end

abspath(PROGRAM_FILE) == (@__FILE__) && main(ARGS...)
