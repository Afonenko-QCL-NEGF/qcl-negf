using LinearAlgebra, QCLNEGF, Unitful, TOML, SHA, Pkg

include(joinpath(@__DIR__, "../fath-v843/controls/v843-input/dupont/dupont_device.jl"))
const REF = QCLNEGF.QCLReferenceOperators
const CORE_REV = "0eba158d21148e0cb3f8c4dae31195aad1f2a43d"
const CORE_TREE = "8f9346f56da1ec40c58f4707035c2349bb31968f"
const RUNNER_MANIFEST_SHA = "0f682678bee9c0284ee4c6de0da17deb6add8a4e608561823afe4bb4afc45474"
const DEVICE_SHA = "82372d9c9537343c4e17aa130f8298b96a07e14f81741f3951a50adf4d3cf145"
const DROP_EV = 0.075936
const PERIOD_NM = 36.16
const FIELD_EV_PER_NM = 0.0021
const ANCHOR_B = 11
const ANCHOR_RANK = 11
const ANCHOR_NZ = 288
const KS = collect(range(0.0, 0.6; length=17))

sha_file(path) = bytes2hex(open(sha256, path))

function verify_h_runtime()
    VERSION == v"1.13.4" || error("Julia 1.13.4 required")
    manifest = normpath(joinpath(@__DIR__, "../../runner/Manifest.toml"))
    sha_file(manifest) == RUNNER_MANIFEST_SHA || error("Runner Manifest SHA-256 mismatch")
    core = only(TOML.parsefile(manifest)["deps"]["QCLNEGF"])
    core["repo-rev"] == CORE_REV && core["git-tree-sha1"] == CORE_TREE ||
        error("Runner does not resolve the required Core identity")
    core_root = dirname(dirname(pathof(QCLNEGF)))
    observation = get(ENV, "QCL_V843_RUNTIME_OBSERVATION", "")
    observed_tree = if isempty(observation)
        Sys.iswindows() && error("Use the campaign runtime verifier on Windows")
        bytes2hex(Pkg.GitTools.tree_hash(core_root))
    else
        runtime = TOML.parsefile(observation)
        realpath(runtime["core_source_path"]) == realpath(core_root) ||
            error("campaign runtime verified a different Core source path")
        runtime["runner_manifest_sha256"] == RUNNER_MANIFEST_SHA ||
            error("campaign runtime verified a different Runner Manifest")
        runtime["core_git_tree_observed"]
    end
    observed_tree == CORE_TREE || error("loaded Core tree differs: $observed_tree")
    sha_file(DupontDevice.DEFAULT_DEVICE) == DEVICE_SHA || error("Dupont V843 device SHA-256 mismatch")
    Dict("core_required_revision" => CORE_REV, "core_manifest_tree_sha1" => CORE_TREE,
         "core_loaded_tree_sha1" => observed_tree, "runner_manifest_sha256" => RUNNER_MANIFEST_SHA,
         "device_sha256" => DEVICE_SHA, "julia_version" => string(VERSION),
         "julia_threads" => Threads.nthreads(), "blas_threads" => BLAS.get_num_threads(),
         "blas_configuration" => string(BLAS.get_config()), "operating_system" => string(Sys.KERNEL),
         "physics_source_sha256" => sha_file(@__FILE__),
         "device_source_sha256" => sha_file(joinpath(dirname(DupontDevice.DEFAULT_DEVICE), "dupont_device.jl")))
end

function h_problem(window, rank, nz)
    inputs = DupontDevice.physical_inputs(21.0)
    p, s = inputs.physical, ScaleSystem()
    n = NumericalParameters(N_z=nz, N_b=rank, P_basis=(window-1)÷2,
        E_min=-0.65u"eV", E_max=1.0u"eV", N_E=121, M_E=0.39u"eV",
        k_max=0.6u"nm^-1", N_k=17, N_φ=32, qz_max=10.0u"nm^-1",
        N_qz=161, η_seed=0.5u"meV")
    grids = build_grids(p, n, s)
    profiles = DupontDevice.sheet_profiles(p, n, s, grids, inputs.donor_center)
    basis = QCLNEGF.build_multiperiod_reference_basis(p, n, s, grids, profiles; localization=:pzp_tails)
    z_nm = basis.coordinates .* (s.L₀_m * 1e9)
    field = ustrip(u"V/nm", p.F_bias)
    @assert isapprox(field * PERIOD_NM, DROP_EV; atol=1e-12)
    @assert ustrip(u"eV", p.E_ref) == 0 && ustrip(u"nm", p.z₀) == 0
    @assert ustrip(u"K", p.Tᴸ) == ustrip(u"K", p.Tᴸᴼ) == 50
    # The input basis is real before the harmless sign/phase normalization.
    @assert norm(imag.(basis.transform)) <= 1e-10
    U = real.(basis.transform)
    @assert norm(U' * U - I) <= 1e-10
    H0 = basis.real_space_hamiltonian
    diag0 = diag(H0) .* s.E₀_eV
    off = diag(H0, 1) .* s.E₀_eV
    d0 = diag0 .+ ustrip(u"eV", p.E_ref) .- field .* (z_nm .- ustrip(u"nm", p.z₀))
    kin = REF._C̄(s) * s.E₀_eV * (s.L₀_m * 1e9)^2 ./ repeat(profiles.m_parallelᵣ, window)
    radial_k = grids.κ ./ (s.L₀_m * 1e9)
    @assert maximum(abs.(radial_k .- KS)) <= 1e-15
    radial_weights = grids.wᵏ ./ (s.L₀_m * 1e9)^2
    @assert isapprox(sum(radial_weights), last(KS)^2/(4π); rtol=1e-14)
    (; U, z_nm, d0, off, kin, radial_weights, basis.central_columns, basis.central_rows,
       basis.subspace_residual, core_energy_scale_eV=s.E₀_eV)
end

function write_h_anchor(path)
    !ispath(path) || error("anchor output already exists")
    runtime = verify_h_runtime()
    b = h_problem(ANCHOR_B, ANCHOR_RANK, ANCHOR_NZ)
    A = b.U[:, b.central_columns]
    open(path, "w") do io
        for a in A
            write(io, htol(reinterpret(UInt64, a)))
        end
    end
    println("anchor SHA-256 ", sha_file(path), ", Core ", runtime["core_loaded_tree_sha1"],
            ", BLAS threads ", runtime["blas_threads"], ", orthogonality defect ", norm(A' * A - I))
end

# Reassemble acting on vectors in coordinate space directly, using the
# dimensional device layers and fluxes, without Core's stored matrix or grid.
function dimensional_action(window, nz)
    input = TOML.parsefile(DupontDevice.DEFAULT_DEVICE)
    dx = input["period_nm"] / nz
    edges = cumsum(input["layer_thickness_nm"])
    C0 = Float64(ustrip(u"eV*nm^2", uconvert(u"eV*nm^2", QCLNEGF.C₀)))
    band = zeros(window*nz)
    masses = similar(band)
    for i in eachindex(band)
        cell = mod1(i, nz)
        q = (cell - 0.5) * dx
        layer = searchsortedlast(edges, q) + 1
        barrier = isodd(layer)
        masses[i] = input[barrier ? "barrier_mass_over_me" : "well_mass_over_me"]
        z = (div(i-1, nz) - (window-1)÷2) * input["period_nm"] + q
        band[i] = (barrier ? input["barrier_offset_meV"]/1000 : 0.0) - FIELD_EV_PER_NM*z
    end
    face = C0 ./ (dx^2 .* vcat(first(masses), (masses[1:end-1] .+ masses[2:end])./2, last(masses)))
    return (X, k) -> begin
        out = similar(X)
        for j in axes(X, 2), i in axes(X, 1)
            u = X[i, j]
            left = i == 1 ? 0.0 : X[i-1, j]
            right = i == size(X, 1) ? 0.0 : X[i+1, j]
            out[i, j] = (band[i] + C0*k^2/masses[i])*u + face[i]*(u-left) + face[i+1]*(u-right)
        end
        out
    end
end
