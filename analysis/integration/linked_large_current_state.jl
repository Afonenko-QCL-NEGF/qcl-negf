using LinearAlgebra
import QCLNEGFRunner as Runner

rank, rings, energies = 100, 100, 2
weights = [0.25,0.75]
problem = (;r=rank,nk=rings,ne=energies,we=weights,
    v=(;coordinate_frame=Matrix{ComplexF64}(I,rank,rank)),
    hops=ones(rank+1,rings),wk=fill(0.5,rings),spin_degeneracy=2,current_scale=π/2)
occupation = [ldexp(Float64(997*i+1723*k+7411*c+1253*e),-32)
    for i in 1:rank^2, c in 1:2, e in 1:energies, k in 1:rings]
seams = vcat(reshape(Float64.(1:rings),1,:),-reshape(Float64.(1:rings),1,:))
projected = (;occupation,seam_lesser=seams)
state = Runner._linked_current_state(problem,Float64.(0:rank),projected)
Runner._write_linked_event(only(ARGS),Dict{String,Any}(
    "schema"=>"qcl-negf-linked-run/v1","state"=>state,
    "input"=>Dict("id"=>"synthetic-rank-100"),"status"=>"completed","exit_code"=>0))
