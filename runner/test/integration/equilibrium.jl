module EquilibriumTests
using Test, TOML, SHA, YAML
import QCLNEGFRunner as Runner

@testset "Complementary energy sums on the thermal grid" begin
    for n in 4:13
        w = [Runner._energy_split_weight(i,n) for i in 1:n]
        @test sum(w) == sum(w .* (1:n)) == 0
        @test maximum(abs,w) == 2
        @test w[1:3] == [1.,-2.,n > 4 ? 2. : 1.]
        @test w[end] == (iseven(n) ? 0. : 1.)
    end
end

@testset "One zero-bias thermal point with reciprocal LO transfers and uncorrected steps" begin
    mktempdir() do directory
        source = normpath(joinpath(@__DIR__,"..","..","examples","config","reference-2019-70k.yaml"))
        study = joinpath(directory,"point.yaml")
        card = joinpath(directory,"thermal.toml")
        output = joinpath(directory,"result")
        definition = Dict(
            "schema"=>"qcl-negf-study-v2","kind"=>"study","id"=>"thermal-test",
            "purpose"=>"diagnostic","operation"=>"stationary",
            "configuration"=>Dict("sources"=>[source],"overrides"=>Dict(
                "physical"=>Dict("alloy_potential"=>"0.6 eV","primitive_cell_volume"=>"0.045 nm^3",
                    "reference_energy"=>"12 meV","lo_phonon_energy"=>"35 meV"),
                "scales"=>Dict("energy"=>"0.2 eV"),
                "physical_models"=>Dict("screening"=>"density_temperature",
                    "screening_temperature_K"=>140.,"screening_mass_ratio"=>0.067),
                "scattering"=>Dict("alloy_disorder"=>true))),
            "axes"=>Dict("temperatures"=>Dict("values"=>[140],"unit"=>"K"),
                "lo_thermostat"=>"lattice","voltages"=>Dict("values"=>[0],"unit"=>"mV")))
        YAML.write_file(study,definition)
        cfg = Dict{String,Any}(
            "schema"=>"qcl-negf-equilibrium/v1","study"=>"point.yaml",
            "donor_center_nm"=>23.0,"roughness"=>"exponential",
            "cells"=>[2,4,1,4,2,3],"periods"=>3,"modes"=>2,"rank"=>16,
            "rings"=>3,"angles"=>8,"qz_nodes"=>33,"kmax_nm_inv"=>0.6,"qmax_nm_inv"=>10.0,
            "energy_lo_min"=>-2,"energy_lo_max"=>10,"lo_steps"=>4,"phase"=>0.25,
            "seed_meV"=>0.5,"eta_meV"=>0.0,"mix"=>0.55,"projection_limit"=>0.001,
            "max_dress"=>1,"tolerance"=>1e-8,"free_steps"=>3,"poisson_steps"=>0,"dump_modes"=>true)
        write_card(overrides...) = open(io->TOML.print(io,merge(cfg,Dict(overrides...))),card,"w")
        args = ["equilibrium",card,output]
        for override in ("rank"=>true,"periods"=>4,"rings"=>typemax(Int),"lo_steps"=>0,
                "donor_center_nm"=>15.0,"cells"=>[3,3,3],"gauss_orders"=>[2],"eta_meV"=>Inf,
                "lo_displacement"=>0.367,"angular_tolerance"=>0.0,"angular_depth"=>0,
                "longitudinal_tolerance"=>true,"lo_longitudinal"=>"unknown",
                "spectral_scatter"=>1,"packed_vertices"=>true,"packed_vertices"=>"false",
                "packed_kinetics"=>true,"packed_kinetics"=>1,
                "dump_sources"=>"true","poisson_interval"=>false,"poisson_interval"=>-1)
            write_card(override)
            @test_throws ArgumentError Runner.run_equilibrium(card,output;check=true)
        end
        write_card("dump_modes"=>false,"dump_sources"=>true)
        @test_throws ArgumentError Runner.run_equilibrium(card,output;check=true)
        write_card("longitudinal_tolerance"=>0.01,"qz_nodes"=>32)
        @test_throws ArgumentError Runner.run_equilibrium(card,output;check=true)
        write_card("longitudinal_tolerance"=>0.01,"lo_longitudinal"=>"continuum")
        @test_throws ArgumentError Runner.run_equilibrium(card,output;check=true)
        write_card("poisson_interval"=>1,"poisson_steps"=>2)
        @test_throws ArgumentError Runner.run_equilibrium(card,output;check=true)
        write_card("poisson_interval"=>1,"poisson_steps"=>1,"max_dress"=>2)
        @test_throws ArgumentError Runner.run_equilibrium(card,output;check=true)
        write_card()
        @test Runner.main([args;"--check";"false"]) == 2
        definition["axes"]["voltages"]["values"] = [1]
        YAML.write_file(study,definition)
        @test_throws ArgumentError Runner.run_equilibrium(card,output;check=true)
        definition["axes"]["voltages"]["values"] = [0]
        YAML.write_file(study,definition)
        log = joinpath(directory,"check.toml")
        open(log,"w") do io
            redirect_stdout(io) do
                @test Runner.main([args;"--check";"true"]) == 0
            end
        end
        header = TOML.parsefile(log)
        @test header["process"] == "checked"
        @test header["environment"]["required_memory_bytes"] > 0
        @test header["environment"]["packed_vertices_bytes"] == 0
        source_bytes = 16*16^2*2*49*3*5
        @test header["environment"]["source_dump_bytes"] == source_bytes
        hamiltonian_bytes = 16*(cfg["modes"]*cfg["periods"])^2*cfg["rings"]
        @test header["environment"]["thermal_hamiltonian_bytes"] == hamiltonian_bytes
        write_card("dump_sources"=>false)
        no_sources = Runner.run_equilibrium(card,output;check=true)
        @test no_sources["environment"]["source_dump_bytes"] == 0
        @test no_sources["environment"]["thermal_hamiltonian_bytes"] == 0
        @test no_sources["environment"]["required_disk_bytes"] + source_bytes + hamiltonian_bytes ==
            header["environment"]["required_disk_bytes"]
        @test no_sources["environment"]["required_memory_bytes"] == header["environment"]["required_memory_bytes"]
        write_card()
        @test header["passport"]["acoustic"] == Dict("model"=>"elastic","elastic"=>true)
        @test !haskey(header["environment"],"la_storage")
        @test header["execution_options"] == Dict{String,Any}(
            "spectral_scatter"=>false,"packed_vertices"=>false,"packed_kinetics"=>false,"poisson_interval"=>0)
        @test !haskey(header["passport"],"projection_loss")
        # H и две суммы L,A зависят одновременно от числа колец и длины
        # цепи. Разность убирает прочие резервы, включая потоки.
        function ring_cost(periods)
            function required(rings)
                write_card("periods"=>periods,"rings"=>rings,"dump_modes"=>false)
                checked = Runner.run_equilibrium(card,output;check=true)
                return checked["environment"]["required_memory_bytes"]
            end
            return required(4)-required(3)
        end
        @test ring_cost(5)-ring_cost(3) == 3sizeof(ComplexF64)*cfg["modes"]^2*(5^2-3^2)
        write_card()
        @test !ispath(output)
        @test Runner.main(args) == 0
        report = TOML.parsefile(joinpath(output,"summary.toml"))
        passport = report["passport"]
        @test report["process"] == "completed"
        @test report["physical_validation"] == "pending"
        @test report["environment"]["resolution_bytes"] == header["environment"]["resolution_bytes"] > 0
        probe = report["resolution"]
        @test probe["status"] == "refine" && probe["off_grid"] == "unverified"
        @test "charge_split" in probe["reasons"] && "spectral_window" in probe["reasons"]
        @test probe["profile_L1_fraction"] >= probe["number_fraction"] > 1e-10
        @test length(probe["spectral_by_ring"]) == cfg["rings"]
        @test !report["construction_converged"] && !report["discrete_stationary"]
        @test report["input_sha256"] == bytes2hex(open(sha256,card))
        @test passport["study_sha256"] == bytes2hex(open(sha256,study))
        @test passport["device_sha256"] == bytes2hex(open(sha256,source))
        @test passport["lattice_K"] == passport["lo_K"] == 140.0
        @test sum(passport["donor_cells_cm2"]) ≈ passport["sheet_cm2"]
        @test passport["donor_centroid_nm"] ≈ 23.0
        @test passport["E0_eV"] == 0.2
        @test passport["q_s_nm_inv"] != 0.20
        @test passport["width_meV"] ≈ 8.75
        e = passport["energy_meV"]
        @test first(e) ≈ -70 + 0.25*8.75
        @test report["mu_absolute_meV"] - report["mu_meV"] ≈ 12.
        @test e[5:end] .- e[1:end-4] ≈ fill(35.,length(e)-4)
        @test passport["error_nm"] <= passport["tolerance_nm"]
        @test length(report["free"]) == 3
        @test all(row -> length(row["current_A_cm2"]) == length(passport["faces_nm"]) == 17,report["free"])
        @test all(row -> length(row["r_sigma_R_L_U"]) == 5,report["free"])
        @test report["mode_files"]["R"]["sha256"] == bytes2hex(open(sha256,joinpath(output,"R.bin")))
        @test filesize(joinpath(output,"H0.bin")) == hamiltonian_bytes
        @test report["mode_files"]["H0"]["sha256"] == bytes2hex(open(sha256,joinpath(output,"H0.bin")))
        @test report["source_pair"]["iteration"] == report["mode_iteration"] == 3
        for role in ("source_used","source_fresh")
            path = joinpath(output,role*".bin")
            @test report["mode_files"][role]["sha256"] == bytes2hex(open(sha256,path))
            @test report["mode_files"][role]["shape"] == [256,2,49,3,5]
            @test filesize(path)*2 == source_bytes
        end
        @test report["mode_files"]["source_used"]["sha256"] != report["mode_files"]["source_fresh"]["sha256"]
        @test Runner.main(args) == 2
        @testset "Explicit inelastic LA replaces the elastic vertex" begin
            la = ("acoustic_model"=>"inelastic","la_cutoff_meV"=>19.0)
            path = joinpath(directory,"la")
            for override in ("la_algorithm"=>"fft","la_algorithm"=>"guarded_local_fft","la_cutoff_meV"=>true,
                    "la_cutoff_meV"=>0,"la_cutoff_meV"=>Inf,"la_cutoff_meV"=>500.,
                    "la_vertex"=>"local","la_order"=>129,"la_order"=>true,"la_order"=>1,
                    "la_nangle"=>false,"la_nangle"=>0,"la_phase_limit"=>0,
                    "la_phase_limit"=>NaN,"acoustic_model"=>"illegal")
                write_card(la...,override)
                @test_throws ArgumentError Runner.run_equilibrium(card,path;check=true)
            end
            for args in (("la_order"=>16,),("acoustic_model"=>"elastic","la_vertex"=>"cell"),
                    ("acoustic_model"=>"inelastic",))
                write_card(args...)
                @test_throws ArgumentError Runner.run_equilibrium(card,path;check=true)
            end
            write_card(la...,"fft"=>true,"dump_modes"=>false)
            definition["configuration"]["overrides"]["physical_models"]["screening_temperature_K"] = 139.
            YAML.write_file(study,definition)
            @test_throws ArgumentError Runner.run_equilibrium(card,path;check=true)
            definition["configuration"]["overrides"]["physical_models"]["screening_temperature_K"] = 140.
            YAML.write_file(study,definition)
            pre = Runner.run_equilibrium(card,path;check=true)
            @test !ispath(path)
            budget = pre["environment"]["la_storage"]
            a = pre["passport"]["acoustic"]
            @test !a["elastic"] && a["algorithm"] == "direct" && a["model"] == "inelastic"
            @test a["workers"] == min(3,Threads.nthreads(:default))
            @test a["shifts"] == 3 && a["temperature_K"] == 140.
            @test a["step"] ≈ 8.75/200
            @test a["cutoff"] ≈ 19/200
            @test !haskey(a,"emission")
            storage = Runner.LinkedCore.la_storage(16,16,3,49,3,a["workers"])
            @test all(budget[String(k)] == v for (k,v) in pairs(storage))
            input = Runner._equilibrium_card(card)
            base = Runner._with_execution_threads() do
                Runner._equilibrium_admission(input,path)
            end
            @test pre["environment"]["required_memory_bytes"] >=
                base["required_memory_bytes"] + budget["peak"]
            @test_throws ArgumentError Runner._equilibrium_admission(input,path;
                la_storage=(;peak=big(typemax(Int))))
            point = Runner._equilibrium_point(input)
            for axis in (point.g.ε,point.g.κ,point.g.wᵏ)
                original = axis[2]
                axis[2] = -Inf
                @test_throws ArgumentError Runner._equilibrium_la_admission!(input,point,path)
                axis[2] = original
            end
            @test Runner.main(["equilibrium",card,path]) == 0
            saved = TOML.parsefile(joinpath(path,"summary.toml"))
            @test saved["configuration"]["fft"] && saved["channels"] == report["channels"]
            @test saved["process"] == "completed" && !saved["discrete_stationary"]
            @test !haskey(saved,"mode_files") && saved["resolution"]["method"] == "energy_split_v1"
            @test !haskey(saved,"source_pair") && iszero(saved["environment"]["source_dump_bytes"])
            a = saved["passport"]["acoustic"]
            @test a["active"] == collect(0:3)
            @test a["emission"][1] == a["absorption"][1] == 0.5
            @test a["absorption"] ./ a["emission"] ≈ exp.(-(0:3).*a["step"]./a["kT"])
            @test !isapprox(saved["history"][1]["r_sigma"],report["history"][1]["r_sigma"])
            write_card(la...,"spectral_scatter"=>true,"packed_vertices"=>true,"dump_modes"=>false)
            packed = Runner.run_equilibrium(card,joinpath(directory,"la-packed"))
            @test packed["history"][1]["r_sigma"] ≈ saved["history"][1]["r_sigma"] rtol=1e-10
            @test packed["free"][1]["profile"] ≈ saved["free"][1]["profile"] rtol=1e-10
            paired = (la...,"spectral_scatter"=>true,"packed_vertices"=>true,
                "packed_kinetics"=>true,"dump_modes"=>false)
            write_card(paired...)
            mixed = joinpath(directory,"mixed-la")
            if isdefined(Runner.LinkedCore,:LinkedKineticPlan)
                direct = Runner.run_equilibrium(card,mixed)
                @test !haskey(direct,"la_guard") && !haskey(direct["environment"],"la_guard_storage")
                @test [r["collision_method"] for r in direct["free"]] == ["packed_pair","packed_pair","coordinate"]
                @test direct["free"][end]["profile"] ≈ packed["free"][end]["profile"] rtol=1e-10
            else
                @test_throws ArgumentError Runner.run_equilibrium(card,mixed;check=true)
            end
            write_card(paired...,"la_algorithm"=>"guarded_local_fft","max_dress"=>2)
            guarded = joinpath(directory,"guarded-la")
            if Runner._equilibrium_guard_available() && isdefined(Runner.LinkedCore,:LinkedKineticPlan)
                check = Runner.run_equilibrium(card,guarded;check=true)
                @test !ispath(guarded)
                bytes = check["environment"]["la_guard_storage"]
                storage = Runner.LinkedCore.la_guard_storage(16,16,3,49,3,a["workers"])
                @test all(bytes[String(k)] == v for (k,v) in pairs(storage))
                @test check["environment"]["required_memory_bytes"] >=
                    direct["environment"]["required_memory_bytes"] + bytes["peak"]
                @test_throws ArgumentError Runner._equilibrium_admission(input,guarded;
                    la_storage=storage,la_guard_storage=(;peak=big(typemax(Int))))
                Runner.run_equilibrium(card,guarded)
                result = TOML.parsefile(joinpath(guarded,"summary.toml"))
                @test result["passport"]["acoustic"]["algorithm"] == "guarded_local_fft"
                @test result["history"][1]["la_check"]["mode"] == "audit"
                @test result["history"][1]["r_sigma"] ≈ direct["history"][1]["r_sigma"] rtol=1e-10
                @test result["la_guard"]["calls"] == length(result["history"]) == 2
                @test result["la_guard"]["peak_bytes"] == bytes["peak"]
                @test result["free"][end]["collision_method"] == "coordinate"
            else
                @test_throws ArgumentError Runner.run_equilibrium(card,guarded;check=true)
            end
            @testset "No loss of LA through linked archive v1" begin
                geo,_ = Runner.LinkedCore.linked_reference_geometry(point.p,point.n,point.s,
                    point.g,point.profiles;local_rank=16,projection_tolerance=0.001)
                function vertex(acoustic)
                    flags = Runner.ScatteringOptions(;LO=true,acoustic,impurity=true,IFR=true,alloy=true)
                    return Runner._linked_kernels(point.p,point.s,point.g,point.profiles,
                        geo.local_frame,flags,point.quadrature;roughness=:exponential).kernel
                end
                @test_throws ErrorException Runner._equilibrium_attach_la!(
                    vertex(true),point,geo.local_frame,pre)
                kernel = Runner._equilibrium_attach_la!(vertex(false),point,geo.local_frame,pre)
                @test all(iszero,kernel.acoustic) && !isnothing(kernel.la)
                p = (;v=kernel)
                original = (;problem=p,radial_nodes=nothing)
                archive = joinpath(directory,"unsupported")
                @test_throws ArgumentError Runner._write_linked_cold_archive(archive,original)
                @test_throws ArgumentError Runner._admit_linked_input(original,nothing)
                @test_throws ArgumentError Runner._linked_target_on_energy(p,p,Dict())
                @test_throws ArgumentError Runner._write_linked_restart(archive,original,p,nothing,1,Dict())
                @test_throws ArgumentError Runner._restore_linked_restart(archive,original)
                @test !ispath(archive)
                mkdir(archive)
                write(joinpath(archive,"spec.toml"),"acoustic_model = \"inelastic\"\n")
                @test_throws ArgumentError Runner._read_linked_checkpoint(archive;header_only=true)
            end
        end
        write_card("spectral_scatter"=>true,"packed_vertices"=>true)
        fast_output = joinpath(directory,"packed")
        if Runner._equilibrium_acceleration_available()
            check = Runner.run_equilibrium(card,fast_output;check=true)
            extra = 8*16^4*3*4 + 16*(16*16^2 + Threads.nthreads(:default)*(16^2 + 16*16^2 + 16^4))
            @test check["environment"]["packed_vertices_bytes"] == extra
            @test check["environment"]["required_memory_bytes"] ==
                header["environment"]["required_memory_bytes"] + extra
            fast = Runner.run_equilibrium(card,fast_output)
            @test fast["execution_options"]["spectral_scatter"]
            @test fast["execution_options"]["packed_vertices"]
            # Roundoff allowance for changing the contraction order on this small grid.
            rtol = 64eps(Float64)*cfg["rank"]^2*cfg["rings"]
            @test fast["mu_meV"] ≈ report["mu_meV"] rtol=rtol
            @test fast["history"][1]["r_sigma"] ≈ report["history"][1]["r_sigma"] rtol=rtol
            @test fast["free"][1]["profile"] ≈ report["free"][1]["profile"] rtol=rtol
            @test all(r->r["collision_method"]=="coordinate",fast["free"])
            write_card("spectral_scatter"=>true,"packed_vertices"=>true,"packed_kinetics"=>true)
            pair = Runner.run_equilibrium(card,joinpath(directory,"kinetics"))
            @test pair["execution_options"]["packed_kinetics"]
            @test [r["collision_method"] for r in pair["free"]] == ["packed_pair","packed_pair","coordinate"]
            @test pair["mu_meV"] ≈ report["mu_meV"] rtol=rtol
            @test last(pair["free"])["profile"] ≈ last(report["free"])["profile"] rtol=rtol
            write_card("spectral_scatter"=>true,"packed_vertices"=>true,"rank"=>100000,
                "cells"=>fill(100000,6))
            @test_throws ArgumentError Runner.run_equilibrium(card,joinpath(directory,"oversize");check=true)
            write_card("max_dress"=>2,"poisson_steps"=>2,"poisson_interval"=>1,"dump_modes"=>false)
            early = Runner.run_equilibrium(card,joinpath(directory,"early"))
            @test [row["cycle"] for row in early["history"]] == [1,2,2]
            @test only(early["outer"])["early"]
            @test isfinite(early["free"][1]["gauss"]["change"])
            @test !early["construction_converged"] && !early["poisson_converged"]
            @test !early["discrete_stationary"]
        else
            @test_throws ArgumentError Runner.run_equilibrium(card,fast_output;check=true)
        end
        # A small diagnostic grid exercises both refinements, not an accuracy claim.
        write_card("rank"=>6,"projection_limit"=>0.99,"angular_tolerance"=>0.01,
            "angular_depth"=>7,"longitudinal_tolerance"=>0.5,"qmax_nm_inv"=>1.0,
            "qz_nodes"=>65,"gauss_edges"=>[0.,1.],"gauss_orders"=>[3],"dump_modes"=>false)
        adaptive = Runner.run_equilibrium(card,joinpath(directory,"adaptive"))["passport"]
        @test adaptive["angular_estimated_relative_error"] <= 0.01
        @test adaptive["radial_method"] == "gauss_k_squared"
        @test adaptive["lo_longitudinal"] == "axis"
        @test length(adaptive["longitudinal_quadrature"]["axis"]) == 65
        @test maximum(adaptive["longitudinal_quadrature"]["diagnostic"]["relative_indicators"]) <= 0.5
        write_card("lo_longitudinal"=>"continuum","dump_modes"=>false)
        if Runner._linked_continuum_available()
            continuum = Runner.run_equilibrium(card,joinpath(directory,"continuum"))["passport"]
            @test continuum["lo_longitudinal"] == "continuum"
            @test isempty(continuum["longitudinal_quadrature"]["axis"])
            @test isempty(continuum["longitudinal_quadrature"]["weights"])
        else
            @test_throws ArgumentError Runner.run_equilibrium(card,joinpath(directory,"continuum");check=true)
        end
    end
end
end
