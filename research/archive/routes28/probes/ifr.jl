using QCLNEGF, LinearAlgebra
BLAS.set_num_threads(1)
println(VERSION, " ",pathof(QCLNEGF))
t=tutorial_numerics()
v=(;N_z=36,N_b=1,N_k=3,N_φ=8)
numerical=NumericalParameters(; (k=>get(v,k,getproperty(t,k)) for k in fieldnames(NumericalParameters))...)
common=(;physical=reference_parameters(), numerical,scales=ScaleSystem(),
 scattering=ScatteringOptions(LO=false,IFR=true,acoustic=false,impurity=false,alloy=false),kernel_options=ProductionKernelOptions(),validate_static=false)
function probe(kind,method)
 alg=AlgorithmOptions(kernel_build=method,localization=:none)
 b=kind==:production ? build_problem_production(;common...,localization=:none,production_options=ProductionOptions(algorithms=alg,worker_count=1)) :
   build_configured_scattering_problem(;common...,algorithms=alg)
 d=b.kernel_diagnostics.mechanisms[:IFR]
 k=b.problem.kernels
 x=k.K[:IFR].*k.qᴷ[:IFR]
 println((;kind,method,d.construction,d.angular_quadrature_checked,scale=norm(x)))
 x
end
a,b,c,d=(probe(i,j) for i in (:production,:configured) for j in (:direct,:adaptive_all_angles))
println("prod equal ",isequal(a,b)," same direct ",isequal(a,c)," rel change configured ",norm(c-d)/norm(c)," rel change prod ",norm(a-b)/norm(a))
@assert isequal(a,b) && isequal(a,c) && !isequal(c,d)
