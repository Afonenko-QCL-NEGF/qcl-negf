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

@testset "Skipped evaluations remain unevaluated throughout the study" begin
    mktempdir() do directory
        assertion = Dict("measurement"=>"signal","unit"=>"A/cm²","maximum"=>1.0)
        needs(id,status) = Dict("case"=>id,"status"=>status)
        card = Dict("schema"=>"qcl-negf-linked-study/v1","input"=>"unused", "cases"=>[
            Dict("id"=>"reference"),
            Dict("id"=>"check","assertion"=>assertion),
            Dict("id"=>"skipped_current","requires"=>needs("check","fail"),
                "current_gate"=>Dict("reference"=>"reference","reference_check"=>"check",
                    "tolerance_A_cm2"=>1.0)),
            Dict("id"=>"skipped_assertion","assertion"=>assertion,
                "requires"=>needs("skipped_current","pass")),
            Dict("id"=>"skipped_dependent","requires"=>needs("skipped_assertion","fail")),
        ])
        plan = Runner.resolve_linked_study(card;base_directory=directory,output_directory=directory)
        calls, measurements = String[], String[]
        function execute(_, options; prepared_input)
            id = first(splitext(first(splitext(basename(options.action)))))
            push!(calls,id)
            return merge(event([0.,0.]),Dict("exit_code"=>0,"id"=>id))
        end
        observations = Dict("signal"=>event->begin
            push!(measurements,event["id"])
            (;value=0.25,uncertainty=0.0,unit="A/cm²")
        end)
        @test Runner._run_linked_study(plan,execute,observations) == 0
        @test calls == ["reference","check"]
        @test measurements == ["check"]
        _, _, skipped_current, skipped_assertion, dependent = [
            Runner.YAML.load_file(case.result) for case in plan]
        @test skipped_current["current_gate"]["status"] == "not_evaluated"
        @test skipped_assertion["assertion"]["status"] == "not_evaluated"
        @test dependent["status"] == "skipped"
        @test dependent["actual_gate"]["status"] == "not_evaluated"
    end
end

@testset "Cancellation stops both complete and selected studies" begin
    mktempdir() do directory
        card = Dict("schema"=>"qcl-negf-linked-study/v1","input"=>"unused",
            "cases"=>[Dict("id"=>"first"),Dict("id"=>"second")])
        for (case_id,status,code,expected,calls_count) in (
                (nothing,"cancelled",130,130,1), ("first","cancelled",130,130,1),
                (nothing,"failed",1,1,2))
            calls = String[]
            function execute(_, options; prepared_input)
                push!(calls,basename(options.action))
                return length(calls) == 1 ? Dict("status"=>status,"exit_code"=>code) :
                    Dict("status"=>"completed","exit_code"=>0)
            end
            output = joinpath(directory,string(case_id,status))
            plan = Runner.resolve_linked_study(card;base_directory=directory,output_directory=output,case_id)
            @test Runner._run_linked_study(plan,execute,Dict()) == expected
            @test length(calls) == calls_count
            @test first(calls) == "first.lo.h5"
            @test isfile(joinpath(output,"second.json")) == (calls_count == 2)
            result = Runner.YAML.load_file(first(plan).result)
            @test result["exit_code"] == code
            @test result["status"] == status
        end
    end
end

end
