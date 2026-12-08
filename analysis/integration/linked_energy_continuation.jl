using LinearAlgebra, QCLNEGFRunner
import QCLNEGF.LinkedTransport as LT
include("linked_layer_passport_fixture.jl")

# Two distinct modes inside one initial energy cell, with open period seams.
function fixture(directory)
    energy = [-2.,-1.,0.,1.,2.]
    transfers = LT.linked_energy_transfers(energy,0.35)
    q = ComplexF64[1 0; 0 1; 1 0]
    q[:,1] ./= sqrt(2)
    modes = zeros(ComplexF64,9,6)
    for (period,row) in enumerate(1:3:7)
        modes[row:row+2,2period-1:2period] .= q
    end
    h = Matrix{ComplexF64}(Diagonal([0.19,0.61,0.22,0.72,0.29,0.81]))
    for i in 1:5
        h[i,i+1] = 0.007im
        h[i+1,i] = conj(h[i,i+1])
    end
    cov = reshape(Matrix{Float64}(I,3,3),3,3,1,1)
    seed = zeros(4,2,length(energy),1,5)
    seed[1,1,:,1,1] .= 0.005
    seed[2,1,:,1,1] .= 0.008
    seed[1:2,2,:,1,1] .= 0.009
    mkpath(directory)
    for (name,array) in pairs((;energy,weights_E=transfers.weights,weights_k=[1.],Q=q,W=modes,H=h,
            hop=ones(4),anchor_by_channel=zeros(ComplexF64,2,2,1,5),acoustic=[0.03,0.05,0.03],
            alloy=zeros(3),ifr_sites=zeros(1,3),ifr_pair=zeros(1,1),
            lo_covariance=complex.(cov).*0.1,impurity_covariance=cov.*0.02,
            LO_plus=transfers.plus,LO_minus=transfers.minus,seed_packed_LG=seed))
        open(io->write(io,array),joinpath(directory,string(name,".bin")),"w")
    end
    write(joinpath(directory,"spec.toml"),"""
        device = "synthetic"
        physical_T_K = 50
        source_model_sha = "synthetic-refinement-fixture"
        source_fresh_sha = "analytic-seed"
        channels = ["LO","acoustic","impurity","IFR","alloy"]
        ne = 5
        nk = 1
        r = 2
        nb = 2
        nz = 3
        n_modes = 6
        n_interfaces = 1
        periods = [-1,0,1]
        voltage = 0.21
        reach = 1
        bose = 0.1
        g_s = 2
        J0 = 1
        density_scale = 1
        target_dimless = 0.05
        coordinates_of_current_midpoints_nm = [0,1,2,3]
        radial_nodes_per_nm = [0.0]
        """)
end

BLAS.set_num_threads(1)
directory,expected = ARGS
fixture(directory)
passport = QCLNEGFRunner._read_linked_layer_passport(fixture_layer_passport(dirname(expected),(directory,)))
original = QCLNEGFRunner._admit_linked_input(QCLNEGFRunner._read_linked_checkpoint(directory),passport)
refinement = LT.LinkedEnergyRefinement(0.35;relative_tolerance=0.3,absolute_tolerance=1e-5,max_nodes=36)
first = LT.advance_linked(original.problem,original.seed;mixing=0.4,energy_refinement=refinement,
    subdivisions=3,workers=1)
second = LT.advance_linked(first.problem,first.next;mixing=0.4,energy_refinement=refinement,
    subdivisions=3,workers=1)
current = QCLNEGFRunner._linked_current_state(second.problem,original.current_midpoints,second.result.projected)
recipe = Dict("projector"=>"resonance","solve"=>"full","collision_measure"=>"projected",
    "order"=>12,"subdivisions"=>3,"mixing"=>0.4,"lo_displacement"=>0.35,"shape_rtol"=>0.3,
    "shape_atol"=>1e-5,"max_nodes"=>36)
first_path, second_path = expected*".step1.h5", expected*".step2.h5"
QCLNEGFRunner._write_linked_restart(first_path,original,first.problem,first.next,1,recipe;
    layer_passport_sha=original.layer_passport_sha,required_spatial_faces=original.required_spatial_faces)
restored = QCLNEGFRunner._restore_linked_restart(first_path,original)
restarted = LT.advance_linked(restored.p,restored.seed;mixing=0.4,energy_refinement=refinement,
    subdivisions=3,workers=1,chunk_workers=2)
@assert second.result.source == restarted.result.source
@assert second.next == restarted.next
QCLNEGFRunner._write_linked_restart(second_path,original,second.problem,second.next,2,recipe;
    layer_passport_sha=original.layer_passport_sha,required_spatial_faces=original.required_spatial_faces)
continuous = (;profile=second.result.summary["projected_fresh"]["raw_profile_A_cm2"],current)
open(io->QCLNEGFRunner._light_json(io,continuous),expected,"w")
