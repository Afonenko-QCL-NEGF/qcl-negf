const ANCHOR_MIN_RETAINED = 0.90
const ALGEBRA_TOL = 1e-10
const ANCHOR_FILE = joinpath(@__DIR__, "inputs", "h_anchor_Z288.bin")
const ANCHOR_SHA = "638f726e860c6b3ad0ef75a8545a7b840f9acacc335d3b5e0c1a009eddf02d80"

rows(A) = [collect(row) for row in eachrow(A)]

function translate_zero(W, nz, d)
    dest = zero(W)
    if d == 1
        dest[nz+1:end, :] .= W[1:end-nz, :]
    elseif d == -1
        dest[1:end-nz, :] .= W[nz+1:end, :]
    else
        throw(ArgumentError("translation requires one period in either direction"))
    end
    return dest
end

function symmetric_whiten(W)
    f = eigen(Hermitian(W' * W))
    minimum(f.values) > 1e-12 || error("anchor mapping lost numerical rank")
    return W * (f.vectors * Diagonal(inv.(sqrt.(f.values))) * f.vectors'), f.values
end

function clip_probability(W, nz, d)
    discarded = d == 1 ? view(W, size(W, 1)-nz+1:size(W, 1), :) : view(W, 1:nz, :)
    return vec(sum(abs2, discarded; dims=1))
end

function read_anchor(path=ANCHOR_FILE)
    sha_file(path) == ANCHOR_SHA || error("frozen H anchor SHA-256 mismatch")
    A = open(path, "r") do io
        words = read!(io, Vector{UInt64}(undef, ANCHOR_B*ANCHOR_NZ*ANCHOR_RANK))
        eof(io) || error("frozen H anchor has trailing bytes")
        reshape(reinterpret.(Float64, ltoh.(words)), ANCHOR_B*ANCHOR_NZ, ANCHOR_RANK)
    end
    all(isfinite, A) && norm(A' * A - I) <= ALGEBRA_TOL || error("frozen H anchor is not orthonormal")
    return A
end

function embed_anchor(A, window, nz, z_target)
    offset = ((window-ANCHOR_B)÷2)*nz
    interval = offset+1:offset+ANCHOR_B*nz
    source_z = [(cell - 0.5)*PERIOD_NM/ANCHOR_NZ + (period-(ANCHOR_B-1)÷2)*PERIOD_NM
                for period in 0:ANCHOR_B-1 for cell in 1:ANCHOR_NZ]
    mapped = zeros(window*nz, ANCHOR_RANK)
    if nz == ANCHOR_NZ
        maximum(abs.(z_target[interval] .- source_z)) <= 1e-12 ||
            error("same-grid A0 embedding changed physical coordinates")
        mapped[interval, :] .= A
        gram = eigvals(Hermitian(mapped' * mapped))
        return mapped, gram, "zero-pad at identical physical cell centres"
    end
    source_dx = PERIOD_NM/ANCHOR_NZ
    target_dx = PERIOD_NM/nz
    # Interpolate physical envelopes with zero endpoint values. The √(dx)
    # factor places the interpolated samples in the target Core metric.
    xs = [first(source_z)-source_dx/2; source_z; last(source_z)+source_dx/2]
    values = vcat(zeros(1, ANCHOR_RANK), A, zeros(1, ANCHOR_RANK)) .* sqrt(target_dx/source_dx)
    for i in interval
        q = z_target[i]
        j = searchsortedlast(xs, q)
        t = (q-xs[j])/(xs[j+1]-xs[j])
        mapped[i, :] .= (1-t).*values[j, :] .+ t.*values[j+1, :]
    end
    F, gram = symmetric_whiten(mapped)
    return F, gram, "linear interpolation of physical envelopes with zero endpoints and symmetric whitening"
end

function align_common(X, A)
    n = size(A, 2)
    overlap = X' * A
    s = svd(overlap; full=true)
    common = X * (s.U[:, 1:n] * s.Vt)
    extra = X * s.U[:, n+1:end]
    gram_error = norm(hcat(common, extra)' * hcat(common, extra) - I)
    gram_error <= ALGEBRA_TOL || error("aligned H frame is not orthonormal")
    lost_by_column = vec(sum(abs2, A - X*overlap; dims=1))
    numerical_rank = count(>(sqrt(eps(Float64))), s.S)
    alignment = Dict(
        "singular_values" => s.S,
        "anchor_lost_probability_per_column" => lost_by_column,
        "anchor_lost_probability_fraction" => sum(lost_by_column)/n,
        "minimum_retained_direction_probability" => minimum(abs2, s.S),
        "numerical_rank" => numerical_rank,
        "orthogonality_error" => gram_error,
        "status" => numerical_rank == n && minimum(abs2, s.S) >= ANCHOR_MIN_RETAINED ? "pass" : "unresolved",
    )
    return common, extra, alignment
end

function signed_max(A)
    i = argmax(abs.(A))
    Dict("row"=>i[1], "column"=>i[2], "abs_eV"=>abs(A[i]), "signed_eV"=>A[i])
end

function residual(A, denominator)
    numerator = norm(A)
    d = norm(denominator)
    out = Dict{String,Any}(
        "abs_frobenius_eV" => numerator, "raw_denominator_frobenius_eV" => d,
        "fraction_of_physical_scale" => numerator/DROP_EV,
        "delta_rows_eV" => rows(A), "argmax" => signed_max(A),
        "relative_status" => d > eps(Float64) ? "measured" : "near_zero_denominator",
    )
    d > eps(Float64) && (out["relative_frobenius"] = numerator/d)
    return out
end

# Rotate the independent J frame into the translated J gauge for the optional
# matrix residual, and retain basis-invariant J and LJ quantities separately.
function align_extra(Jv, Jt)
    isempty(Jv) && return Jv, Float64[]
    f = svd(Jv' * Jt)
    return Jv * (f.U * f.Vt), f.S
end

function added_blocks(hv, ht, n, extra_overlap)
    length(extra_overlap) == 0 && return Dict("status"=>"no_added_modes", "dimension"=>0)
    L = 1:n
    J = n+1:size(hv, 1)
    neighbor_lj = hv[L, J]
    translated_lj = ht[L, J]
    neighbor_jj = hv[J, J]
    translated_jj = ht[J, J]
    r = Dict{String,Any}(
        "dimension"=>length(J), "singular_values_J_overlap"=>extra_overlap,
        "status"=> minimum(abs2, extra_overlap) >= ANCHOR_MIN_RETAINED ? "aligned" : "invariants_only",
        "neighbor_H_LJ_frobenius_eV"=>norm(neighbor_lj),
        "translated_H_LJ_frobenius_eV"=>norm(translated_lj),
        "neighbor_H_LJ_singular_values_eV"=>svdvals(neighbor_lj),
        "translated_H_LJ_singular_values_eV"=>svdvals(translated_lj),
        "neighbor_H_JJ_eigenvalues_eV"=>eigvals(Hermitian(neighbor_jj)),
        "translated_H_JJ_eigenvalues_eV"=>eigvals(Hermitian(translated_jj)),
        "neighbor_H_JJ_frobenius_eV"=>norm(neighbor_jj),
        "translated_H_JJ_frobenius_eV"=>norm(translated_jj),
        "neighbor_H_LJ_and_H_JL_frobenius_squared_eV2"=>2sum(abs2, neighbor_lj),
        "translated_H_LJ_and_H_JL_frobenius_squared_eV2"=>2sum(abs2, translated_lj),
    )
    if r["status"] == "aligned"
        dl = hv[L, L] - ht[L, L]
        dc = neighbor_lj - translated_lj
        dj = neighbor_jj - translated_jj
        distribution = [sum(abs2, dl), 2sum(abs2, dc), sum(abs2, dj)]
        total = sum(abs2, hv-ht)
        abs(sum(distribution)-total) <= ALGEBRA_TOL*max(total, 1.0) ||
            error("paired LL/LJ/JL/JJ squared Frobenius sum differs")
        r["neighbor_minus_translated_H_LJ"] = residual(dc, translated_lj)
        r["neighbor_minus_translated_H_JJ"] = residual(dj, translated_jj)
        r["residual_squared_LL_LJ_plus_JL_JJ_eV2"] = distribution
        r["residual_squared_total_eV2"] = total
    end
    return r
end
