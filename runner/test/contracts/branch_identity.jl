module BranchIdentity
using Test, QCLNEGFRunner, YAML
const W = QCLNEGFRunner.QCLScientificWorkflow
@testset "Physical branches survive queue splitting" begin
    examples = normpath(joinpath(@__DIR__, "..", "..", "examples", "config"))
    definition = YAML.load_file(joinpath(examples,"stationary-smoke.yaml"))
    definition["axes"]["voltages"]["values"]=[45,48,51]
    plan=resolve_scientific_plan(definition;base_directory=examples)
    @test length(plan.executions)==3
    @test length(unique(p.branch_id for p in plan.points))==1
    @test [p.order for p in plan.points]==[1,2,3]
    data=scientific_plan_dict(plan)
    @test scientific_plan_dict(load_scientific_plan(data))==data
    for tamper in (d->push!(d["executions"][1]["point_ids"],"point-1"),
                   d->d["points"][2]["order"]=1)
        bad=deepcopy(data)
        tamper(bad)
        bad["scientific_fingerprint"]=W._scientific_fingerprint(bad)
        bad["fingerprint"]=W._plan_fingerprint(bad)
        @test_throws ArgumentError load_scientific_plan(bad)
    end
    rows=[Dict("id"=>p.id, "execution_id"=>p.execution_id,
        "coordinates"=>Dict(String(k)=>v for (k,v) in pairs(W._coordinates(p))),
        "observables"=>Dict("current_density_A_per_m2"=>100p.voltage_per_period_V),
        "quality"=>"strictly_converged",
        "scientific_status"=>Dict("process"=>"completed","physical_candidate"=>"passed"))
        for p in plan.points]
    results=W._scalar_series(reverse(rows),"differential_conductance")
    @test all(p->p["differential_conductance_A_per_m2_V"]≈100,results)
    for gap in (rows[[1,3]],deepcopy(rows))
        length(gap)==3 && empty!(gap[2]["observables"])
        @test_throws ArgumentError W._scalar_series(gap,"differential_conductance")
        @test length(W._continuous_segments(W._scalar_series(gap,"iv")))==2
    end
    rows[2]["scientific_status"]["physical_candidate"]="failed"
    @test_throws ArgumentError W._scalar_series(rows,"differential_conductance")
end
end
