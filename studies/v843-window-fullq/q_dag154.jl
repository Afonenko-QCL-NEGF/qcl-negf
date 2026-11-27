# DAG 154 source 082de5a9c78a5251c222e2b2e9576dfff853f1a8.
# basis.jl context/read_basis (protocol relocated) and collisions.jl test_fields.
module FirstMapBasis

using HDF5
using LinearAlgebra
using QCLNEGF
using QCLNEGFRunner
using SHA
using TOML
using Unitful

include("../v843-spectrum/domain-control.jl")
include("../fath-v843/controls/v843-input/dupont/dupont_device.jl")

const REPO = normpath(joinpath(@__DIR__, "../.."))
const PROTOCOL = TOML.parsefile(joinpath(REPO, "studies", "v843-full-window-first-map", "campaign.toml"))
const REF = QCLNEGF.QCLReferenceOperators
const NUM = QCLNEGF.QCLNumerics

function context(plan_path)
    plan = load_scientific_plan(plan_path)
    execution, point = only(plan.executions), only(plan.points)
    execution.operation === :structure_spectrum || error("Unexpected plan operation")
    raw = QCLNEGFRunner.QCLScientificWorkflow._point_resolved_raw(execution.configuration, point)
    resolved = QCLNEGFRunner._resolve_configuration(raw, execution.configuration.provenance)
    static, numerical, scales = resolved.physical, resolved.numerical, resolved.scales
    p, spec, grid = PROTOCOL["point"], PROTOCOL["representation"], PROTOCOL["map"]
    physical = DupontDevice.physical_inputs(p["field_kV_cm"]; device=joinpath(REPO, PROTOCOL["device"]))
    physical.ifr === :exponential || error("V843 requires exponential IFR")
    @assert (2numerical.P_basis+1) in (spec["hamiltonian_periods"],spec["confirmation_periods"])
    @assert numerical.N_b == spec["rank_per_period"] && numerical.N_z == spec["spatial_nodes_per_period"]
    @assert point.temperature_K == point.lo_temperature_K == p["temperature_K"] == p["lo_temperature_K"]
    @assert isapprox(point.voltage_per_period_V, p["voltage_mV_per_period"]/1000; rtol=1e-14)
    @assert numerical.N_E == grid["energy_nodes"] && numerical.N_k == grid["radial_nodes"]
    @assert numerical.N_φ == grid["angular_nodes"] && numerical.N_qz == grid["qz_nodes"]
    transport = physical.physical
    @assert static.F_bias ≈ transport.F_bias && static.z₀ == transport.z₀ && static.E_ref == transport.E_ref
    grids = build_grids(transport, numerical, scales)
    profiles = DupontDevice.sheet_profiles(transport, numerical, scales, grids, physical.donor_center)
    reference_profiles = build_profiles(static, numerical, scales, build_grids(static,numerical,scales))
    for field in (:Eᶜ,:mᶻᵣ,:m_parallelᵣ,:x_Al)
        getproperty(profiles,field) == getproperty(reference_profiles,field) ||
            error("Catalog and transport coordinate Hamiltonians differ in $field")
    end
    return (; plan, numerical, scales, transport, grids, profiles, correlation=physical.ifr)
end

function read_basis(path, plan_path)
    return h5open(path,"r") do f
        read(f["frozen_plan_sha256"]) == bytes2hex(open(sha256,plan_path)) ||
            error("Basis artifact is from a different frozen plan")
        W = complex.(read(f["W_real"]),read(f["W_imag"]))
        Q = complex.(read(f["Q_real"]),read(f["Q_imag"]))
        (; W,Q,x=read(f["coordinate_bar"]),wx=read(f["coordinate_weight_bar"]),
            v=read(f["potential_bar"]),mz=read(f["longitudinal_mass_ratio"]),
            mp=read(f["transverse_mass_ratio"]))
    end
end

function test_fields(g)
    n,r = size(g.b.Q)
    nk = g.c.numerical.N_k
    frames = zeros(ComplexF64,r,r,nk,2)
    coord = zeros(ComplexF64,n,n,nk,2)
    for (k,κ) in pairs(g.c.grids.κ)
        positive = 1 .+ cos.(range(0,π;length=r))./2
        test = cis.(range(0,2π;length=r)) .* sqrt.(positive) ./ sqrt(sum(positive))
        # Fixed diagonal and positive coherent fields on the same local representation.
        frames[:,:,k,1] .= (1+κ/last(g.c.grids.κ)).*Diagonal(positive./sum(positive))
        frames[:,:,k,2] .= exp(-κ/last(g.c.grids.κ)).*(test*test')
        for field in 1:2
            coord[:,:,k,field] .= g.b.Q*view(frames,:,:,k,field)*g.b.Q'
        end
    end
    return frames,coord
end


end
