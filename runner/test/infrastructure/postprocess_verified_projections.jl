module PostprocessVerifiedProjections
include("../support/common.jl")
include("../support/native_physics_fixture.jl")
using SHA
const Runner = QCLNEGFRunner
const Workflow = Runner.QCLScientificWorkflow

@testset "Общая проверка проекций в пределах неизменного поколения" begin
    fixture = native_physics_fixture(; energy_nodes = 17)
    identity = Dict{String,Any}(
        "point_id"=>"p", "execution_id"=>"e", "attempt"=>1, "plan_fingerprint"=>repeat("a", 64),
    )
    mktempdir() do directory
        algorithms = AlgorithmOptions()
        parent = Runner.commit_point_artifacts(directory, fixture; identity, algorithms)
        child = Runner.commit_point_artifacts(directory, fixture; identity, algorithms, analysis=false)
        commit = Runner.verify_point_artifacts(child)
        point = Dict(
            "id"=>"p", "execution_id"=>"e", "attempt"=>1, "status"=>"completed",
            "coordinates"=>Dict("temperature_K"=>300, "voltage_per_period_V"=>0.1),
            "quality"=>commit["quality"], "scientific_status"=>commit["scientific_status"],
            "data"=>Dict("result_commit"=>replace(relpath(child, directory), '\\'=>'/'), "optical"=>true),
        )
        series = Dict(
            "schema"=>"qcl-negf-series-result-v4", "contract_set"=>Runner._RESULT_CONTRACT_SET,
            "name"=>"fixture", "status"=>"completed", "points"=>[point],
            "plan_fingerprint"=>identity["plan_fingerprint"],
        )
        Workflow._scientific_json(joinpath(directory, "series_result.json"), series)
        maps = ["populations", "density_map", "potential_map", "energy_density_map"]
        operations = [maps; "optical_map"]
        results = postprocess_series(directory; operations)["operations"]
        path = joinpath(dirname(parent), "analysis.h5")
        digest = bytes2hex(open(sha256, path))
        for op in maps
            @test results[op]["status"] == "completed"
            data = only(results[op]["data"])["data"]
            @test data["sha256"] == digest
            @test joinpath(directory, data["artifact"]) == path
        end
        @test results["optical_map"]["status"] == "insufficient_data"
        @test occursin("optical response is absent", results["optical_map"]["message"])

        original = read(child)
        commit["science_parent_commit"]["sha256"] = nothing
        Workflow._scientific_json(child, commit)
        wrong = postprocess_series(directory; operations=["density_map"])["operations"]["density_map"]
        @test wrong["status"] == "insufficient_data"
        @test occursin("science parent digest differs", wrong["message"])
        write(child, original)

        index = Workflow._projection_index(operations)
        analysis = Workflow._analysis_artifact(point, directory, index)
        @test Workflow._analysis_artifact(point, directory, index) === analysis
        @test length(index.generations) == 2
        @test_throws r"science parent digest differs" Workflow._projection_generation(
            index, parent, Dict("sha256"=>repeat("0", 64)),
        )

        # Замена файлом того же размера исключает и повторное, и новое чтение.
        damaged = read(path)
        damaged[end] ⊻= 0x01
        write(path*".new", damaged)
        mv(path*".new", path; force=true)
        @test_throws r"changed during postprocessing" Workflow._analysis_artifact(point, directory, index)
        failed = postprocess_series(directory; operations)["operations"]
        @test all(result -> result["status"] == "insufficient_data" &&
                  occursin("artifact digest differs", result["message"]), values(failed))
    end
end
end
