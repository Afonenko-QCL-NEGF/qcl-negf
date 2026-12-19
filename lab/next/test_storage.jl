# Только синтетическая передача. Настоящее состояние машины не меняется.
using Test
include(joinpath(pwd(),"bootstrap.jl"))

config = QCLBatch.verify_inputs()
s = config["storage"]
free = s["extracted_bytes"] + s["pair_disk_bytes"]
slot = Dict{String,Any}()

@testset "one sandbox, one pair" begin
    wrong = deepcopy(config)
    wrong["storage"]["extracted_bytes"] -= 4096
    @test_throws "portable.tar size mismatch" QCLBatch.unpack!(wrong,slot)
    wrong = deepcopy(config)
    wrong["storage"]["replay_bytes"] -= 1
    @test_throws "Inconsistent BDD pair_storage" QCLBatch.unpack!(wrong,slot)
    wrong = deepcopy(config)
    delete!(wrong,"storage")
    @test_throws "Missing BDD package storage" QCLBatch.unpack!(wrong,slot)
    @test !ispath("portable")

    # Входы уже переданы. Один недостающий байт должен остановить распаковку.
    @test_throws "Insufficient free disk before extraction" QCLBatch.unpack!(
        config,slot;available=()->free-1)
    @test slot["free_disk_before_extract_bytes"] == free-1
    @test !ispath("portable")
    QCLBatch.unpack!(config,slot;available=()->free)
    @test slot["free_disk_before_extract_bytes"] == free
    @test slot["storage"] == s
    @test filesize("portable/packages/QCL/kernel.jl") == 8193
    @test filesize("portable/packages/QCL/copy.jl") == 8193
    @test filesize("portable/kernel.jl") == 8193
    @test filesize("portable/mirror/kernel.jl") == 8193

    @test_throws "Insufficient free disk before BDD pair" QCLBatch.check_task_disk!(
        slot;available=()->s["pair_disk_bytes"]-1)
    QCLBatch.check_task_disk!(slot;available=()->s["pair_disk_bytes"])
    @test slot["free_disk_bytes"] == s["pair_disk_bytes"]
end
