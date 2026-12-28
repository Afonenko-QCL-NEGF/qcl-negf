using QCLNEGFRunner, Test
import QCLNEGF as Q
const R=QCLNEGFRunner
const W=R.QCLScientificWorkflow
println(VERSION)
for status in (:converged,:approximately_converged,:approximate,:research_continue,:invalid)
 scba=(;converged=status===:converged,quality=status===:converged ? :strictly_converged : :approximate_fixed_point,status,green=(;Gˡ=[1.],Gᴿ=[1.]))
 s=(;scba,Uᴴ=[1.],converged=scba.converged)
 u=W._usable_voltage_state(s,:research)
 println((;status,u,boundary=R._checkpoint_boundary(status)))
 @test u == (status in (:converged,:approximately_converged,:research_continue))
end
for n in (:paired_convex,:scalar_lesser,:unconstrained)
 println(n," ",Q.algorithm_impact(Q.AlgorithmOptions(kernel_build=:direct,occupation_normalization=n)))
end
E=[0.,1.,2.]
plan=Q.ProductionFFTHilbertPlan(E,1;column_chunk=1,worker_count=1,verify_roundoff=false)
G=reshape([0.,0.,1.],3,1,1,1)
a=Q.production_fft_hilbert_transform(G,E,[.5,1.,.5],plan)
try
 Q.production_fft_hilbert_transform(G,E,[.5,1.,.5],plan;return_roundoff=true)
 error("no error")
catch err
 @test err isa ArgumentError
 println(err)
end
mktempdir() do directory
 function point(ok,t)
  row=ProductionSweepRecord(200.,.056,1.891e6,ok ? 10. : NaN,ok,ok ? :converged : :execution_failed,ok ? :strictly_converged : :invalid,4,12,1024,t,Dict{Symbol,Float64}(:current_continuity=>.2),ok ? "state.h5" : "")
  ProductionSweepResult([row],joinpath(directory,"p.csv"))
 end
 x=R._aggregate_sweep_repetitions([point(true,3.),point(false,1.)],joinpath(directory,"all"))
 println("first=converged 3.0s, second=execution_failed 1.0s")
 println(only(x.records))
 println(read(joinpath(directory,"all","repetition_aggregation.csv"),String))
end
