module ScientificCLI
include("../support/common.jl")
using YAML

const Runner = QCLNEGFRunner
const examples = normpath(joinpath(TEST_ROOT, "..", "examples", "config"))

@testset "CLI validates input without applying execution policy" begin
    initial = BLAS.get_num_threads()
    try
        BLAS.set_num_threads(2)
        actual = BLAS.get_num_threads()
        redirect_stdout(devnull) do
            @test Runner.main(["--help"]) == 0
            @test Runner.main(["validate-config", joinpath(examples, "reference-2019-70k.yaml")]) == 0
        end
        @test BLAS.get_num_threads() == actual
        redirect_stderr(devnull) do
            @test Runner.main(["validate-config"]) == 2
            @test Runner.main(["validate-config", examples]) == 2
            @test Runner.main(["plan", "input", "--max-runs", "0"]) == 2
            @test Runner.main(["plan", "input", "--strict-build", "--strict-build"]) == 2
            @test Runner.main(["run-plan", "input", "output", "--execution-id"]) == 2
            @test Runner.main(["run-plan", "input", "output", "--execution-id", "x", "--execution-id", "y"]) == 2
            @test Runner.main(["linked-study", "input", "output", "--check", "false"]) == 2
        end
        @test BLAS.get_num_threads() == actual
    finally
        BLAS.set_num_threads(initial)
    end
end

@testset "Strict execution records the active solver toolchain" begin
    old = BLAS.get_num_threads()
    try
        BLAS.set_num_threads(2)
        original = BLAS.get_num_threads()
        plan = resolve_scientific_plan(joinpath(examples,"operator-algebra.yaml"); strict_build=true)
        toolchain = plan.implementation["toolchain"]
        @test toolchain["blas_threads"] == toolchain["fftw_threads"] == 1
        @test BLAS.get_num_threads() == original
        mktempdir() do directory
            execute_scientific_plan(plan, directory)
            series = YAML.load_file(joinpath(directory,"series_result.json"))
            @test series["executing_implementation"] == plan.implementation
        end
        @test BLAS.get_num_threads() == original
    finally
        BLAS.set_num_threads(old)
    end
end

@testset "CLI process outcome is separate from scientific convergence" begin
    point = Dict{String,Any}(
        "id" => "point-1", "status" => :completed, "converged" => false, "data" => Dict(),
        "postprocessing" => Dict("optical" => Dict("status" => "not_requested")),
    )
    result = Dict{String,Any}(
        "status" => "completed_with_warnings", "points" => [point],
        "available_point_count" => 1, "expected_point_count" => 1,
    )
    code() = Runner._series_exit_code(result, ["point-1"])
    optical_code() = Runner._series_exit_code(result, ["point-1"], ["point-1"])
    @test code() == 0
    @test optical_code() == 1
    @test Runner._series_exit_code(result, ["point-2"]) == 1
    @test Runner._series_exit_code(result, ["point-1", "point-2"]) == 1
    for stage in ("failed", "pending")
        point["postprocessing"]["optical"]["status"] = stage
        @test code() == 1
    end
    point["postprocessing"]["optical"]["status"] = "completed"
    @test optical_code() == 1
    point["data"]["optical"] = "analysis.h5"
    @test optical_code() == 0
    point["status"] = :failed
    @test code() == 1
    for (status, expected) in ("failed" => 1, "running" => 1, "cancelled" => 130, "paused" => 75)
        result["status"] = status
        @test code() == expected
    end
end

@testset "CLI publishes a rejected admission and signals failure" begin
    mktempdir() do directory
        source = YAML.load_file(joinpath(examples, "stationary-smoke.yaml"))
        config = source["configuration"]
        config["sources"] = [joinpath(examples, "reference-2019-70k.yaml")]
        config["overrides"]["execution"] = Dict{String,Any}(
            "auto" => Dict{String,Any}("minimum_memory_reserve_bytes" => typemax(Int) ÷ 2),
        )
        plan = resolve_scientific_plan(source; base_directory=directory, maximum_solver_runs=1)
        path = joinpath(directory, "plan.json")
        open(io -> write_scientific_plan(io, plan), path, "w")
        output = joinpath(directory, "output")
        exit_code = redirect_stdio(stdout=devnull, stderr=devnull) do
            Runner.main(["run-plan", path, output])
        end
        @test exit_code == 1
        series = YAML.load_file(joinpath(output, "series_result.json"))
        @test series["status"] == "failed"
        @test only(series["points"])["status"] == "failed"
    end
end
end
