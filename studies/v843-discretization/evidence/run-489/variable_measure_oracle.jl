using LinearAlgebra, SparseArrays, QCLNEGF

const LT = QCLNEGF.LinkedTransport
const ALGEBRA = 1e-10

function gram_covariance(z, k, angles, angular_weights, qz, qz_weights, donor_sheet)
    nz, nk = length(z), length(k)
    lo = zeros(ComplexF64,nz,nz,nk,nk)
    impurity = zeros(Float64,nz,nz,nk,nk)
    roughness = zeros(nk,nk)
    for o in eachindex(k), i in eachindex(k), (angle, weight) in zip(angles,angular_weights)
        q = hypot(k[o]-k[i], 2sqrt(k[o]*k[i])*sin(angle/2))
        roughness[i,o] += weight*2*(1+q^2)^(-1.5)
        for d in eachindex(z)
            v = exp.(-q .* abs.(z .- z[d])) ./ (q+0.22)
            impurity[:,:,i,o] .+= (weight*donor_sheet[d]).*(v*v')
        end
        for (p,w) in zip(qz,qz_weights)
            phase = cis.(p.*z)
            lo[:,:,i,o] .+= (weight*w/(q^2+p^2+0.17^2)).*(phase*phase')
        end
    end
    return lo,impurity,roughness
end

function direct_action(h,z,chi,probes,green,channel,c,e,o,k,wk,
        angles,angular_weights,qz,qz_weights,donor_positions,donor_density,alloy,plus,minus,bose)
    r = size(chi,2)
    sigma = zeros(ComplexF64,r,r)
    function add!(v, rho, weight)
        sigma .+= weight .* (v*rho*v')
    end
    for i in eachindex(k)
        incoming = green[:,:,c,e,i]
        if channel in (2,5)
            for g in eachindex(z)
                amplitude = chi[g,:]
                vertex = conj(amplitude)*transpose(amplitude)
                strength = channel==2 ? 1.0 : alloy[g]
                add!(vertex,incoming,wk[i]*h[g]*strength)
            end
            continue
        end
        for (angle, weight) in zip(angles,angular_weights)
            q = sqrt(max(0,k[o]^2+k[i]^2-2k[o]*k[i]*cos(angle)))
            wkth = wk[i]*weight
            if channel==1
                for (p,w) in zip(qz,qz_weights)
                    vertex = chi' * Diagonal(h .* cis.(p.*z)) * chi
                    for src in axes(green,4)
                        a,b = c==1 ? (plus[e,src],minus[e,src]) : (minus[e,src],plus[e,src])
                        shift = (1+bose)*a + bose*b
                        add!(vertex,green[:,:,c,src,i],wkth*w*shift/(q^2+p^2+0.17^2))
                    end
                end
            elseif channel==3
                for d in eachindex(donor_positions)
                    v = [exp(-q*abs(x-donor_positions[d]))/(q+0.22) for x in z]
                    vertex = chi' * Diagonal(h.*v) * chi
                    add!(vertex,incoming,wkth*h[d]*donor_density[d])
                end
            elseif channel==4
                for f in axes(probes,1)
                    amplitude = [sum(probes[f,g]*chi[g,a] for g in eachindex(z)) for a in 1:r]
                    vertex = conj(amplitude)*transpose(amplitude)
                    add!(vertex,incoming,wkth*2/(1+q^2)^1.5)
                end
            end
        end
    end
    return sigma
end

function current_control(h,q)
    nz,r = size(q)
    rows = 3nz
    mode = zeros(ComplexF64,rows,3r)
    for period in 1:3
        mode[(period-1)*nz+1:period*nz,(period-1)*r+1:period*r] = q
    end
    geo = LT.TailGeometry(mode,q,r,[-1,0,1],0.45,2)
    ws = LT.TailWorkspace(geo)
    widths = repeat(h,3)
    masses = repeat([0.09,0.065,0.065,0.09],3)
    left = first(geo.monitor):last(geo.monitor)-1
    right = left .+ 1
    conductance = 2 ./ (masses[left].*widths[left] .+ masses[right].*widths[right])
    hopping = -conductance ./ sqrt.(widths[left].*widths[right])
    state = complex.(cos.(0.14 .* (1:3r)),sin.(0.63 .* (1:3r)))
    ws.mode_green[:,:,2] .= im .* (state*state')
    actual = copy(LT.observe_profile!(ws,geo,hopping)[:,1])
    psi = (mode*state) ./ sqrt.(widths)
    expected = 2 .* conductance .* imag.(conj.(psi[left]).*psi[right])
    relative = norm(actual-expected)/norm(expected)
    min(abs(expected[1]),abs(expected[end])) > 1e-3 || error("Degenerate seam test")
    relative <= ALGEBRA || error("Current oracle discrepancy $relative")
    wrong_hops = -conductance ./ first(h)
    wrong = copy(LT.observe_profile!(ws,geo,wrong_hops)[:,1])
    defect = norm(wrong-expected)/norm(expected)
    defect > 0.05 || error("Uniform-width current mutation escaped detection")
    return (;relative,defect,seams=(first(expected),last(expected)))
end

function run_oracle()
    h = [0.2,0.45,0.30,0.55]
    edges = [0;cumsum(h)]
    z = (edges[1:end-1]+edges[2:end])/2
    frame = [1.0 0.3; 0.7 -0.2; -0.2 0.8; 0.4 0.6]
    q = Matrix(qr(frame).Q)[:,1:2]
    chi = q ./ sqrt.(h)
    r,nk,ne = size(q,2),3,3
    k = [0.0,0.35,0.6]
    boundaries = [0,0.175,0.475,0.6]
    wk = diff(boundaries.^2)./(4π)
    we = [0.5,1.,0.5]
    plus = [0.5 0.5 0.0; 0.0 0.75 0.25; 0.0 0.0 0.5]
    minus = (we.*plus)' ./ we
    @assert norm(we.*plus-(we.*minus)') < ALGEBRA
    angles, angular_weights = [0.0,0.2,1.3,3.1,5.2], [0.07,0.11,0.19,0.35,0.28]
    qz,qz_weights = [-2.,0.,2.],[0.19,0.62,0.19]
    donor_density = [2.1,0.0,0.0,0.15]
    alloy = [0.22,0.,0.19,0.07]
    probes = zeros(3,length(z))
    probes[1,1] = 1.0
    for (f,j) in enumerate((1,3))
        t = (edges[j+1]-z[j])/(z[j+1]-z[j])
        probes[f+1,j:j+1] .= (1-t,t)
    end
    lo,imp,rough = gram_covariance(z,k,angles,angular_weights,qz,qz_weights,h.*donor_density)
    bose = 0.31
    make_kernel(widths) = LT.LocalCollisionKernels(q,wk,1 ./ widths,alloy ./ widths,
        probes ./ transpose(sqrt.(widths)),rough,lo,imp,plus,minus,bose)
    green = zeros(ComplexF64,r,r,2,ne,nk)
    packed = zeros(r^2,2,ne,nk)
    for i in 1:nk, e in 1:ne, c in 1:2
        vector = [complex(0.2*i,0.4*c),complex(-0.1*e,0.7-0.2*i)]
        green[:,:,c,e,i] .= vector*vector' + (0.1*i*e*c)*Matrix{ComplexF64}(I,r,r)
        LT.pack_hermitian!(view(packed,:,c,e,i),view(green,:,:,c,e,i))
    end
    dest = zeros(r^2,2,ne,nk,5)
    wrong = similar(dest)
    LT.scatter_packed!(dest,packed,make_kernel(h);tile=2)
    LT.scatter_packed!(wrong,packed,make_kernel(fill(first(h),length(h)));tile=2)
    actual,negative = zeros(ComplexF64,r,r),zeros(ComplexF64,r,r)
    defects,mutants = zeros(5),zeros(5)
    for channel in 1:5, o in 1:nk, e in 1:ne, c in 1:2
        expected = direct_action(h,z,chi,probes,green,channel,c,e,o,k,wk,angles,angular_weights,
            qz,qz_weights,z,donor_density,alloy,plus,minus,bose)
        LT.unpack_hermitian!(actual,view(dest,:,c,e,o,channel))
        LT.unpack_hermitian!(negative,view(wrong,:,c,e,o,channel))
        defects[channel] = max(defects[channel],norm(actual-expected)/norm(expected))
        mutants[channel] = max(mutants[channel],norm(negative-expected)/norm(expected))
        eigmin(Hermitian(actual)) >= -ALGEBRA*norm(actual) || error("Channel $channel lost PSD")
    end
    maximum(defects) <= ALGEBRA || error("Collision oracle discrepancies $defects")
    minimum(mutants[[2,4,5]]) > 0.05 || error("Uniform-width collision mutation escaped detection")
    maximum(mutants[[1,3]]) <= ALGEBRA || error("Copied local width alters LO/impurity unexpectedly")
    println((;channels=LT.COLLISION_CHANNELS,defects,uniform_width_mutation=mutants,current=current_control(h,q)))
end

if abspath(PROGRAM_FILE) == @__FILE__
    run_oracle()
end
