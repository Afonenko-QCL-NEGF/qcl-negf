module LinkedStudyGates
using Test
import QCLNEGFRunner as Runner

function event(profile; cuts=[0.0,1.0], status="completed")
    return Dict(
        "status"=>status,
        "state"=>(;current_midpoints_nm=cuts),
        "metrics"=>Dict("projected_fresh"=>Dict("raw_profile_A_cm2"=>profile)),
    )
end

@testset "Measure, uncertainty and missing input have distinct outcomes" begin
    gate = Dict("reference"=>"ref","reference_check"=>"check","tolerance_A_cm2"=>1.0)
    outcomes = Dict("ref"=>event([0.0,0.0]),"check"=>event([0.2,-0.2]))
    evaluate(profile) = Runner._linked_current_gate(gate,event(profile),outcomes)
    @test evaluate([0.7,-0.6]).status == "pass"
    @test evaluate([0.9,-0.9]).status == "uncertain"
    @test evaluate([1.3,-0.4]).status == "fail"
    @test Runner._linked_current_gate(gate,event([0.0,0.0];cuts=[0.0,2.0]),
        outcomes).status == "technical_error"
    @test Runner._linked_current_gate(gate,event([0.0,0.0];status="failed"),
        outcomes).status == "technical_error"
end
end
