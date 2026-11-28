module CurrentExactRestartContract
include("../support/common.jl")
using HDF5
using SHA
include("../support/native_physics_fixture.jl")

function edit_contract!(path, change)
    h5open(path,"r+") do file
        group = file["metadata"]
        contract = QCLNEGFRunner.YAML.load(String(read(group["restart_contract_yaml"]));
            dicttype=Dict{String,Any})
        change(contract)
        HDF5.delete_object(group,"restart_contract_yaml")
        group["restart_contract_yaml"] = QCLNEGFRunner.YAML.write(contract)
    end
    QCLNEGFRunner._seal_production_checkpoint!(path)
end

@testset "Exact restart requires the complete current numerical contract" begin
    # State-storage fixture, no SCBA/Poisson solve or convergence claim.
    solution = native_physics_fixture(energy_nodes=65)
    problem = solution.problem
    hilbert = AlgorithmOptions()
    direct = AlgorithmOptions(elastic_retarded=:direct_green)
    mktempdir() do directory
        modern = joinpath(directory,"explicit_hilbert.h5")
        save_checkpoint(modern,solution;include_kernels=false,algorithms=hilbert)
        restored = load_production_restart(modern,problem;
            algorithms=hilbert,solver_options=solution.options)
        @test restored !== nothing
        @test restored.Uᴴ == solution.Uᴴ
        @test restored.scba.green.Gᴿ == solution.scba.green.Gᴿ
        @test restored.scba.green.Gˡ == solution.scba.green.Gˡ
        @test restored.scba.embedding_plus.Σᴿ == solution.scba.embedding_plus.Σᴿ
        @test restored.scba.restart_contract["algorithms"]["elastic_retarded"] == "hilbert"
        @test_throws ArgumentError load_production_restart(modern,problem;algorithms=direct)
        for (field, invalid) in (
            ("checkpoint_boundary", "after_poisson_evaluation"),
            ("poisson_convergence_streak", 1),
        )
            corrupted = joinpath(directory, field * ".h5")
            cp(modern, corrupted)
            h5open(corrupted, "r+") do file
                metadata = file["metadata"]
                HDF5.delete_attribute(metadata, field)
                HDF5.write_attribute(metadata, field, invalid)
            end
            @test_throws ArgumentError load_production_restart(corrupted, problem)
        end

        for (label,change) in (
            ("unknown", contract->(contract["algorithms"]["future_switch"]="unqualified")),
            ("missing_required", contract->delete!(contract["algorithms"],"hilbert")),
            ("missing_elastic_retarded", contract->delete!(contract["algorithms"],"elastic_retarded")),
            ("missing_solver_option", contract->delete!(contract["solver"],"convergence")),
            ("missing_nested_option", contract->delete!(
                contract["solver"]["convergence"]["diagnostic_quality"], "enabled",
            )),
            ("wrong_algorithm_type", contract->(contract["algorithms"]["hilbert"]=42)),
            ("wrong_tolerance_type", contract->(contract["solver"]["tolerances"]["r_K"]="loose")),
            ("unknown_envelope_field", contract->(contract["future_field"]=true)),
        )
            rejected = joinpath(directory,label*".h5")
            cp(modern,rejected)
            edit_contract!(rejected,change)
            bytes = read(rejected)
            @test_throws ArgumentError load_production_restart(rejected,problem)
            @test_throws ArgumentError load_production_restart(rejected,problem;algorithms=hilbert)
            @test load_production_restart(rejected,problem;
                incompatible=:ignore) === nothing
            @test read(rejected) == bytes
        end

        strict = joinpath(directory,"strict.h5")
        save_checkpoint(strict,solution;include_kernels=false,algorithms=hilbert,strict_build=true)
        @test load_production_restart(strict,problem;strict_build=true).completed
        @test_throws ArgumentError load_production_restart(modern,problem;strict_build=true)
        h5open(strict,"r+") do file
            group = file["metadata"]
            build = QCLNEGFRunner.YAML.load(String(read(group["strict_build_yaml"])))
            build["core"]["source_tree_sha256"] = repeat("0",64)
            HDF5.delete_object(group,"strict_build_yaml")
            group["strict_build_yaml"] = QCLNEGFRunner.YAML.write(build)
            producer = QCLNEGFRunner.YAML.load(String(read(group["producer_build_yaml"])))
            producer["runner"]["version"] = "synthetic-prior-version"
            HDF5.delete_object(group,"producer_build_yaml")
            group["producer_build_yaml"] = QCLNEGFRunner.YAML.write(producer)
        end
        QCLNEGFRunner._seal_production_checkpoint!(strict)
        transitioned = load_production_restart(strict,problem)
        @test transitioned.scba.green.Gᴿ == solution.scba.green.Gᴿ
        @test !transitioned.completed && !transitioned.converged
        @test isempty(transitioned.scba.history) && isempty(transitioned.outer_history)
        @test transitioned.poisson_streak == 0
        @test transitioned.transition["producer"]["runner"]["version"] == "synthetic-prior-version"
        @test load_production_restart(strict,problem;for_analysis=true).completed
        @test_throws ArgumentError load_production_restart(strict,problem;strict_build=true)

        corrupt_data = joinpath(directory,"changed_array.h5")
        cp(modern,corrupt_data)
        h5open(corrupt_data,"r+") do file
            dataset = file["state_dimensionless/GR/real"]
            first_index = ntuple(_ -> 1,ndims(dataset))
            dataset[first_index...] = dataset[first_index...] + 0.125
        end
        @test_throws ArgumentError load_production_restart(corrupt_data,problem;incompatible=:ignore)

        legacy = joinpath(directory,"legacy-v4.h5")
        h5open(modern,"r") do source
            h5open(legacy,"w") do target
                for key in keys(source)
                    HDF5.copy_object(source,key,target,key)
                end
                HDF5.delete_object(target["metadata"],"producer_build_yaml")
            end
        end
        @test_throws ArgumentError load_production_restart(legacy,problem)
        legacy_sha = bytes2hex(open(sha256,legacy))
        @test_throws ArgumentError load_production_restart(legacy,problem;archive_sha256=repeat("0",64))
        archived = load_production_restart(legacy,problem;archive_sha256=legacy_sha,for_analysis=true)
        @test archived.completed && archived.scba.green.Gᴿ == solution.scba.green.Gᴿ
        @test !load_production_restart(legacy,problem;archive_sha256=legacy_sha).completed

        modern_direct = joinpath(directory,"explicit_direct_green.h5")
        save_checkpoint(modern_direct,solution;include_kernels=false,algorithms=direct)
        h5open(modern_direct,"r") do file
            contract = QCLNEGFRunner.YAML.load(String(read(file["metadata/restart_contract_yaml"])))
            @test contract["algorithms"]["elastic_retarded"] == "direct_green"
        end
        selected = load_production_restart(modern_direct,problem;
            algorithms=direct,solver_options=solution.options)
        @test selected.scba.green.Gᴿ == solution.scba.green.Gᴿ
        @test load_production_restart(modern_direct,problem).scba.green.Gᴿ == solution.scba.green.Gᴿ
        @test selected.scba.restart_contract["algorithms"]["elastic_retarded"] == "direct_green"
        @test_throws ArgumentError load_production_restart(modern_direct,problem;algorithms=hilbert)
    end
end
end
