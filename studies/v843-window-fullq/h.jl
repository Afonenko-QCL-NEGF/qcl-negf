include("h_physics.jl")
include("h_alignment.jl")
include("h_gaussian.jl")
include("h_selftest.jl")

const HISTORY = Dict(
    11 => (paired=3.6733591399973776e-4, pure=1.097309034008691e-5,
           gaussian=0.03769681359971749,
           h_sha="55c2f5c806bb670f0f7c7a7e9209535cfa6499a45aae3de74d6f06062e88a6bc",
           g_sha="3d3d562dc235f47bd2801abcafc07ded31d7da4b132dd5f0a21c289f0c8f945f"),
    14 => (paired=6.228304267415939e-4, pure=7.389671680869068e-6,
           gaussian=0.019336073203776415,
           h_sha="1247846a3940406b342022fdea97e9eb6924488fdc5753364257226fcd14d67d",
           g_sha="2b5282da16f1366236fc88e95e58677e11018c252b1326c716a548ad487fa3d9"),
)
const HISTORICAL_ABSOLUTE_TOL = 1e-8
const PRIMARY_K_INDEX = 14

function side_frames(U, central_columns, rank, nz, d, A, Lc)
    W = U[:, central_columns]
    V = U[:, central_columns .+ d*rank]
    rawT = translate_zero(W, nz, d)
    T, tgram = symmetric_whiten(rawT)
    Ad_raw = translate_zero(A, nz, d)
    Ad, agram = symmetric_whiten(Ad_raw)
    Lv, Jv, v_alignment = align_common(V, Ad)
    Lt, Jt, t_alignment = align_common(T, Ad)
    Jv, extra_overlap = align_extra(Jv, Jt)
    rawP = translate_zero(Lc, nz, d)
    P, pgram = symmetric_whiten(rawP)
    Lp, _, p_alignment = align_common(P, Ad)
    f = svd(T' * V)
    historical_neighbor = V * f.V * f.U'
    lost = clip_probability(A, nz, d)
    status = all(g -> g["status"] == "pass", (v_alignment, t_alignment, p_alignment)) ?
        "pass" : "unresolved"
    provenance = Dict{String,Any}(
        "direction_periods"=>d,
        "hamiltonian_shift_eV"=>-d*DROP_EV,
        "anchor_clipped_probability_per_column"=>lost,
        "anchor_clipped_probability_fraction"=>sum(lost)/size(A, 2),
        "anchor_retained_gram_eigenvalues"=>agram,
        "translated_frame_clipped_probability_per_column"=>clip_probability(W, nz, d),
        "translated_frame_retained_gram_eigenvalues"=>tgram,
        "pure_L_clipped_probability_per_column"=>clip_probability(Lc, nz, d),
        "pure_L_retained_gram_eigenvalues"=>pgram,
        "historical_overlap_singular_values"=>f.S,
        "anchor_alignment_status"=>status,
        "alignment"=>Dict("neighbor"=>v_alignment, "translated"=>t_alignment, "pure_L"=>p_alignment),
    )
    return (; d, T, historical_neighbor, Lv, Jv, Lt, Jt, Lp, extra_overlap, provenance)
end

function side_at_k(H, k, side, hc, hcc, ref_action, central_action, g)
    (; d, T, historical_neighbor, Lv, Jv, Lt, Jt, Lp, extra_overlap) = side
    core_ht = T' * (H * T)
    core_hv = historical_neighbor' * (H * historical_neighbor)
    historical_delta = core_hv - core_ht
    historical_pure = core_ht - (hc - d*DROP_EV*I)
    historical = Dict(
        "paired_H_relative_residual"=>norm(historical_delta)/max(norm(core_ht), eps(Float64)),
        "paired_H_residual_eV_frobenius"=>norm(historical_delta),
        "paired_H_denominator_eV_frobenius"=>norm(core_ht),
        "translation_covariance_relative_residual"=>norm(historical_pure)/max(norm(hc), eps(Float64)),
        "translation_covariance_residual_eV_frobenius"=>norm(historical_pure),
        "translation_covariance_denominator_eV_frobenius"=>norm(hc))
    Xv, Xt = hcat(Lv, Jv), hcat(Lt, Jt)
    hv, ht = Xv' * (H * Xv), Xt' * (H * Xt)
    n = size(Lp, 2)
    L = 1:n
    hvll, htll = hv[L, L], ht[L, L]
    hp = Lp' * (H * Lp)
    shifted = hcc - d*DROP_EV*I
    actions = Dict("central"=>central_action)
    for (name, X) in (("neighbor", Lv), ("translated", Lt), ("pure_L", Lp))
        actions[name] = norm(H*X - ref_action(X, k))
    end
    common = Dict(
        "neighbor_H_LL_rows_eV"=>rows(hvll),
        "translated_H_LL_rows_eV"=>rows(htll),
        "central_H_LL_rows_eV"=>rows(hcc),
        "central_shifted_H_LL_rows_eV"=>rows(shifted),
        "pure_translated_H_LL_rows_eV"=>rows(hp),
        "neighbor_minus_translated"=>residual(hvll-htll, htll),
        "pure_shift"=>residual(hp-shifted, shifted),
        "full_frame_translated_minus_central_shift_LL"=>residual(htll-shifted, shifted),
        "coordinate_action_by_frame_eV"=>actions,
        "coordinate_action_discrepancy_eV"=>sum(values(actions)),
    )
    shifted_e = -d*DROP_EV
    Dict("k_nm_inverse"=>k, "common_L"=>common, "historical"=>historical,
         "added_blocks"=>added_blocks(hv, ht, n, extra_overlap),
         "gaussian_local"=>Dict("neighbor"=>local_probe(hv, Lv, g, shifted_e),
                                "translated"=>local_probe(ht, Lt, g, shifted_e)))
end

function main_measurement(window, rank, nz)
    runtime = verify_h_runtime()
    anchor = read_anchor()
    b = h_problem(window, rank, nz)
    (; U, z_nm, d0, off, kin, central_columns, central_rows) = b
    action = dimensional_action(window, nz)
    A, mapping_gram, mapping_rule = embed_anchor(anchor, window, nz, z_nm)
    W = U[:, central_columns]
    Lc, Jc, central_alignment = align_common(W, A)
    Xc = hcat(Lc, Jc)
    sides = Dict(label=>side_frames(U, central_columns, rank, nz, d, A, Lc)
                 for (label, d) in (("minus", -1), ("plus", +1)))
    gaussian = Dict{String,Any}(
        "density_sigma_nm"=>SIGMA_NM, "centre_nm"=>PERIOD_NM/2, "eta_eV"=>ETA_EV,
        "energy_eV"=>ENERGIES_EV, "coarse_241_indices_1_based"=>collect(1:2:481),
        "normalization"=>"-Im(<probe|G|probe>)/π per eV; unit coordinate probe, no renormalization after projection",
        "local_scope"=>"One selected period. L-only source vector in connected L+J vs isolated L. Neighbor spectrum energy translated by the specified shift.",
        "k_results"=>Any[],
    )
    g = exp.(-((z_nm .- PERIOD_NM/2).^2) ./ (4SIGMA_NM^2))
    g ./= norm(g)
    gaussian["full_galerkin_probe_weight"] = sum(abs2, U' * g)
    results = Dict(label=>Any[] for label in keys(sides))
    for k in KS
        H = SymTridiagonal(d0 .+ (k^2).*kin, off)
        hc = W' * (H * W)
        h_c_full = Xc' * (H * Xc)
        n = size(Lc, 2)
        hcc = h_c_full[1:n, 1:n]
        c_act = norm(H*Lc - action(Lc, k))
        for (label, side) in sides
            shifted_g = exp.(-((z_nm .- (0.5+side.d)*PERIOD_NM).^2) ./ (4SIGMA_NM^2))
            shifted_g ./= norm(shifted_g)
            push!(results[label], side_at_k(H, k, side, hc, hcc, action, c_act, shifted_g))
        end
        direct = coordinate_probe(H, g)
        reduced = spectral_probe(U' * (H * U), U' * g)
        @assert all(isfinite, direct) && minimum(direct) >= -ALGEBRA_TOL
        push!(gaussian["k_results"], Dict("k_nm_inverse"=>k, "coordinate_per_eV"=>direct,
            "full_window_galerkin_per_eV"=>reduced, "central_local"=>local_probe(h_c_full, Lc, g),
            "coordinate_vs_full_window_galerkin"=>Dict("481"=>spectral_relative(direct, reduced, 1),
                                                       "241"=>spectral_relative(direct, reduced, 2))))
    end
    paired = Dict{String,Any}()
    for (label, side) in sides
        r = results[label]
        pairs = side.provenance
        pairs["k_results"] = r
        maxima = Dict{String,Any}()
        for name in ("neighbor_minus_translated", "pure_shift")
            vals = [row["common_L"][name]["abs_frobenius_eV"] for row in r]
            peak, i = findmax(vals)
            maxima[name] = Dict("k_index"=>i, "k_nm_inverse"=>KS[i], "abs_frobenius_eV"=>peak)
        end
        pairs["maxima_over_k"] = maxima
        paired[label] = pairs
    end
    historical = Dict{String,Any}("status"=>"not_applicable")
    if window == ANCHOR_B && nz == ANCHOR_NZ
        archive = HISTORY[rank]
        h = results["plus"][PRIMARY_K_INDEX]["historical"]
        g_obs = gaussian["k_results"][PRIMARY_K_INDEX]["coordinate_vs_full_window_galerkin"]["481"]
        actual = [h["paired_H_relative_residual"], h["translation_covariance_relative_residual"],
                  g_obs["relative_integrated_difference"]]
        expected = [archive.paired, archive.pure, archive.gaussian]
        deviation = abs.(actual-expected)
        historical = Dict("status"=>maximum(deviation) <= HISTORICAL_ABSOLUTE_TOL ? "matched" : "mismatch",
            "source_H_sha256"=>archive.h_sha, "source_G_sha256"=>archive.g_sha,
            "direction_periods"=>1, "k_index"=>PRIMARY_K_INDEX, "k_nm_inverse"=>KS[PRIMARY_K_INDEX],
            "keys_in_order"=>["H_paired_relative", "H_pure_relative", "G_trapezoid_481_relative"],
            "observed"=>actual, "historical"=>expected, "absolute_difference"=>deviation,
            "absolute_tolerance"=>HISTORICAL_ABSOLUTE_TOL)
    end
    overlaps_ok = central_alignment["status"] == "pass" &&
        all(s -> s.provenance["anchor_alignment_status"] == "pass", values(sides))
    action_errors = [k["common_L"]["coordinate_action_discrepancy_eV"]
                     for r in values(results) for k in r]
    action_tolerance = b.core_energy_scale_eV * ALGEBRA_TOL
    action_ok = maximum(action_errors) <= action_tolerance
    science_status = if !action_ok || historical["status"] == "mismatch"
        "scientific_reject"
    elseif overlaps_ok
        "measured"
    else
        "uncertain"
    end
    return Dict{String,Any}(
        "schema"=>"v843-common-anchor-h-v1", "status"=>science_status,
        "periods"=>window, "rank"=>rank, "nodes_per_period"=>nz,
        "k_nm_inverse"=>KS, "primary_k_index"=>PRIMARY_K_INDEX,
        "field_kV_cm"=>21.0, "temperature_K"=>50.0, "illumination"=>"dark",
        "hartree_eV"=>0.0, "energy_reference_eV"=>0.0, "drop_eV"=>DROP_EV,
        "period_nm"=>PERIOD_NM, "boundary"=>"dirichlet", "localization"=>"pzp_tails",
        "physical_scale_eV"=>DROP_EV, "physical_scale_definition"=>"one period field energy drop",
        "core_energy_scale_eV"=>b.core_energy_scale_eV,
        "coordinate_action_gate"=>Dict("maximum_sum_discrepancy_eV"=>maximum(action_errors),
                                       "tolerance_eV"=>action_tolerance,
                                       "status"=>action_ok ? "pass" : "scientific_reject"),
        "radial_weights_nm_inverse_squared"=>b.radial_weights,
        "radial_measure"=>"ring area divided by (2π)^2, per spin",
        "subspace_residual"=>b.subspace_residual,
        "metric"=>"Euclidean Core transform incorporating sqrt(dx); padded zeros retain the same physical cell centres",
        "runtime"=>runtime, "driver_sha256"=>sha_file(@__FILE__),
        "anchor"=>Dict("sha256"=>ANCHOR_SHA, "reference_periods"=>ANCHOR_B,
            "reference_rank"=>ANCHOR_RANK, "reference_nodes_per_period"=>ANCHOR_NZ,
            "generator_core_tree_sha1"=>CORE_TREE,
            "minimum_acceptable_squared_singular_value"=>ANCHOR_MIN_RETAINED,
            "mapping_rule"=>mapping_rule, "mapping_gram_eigenvalues_before_whitening"=>mapping_gram,
            "central_alignment"=>central_alignment),
        "pairs"=>paired, "historical_comparison"=>historical, "gaussian"=>gaussian,
    )
end

function write_report(output, report)
    !ispath(output) || error("output already exists")
    mktemp(dirname(abspath(output))) do temporary, io
        TOML.print(io, report; sorted=true)
        close(io)
        mv(temporary, output)
    end
end

function main(args)
    if length(args) == 2 && first(args) == "--selftest"
        return write_report(args[2], h_selftest())
    end
    length(args) == 4 || error("usage: h.jl B RANK NZ OUTPUT.toml | --selftest OUTPUT.toml")
    window, rank, nz = parse.(Int, args[1:3])
    window in (11, 13, 15, 19) && rank in (11, 14) && nz in (288, 384) ||
        error("case is outside the frozen H matrix")
    !ispath(args[4]) || error("output already exists")
    return write_report(args[4], main_measurement(window, rank, nz))
end

if abspath(PROGRAM_FILE) == @__FILE__
    main(ARGS)
end
