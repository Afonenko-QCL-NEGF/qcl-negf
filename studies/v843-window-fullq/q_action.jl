using HDF5, LinearAlgebra, SparseArrays, Unitful, QCLNEGF
include("q_dag154.jl")

const LT = QCLNEGF.LinkedTransport
const HISTORICAL_PLAN = "b7fbff6c750fcdd9c682d76cf0c05ad8b6ed2fc51ad4fd6610694a30553f3825"
const HISTORICAL_BASIS = "230bb2c2e2728c318999807f3c2c3ea068aa508ca89eb5ba133bc46cba8a0d22"
const HISTORICAL_PROTOCOL = "10c9afcee7df57ba03815f8b4fb11f9fbe257cb41f4c80167b66bd256a4031d5"
const HISTORICAL_ERRORS = (0.04056420949910892, 0.04824175205814913)
const CORE_COMMIT = "0eba158d21148e0cb3f8c4dae31195aad1f2a43d"
const CORE_TREE = "8f9346f56da1ec40c58f4707035c2349bb31968f"
const VACUUM_PERMITTIVITY = 8.8541878128e-12
const E_CHARGE = 1.602176634e-19
const FIELD_NAMES = ("local diagonal","local coherent")

function array_sha(a)
    bytes2hex(sha256(reinterpret(UInt8,vec(a))))
end

function model(plan, basis)
    sha(plan) == HISTORICAL_PLAN || error("DAG 154 plan sha256 mismatch")
    sha(basis) == HISTORICAL_BASIS || error("DAG 154 basis sha256 mismatch")
    protocol_path = joinpath(FirstMapBasis.REPO,"studies","v843-full-window-first-map","campaign.toml")
    sha(protocol_path) == HISTORICAL_PROTOCOL || error("DAG 154 protocol sha256 mismatch")
    c = FirstMapBasis.context(plan)
    b = FirstMapBasis.read_basis(basis,plan)
    size(b.Q) == (288,30) && size(b.W) == (3168,121) || error("Wrong historical window or projection")
    n, p, grid, s = c.numerical, c.transport, c.grids, c.scales
    (;x,κ,wˣ,wᵏ,ε,wᴱ) = grid
    @assert (n.P_basis,n.N_b,n.N_z,n.N_E,n.N_k) == (5,11,288,239,17)
    @assert all(>(0),wᵏ) && all(>(0),wˣ) && all(>(0),wᴱ)
    @assert isapprox(last(κ)*1e-9/s.L₀_m,0.6;rtol=1e-14)
    @assert length(unique(wˣ)) == 1
    @assert maximum(abs,x .- (first(x) .+ wˣ[1].*(0:length(x)-1))) <= 1e-12
    qmetric = norm(b.Q'*b.Q-I)/sqrt(size(b.Q,2))
    qmetric <= ALGEBRA || error("Q is not orthonormal")
    ss = scaled_value(p.q_s,s,:wavenumber)
    ss > 0 || error("Expected positive screened momentum")
    donor_sheet = wˣ.*c.profiles.Nᴰ ./ s.L₀_m^2
    active = findall(>(0),donor_sheet)
    length(active) in (1,2) && all(>=(0),donor_sheet) || error("Unexpected donor profile")
    distances = abs.(x .- transpose(x[active]))
    pref = E_CHARGE^2/(2VACUUM_PERMITTIVITY*p.ε_s*s.E₀_J)
    frames, coordinate = FirstMapBasis.test_fields((;c,b))
    frame_min_psd = minimum(eigmin(Hermitian(view(frames,:,:,k,f))) for k in eachindex(κ), f in 1:2)
    frame_min_psd >= -ALGEBRA || error("Nonpositive test field")
    bn = s.L₀_m*1e9
    input = Dict(
        "historical_dag"=>"154.0","historical_executor_commit"=>"082de5a9c78a5251c222e2b2e9576dfff853f1a8",
        "frozen_plan_sha256"=>HISTORICAL_PLAN,"historical_basis_sha256"=>HISTORICAL_BASIS,
        "historical_protocol_sha256"=>HISTORICAL_PROTOCOL,
        "plan_fingerprint"=>c.plan.fingerprint, "device_sha256"=>sha(joinpath(FirstMapBasis.REPO,FirstMapBasis.PROTOCOL["device"])),
        "base_periods"=>11,"rank_per_period"=>11,"spatial_nodes"=>288,"q_rank"=>30,"energy_nodes"=>239,"radial_nodes"=>17,
        "field_kV_cm"=>21.0,"temperature_K"=>50.0,"period_nm"=>36.16,"voltage_mV_per_period"=>75.936,
        "hartree"=>"fixed_zero","illumination"=>"dark","energy_reference_eV"=>ustrip(u"eV",p.E_ref),
        "coordinate_frame_sha256"=>array_sha(b.Q),"local_diagonal_frames_sha256"=>array_sha(frames[:,:,:,1]),
        "local_coherent_frames_sha256"=>array_sha(frames[:,:,:,2]),
        "local_diagonal_coordinate_sha256"=>array_sha(coordinate[:,:,:,1]),
        "local_coherent_coordinate_sha256"=>array_sha(coordinate[:,:,:,2]),
        "array_sha256_encoding"=>"Julia column-major ComplexF64, interleaved Float64 real/imag, native little-endian",
        "energy_slice"=>"The separable elastic spatial map uses identity transfer on one energy slice; E239 axes are retained.",
        "screening_core"=>ss,"screening_nm_inverse"=>ss/bn,"energy_scale_eV"=>s.E₀_eV,
        "length_scale_nm"=>bn,"background_relative_permittivity"=>p.ε_s,
        "donor_sheet_density_m2"=>sum(donor_sheet),"donor_active_indices_1based"=>active,
        "donor_active_sheet_weights_m2"=>donor_sheet[active],"q_orthogonality_relative"=>qmetric,
        "minimum_input_psd_core"=>frame_min_psd,"radial_k_nm_inverse"=>κ./bn,"radial_weights_core"=>wᵏ)
    return (; c,b,frames,coordinate,active,distances,donor_sheet,ss,pref,input)
end

# Main path: on a uniform z grid each donor contribution is a function of
# m=|row-donor|+|col-donor|. Summing its powers in m avoids an angular loop
# over every coordinate matrix element. The oracle below uses the physical
# distances at each coordinate directly and forms blockwise Gram products.
function candidate_covariance!(covariance, m, kout, kin, rule)
    z, k = m.c.grids.x, m.c.grids.κ
    n = length(z)
    dx = m.c.grids.wˣ[1]
    lag = zeros(2n-1)
    lo, li = k[kout],k[kin]
    for (angle,weight) in zip(rule.angles,rule.weights)
        q = sqrt((lo-li)^2+4lo*li*sin(angle/2)^2)
        ratio = exp(-q*dx)
        sample = weight*(m.pref/(q+m.ss))^2
        @inbounds for l in eachindex(lag)
            lag[l] += sample
            sample *= ratio
        end
    end
    fill!(covariance,0)
    @inbounds for d in m.active, col in 1:n
        col_distance = abs(col-d)
        sheet = m.donor_sheet[d]
        @simd for row in 1:n
            covariance[row,col] += sheet*lag[1+abs(row-d)+col_distance]
        end
    end
    return length(rule.angles)
end

# Independently evaluate actual positions. Each evaluated angular sample
# contributes a positive donor-weighted outer product. Only one triangular
# half of each real covariance is needed. A fixed angle/donor block bounds RSS.
function add_coordinate_gram!(cov, factors, m, ko, ki, angles, weights)
    row_count, donor_count = size(m.distances)
    for start in 1:COORDINATE_BLOCK:length(angles)
        stop = min(start+COORDINATE_BLOCK-1,length(angles))
        for (j,a) in enumerate(start:stop)
            q = hypot(ko-ki,2sqrt(ko*ki)*sin(angles[a]/2))
            coeff = m.pref*sqrt(weights[a])/(q+m.ss)
            @inbounds for d in 1:donor_count
                col = (j-1)*donor_count+d
                amp = coeff*sqrt(m.donor_sheet[m.active[d]])
                @simd for x in 1:row_count
                    factors[x,col] = exp(-q*m.distances[x,d])*amp
                end
            end
        end
        BLAS.syrk!('U','N',1.0,view(factors,:,1:donor_count*(stop-start+1)),1.0,cov)
    end
    return nothing
end

function projected_pair!(dest, q, coordinate, cov, kin, work)
    for f in 1:2
        work .= Symmetric(cov,:U).*view(coordinate,:,:,kin,f)
        dest[:,:,f] .= q'*(work*q)
    end
    return nothing
end

function references(m)
    k,r,n = m.c.grids.κ,size(m.b.Q,2),size(m.b.Q,1)
    nk = length(k)
    output = zeros(ComplexF64,r,r,nk,nk,2,length(REFERENCE_COUNTS))
    finest = last(REFERENCE_COUNTS)
    groups = (0:4:finest-1,2:4:finest-1,1:2:finest-1)
    # Use distinct angular classes at the finest spacing. The contributions
    # already computed in a coarse class are rescaled for the next grid.
    Threads.@threads for pair in CartesianIndices((nk,nk))
        kout,kin = Tuple(pair)
        cov = zeros(n,n)
        factors = Matrix{Float64}(undef,n,COORDINATE_BLOCK*length(m.active))
        work = Matrix{ComplexF64}(undef,n,n)
        for (j,group) in pairs(groups)
            count = REFERENCE_COUNTS[j]
            cov .*= 0.5
            angles = 2π .* collect(group) ./ finest
            add_coordinate_gram!(cov,factors,m,k[kout],k[kin],angles,fill(1/count,length(group)))
            projected_pair!(view(output,:,:,kout,kin,:,j),m.b.Q,m.coordinate,cov,kin,work)
        end
    end
    all(isfinite,output) || error("Nonfinite coordinate reference")
    return output
end

function apply_core(m, covariance)
    r,_,nk,_ = size(m.frames)
    nz = size(m.b.Q,1)
    shift = sparse([1],[1],[1.0],1,1)
    kernel = LT.LocalCollisionKernels(m.b.Q,m.c.grids.wᵏ,
        zeros(nz),zeros(nz),zeros(0,nz),zeros(nk,nk),
        zeros(nz,nz,nk,nk),covariance,shift,shift,0.0)
    state = zeros(r^2,2,1,nk)
    output = zeros(r^2,2,1,nk,length(LT.COLLISION_CHANNELS))
    for k in 1:nk, f in 1:2
        LT.pack_hermitian!(view(state,:,f,1,k),view(m.frames,:,:,k,f))
    end
    LT.scatter_packed!(output,state,kernel;tile=1)
    result = Array{ComplexF64}(undef,r,r,nk,2)
    channel = findfirst(==(:impurity),LT.COLLISION_CHANNELS)
    for k in 1:nk, f in 1:2
        LT.unpack_hermitian!(view(result,:,:,k,f),view(output,:,f,1,k,channel))
    end
    return result
end

function evaluate_candidate(m, rule)
    k,r,n = m.c.grids.κ,size(m.b.Q,2),size(m.b.Q,1)
    nk = length(k)
    covariance = zeros(n,n,nk,nk)
    production = zeros(ComplexF64,r,r,nk,nk,2)
    direct = similar(production)
    evaluated = zeros(Int,nk,nk)
    Threads.@threads for pair in CartesianIndices((nk,nk))
        kout,kin = Tuple(pair)
        cov = view(covariance,:,:,kin,kout)
        work = Matrix{ComplexF64}(undef,n,n)
        evaluated[pair] = candidate_covariance!(cov,m,kout,kin,rule)
        projected_pair!(view(production,:,:,kout,kin,:),m.b.Q,m.coordinate,cov,kin,work)
        factors = Matrix{Float64}(undef,n,COORDINATE_BLOCK*length(m.active))
        independent = zeros(n,n)
        add_coordinate_gram!(independent,factors,m,k[kout],k[kin],rule.angles,rule.weights)
        projected_pair!(view(direct,:,:,kout,kin,:),m.b.Q,m.coordinate,independent,kin,work)
    end
    core = apply_core(m,covariance)
    all(isfinite,production) && all(isfinite,direct) && all(isfinite,core) ||
        error("Nonfinite candidate actions")
    all(==(length(rule.angles)),evaluated) || error("Kernel evaluations did not match frozen budget")
    return (;production,direct,core,evaluated)
end

function weighted_action(pairs, wk)
    r,_,nk,_,nf = size(pairs)
    output = zeros(ComplexF64,r,r,nk,nf)
    for f in 1:nf, o in 1:nk, i in 1:nk
        view(output,:,:,o,f) .+= wk[i].*view(pairs,:,:,o,i,f)
    end
    return output
end

weighted_norm(x, wk, f) = sqrt(sum(wk[k]*sum(abs2,view(x,:,:,k,f)) for k in eachindex(wk)))

function two_point_control(m)
    k, x, wx = m.c.grids.κ, m.c.grids.x, m.c.grids.wˣ
    device = FirstMapBasis.DupontDevice.physical_inputs(21.0)
    center = scaled_value(device.donor_center,m.c.scales,:length)
    middle = first(x)-wx[1]/2+length(x)*wx[1]/2
    picks = [argmin(abs.(x.-center)),argmin(abs.(x.-middle))]
    length(unique(picks)) == 2 || error("Two-point control picks coincide")
    geometry = merge(m,(distances=m.distances[picks,:],))
    counts = (128,512,2048,4096)
    cov = zeros(2,2,length(counts))
    factors = zeros(2,COORDINATE_BLOCK*length(m.active))
    for (j,n) in pairs(counts)
        r = quadrature("uniform",n,0)
        add_coordinate_gram!(view(cov,:,:,j),factors,geometry,last(k),last(k),r.angles,r.weights)
    end
    diagonal = Diagonal(fill(0.5,2))
    coherent = fill(0.5,2,2)
    values = map((diagonal,coherent)) do field
        ref = Symmetric(view(cov,:,:,length(counts)),:U).*field
        [norm(Symmetric(view(cov,:,:,j),:U).*field-ref)/max(norm(ref),FLOOR) for j in eachindex(counts)]
    end
    return Dict("endpoint_nm_inverse"=>[0.6,0.6],"picked_indices_1based"=>picks,
        "picked_z_nm"=>x[picks].*m.input["length_scale_nm"],"uniform_nodes"=>collect(counts),
        "diagonal_relative_vs_4096"=>values[1],"coherent_relative_vs_4096"=>values[2])
end
