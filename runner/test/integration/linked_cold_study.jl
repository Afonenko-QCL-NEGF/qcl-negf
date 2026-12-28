module LinkedColdStudyTests
using Test
using YAML
using TOML
import QCLNEGFRunner as Runner
include(joinpath(@__DIR__,"..","..","scripts","linked_archive_replay.jl"))

@testset "Fresh occupations retain separate ring, component and packing order" begin
    problem = (; r=2, nk=2, ne=2, we=[2.0, 5.0],
        v=(; coordinate_frame=ones(ComplexF64, 2, 2)), hops=zeros(3, 2),
        wk=[0.25, 0.75], spin_degeneracy=2, current_scale=1.0)
    occupation = Array{Float64}(undef,4,2,2,2)
    for k in 1:2, e in 1:2, c in 1:2, index in 1:4
        occupation[index,c,e,k] = 1000*k + 100*c + 10*e + index
    end
    projected = (;occupation,seam_lesser=zeros(2, 2))
    state = Runner._linked_current_state(problem, [0.0, 1.0, 2.0], projected)
    mktempdir() do directory
        result = joinpath(directory,"result.json")
        Runner._write_linked_event(result,Dict{String,Any}("state"=>state))
        saved = YAML.load_file(result)["state"]
        @test saved["packed_lesser_energy_moment_by_ring"] ==
            [[7827, 7834, 7841, 7848], [14827, 14834, 14841, 14848]]
        @test saved["packed_greater_energy_moment_by_ring"] ==
            [[8527, 8534, 8541, 8548], [15527, 15534, 15541, 15548]]
    end
end

@testset "Three linked discretizations share one declared cold physical input" begin
    mktempdir() do directory
        reference = normpath(joinpath(@__DIR__,"..","..","examples","config","reference-2019-70k.yaml"))
        definition = Dict(
            "schema"=>"qcl-negf-study-v2","id"=>"cold-control","kind"=>"study",
            "purpose"=>"diagnostic","operation"=>"stationary",
            "configuration"=>Dict("sources"=>[reference],"overrides"=>Dict(
                "numerical"=>Dict("spatial_nodes"=>18,"basis_states"=>2,"basis_periods"=>1,
                    "energy_min"=>"-0.8 eV","energy_max"=>"1.2 eV","energy_nodes"=>41,
                    "energy_trust_margin"=>"80 meV","momentum_nodes"=>2,
                    "angular_nodes"=>8,"longitudinal_momentum_nodes"=>33,
                    "seed_broadening"=>"30 meV"),
                "scattering"=>Dict("lo_phonon"=>true,"acoustic_phonon"=>true,
                    "ionized_impurity"=>false,"interface_roughness"=>false,"alloy_disorder"=>false),
            )),
            "axes"=>Dict("temperatures"=>Dict("values"=>[70],"unit"=>"K"),
                "voltages"=>Dict("values"=>[56],"unit"=>"mV"),"lo_thermostat"=>"fixed"),
        )
        YAML.write_file(joinpath(directory,"point.yaml"),definition)
        authored = Dict(
            "schema"=>"qcl-negf-linked-study/v1",
            "cold"=>Dict("study"=>"point.yaml","causal_anchor"=>"zero","local_rank"=>18,
                "projection_tolerance"=>1e-12),
            "common"=>Dict("workers"=>1),
            "cases"=>[
                Dict("id"=>"fixed","options"=>Dict("projector"=>"fixed","order"=>6)),
                Dict("id"=>"uniform","options"=>Dict("projector"=>"uniform","order"=>6,"subdivisions"=>2),
                    "assertion"=>Dict("measurement"=>"fresh-charge","unit"=>"cm^-2","maximum"=>1e15)),
                Dict("id"=>"local","checkpoint"=>true,"options"=>Dict(
                    "projector"=>"resonance","order"=>6,"mixing"=>0.35,
                    "lo-displacement"=>0.367,"shape-rtol"=>0.05,"shape-atol"=>1e-9,"max-energy-nodes"=>65)),
                Dict("id"=>"local_resume","resume"=>"local",
                    "requires"=>Dict("case"=>"uniform","status"=>"pass")),
            ],
        )
        plan=Runner.resolve_linked_study(authored;base_directory=directory,output_directory=directory)
        observations = Dict("fresh-charge"=>event->(;
            value=event["metrics"]["projected_fresh"]["raw_sheet_cm2"],
            uncertainty=1.0,unit="cm^-2",
        ))
        @test_throws ArgumentError Runner.preflight_linked_study(plan)
        header = YAML.load(Runner.preflight_linked_study(plan;observations))
        @test header["dimensions"]["energy"] == 41
        @test header["input"]["lo_displacement"] ≈ 0.367
        @test header["input"]["kernel_measures"]["impurity"]=="disabled"
        @test !haskey(header["input"],"input_seed_sha256")
        @test all(c -> c["admission"]["required_memory_bytes"]>0,header["cases"])
        @test Runner.run_linked_study(plan;observations) == 0
        events = [YAML.load_file(case.result) for case in plan]
        @test all(e -> e["input"]["input_kind"]=="declared_cold",events)
        @test length(unique(e["input"]["id"] for e in events)) == 1
        @test all(e -> e["dyson_node_solves"] > 0, events)
        @test all(e -> e["convergence_status"]=="not_assessed",events)
        @test all(e -> e["environment"]["blas_threads"] == e["environment"]["fftw_threads"] == 1,events)
        @test events[2]["assertion"]["status"] == "pass"
        @test events[2]["assertion"]["unit"] == "cm^-2"
        @test events[3]["linked_step"]["energy_adaptation"]["inserted_nodes"] > 0
        @test events[4]["continuation"]["source_step"] == 1
        @test events[3]["collision_usage"]==events[4]["collision_usage"]
        @test all(e->e["collision_usage"]["LO"]=="projected",events)
        @test all(e -> all(isfinite,e["metrics"]["projected_fresh"]["raw_profile_A_cm2"]),events)
        for event in events
            state = event["state"]
            greater = state["packed_greater_energy_moment_by_ring"]
            _, rings, rank, _ = event["metrics"]["dimensions"]
            @test length(greater) == rings
            @test all(ring -> length(ring) == rank^2 && all(isfinite, ring), greater)
        end

        card = joinpath(directory,"card.toml")
        open(io -> TOML.print(io,authored),card,"w")
        baseline = Runner.freeze_linked_input(card,joinpath(directory,"baseline"))
        loaded = Runner._read_linked_checkpoint(baseline)
        @test loaded.identity["cold_origin"]["kernel_measures"]==header["input"]["kernel_measures"]
        @test loaded.identity["input_seed_sha256"] == events[1]["input"]["input_seed_sha256"]
        @testset "Проверка бинарного архива без загрузки исходного seed" begin
            probe = Runner._read_linked_checkpoint(baseline;load_seed=false)
            @test loaded.seed isa Array{Float64,5}
            @test isnothing(probe.seed)
            @test probe.identity == loaded.identity
            @test probe.problem.h == loaded.problem.h
            for load_seed in (true,false)
                header = Runner._read_linked_checkpoint(baseline;header_only=true,load_seed)
                @test isnothing(header.seed)
                @test header.identity == loaded.identity
                @test !hasproperty(header.problem,:h)
            end
            damaged = cp(baseline,joinpath(directory,"damaged"))
            path = joinpath(damaged,"seed_packed_LG.bin")
            bytes = read(path)
            bytes[1] ⊻= 0x01
            write(path,bytes)
            @test_throws "SHA-256 mismatch" Runner._read_linked_checkpoint(damaged;load_seed=false)
            @test_throws "SHA-256 mismatch" Runner._read_linked_checkpoint(damaged;header_only=true)
            write(path,bytes[1:end-1])
            @test_throws "Wrong size" Runner._read_linked_checkpoint(damaged;load_seed=false)
            @test_throws "Wrong size" Runner._read_linked_checkpoint(damaged;header_only=true)
        end
        @test length(loaded.radial_nodes) == 2
        @test loaded.identity["input_kind"] == "declared_cold"
        @test loaded.identity["cold_origin"]["physics"]["causal_anchor"] == "zero"
        @test loaded.identity["energy_scale_eV"] ≈ 0.1
        @test loaded.identity["length_scale_nm"] ≈ 10.0
        @test loaded.identity["lo_bose"] ≈ loaded.problem.v.bose
        denied = Runner.run_linked_map(baseline,["--direct-lo-displacement","0.36"])
        @test denied["status"] == "failed"
        @test occursin("LO displacement",denied["error"])
        @test denied["dyson_node_solves"] == 0
        @test_throws ArgumentError Runner._linked_options([
            "--direct-lo-displacement","0.36","--lo-displacement","0.367",
            "--uniform-storage-subdivisions","2","--checkpoint","unused","--mixing","0.35"])
        @test loaded.spatial.interfaces ≈ [0,3.26,11.25,13.15]
        required = Runner._admit_linked_input(loaded,nothing).required_spatial_faces
        @test required ≈ [0,3.26,11.25,13.15,21.55,24.45,29.61]
        legacy = merge(loaded.spatial,(;interfaces=required))
        @test Runner._linked_cold_spatial(legacy,loaded.identity;legacy=true) == loaded.spatial
        @test_throws ArgumentError Runner._linked_cold_spatial(legacy,loaded.identity;legacy=false)
        @test length(loaded.spatial.faces) == 19
        @test all(z -> count(x -> abs(x-z)<1e-12, loaded.current_midpoints)==1,
            required)

        definition["configuration"]["overrides"]["numerical"]["momentum_nodes"] = 3
        YAML.write_file(joinpath(directory,"point.yaml"),definition)
        target = Runner.freeze_linked_input(card,joinpath(directory,"refined"))
        refined = Runner._read_linked_checkpoint(target)
        @test refined.identity["source_geometry_model_sha256"] == loaded.identity["source_geometry_model_sha256"]
        @test length(refined.radial_nodes) == 3

        saved, continued = joinpath.(directory,["from_archive.h5","after_radial.h5"])
        first_result, next_result = joinpath.(directory,["from_archive.json","after_radial.json"])
        @test Runner.main(["run-linked",baseline,first_result,"--projector","uniform",
            "--subdivisions","2","--order","6","--checkpoint",saved,"--mixing","0.35",
            "--strict-build","true"]) == 0
        @test Runner.main(["run-linked",baseline,next_result,"--resume",saved,
            "--checkpoint",continued,"--radial-target",target,"--strict-build","true"]) == 0
        radial = YAML.load_file(next_result)
        @test radial["linked_step"]["radial_transition"]["selected"]
        @test radial["metrics"]["dimensions"][2] == 3
        @test radial["continuation"]["source_step"] == 1
        third = joinpath(directory,"restored_radial.json")
        @test Runner.main(["run-linked",target,third,"--resume",continued,
            "--checkpoint",joinpath(directory,"restored_radial.h5")]) == 0
        restored = YAML.load_file(third)
        @test restored["metrics"]["dimensions"][2] == 3
        @test restored["continuation"]["source_step"] == 2
        definition["configuration"]["overrides"]["numerical"]["angular_nodes"] = 16
        YAML.write_file(joinpath(directory,"point.yaml"),definition)
        angle = Runner.freeze_linked_input(card,joinpath(directory,"angle"))
        angular_result = joinpath(directory,"after_angle.json")
        @test Runner.main(["run-linked",target,angular_result,"--resume",continued,
            "--checkpoint",joinpath(directory,"after_angle.h5"),"--kernel-target",angle]) == 0
        angular = YAML.load_file(angular_result)
        @test angular["kernel_transition"]["source_step"] == restored["continuation"]["source_step"]
        @test angular["metrics"]["projected_input"]["raw_sheet_cm2"] ==
            restored["metrics"]["projected_input"]["raw_sheet_cm2"]
        definition["configuration"]["overrides"]["numerical"]["angular_nodes"] = 8
        definition["configuration"]["overrides"]["numerical"]["longitudinal_momentum_max"] = "12 nm^-1"
        definition["configuration"]["overrides"]["numerical"]["longitudinal_momentum_nodes"] = 65
        YAML.write_file(joinpath(directory,"point.yaml"),definition)
        longitudinal = Runner.freeze_linked_input(card,joinpath(directory,"longitudinal"))
        longitudinal_result = joinpath(directory,"after_longitudinal.json")
        @test Runner.main(["run-linked",target,longitudinal_result,"--resume",continued,
            "--checkpoint",joinpath(directory,"after_longitudinal.h5"),"--kernel-target",longitudinal]) == 0
        changed = YAML.load_file(longitudinal_result)
        @test changed["continuation"]["state_sha256"] == angular["continuation"]["state_sha256"]
        @test changed["metrics"]["projected_input"]["raw_sheet_cm2"] ==
            restored["metrics"]["projected_input"]["raw_sheet_cm2"]
        @test Runner.main(["run-linked",target,joinpath(directory,"invalid_angle.json"),
            "--resume",continued,"--checkpoint",joinpath(directory,"invalid_angle.h5"),
            "--kernel-target",baseline]) == 1

        # A non-default scale and origin distinguish energy differences from absolute values.
        overrides = definition["configuration"]["overrides"]
        overrides["scales"] = Dict("energy"=>"0.2 eV")
        overrides["physical"] = Dict("reference_energy"=>"20 meV","lo_temperature"=>"90 K")
        YAML.write_file(joinpath(directory,"point.yaml"),definition)
        @test_throws ArgumentError Runner.freeze_linked_input(card,joinpath(directory,"invalid_scale"))
        first(filter(c->c["id"]=="local",authored["cases"]))["options"]["lo-displacement"] = 0.1835
        open(io->TOML.print(io,authored),card,"w")
        scaled = Runner.freeze_linked_input(card,joinpath(directory,"scaled"))
        scaled_input = Runner._read_linked_checkpoint(scaled)
        identity = scaled_input.identity
        @test identity["temperature_K"] == 70
        @test identity["lo_temperature_K"] == 90
        @test identity["energy_scale_eV"] ≈ 0.2
        @test identity["energy_reference_eV"] ≈ 0.02
        @test identity["seed_chemical_potential_absolute_eV"] ≈
            identity["seed_chemical_potential_relative_eV"] + 0.02
        @test scaled_input.problem.v.bose ≈ inv(expm1(0.0367/(8.617333262145e-5*90))) rtol=1e-12
        event = Runner.run_linked_map(scaled,["--projector","fixed","--order","6"])
        @test event["status"] == "completed"
        @test event["metrics"]["voltage_meV_per_period"] ≈ 56.
        @test event["metrics"]["physical_E_measure_meV"] ≈ 2000.
        replay_output = IOBuffer()
        @test write_replay_summary(replay_output,"v3",event) == 0
        replay = TOML.parse(String(take!(replay_output)))
        @test replay["BLAS_threads"] == 1
        @test replay["projection_recipe"] == "v3"
    end
end
end
