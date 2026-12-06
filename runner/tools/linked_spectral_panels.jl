using HDF5, LinearAlgebra, SHA, TOML
import QCLNEGF.LinkedTransport as LT

const PANEL_SCHEMA = "qcl-qd011-panels/v1"
const RING_SCHEMA = "qcl-qd011-x395-ring/v1"
const WINDOW_LABELS = ["left", "archive", "right"]
const IDENTITY_LABELS = ["jump", "full", "omitted"]

array_sha(array) = bytes2hex(sha256(reinterpret(UInt8, vec(array))))
file_sha(path) = open(io -> bytes2hex(sha256(io)), path)

function check_sha(actual, expected, label)
    occursin(r"^[0-9a-f]{64}$", expected) && actual == expected ||
        error("SHA-256 mismatch: $label")
end

function read_grid(grid_directory, plan)
    grid_toml = read(joinpath(grid_directory, "grid.toml"), String)
    check_sha(bytes2hex(sha256(grid_toml)), plan["grid_sha256"], "grid.toml")
    grid = TOML.parse(grid_toml)
    arrays = Dict{String,Array}()
    required = ("Q.bin", "W.bin", "H.bin", "faces_nm.bin", "energy.bin", "radial.bin")
    for name in required
        entry = grid["assets"][name]
        bytes = read(joinpath(grid_directory, name))
        length(bytes) == entry["bytes"] || error("Incorrect size: $name")
        check_sha(bytes2hex(sha256(bytes)), entry["sha256"], name)
        kind = name in ("Q.bin", "W.bin", "H.bin") ? ComplexF64 : Float64
        entry["element_type"] == string(kind) || error("Incorrect element type: $name")
        array = reshape(reinterpret(kind, bytes), Tuple(entry["shape"]))
        all(isfinite, array) || error("Nonfinite grid values: $name")
        arrays[name] = Array(array)
    end
    q, modes, h, faces, energy, radial = (arrays[name] for name in required)
    passport = Float64.(plan["passport_faces_nm"])
    grid_passport = Float64.(grid["passport_faces_nm"])
    length(faces) == size(q, 1) + 1 && all(>(0), diff(faces)) || error("Invalid physical faces")
    all(isfinite, passport) && all(>(0), diff(passport)) || error("Invalid passport faces")
    tolerance = 8eps(last(passport))
    length(grid_passport) == length(passport) &&
        all(abs.(grid_passport .- passport) .<= tolerance) || error("Grid and plan passport differ")
    abs(first(faces) - first(passport)) <= tolerance &&
        abs(last(faces) - last(passport)) <= tolerance || error("Period endpoints differ")
    face_errors = [minimum(abs.(faces .- boundary)) for boundary in passport]
    maximum(face_errors) <= tolerance || error("Missing physical layer or interface face")
    face_indices = [argmin(abs.(faces .- boundary)) for boundary in passport]
    all(>(0), diff(face_indices)) || error("Multiple layer boundaries share a physical face")
    face_indices == grid["native_face_indices_julia"] || error("Declared layer face indices differ")

    ring = plan["radial_index"]
    checkbounds(Bool, radial, ring) || error("Radial address is out of bounds")
    k_nm_inv = radial[ring] / grid["nm_per_scaled_length"]
    isapprox(k_nm_inv, plan["k_nm_inv"]; rtol=8eps()) || error("Radial address mismatch")
    grid["eV_per_scaled_energy"] * 1000 == plan["energy_scale_meV"] || error("Energy scale mismatch")
    length(energy) >= 2 && all(>(0), diff(energy)) ||
        error("Non-increasing energy knots")
    plan["energy_scaled"] in energy || error("Held energy absent from the source axis")
    size(q, 2) == grid["local_rank"] || error("Local rank mismatch")
    periods = grid["W11_B9_periods"]
    half_periods = div(periods, 2)
    offsets = collect(-half_periods:half_periods)
    voltage = grid["voltage_scaled"]
    isfinite(voltage) || error("Invalid voltage")
    size(h) == (size(modes, 2), size(modes, 2), length(radial)) ||
        error("Hamiltonian shape mismatch")
    size(modes, 2) % periods == 0 || error("Mode count is not a multiple of the period count")
    geometry = LT.TailGeometry(modes, q, div(size(modes, 2), periods), offsets, voltage, periods - 1)
    return (; grid, geometry, h=h[:, :, ring], faces, face_errors, face_indices, tolerance,
        passport, energy, ring, k_nm_inv, rank=size(q, 2))
end

function read_frozen_ring(path, expected_sha, static, plan)
    check_sha(file_sha(path), expected_sha, "ring HDF5")
    return h5open(path, "r") do input
        attr(name) = read_attribute(input, name)
        attr("schema") == RING_SCHEMA || error("Unknown ring archive schema")
        attr("packed_ring_index_1based") == static.ring || error("Archive radial address mismatch")
        for key in ("historical_plan_sha256", "seed_packed_sha256", "anchor_sha256")
            check_sha(attr(key), plan[key], key)
        end
        check_sha(attr("energy_sha256"), static.grid["assets"]["energy.bin"]["sha256"], "energy provenance")
        energy = read(input["energy"])
        energy isa Vector{Float64} && energy == static.energy || error("Archive energy axis mismatch")
        check_sha(array_sha(energy), attr("energy_sha256"), "ring energy")
        packed = read(input["packed"])
        anchor_real = read(input["anchor/real"])
        anchor_imag = read(input["anchor/imag"])
        anchor_shape = (static.rank, static.rank, 5)
        packed isa Array{Float64,4} &&
            size(packed) == (static.rank^2, 2, length(energy), 5) || error("Invalid packed shape or type")
        anchor_real isa Array{Float64,3} && anchor_imag isa Array{Float64,3} &&
            size(anchor_real) == size(anchor_imag) == anchor_shape || error("Invalid anchor shape or type")
        anchor = complex.(anchor_real, anchor_imag)
        all(isfinite, packed) && all(isfinite, anchor) || error("Nonfinite ring data")
        packed_sha, anchor_sha = array_sha(packed), array_sha(anchor)
        check_sha(packed_sha, attr("packed_ring_sha256"), "packed ring")
        check_sha(anchor_sha, attr("anchor_ring_sha256"), "anchor ring")
        receipt = read(input["receipt"])
        receipt isa String && !isempty(receipt) || error("Missing ring receipt")
        return (; packed=dropdims(sum(packed; dims=4); dims=4),
            anchor=dropdims(sum(anchor; dims=3); dims=3), packed_sha, anchor_sha, receipt)
    end
end

function make_panels(static, support, outer)
    energy, geometry = static.energy, static.geometry
    shifted = [x - offset * geometry.voltage for offset in geometry.offsets for x in support]
    window_edges = [-outer, first(energy), last(energy), outer]
    first(window_edges) < minimum(shifted) && maximum(shifted) < last(window_edges) ||
        error("The outer window must contain all translated support")
    # Resolve the transition to the far field while retaining each distinct translated knot.
    left, right = extrema(shifted)
    for distance in exp2.(-3:ceil(Int, log2(2outer)))
        push!(shifted, left - distance, right + distance)
    end
    sort!(shifted)
    edges = [first(window_edges)]
    windows = Int[]
    merge_tolerance = 64eps(Float64) * max(maximum(abs, support), 1)
    for window in eachindex(WINDOW_LABELS)
        lo, hi = window_edges[window], window_edges[window + 1]
        for x in shifted
            lo < x < hi || continue
            x - last(edges) > merge_tolerance && hi - x > merge_tolerance || continue
            push!(edges, x)
            push!(windows, window)
        end
        push!(edges, hi)
        push!(windows, window)
    end
    return (; edges, windows, window_edges, merge_tolerance)
end

function read_recipe(plan, static)
    etas = Float64.(plan["eta_values_scaled"])
    orders = Int.(plan["gl_orders"])
    length(etas) >= 2 && all(isfinite, etas) && all(>(0), etas) && all(<(0), diff(etas)) ||
        error("Expected distinct descending positive regulators")
    length(orders) >= 2 && first(orders) >= 2 && all(>(0), diff(orders)) ||
        error("Expected distinct ascending Gauss orders of at least two")
    support_edges = Float64.(plan["support_scaled"])
    length(support_edges) == 2 || error("Expected two taper edges")
    support = LT.tapered_support(static.energy, support_edges)
    outer = Float64(plan["outer_limit_scaled"])
    isfinite(outer) && outer > 0 || error("Invalid outer limit")
    batch_size = Int(plan["batch_size"])
    batch_size > 0 || error("Invalid point batch size")
    return (; etas, orders, support_edges=support_edges, support, outer, batch_size)
end

function sample_sources(static, input, recipe, energies)
    queries = LT.shifted_queries(static.geometry, energies)
    rows = LT.CausalRows(static.energy, queries; support=recipe.support)
    return LT.sample_packed_ring(rows, input.packed, input.anchor)
end

function relative_difference(sample, reference)
    residual = norm(sample - reference)
    return iszero(residual) ? 0.0 : residual / norm(reference)
end

function point_checks(static, input, recipe, panels, plan)
    energy = plan["energy_scaled"]
    windows = panels.window_edges
    points = get(plan, "point_energies_scaled") do
        unique([energy; [lo + (hi - lo) * fraction
            for (lo, hi) in zip(windows[1:end-1], windows[2:end])
            for fraction in (0.25, 0.75)]])
    end
    length(points) in 3:10 && energy in points &&
        all(x -> first(windows) < x < last(windows), points) ||
        error("Invalid spectral point controls")
    etas = [0.0; recipe.etas]
    sources = sample_sources(static, input, recipe, points)
    n = size(static.h, 1)
    retarded = Array{ComplexF64}(undef, n, n, length(etas), length(points))
    residual = Array{Float64}(undef, 2, length(etas), length(points))
    jump_norm = Array{Float64}(undef, length(etas), length(points))
    @views for (j, e) in enumerate(points), (i, eta) in enumerate(etas)
        result = LT.linked_spectral_identity(static.geometry, e, static.h, sources[:, :, :, j, :]; eta)
        retarded[:, :, i, j] .= result.retarded
        jump_norm[i, j] = norm(result.jump)
        residual[1, i, j] = relative_difference(result.full, result.jump)
        residual[2, i, j] = relative_difference(result.omitted, result.jump)
    end
    all(isfinite, retarded) || error("Nonfinite point-check retarded matrix")
    return (; points, etas, retarded, residual, jump_norm)
end

function integrate_panel_range!(sums, weight_sums, static, input, recipe, panels, indices, rule)
    tail, h = static.geometry, static.h
    ws = LT.TailWorkspace(tail)
    sigma = view(ws.mode_source, :, :, 1)
    r = view(ws.mode_green, :, :, 1)
    physical = similar(h)
    projected = similar(h)
    intermediates = similar(h)
    real_inverse = similar(h)
    S = tail.metric
    order = length(rule.nodes)
    first_sample = (first(indices) - 1) * order + 1
    last_sample = last(indices) * order
    for start in first_sample:recipe.batch_size:last_sample
        sample_indices = start:min(start + recipe.batch_size - 1, last_sample)
        panel_indices = [fld(i - 1, order) + 1 for i in sample_indices]
        gauss_indices = [mod(i - 1, order) + 1 for i in sample_indices]
        widths = [(panels.edges[p + 1] - panels.edges[p]) / 2 for p in panel_indices]
        energies = [panels.edges[p] + halfwidth * (1 + rule.nodes[g])
            for (p, halfwidth, g) in zip(panel_indices, widths, gauss_indices)]
        weights = widths .* rule.weights[gauss_indices]
        values = sample_sources(static, input, recipe, energies)
        @views for (q, (p, e, w)) in enumerate(zip(panel_indices, energies, weights))
            LT.assemble_sources!(ws, tail, values[:, :, :, q, :])
            physical .= im .* (sigma .- sigma')
            real_inverse .= e .* S .- h .- sigma
            weight_sums[p] += w
            for (i, eta) in enumerate(recipe.etas)
                ws.d .= real_inverse .+ (im * eta) .* S
                LT.invert_chain!(r, ws.factor, ws.d, tail)
                # Cyclicity puts both width contractions on the same R† S R.
                mul!(intermediates, S, r)
                mul!(projected, r', intermediates)
                jump = -2imag(dot(S, r))
                omitted = real(dot(projected, physical))
                full = omitted + 2eta * real(dot(projected, S))
                sums[:, i, p] .+= (w / (2π)) .* (jump, full, omitted)
            end
        end
    end
    return nothing
end

function integrate_panels(static, input, recipe, panels; panel_indices=1:length(panels.windows))
    count = length(panels.windows)
    sums = zeros(3, length(recipe.etas), length(recipe.orders), count)
    window_sums = zeros(3, length(recipe.etas), length(recipe.orders), length(WINDOW_LABELS))
    weight_sums = zeros(length(recipe.orders), count)
    workers = min(Threads.nthreads(), length(panel_indices))
    # Keep batches aligned to panel boundaries when changing the thread count.
    # The same panel is always accumulated in Gauss node order by one task.
    ranges = collect(Iterators.partition(panel_indices, cld(length(panel_indices), workers)))
    order_seconds = zeros(length(recipe.orders))
    @views for (o, order) in enumerate(recipe.orders)
        rule = LT.gauss_rule(order)
        order_seconds[o] = @elapsed begin
            Threads.@threads for indices in ranges
                integrate_panel_range!(sums[:, :, o, :], weight_sums[o, :],
                    static, input, recipe, panels, indices, rule)
            end
        end
        @info "Готовы вещественные панели QD011" order samples=order*length(panel_indices)
    end
    all(isfinite, sums) || error("Nonfinite spectral integrals")
    @views for (i, window) in enumerate(panels.windows)
        window_sums[:, :, :, window] .+= sums[:, :, :, i]
    end
    return (; sums, window_sums, weight_sums, order_seconds)
end

function run_panels(plan_path, grid_directory, archive_path, output_path, ring_sha=nothing;
        preflight=false)
    BLAS.set_num_threads(1)
    Base.ENDIAN_BOM == 0x04030201 || error("The archived binary arrays require little endian")
    ispath(output_path) && error("Panel output already exists")
    plan_toml = read(plan_path, String)
    plan = TOML.parse(plan_toml)
    plan["schema"] == PANEL_SCHEMA && plan["idea_id"] == "QD011" || error("Unknown spectral panel plan")
    expected = get(plan, "ring_hdf_sha256", ring_sha)
    isnothing(expected) && error("Supply EXPECTED_RING_SHA256 from the extraction receipt")
    isnothing(ring_sha) || ring_sha == expected || error("CLI SHA-256 disagrees with the frozen plan")
    static = read_grid(grid_directory, plan)
    input = read_frozen_ring(archive_path, expected, static, plan)
    recipe = read_recipe(plan, static)
    panels = make_panels(static, recipe.support, recipe.outer)
    points = point_checks(static, input, recipe, panels, plan)
    schema = preflight ? "qcl-qd011-panels-preflight/v1" : PANEL_SCHEMA
    provenance = (; schema, plan_toml, plan_sha256=bytes2hex(sha256(plan_toml)),
        grid_sha256=plan["grid_sha256"], ring_hdf_sha256=expected, ring_receipt_json=input.receipt,
        driver_sha256=file_sha(@__FILE__), julia_threads=Threads.nthreads(),
        packed_ring_sha256=input.packed_sha, anchor_ring_sha256=input.anchor_sha)
    geometry = (; faces_nm=static.faces, passport_faces_nm=static.passport,
        passport_face_error_nm=static.face_errors, passport_face_tolerance_nm=static.tolerance,
        passport_face_indices=static.face_indices, energy_nodes_scaled=static.energy,
        energy_scale_meV=plan["energy_scale_meV"], radial_index=static.ring, k_nm_inv=static.k_nm_inv,
        offsets=static.geometry.offsets, voltage_scaled=static.geometry.voltage,
        hamiltonian_hermitian_relative_residual=relative_difference(static.h', static.h),
        reference_full_mass=size(static.h, 1))
    quadrature = (; support_scaled=recipe.support_edges, outer_limit_scaled=recipe.outer,
        eta_values_scaled=recipe.etas, gl_orders=recipe.orders, window_labels=WINDOW_LABELS,
        identity_labels=IDENTITY_LABELS, measure="Tr(S*A) dE_scaled/(2pi)",
        window_edges_scaled=panels.window_edges, panel_edges_scaled=panels.edges,
        panel_knot_merge_tolerance_scaled=panels.merge_tolerance, panel_window_index=panels.windows)
    controls = (; point_energies_scaled=points.points, point_eta_values_scaled=points.etas,
        point_residual_labels=IDENTITY_LABELS[2:3], point_relative_residual=points.residual,
        point_jump_norm=points.jump_norm, point_retarded_real=real(points.retarded),
        point_retarded_imag=imag(points.retarded))
    if preflight
        # A contiguous sample around the held address times the same batched Dyson path.
        center = searchsortedlast(panels.edges, plan["energy_scaled"])
        count = length(panels.windows)
        start = clamp(center - 6, 1, max(count - 11, 1))
        indices = start:min(start + 11, count)
        integrate_panels(static, input, recipe, panels; panel_indices=start:start)
        integral = integrate_panels(static, input, recipe, panels; panel_indices=indices)
        observations = (; preflight_panel_indices=collect(indices),
            preflight_samples_by_order=recipe.orders .* length(indices),
            preflight_elapsed_seconds_by_order=integral.order_seconds)
    else
        integral = integrate_panels(static, input, recipe, panels)
        observations = (; panel_weight_sums_scaled=integral.weight_sums,
            panel_integrals=integral.sums, window_integrals=integral.window_sums,
            panel_elapsed_seconds_by_order=integral.order_seconds)
    end
    mktemp(dirname(abspath(output_path))) do temporary, stream
        close(stream)
        h5open(temporary, "w") do out
            for (key, value) in pairs((; provenance..., geometry..., quadrature..., controls..., observations...))
                out[string(key)] = value
            end
        end
        hardlink(temporary, output_path)
    end
end

if abspath(PROGRAM_FILE) == @__FILE__
    preflight = !isempty(ARGS) && first(ARGS) == "--preflight"
    positional = preflight ? ARGS[2:end] : ARGS
    length(positional) in (4, 5) ||
        error("Usage: linked_spectral_panels.jl [--preflight] PLAN GRID RING_HDF OUTPUT [EXPECTED_RING_SHA256]")
    run_panels(positional...; preflight)
end
