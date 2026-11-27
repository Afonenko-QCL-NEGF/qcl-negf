const ENERGIES_EV = collect(range(-0.060, 0.120; length=481))
const ETA_EV = 0.0005
const SIGMA_NM = 2.0

function spectral_probe(H, p, shift=0.0)
    eig = eigen(Hermitian(H))
    residues = abs2.(eig.vectors' * p)
    [sum(residues .* (ETA_EV ./ ((E .+ shift .- eig.values).^2 .+ ETA_EV^2))) / π
     for E in ENERGIES_EV]
end

function coordinate_probe(H, probe)
    off = complex.(-H.ev)
    diag_h = complex.(H.dv)
    [-imag(dot(probe, Tridiagonal(copy(off), complex(E, ETA_EV) .- diag_h, copy(off)) \ probe))/π
     for E in ENERGIES_EV]
end

function spectral_relative(reference, candidate, stride)
    index = 1:stride:length(ENERGIES_EV)
    function trapz(y)
        (sum(y[index]) - (first(y)+last(y))/2)*(ENERGIES_EV[2]-ENERGIES_EV[1])*stride
    end
    den = trapz(reference)
    num = trapz(abs.(candidate-reference))
    r = Dict{String,Any}("absolute_integrated_difference"=>num, "reference_integral"=>den,
                         "status"=>den > eps(Float64) ? "measured" : "near_zero_denominator")
    den > eps(Float64) && (r["relative_integrated_difference"] = num/den)
    return r
end

function local_probe(H, L, probe, shift=0.0)
    n, m = size(L, 2), size(H, 1)
    beta = L' * probe
    full = spectral_probe(H, [beta; zeros(m-n)], shift)
    isolated = spectral_probe(H[1:n, 1:n], beta, shift)
    Dict("common_L_probe_weight"=>sum(abs2, beta),
        "energy_shift_for_neighbor_eV"=>shift,
        "connected_per_eV"=>full, "disconnected_per_eV"=>isolated,
        "connected_vs_disconnected"=>Dict("481"=>spectral_relative(isolated, full, 1),
                                            "241"=>spectral_relative(isolated, full, 2)))
end
