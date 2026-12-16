module LinkedStudyGates
using Test
import QCLNEGFRunner as Runner

@testset "Linked v1 rejects a nested inelastic LA declaration before reading arrays" begin
    mktempdir() do directory
        for contents in ("[passport.acoustic]\nmodel = \"inelastic\"",
                         "[passport.acoustic]\nelastic = false",
                         "[restart]\nacoustic_model = \"inelastic\"",
                         "[[restart.stages]]\nacoustic_model = \"inelastic\"",
                         "[physics.scattering]\nla_cutoff_meV = 19")
            write(joinpath(directory,"spec.toml"),contents)
            @test_throws ArgumentError Runner._read_linked_checkpoint(directory;header_only=true)
        end
    end
    @test isnothing(Runner._check_linked_archive_model(Dict("passport"=>Dict(
        "acoustic"=>Dict("model"=>"elastic","elastic"=>true)))))
end

@testset "The whole selected graph is checked before invoking the first map" begin
    mktempdir() do directory
        card = Dict("schema"=>"qcl-negf-linked-study/v1","input"=>"unused","cases"=>[
            Dict("id"=>"first"),
            Dict("id"=>"second","assertion"=>Dict(
                "measurement"=>"missing","unit"=>"cm^-2","maximum"=>1.0)),
        ])
        plan = Runner.resolve_linked_study(card;base_directory=directory,output_directory=directory)
        calls = Ref(0)
        function execute(_, options; prepared_input)
            calls[] += 1
            return Dict("status"=>"completed","exit_code"=>0)
        end
        @test_throws ArgumentError Runner._run_linked_study(plan,execute,Dict())
        @test_throws ArgumentError Runner.preflight_linked_study(plan)
        @test_throws ArgumentError Runner._run_linked_study(plan,execute,Dict("missing"=>42))
        @test calls[] == 0
        @test isempty(readdir(directory))
    end
end

@testset "One physical LO quantum for both direct and storage operators" begin
    energy = [-1.,0.,1.]
    op = Runner.linked_energy_transfers(energy,0.35)
    v = (;lo_plus=op.plus,lo_minus=op.minus)
    p = (;en=energy,we=op.weights,v,ne=length(energy))
    direct = Dict("direct_lo_displacement"=>0.35)
    both = merge(direct,Dict("lo_displacement"=>0.35))
    @test Runner._check_linked_recipe(p,direct) ≈ 0.35
    @test Runner._check_linked_recipe(p,both) ≈ 0.35
    @test_throws ArgumentError Runner._linked_options(["--direct-lo-displacement","0"])
    @test_throws ArgumentError Runner._check_linked_recipe(p,Dict("direct_lo_displacement"=>0.3))
    @test_throws ArgumentError Runner._check_linked_recipe(p,merge(both,Dict("direct_lo_displacement"=>0.3)))
    @test_throws ArgumentError Runner._check_linked_recipe(p,both;quantum=0.25)
    @test_throws ArgumentError Runner._check_linked_recipe(merge(p,(;we=2op.weights)),direct)
    @test_throws ArgumentError Runner._check_linked_recipe(p,Dict("max_nodes"=>2))
end

@testset "Oversized packed input rejected before reading its first array" begin
    @test_throws ArgumentError Runner._linked_storage(5,2,2,1,1,3;recipe=Dict("max_nodes"=>typemax(Int)))
    mktempdir() do directory
        spec = Dict("coordinates_of_current_midpoints_nm"=>[0.,1.,2.],
            "channels"=>["LO","acoustic","impurity","IFR","alloy"],
            "ne"=>10_000_000,"nk"=>2,"nz"=>2,"r"=>1,"nb"=>1,
            "n_modes"=>3,"n_interfaces"=>0,"periods"=>[-1,0,1])
        open(io->Runner.TOML.print(io,spec),joinpath(directory,"spec.toml"),"w")
        # The archive has no .bin files. A late check would see an I/O failure.
        original_blas = Runner.BLAS.get_num_threads()
        original_fftw = Runner.FFTW.get_num_threads()
        event = Runner.run_linked_map(directory)
        @test event["status"] == "failed"
        @test event["dyson_node_solves"] == 0
        @test occursin("refusing allocation",event["error"])
        @test Runner.BLAS.get_num_threads() == original_blas
        @test Runner.FFTW.get_num_threads() == original_fftw
    end
end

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
