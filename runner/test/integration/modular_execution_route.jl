module ModularExecutionRouteTests
using Test, TOML
import QCLNEGFRunner as R
include("../support/modular_s.jl")
const S = EquilibriumModularSTests

@testset "Центры не заменяют фазовую опору V843" begin
    function report(id; device="dupont-v843", temperature=140., rule="centres")
        Dict{String,Any}(
            "passport"=>Dict("device"=>device,"lattice_K"=>temperature,"lo_K"=>temperature),
            "model"=>Dict("id"=>id), "operator"=>Dict("quadrature"=>rule),
            "configuration"=>Dict("lo_steps"=>64,"energy_lo_min"=>-8,"energy_lo_max"=>20))
    end
    for id in ("S3","M6","M6IIArea","S3IIPairs","S3IIAngle")
        t = report(id)
        @test isnothing(R._check_centre_parent(t))
        @test_throws ArgumentError R._confirm_modular_centres!(t;check=false,allow_centres=false)
        @test_logs (:warn,r"phases-140K.toml") R._confirm_modular_centres!(t;check=true,allow_centres=false)
        @test !t["centre_control"]["explicit"]
        @test_throws ArgumentError R._check_centre_parent(t)
        R._confirm_modular_centres!(t;check=false,allow_centres=true)
        @test t["centre_control"]==Dict("reference"=>false,"explicit"=>true)
        @test isnothing(R._check_centre_parent(t))
        t["centre_control"]["reference"] = true
        @test_throws ArgumentError R._check_centre_parent(t)
    end
    for t in (report("E0"),report("M6";device="other"),report("S3";temperature=50.),
              report("S3";rule="adaptive"))
        R._confirm_modular_centres!(t;check=false,allow_centres=false)
        @test !haskey(t,"centre_control")
    end
    @test_throws ArgumentError R._modular_cli(["unused","out","--allow-centres","yes"])
end

@testset "Модульная модель, параметры подготовки и источник старта" begin
    mktempdir() do root
        S.fixture(root;wannier=true)
        out = joinpath(root,"unused")
        # Один базовый паспорт по-разному используется в E, M и S.
        for id in ("E0", ("M"*string(i) for i in 1:10)..., S.IDS...,
                   "S3IIAngle","S3IIArea","S3IIPairs","M6IIAngle","M6IIArea","M6IIPairs")
            req = R._modular_request(S.card(root,"input",id;seed_factor=.4))
            t = Dict{String,Any}("shift"=>0)
            R._modular_route!(t,req,nothing)
            route = t["execution_route"]
            @test route["la"]==(id in ("E0","M1","M2","M3","M4") ? "elastic_cutoff" : "inelastic_paired")
            @test route["model"]==id && route["periods"]==req.input.cfg["bdd_periods"]
            @test route["start"]=="seed" && route["seed_meV"]==.2
            @test route["history"]==0 && route["free"]==1 && route["check_pairs"]
        end
        input = S.card(root,"elastic","M3";seed_factor=.4)
        plan = R.run_modular(input,out;check=true)
        @test plan["configuration"]["acoustic_model"]=="inelastic"
        @test plan["execution_route"]["la"]=="elastic_cutoff"
        @test plan["execution_route"]["seed_meV"]==.2
        layout = plan["discretization"]
        @test layout["coordinates"]==layout["states_per_period"]==9
        @test layout["wannier_modes"]==layout["bloch_phases"]==0
        @test layout["acoustic"]["model"]=="elastic_cutoff"
        @test layout["impurity"]["rule"]=="off"
        @test layout["groups"]["LO"]==[1,1]
        layers = layout["layers"]
        @test layers["face_indices_zero_based"] == [0; cumsum(layout["cells"])]
        @test layers["widths_nm"] == diff(layers["faces_nm"])
        @test maximum(abs,layers["faces_nm"] .- plan["passport"]["required_faces_nm"]) <= layers["tolerance_nm"]
        @test isnothing(R._modular_check_discretization(plan))
        for edit in (x->x["discretization"]["wannier_modes"]=2,
                     x->x["discretization"]["layers"]["widths_nm"][1]+=1e-5,
                     x->x["passport"]["faces_nm"][1+layers["face_indices_zero_based"][2]]+=1e-5,
                     x->x["discretization"]["groups"]["LO"][2]=2,
                     x->x["execution_route"]["representation"]="wannier_5",
                     x->x["execution_route"]["groups"]="all_rings",
                     x->x["execution_route"]["free"]=2,
                     x->x["execution_route"]["free"]=true,
                     x->x["execution_route"]["phase_la"]="aligned",
                     x->x["request"]["free"]=1.0,
                     x->delete!(x["execution_route"],"free"),
                     x->delete!(x,"discretization"),
                     x->x["execution_route"]["discretization_version"]=true)
            bad = deepcopy(plan)
            edit(bad)
            @test_throws ArgumentError R._modular_check_discretization(bad)
        end
        req = R._modular_request(S.card(root,"next","M3";seed_factor=.7))
        child = Dict{String,Any}("restart_mode"=>"fresh","shift"=>0)
        @test_throws "seed_factor" R._modular_route!(child,req,plan)
        for mode in ("fresh","used","history")
            child["restart_mode"] = mode
            R._modular_route!(child,R._modular_request(S.card(root,"same","M3")),plan)
            @test child["execution_route"]["start"]==mode
            @test !haskey(child["execution_route"],"seed_meV")
            @test child["execution_route"]["origin_seed_factor"]==.4
        end
        nodes,weights = [-.25,.25],[.5,.5]
        rule = Dict{String,Any}("nodes"=>nodes,"weights"=>weights,"gamma_degree"=>7,
            "phase_la"=>"aligned","transfer"=>"mean","regularize"=>false,
            "reduce_la"=>false,"real_history"=>false,"grouped_free_la"=>true,"flux_steps"=>0)
        params = (;shift=1,prepare="transfer",steps=4,free=2,save_free=true,history=2)
        direct = S.card(root,"direct","S1";params...)
        explicit = S.card(root,"phase","S1";params...,schema="qcl-modular-phase-input/v1",phase_rule=rule)
        a = R.run_modular_phases(direct,out;nodes,weights,degree=7,transfer=:mean,grouped_free_la=true,check=true)
        b = R.run_modular_phase_card(explicit,out;check=true)
        @test a["execution_route"]==b["execution_route"]
        @test a["discretization"]==b["discretization"]
        @test a["discretization"]["fixed_phase_nodes"]==2
        @test a["discretization"]["acoustic"]["phase"]=="aligned"
        @test a["execution_route"]["free_transfer"]=="mean"
        @test a["execution_route"]["accelerator"]=="diagonal"
        @test a["execution_route"]["history"]==2
        @test a["execution_route"]["charge_method"]=="legacy"
        @test a["execution_route"]["steps"]==4 && a["execution_route"]["free"]==2
        @test isnothing(R._modular_check_discretization(a))
        @test isnothing(R._modular_check_discretization(b))
        for edit in (x->x["execution_route"]["phase_la"]="overlap",
                     x->x["request"]["phase_rule"]["phase_la"]="overlap",
                     x->x["operator"]["rule"]["phase_la"]="overlap_v1",
                     x->delete!(x["execution_route"],"phase_la"),
                     x->delete!(x["request"],"phase_rule"),
                     x->x["request"]["free"]=1,
                     x->x["execution_route"]["free"]=1)
            bad = deepcopy(b)
            edit(bad)
            @test_throws ArgumentError R._modular_check_discretization(bad)
        end
        ov = S.card(root,"overlap","S1";shift=1,save_free=true,offgrid=3,la_sampling="resolved")
        c = R.run_modular_phases(ov,out;nodes,weights,phase_la=:overlap,transfer=:resolved,check=true)
        @test isnothing(R._modular_check_discretization(c))
        for edit in (x->x["execution_route"]["phase_la"]="aligned",
                     x->x["operator"]["rule"]["phase_la"]="overlap_v2",
                     x->x["operator"]["rule"]["phase_la_plan"]["count"]=1,
                     x->delete!(x["operator"]["rule"],"variant_id"))
            bad = deepcopy(c)
            edit(bad)
            @test_throws ArgumentError R._modular_check_discretization(bad)
        end
        @test_throws ArgumentError R._modular_cli([direct,out,"--from","history","--check","true"])
        @test_throws ArgumentError R._modular_phases_cli([explicit,out,"--restart","absent",
            "--sha256","0"^64,"--from","history","--check","true"])
        req = R._modular_request(explicit;phase_card=true)
        @test isnothing(R._modular_unchanged(req,b,nothing))
        open(io->println(io,"# changed"),explicit,"a")
        @test_throws "modular input changed" R._modular_unchanged(req,b,nothing)
        @test !ispath(out)
    end
end
end
