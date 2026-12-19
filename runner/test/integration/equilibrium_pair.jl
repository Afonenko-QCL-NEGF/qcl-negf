module EquilibriumPairTests
using Test, TOML, YAML, Pkg
import QCLNEGFRunner as Runner

function small_card(directory)
    source = normpath(joinpath(@__DIR__,"..","..","examples","config","reference-2019-70k.yaml"))
    study = joinpath(directory,"point.yaml")
    card = joinpath(directory,"field.toml")
    definition = Dict(
        "schema"=>"qcl-negf-study-v2","kind"=>"study","id"=>"thermal-test",
        "purpose"=>"diagnostic","operation"=>"stationary",
        "configuration"=>Dict("sources"=>[source],"overrides"=>Dict(
            "physical"=>Dict("alloy_potential"=>"0.6 eV","primitive_cell_volume"=>"0.045 nm^3",
                "lo_phonon_energy"=>"35 meV"),
            "physical_models"=>Dict("screening"=>"density_temperature",
                "screening_temperature_K"=>140.,"screening_mass_ratio"=>0.067),
            "scattering"=>Dict("alloy_disorder"=>true))),
        "axes"=>Dict("temperatures"=>Dict("values"=>[140],"unit"=>"K"),
            "lo_thermostat"=>"lattice","voltages"=>Dict("values"=>[0],"unit"=>"mV")))
    YAML.write_file(study,definition)
    cfg = Dict{String,Any}(
        "schema"=>"qcl-negf-equilibrium/v1","study"=>"point.yaml",
        "donor_center_nm"=>23.0,"roughness"=>"exponential",
        "cells"=>[1,1,1,1,2,1],"periods"=>3,"modes"=>2,"rank"=>7,
        "rings"=>2,"angles"=>8,"qz_nodes"=>9,"kmax_nm_inv"=>0.2,"qmax_nm_inv"=>1.0,
        "energy_lo_min"=>-2,"energy_lo_max"=>4,"lo_steps"=>8,"phase"=>0.,
        "seed_meV"=>0.5,"eta_meV"=>0.0,"mix"=>0.5,"projection_limit"=>0.001,
        "max_dress"=>1,"tolerance"=>1e-12,"free_steps"=>8,"poisson_steps"=>8,
        "dump_modes"=>true,"poisson_mix"=>1., "acoustic_model"=>"inelastic",
        "la_cutoff_meV"=>5.0,"la_order"=>8,"la_nangle"=>8,
        "matsubara_grid"=>"standard","matsubara_contour"=>true,
        "bdd_periods"=>3,"interface_count"=>0,"field_stride"=>1,"field_steps"=>12)
    open(io->TOML.print(io,cfg),card,"w")
    return card
end

@testset "Размер и мера окна определяются независимо от края карточки" begin
    mktempdir() do directory
        card = small_card(directory)
        cfg = TOML.parsefile(card)
        function plan(changes...)
            open(io->TOML.print(io,merge(cfg,Dict(changes))),card,"w")
            Runner.run_equilibrium(card,joinpath(directory,"unused");check=true)
        end
        a = plan()
        layout = a["bdd_layout"]
        ax = layout["axes"]
        @test layout["schema"]=="qcl-negf-bdd-layout/v2"
        @test ax["k"]==ax["k_prime"]
        @test ax["k"]["weights"]==a["passport"]["radial_weights"]
        @test ax["la"]["order"]==8 && ax["la"]["nangle"]==8
        s = layout["settings"]
        @test s["la_order"]["source"]=="card"
        @test s["la_phase_limit"]["applied"]==ax["la"]["phase_limit"]
        @test s["kmax_nm_inv"]["applied"]≈cfg["kmax_nm_inv"]
        @test s["la_cutoff_meV"]["applied"]≈cfg["la_cutoff_meV"]
        @test s["field_steps"]["applied"]==cfg["field_steps"]
        @test s["poisson_tolerance"]["source"]=="default"
        @test plan("poisson_tolerance"=>2e-8)["bdd_layout"]["settings"]["poisson_tolerance"]["applied"]==2e-8
        @test ax["energy"]["cell_weights"][1]==2ax["energy"]["grid_weights"][1]
        expanded = plan("energy_lo_max"=>6)
        @test expanded["bdd_layout"]["axes"]["contour"]==ax["contour"]
        @test expanded["dimensions"]["energy_nodes"]==a["dimensions"]["energy_nodes"]+16
        for key in ("input","algorithm")
            @test expanded["identities"][key]!=a["identities"][key]
        end
        for key in ("model","implementation")
            @test expanded["identities"][key]==a["identities"][key]
        end
        continuum = plan("lo_longitudinal"=>"continuum")["bdd_layout"]
        @test continuum["settings"]["qz_nodes"]["applied"]=="unused"
        @test !haskey(continuum["axes"]["qz"],"nodes")
        @test plan("la_nangle"=>12)["bdd_layout"]["axes"]["la"]["nangle"]==12
        @test plan("field_stride"=>-1)["bdd_layout"]["axes"]["shift"]==-ax["shift"]
        @test_throws ArgumentError plan("angular_depth"=>5)
        @test_throws ArgumentError plan("phase"=>0.5)
        for k in ("bdd_layout","identities")
            bad = deepcopy(a)
            delete!(bad,k)
            @test_throws ArgumentError Runner._bdd_match_plan(a,bad)
        end
    end
end

@testset "Вложенное разбиение и независимые квадратуры пяти каналов" begin
    mktempdir() do directory
        card = small_card(directory)
        original = TOML.parsefile(card)
        cfg = deepcopy(original)
        path = joinpath(directory,"pair")
        function save()
            open(io->TOML.print(io,cfg),card,"w")
            Runner.run_equilibrium_pair(card,path;check=true)
        end
        a = save()
        refinement = cfg["bdd_refinement"] = Dict("max_cells"=>22,
            "interface_levels"=>1,"donor_levels"=>1)
        b = save()
        @test b["dimensions"]["cells"]==14
        cells = b["bdd_layout"]["settings"]["cells"]
        @test cells["requested"]==original["cells"]
        @test cells["applied"]==b["configuration"]["cells"]==b["passport"]["cells"]
        @test sum(cells["applied"])==length(b["bdd_layout"]["refinement"]["parent"])
        @test all(x->minimum(abs,b["passport"]["faces_nm"].-x)<=b["passport"]["tolerance_nm"],
            a["passport"]["faces_nm"])
        @test a["identities"]["model"]==b["identities"]["model"]
        @test a["identities"]["algorithm"]!=b["identities"]["algorithm"]
        refinement["max_cells"] = 13
        @test_throws ArgumentError save()
        refinement["max_cells"] = 22
        cfg["bdd_quadrature"] = Dict("controls"=>Dict("impurity"=>Dict("maximum"=>32)))
        c = save()
        @test c["bdd_layout"]["quadrature"]["controls"]["impurity"]["maximum"]==32
        @test c["bdd_layout"]["settings"]["angles"]["applied"]=="pending"
        @test c["environment"]["required_memory_bytes"]>b["environment"]["required_memory_bytes"]
        cfg["bdd_quadrature"] = Dict("controls"=>Dict("la_qz"=>Dict("initial"=>32)))
        @test_throws ArgumentError save()
        cfg["bdd_quadrature"] = Dict("controls"=>Dict("lo_qz"=>Dict("max_depth"=>4)))
        cfg["lo_longitudinal"] = "continuum"
        @test_throws ArgumentError save()
        delete!(cfg,"lo_longitudinal")
        cfg["bdd_quadrature"] = Dict("max_depth"=>0,"atol"=>1e-17,"rtol"=>1e-16)
        save()
        result = Runner.run_equilibrium_pair(card,path)
        @test result["primary"]["status"]=="blocked_quadrature"
        @test result["comparison"]["verdict"]=="incomplete"
        t = TOML.parsefile(joinpath(path,"primary","summary.toml"))
        @test !t["bdd_applied"]["quadrature"]["accepted"]
        @test length(t["bdd_applied"]["quadrature"]["failed"])==6
        @test !haskey(t,"mu_meV") && !t["construction_converged"]
        @test !isdir(joinpath(path,"replay"))
    end
end

@testset "План БДД для другого слота без расчёта" begin
    mktempdir() do directory
        card = small_card(directory)
        out = joinpath(directory,"pair")
        budget = (;cpus=Threads.nthreads(:default),memory_bytes=8*2^30,disk_bytes=8*2^30)
        plan(;changes...) = Runner.plan_equilibrium_pair(card;budget...,changes...)
        original = plan()
        @test original["dimensions"]["window_modes"]==6
        @test original["dimensions"]["chain_cells"]==21
        @test original["versions"]["tree_verified"]
        @test original["environment"]["source"]=="planned_slot"
        @test original["environment"]["required_memory_bytes"] <
            plan(cpus=budget.cpus+2)["environment"]["required_memory_bytes"]
        @test !original["free_evidence"] && iszero(original["evidence_disk_bytes"])
        full = plan(evidence=true)
        @test full["free_evidence"] && full["evidence_disk_bytes"]>0
        @test full["pair_disk_bytes"]==original["pair_disk_bytes"]+full["evidence_disk_bytes"]
        @test_throws ArgumentError plan(evidence=true,disk_bytes=full["pair_disk_bytes"]-1)
        @test_throws ArgumentError plan(memory_bytes=original["environment"]["required_memory_bytes"])
        @test_throws ArgumentError plan(cpus=0)
        @test_throws ArgumentError Runner.run_equilibrium_pair(card,out;budget)
        frozen = TOML.parse(sprint(io->TOML.print(io,full)))
        check(;evidence=true) = Runner.run_equilibrium_pair(card,out;check=true,frozen,evidence)
        @test check()["process"]=="checked"
        @test_throws ArgumentError check(evidence=false)
        frozen["passport"]["faces_nm"][2] += 1e-4
        @test_throws ArgumentError check()
        cfg = TOML.parsefile(card)
        function change!(key,value)
            cfg[key] = value
            open(io->TOML.print(io,cfg),card,"w")
        end
        change!("periods",5)
        expanded = plan()
        @test expanded["dimensions"]["window_modes"]==10
        @test expanded["dimensions"]["chain_cells"]==21
        @test expanded["environment"]["required_memory_bytes"] >
            original["environment"]["required_memory_bytes"]
        change!("interface_count",1)
        @test_throws ArgumentError plan()
        change!("interface_count",0)
        change!("rank",8)
        @test_throws ArgumentError plan()
        @test !ispath(out)
    end
end

@testset "Пара БДД останавливается до рестарта при непройденном нуле" begin
    mktempdir() do directory
        card = small_card(directory)
        out = joinpath(directory,"result")
        args = ["equilibrium-pair",card,out]
        redirect_stderr(devnull) do
            @test Runner.main([args;"--check";"false"])==2
            @test Runner.main([args;"--restart";out])==2
            @test Runner.main(["equilibrium-profile",card,out])==2
        end
        redirect_stdout(devnull) do
            @test Runner.main([args;"--check";"true"])==0
            @test !ispath(out)
            @test Runner.main(args)==1
        end
        plan = TOML.parsefile(joinpath(out,"check.toml"))
        @test plan["pair_disk_bytes"]==2plan["environment"]["required_disk_bytes"]
        @test plan["versions"]["core_revision"]==TOML.parsefile(
            joinpath(pkgdir(Runner),"Project.toml"))["sources"]["QCLNEGF"]["rev"]
        bad = deepcopy(plan)
        bad["passport"]["faces_nm"][2] += 1e-4
        @test_throws ArgumentError Runner._bdd_match_plan(plan,bad)
        report = TOML.parsefile(joinpath(out,"pair.toml"))
        @test report["process"]=="completed" && report["physical_validation"]=="pending"
        @test report["comparison"]["verdict"]=="incomplete"
        @test report["primary"]["thermal_calls"]["direct"]==1
        @test report["primary"]["status"]=="blocked_zero"
        @test report["profile"]["primary"]["allocated_bytes"]>0
        @test isempty(report["profile"]["primary"]["field_intervals"])
        @test !ispath(joinpath(out,"replay"))
        @test_throws ArgumentError Runner.run_equilibrium_pair(card,out)
        @test_throws ArgumentError Runner.profile_equilibrium(card,joinpath(out,"primary"),
            joinpath(directory,"profile");check=true)
        @test !ispath(joinpath(directory,"profile"))
    end
end

@testset "Наблюдаемые и решения о допуске каждого шага" begin
    row = Dict{String,Any}(k=>0. for k in ("r_sigma","r_n","r_p","r_excess","r_width","r_upper",
        "r_green","r_l","r_u","before","amount","r_P","mean","delta_U","current","flux",
        Runner._BDD_BALANCE_AMPS...,Runner._BDD_BALANCE_POWER...))
    row["number"] = 1.
    row["check"] = Dict("r_K_n"=>0.,"r_K_p"=>0.,"r_identity"=>0.,"minimum_psd"=>zeros(7))
    row["mode"],row["step"],row["free_count"] = "prepare",1,0
    a = Dict{String,Any}("history"=>[row],"resume"=>false,"checkpoint_sha256"=>"same",
        "shift"=>1,"rule"=>Dict("step"=>.1),"status"=>"stationary",
        "screen"=>Dict("failed"=>[],"missing"=>[],"verdict"=>"unknown"),
        "mass"=>Dict("status"=>"conditional"),
        "vertex_window"=>Dict("status"=>"direct","passed"=>true,"direct_count"=>8),
        "charge"=>Dict("profile"=>[.4,.6]),"currents"=>Dict("current"=>[1.],"flux"=>[2.]),
        "vertex"=>Dict("current"=>[1.]),"vertex_power"=>Dict("flux"=>[2.]))
    for i in 1:8
        push!(a["history"],merge(row,Dict("step"=>i+1,"mode"=>"free","free_count"=>i)))
    end
    b = deepcopy(a)
    b["resume"] = true
    b["history"][1]["mode"] = "replay"
    b["history"][1]["r_green"] = 1.
    compare() = Runner._bdd_comparison(a,b)
    @test compare()["verdict"]=="matched"
    @test compare()["free_steps_compared"]==8
    b["history"][3]["number"] += 1e-11
    @test compare()["verdict"]=="matched"
    b["history"][3]["number"] += 2e-10
    @test "free.2" in compare()["issues"]
    b["history"][3]["number"] = 1.
    b["vertex_power"]["flux"][1] += 2e-9
    @test compare()["issues"]==["power_W_cm2"]
    b["history"][4]["free_count"] = 0
    @test_throws ArgumentError compare()
    b["checkpoint_sha256"] = "changed"
    @test_throws ArgumentError compare()
end
end
