function h_selftest()
    tol = 1e-12
    z = Matrix{Float64}(I, 12, 12)
    W = z[:, 5:6]
    H = SymTridiagonal(repeat([0.04, 0.06, 0.08, 0.09], 3) .- repeat([-DROP_EV, 0.0, DROP_EV]; inner=4),
                       fill(-0.02, 11))
    for d in (-1, 1)
        T = translate_zero(W, 4, d)
        @assert norm(T' * T - I) < tol
        @assert norm(T' * H * T - (W' * H * W - d*DROP_EV*I)) < tol
    end

    A = z[:, 5:6]
    X = z[:, 5:7]
    rot = qr([1.0 2.0 3.0; 4.0 1.0 2.0; 0.5 -1.0 3.0]).Q
    L, J, gauge = align_common(X, A)
    Lrot, Jrot, gauge_rot = align_common(X * rot, A)
    @assert norm(L-Lrot) < tol && norm(J*J'-Jrot*Jrot') < tol
    @assert gauge["status"] == gauge_rot["status"] == "pass"
    _, _, weak = align_common(X, z[:, [5, 8]])
    @assert weak["status"] == "unresolved" && weak["numerical_rank"] == 1

    X = hcat(L, J)
    P = X' * (H * X)
    perturbed = P + Diagonal([0.0, 0.0, 0.03])
    b = added_blocks(perturbed, P, 2, [1.0])
    @assert norm(b["residual_squared_LL_LJ_plus_JL_JJ_eV2"]-[0.0, 0.0, 0.03^2]) < tol
    @assert norm(perturbed[1:2, 1:2] - P[1:2, 1:2]) < tol
    b = added_blocks(P + [0.0 0.0 0.01; 0.0 0.0 0.0; 0.01 0.0 0.0], P, 2, [1.0])
    @assert norm(b["residual_squared_LL_LJ_plus_JL_JJ_eV2"]-[0.0, 2*0.01^2, 0.0]) < tol
    local_disconnected = local_probe(Diagonal(diag(P)), L, z[:, 6])
    @assert local_disconnected["connected_vs_disconnected"]["481"]["absolute_integrated_difference"] < tol

    # The independent action of a constant vector, in a barrier cell away
    # from interfaces and boundaries, has zero longitudinal kinetic term.
    tiny_nz = 288
    oracle = dimensional_action(3, tiny_nz)
    i = tiny_nz + 4
    expected = 0.2175 - FIELD_EV_PER_NM * (3.5 * PERIOD_NM/tiny_nz)
    @assert abs(oracle(ones(3*tiny_nz, 1), 0.0)[i, 1] - expected) < tol

    read_anchor()
    return Dict("schema"=>"v843-common-anchor-h-fixture-v1", "status"=>"pass",
        "tests"=>Dict("exact_transfer_both_directions"=>true,
            "rotated_common_gauge"=>true, "rank_loss_is_uncertain"=>true,
            "added_sector_only_perturbation"=>true, "cross_block_counted_twice"=>true,
            "zero_coupling_probe_control"=>true, "coordinate_action_fixture"=>true,
            "frozen_anchor_identity"=>true))
end
