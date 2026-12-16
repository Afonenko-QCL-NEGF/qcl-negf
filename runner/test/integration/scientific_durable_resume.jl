module ScientificDurableResume
include("../support/common.jl")
using HDF5, SHA, YAML
const R = QCLNEGFRunner
const W = R.QCLScientificWorkflow

function plan_fixture()
    root = abspath(joinpath(TEST_ROOT, "..", "examples", "config"))
    definition = YAML.load_file(joinpath(root, "stationary-smoke.yaml"); dicttype=Dict{String,Any})
    definition["outputs"]["optical"] = true
    overrides = definition["configuration"]["overrides"]
    overrides["solver"]["maximum_scba_iterations"] = 3
    overrides["solver"]["maximum_poisson_iterations"] = 1
    overrides["output"]["save_full_state"] = true
    overrides["output"]["intermediate_checkpoints"] = true
    overrides["production"] = Dict("checkpoint_every_scba"=>1)
    return resolve_scientific_plan(definition; base_directory=root)
end

function without_memory(f)
    withenv(f, "QCL_SLOT_CPUS"=>string(Threads.nthreads(:default)),
            "QCL_SLOT_MEMORY_BYTES"=>"1", "QCL_SLOT_DISK_BYTES"=>string(2^30))
end

@testset "Build identity uses source trees independently of process IDs" begin
    build = R._production_build_record()
    for package in (R.QCLNEGF, R)
        @test haskey(R._LOADED_SOURCE_IDENTITIES, package)
        identity = R._package_source_identity(package)
        identity["source_tree_sha256"] = repeat("0", 64)
        @test R._package_source_identity(package) != identity
    end
    @test R._same_production_build(merge(build, Dict("session"=>"previous process")), build)
    for package in ("core", "runner")
        @test occursin(r"^[0-9a-f]{64}$", build[package]["source_tree_sha256"])
        prior = deepcopy(build)
        prior[package]["source_tree_sha256"] = repeat("0", 64)
        @test !R._same_production_build(prior, build)
        delete!(prior[package], "source_tree_sha256")
        @test !R._same_production_build(prior, prior)
    end
end

@testset "Interrupted series publication, repeated admission failure and missing optics" begin
    mktempdir() do directory
        plan = plan_fixture()
        point = only(plan.points)
        flag = joinpath(mkpath(joinpath(directory, "control")), "pause.json")
        write(flag, "{}")
        paused = execute_scientific_plan(plan, directory)
        @test paused["status"] == "paused"
        paused["status"] == "paused" || error("pause did not commit: ", repr(paused["points"]))
        saved = only(paused["points"])
        data = saved["data"]
        first_path = joinpath(directory, data["result_commit"])
        @test data["result_commit_sha256"] == bytes2hex(open(sha256, first_path))
        attempt = joinpath(directory, data["artifact_root"])
        current = R._current_point_commit(attempt)
        @test current.path == first_path
        @test current.commit["restart_coordinates"]["last_inner"] == 1
        pointer = joinpath(attempt, "artifacts", "current.json")
        original = read(pointer)
        for key in ("generation", "sha256", "commit_path")
            damaged = YAML.load(String(copy(original)); dicttype=Dict{String,Any})
            damaged[key] = key == "generation" ? 2 : string(damaged[key], "x")
            W._scientific_json(pointer, damaged)
            @test_throws ArgumentError R._current_point_commit(attempt)
            write(pointer, original)
        end
        wrong_commit = deepcopy(current.commit)
        wrong_commit["restart_coordinates"]["last_inner"] += 1
        wrong_path = joinpath(dirname(first_path), "wrong_coordinates.json")
        W._scientific_json(wrong_path, wrong_commit)
        @test_throws ArgumentError R.verify_point_artifacts(wrong_path)
        rm(flag)
        # Simulate death after the first generation, before publishing any series row.
        path = joinpath(directory, "series_result.json")
        partial = YAML.load_file(path; dicttype=Dict{String,Any})
        partial["points"] = partial["attempt_history"] = Any[]
        partial["status"] = "running"
        partial["available_point_count"] = 0
        W._scientific_json(path, partial)
        # Even the HDF5 file is temporarily unavailable. Refusal must happen
        # on the small pointer and the budget, before touching the payload.
        state = joinpath(directory, data["full_state"])
        mv(state, state*".offline")
        try
            for number in 2:3
                denied = without_memory(() -> execute_scientific_plan(plan, directory))
                result = only(denied["points"])
                @test denied["status"] == "failed"
                @test result["attempt"] == number
                @test only(result["warnings"])["code"] == "PREPARATION_FAILED"
                @test !isdir(joinpath(dirname(attempt), "attempt-$number"))
                @test read(pointer) == original
            end
        finally
            mv(state*".offline", state)
        end
        resumed = execute_scientific_plan(plan, directory)
        result = only(resumed["points"])
        result["status"] === :completed || error("resume failed: ", repr(result["warnings"]))
        @test result["attempt"] == 4
        @test result["initialization"].kind == "checkpoint"
        @test result["initialization"].checkpoint == data["full_state"]
        @test result["status"] === :completed
        @test !result["converged"]
        @test result["postprocessing"]["optical"]["status"] == "failed"
        @test resumed["status"] == "completed_with_warnings"
        @test result["observables"]["operating_point"]["lo_temperature_K"] == point.lo_temperature_K
        second = joinpath(directory, result["data"]["artifact_root"], "artifacts",
                          "generation-000001", "commit.json")
        @test R.verify_point_artifacts(second)["restart_coordinates"]["last_inner"] == 2
        terminal = joinpath(directory, result["data"]["result_commit"])
        terminal_digest = bytes2hex(open(sha256, terminal))
        @test result["data"]["result_commit_sha256"] == terminal_digest
        for key in ("analysis_physics", "full_state")
            h5open(joinpath(directory, result["data"][key]), "r") do file
                @test YAML.load(read(file["metadata/operating_point_json"])) ==
                      result["observables"]["operating_point"]
                if key == "analysis_physics"
                    @test read(file["metadata/lo_temperature_K"]) == point.lo_temperature_K
                end
            end
        end
        # A complete independent state needs verification only, even when
        # another solve would be denied. An unfinished optical request instead
        # requires admission and must never be reported as completed.
        verified = without_memory(() -> execute_scientific_plan(plan, directory))
        @test only(verified["points"])["attempt"] == 4
        partial = YAML.load_file(path; dicttype=Dict{String,Any})
        only(partial["points"])["postprocessing"]["optical"] =
            Dict("status"=>"pending", "error"=>nothing)
        partial["attempt_history"] = filter(r -> r["attempt"] != 4, partial["attempt_history"])
        W._scientific_json(path, partial)
        denied = without_memory(() -> execute_scientific_plan(plan, directory))
        @test denied["status"] == "failed"
        @test only(denied["points"])["attempt"] == 5
        after = execute_scientific_plan(plan, directory)
        recovered = only(after["points"])
        @test recovered["postprocessing"]["optical"]["status"] == "failed"
        @test recovered["attempt"] == 4
        @test recovered["data"]["result_commit_sha256"] == terminal_digest
        @test bytes2hex(open(sha256, terminal)) == terminal_digest
        @test !isdir(joinpath(dirname(attempt), "attempt-6"))
    end
end
end
