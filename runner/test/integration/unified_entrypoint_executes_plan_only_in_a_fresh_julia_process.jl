module ScientificCommandLine
include("../support/common.jl")
using YAML
@testset "Frozen-plan CLI in an isolated process" begin
    root = normpath(joinpath(TEST_ROOT, ".."))
    script = joinpath(root, "scripts", "scientific_workflow.jl")
    source = joinpath(root, "examples", "config", "operator-algebra.yaml")
    command = `$(Base.julia_cmd()) --startup-file=no --project=$(dirname(Base.active_project())) $script plan $source --max-runs 1`
    command = addenv(command, "JULIA_LOAD_PATH" => "@")
    output = read(command, String)
    plan = YAML.load(output)
    @test plan["schema"] == "qcl-negf-scientific-plan-v3"
    @test length(plan["executions"]) == 1
    @test length(plan["points"]) == 1
    mktempdir() do directory
        write(joinpath(directory, "Project.toml"), """
        name = "QCLNEGFRunner"
        uuid = "11111111-2222-3333-4444-555555555555"
        """)
        alternate = addenv(command, "QCL_NEGF_PROJECT" => directory)
        errors = IOBuffer()
        process = run(pipeline(ignorestatus(alternate); stdout=devnull, stderr=errors))
        @test !success(process)
        @test occursin("unexpected UUID", String(take!(errors)))
    end
end
end
