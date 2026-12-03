module LinkedColdStudyTests
using Test
using YAML
using TOML
import QCLNEGFRunner as Runner

@testset "Fresh occupations retain distinct weighted lesser and greater moments" begin
    problem = (; r=1, nk=2, ne=2, we=[2.0, 5.0],
        v=(; coordinate_frame=ones(ComplexF64, 2, 1)), hops=zeros(3, 2),
        wk=[0.25, 0.75], spin_degeneracy=2, current_scale=1.0)
    projected = (; occupation=reshape([1.0, 11.0, 3.0, 31.0, 2.0, 13.0, 4.0, 37.0], 1, 2, 2, 2),
        seam_lesser=zeros(2, 2))
    state = Runner._linked_current_state(problem, [0.0, 1.0, 2.0], projected)
    @test state.packed_lesser_energy_moment_by_ring == [[17.0], [24.0]]
    @test state.packed_greater_energy_moment_by_ring == [[177.0], [211.0]]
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
        @test Runner.run_linked_study(plan;observations) == 0
        events = [YAML.load_file(case.result) for case in plan]
        @test all(e -> e["input"]["input_kind"]=="declared_cold",events)
        @test length(unique(e["input"]["id"] for e in events)) == 1
        @test all(e -> e["dyson_node_solves"] > 0, events)
        @test events[2]["assertion"]["status"] == "pass"
        @test events[2]["assertion"]["unit"] == "cm^-2"
        @test events[3]["linked_step"]["energy_adaptation"]["inserted_nodes"] > 0
        @test events[4]["continuation"]["source_step"] == 1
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
        selected_output = joinpath(directory,"selected")
        selected = Runner.resolve_linked_study(card; output_directory=selected_output, case_id="fixed")
        @test [case.id for case in selected] == ["fixed"]
        @test Runner.main(["linked-study",card,selected_output,"--case","fixed"]) == 0
        selected_event = YAML.load_file(only(selected).result)
        @test selected_event["input"]["id"] == events[1]["input"]["id"]
        @test selected_event["metrics"]["projected_fresh"]["raw_profile_A_cm2"] ==
            events[1]["metrics"]["projected_fresh"]["raw_profile_A_cm2"]
        @test sort(readdir(selected_output)) == ["fixed.json","fixed.lo.h5"]
        for id in ("absent","uniform","local_resume")
            @test Runner.main(["linked-study",card,selected_output,"--case",id]) == 2
        end
        dependent = deepcopy(authored)
        dependent["cases"][4] = Dict("id"=>"conditional",
            "requires"=>Dict("case"=>"uniform","status"=>"pass"))
        push!(dependent["cases"], Dict("id"=>"gated",
            "current_gate"=>Dict("reference"=>"fixed","reference_check"=>"local",
                "tolerance_A_cm2"=>1.0)))
        for id in ("conditional","gated")
            @test_throws ArgumentError Runner.resolve_linked_study(dependent;
                base_directory=directory, output_directory=selected_output, case_id=id)
        end
        push!(dependent["cases"], Dict("id"=>"fixed"))
        @test_throws ArgumentError Runner.resolve_linked_study(dependent;
            base_directory=directory, output_directory=selected_output, case_id="fixed")

        baseline = Runner.freeze_linked_input(card,joinpath(directory,"baseline"))
        loaded = Runner._read_linked_checkpoint(baseline)
        @test loaded.identity["input_seed_sha256"] == events[1]["input"]["input_seed_sha256"]
        @test length(loaded.radial_nodes) == 2
        @test loaded.identity["input_kind"] == "declared_cold"
        @test loaded.identity["cold_origin"]["physics"]["causal_anchor"] == "zero"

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
    end
end
end
