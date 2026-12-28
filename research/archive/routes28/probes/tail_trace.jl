# Изолированный тест передачи параметров. Физические методы заменены регистраторами аргументов.
# Загружаем без изменений две функции Runner из закреплённого исходника.
using Test, Unitful
const source="runner/src/composition/"
module LinkedCore
linked_bdd_quadrature_plan(args...;kwargs...)=(;required_bytes=1)
linked_reference_kernels(args...;kwargs...)=(;kernel=(;kwargs...))
linked_inelastic_la(args...;kwargs...)=nothing
with_inelastic_la(k,la)=k
end
_equilibrium_acoustic(cfg)=(;cutoff_meV=5.,vertex=:cell,nangle=8,order=8,phase_limit=8.)
_bdd_inelastic_base(scatter)=scatter
_bdd_quadrature_plan(cfg,grid,a,workers)=nothing # local_product исключает bdd_quadrature
for (file,rows) in (("linked_cold_input.jl",52:59),("equilibrium_audit.jl",88:117))
    include_string(@__MODULE__,join(readlines(source*file)[rows],"\n"),file)
end
sig=readlines(".build/next/QCLNEGF.jl/src/numerics/linked/reference_kernels.jl")[122]
default=Symbol(only(match(r"interface::Symbol=:(\w+)",sig).captures))
@test default===:amplitude
let
    g=(;κ=[0.,1.],wᵏ=[.3,.7])
    point=(;g,p=nothing,s=nothing,profiles=nothing,scatter=nothing,
        quadrature=(;lo_longitudinal=:axis,angular_depth=14,angular_tolerance=nothing,longitudinal_tolerance=nothing))
    geo=(;local_frame=nothing)
    for model in (:local_product,:amplitude)
        cfg=Dict("rank"=>3,"roughness"=>"exponential","bdd_interface"=>String(model),"matsubara_grid"=>"standard")
        report=Dict("configuration"=>cfg)
        v=_linked_kernels(nothing,nothing,g,nothing,nothing,nothing,point.quadrature;
            roughness=:exponential,interface=Symbol(cfg["bdd_interface"])).kernel
        for axis in (g,(;g...,wᵏ=[.4,.6]),(;κ=[0.,.5,1.],wᵏ=[.1,.3,.6]))
            ix=_bdd_tail_operator(point,geo,(;v),(;source_grids=axis),report,100)
            actual=get(ix.kernel,:interface,default)
            println((;model,axis,rebuilt=ix.bytes>0,passed=keys(ix.kernel),actual))
            @test actual===(axis==g ? model : :amplitude)
            @test ix.kernel.roughness===:exponential
        end
    end
end
