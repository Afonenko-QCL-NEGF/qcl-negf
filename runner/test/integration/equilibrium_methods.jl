module EquilibriumMethodsTests
using Test, TOML, YAML
import QCLNEGFRunner as R

const point = (;quadrature=R._linked_quadrature(Dict()),scatter=(;LO=true,IFR=true,impurity=true))

@testset "Применимость угловой и продольной квадратур" begin
    cold = Dict{String,Any}("causal_anchor"=>"zero","local_rank"=>2,
        "projection_tolerance"=>1e-10,"angular_depth"=>5)
    @test_throws ArgumentError R._linked_cold_settings(cold)
    cold["angular_tolerance"] = 1e-6
    cold["lo_longitudinal"] = "continuum"
    q = R._linked_cold_settings(cold)
    measures = R._linked_kernel_measures(q,point.scatter)
    @test measures.angular_error_channels==["LO","IFR","impurity"]
    @test !measures.finite_qz_used && measures.LO_longitudinal=="continuum"
    saved = YAML.load(sprint(R._light_json,measures))
    @test saved["angular_error_channels"]==measures.angular_error_channels
    paired = R._linked_kernel_measures(point.quadrature,point.scatter;
        impurity_radial=:cell_pair,bdd_quadrature=true)
    @test paired.impurity=="cell_pair" && paired.finite_qz_used
    @test isempty(paired.angular_error_channels)
    @test paired.IFR==paired.LO=="bdd_uniform"
end

@testset "Фактические входы рассеяния run-linked" begin
    options = (;projection_for_collision=false,direct_lo_displacement=0.35)
    summary = Dict{String,Any}("projected_input"=>Dict(),"projected_fresh"=>Dict(),
        "collision_occupation"=>"nodal occupation with adaptive charge coefficients",
        "LO_occupation_transfer"=>"direct shifted Dyson arguments")
    receipt = R._linked_collision_usage(options,summary)
    @test receipt.normalization=="projected" && receipt.other_channels=="normalized-nodal"
    @test receipt.LO=="direct_shifted_dyson" && receipt.stored_current=="projected_fresh"
    @test_throws ErrorException R._linked_collision_usage((;options...,projection_for_collision=true),summary)
    @test_throws ErrorException R._linked_collision_usage((;options...,direct_lo_displacement=nothing),summary)
    for (flag,value) in (("--direct-lo-displacement","0.35"),("--collision-measure","projected"))
        @test_throws ArgumentError R._linked_options(["--resume","a","--checkpoint","b",flag,value])
    end
end

@testset "Сверка и применение ускорения на траектории" begin
    cfg = Dict{String,Any}("field_kinetics"=>"packed","field_steps"=>11,"field_audit_period"=>2)
    usage = R._equilibrium_methods(cfg,point)
    @test usage["field"]["acceleration"]=="eligible"
    @test usage["field"]["max_accelerated_steps"]==0
    @test !haskey(usage["field"],"accelerated_steps")
    rows = [Dict{String,Any}("method"=>"direct") for _ in 1:11]
    for row in rows[1:3]
        row["comparison"] = Dict("agreement"=>true)
    end
    t = Dict("method_usage"=>usage,"field"=>Dict("history"=>rows))
    R._equilibrium_observed_methods!(t)
    @test usage["field"]["comparison_steps"]==3
    @test usage["field"]["direct_steps"]==11 && usage["field"]["accelerated_steps"]==0
    rows[2]["method"] = "guarded_local_fft"
    @test_throws ErrorException R._equilibrium_observed_methods!(t)
    rows[2]["method"] = "packed"
    @test_throws ErrorException R._equilibrium_observed_methods!(t)
    for n in 1:35, period in 1:24
        cfg["field_steps"],cfg["field_audit_period"] = n,period
        available = count(i->i%period!=0,2:n-R._FIELD_DIRECT_TAIL-1)
        R._equilibrium_methods(cfg,point)["field"]["max_accelerated_steps"]==available ||
            error("wrong direct audit schedule for $n, $period")
    end
end

@testset "Мацубара и интегральное поле на рестарте" begin
    card = R._equilibrium_card(joinpath(@__DIR__,"..","..","..","examples",
        "v843-spectrum","matsubara-50K.toml"))
    plan = R._equilibrium_methods(card.cfg,(;point...,card.quadrature))
    @test !haskey(plan,"field") && !plan["thermal"]["compression_requested"]
    cfg = Dict{String,Any}("matsubara_grid"=>"standard","matsubara_compress"=>true,
        "field_steps"=>32,"tolerance"=>1e-6,"poisson_tolerance"=>1e-5,"bdd_radial_order"=>2)
    usage = R._equilibrium_methods(cfg,point;resume=true)
    m = Dict{String,Any}("history"=>[Dict("mode"=>x) for x in ("direct","compressed","fallback")],
        "continuation"=>Dict("history"=>[Dict("mode"=>"free")]))
    R._equilibrium_observed_methods!(Dict("method_usage"=>usage,"matsubara"=>m))
    t = usage["thermal"]
    @test t["history_source"]=="checkpoint"
    @test t["compressed_steps"]==t["direct_steps"]==t["fallback_steps"]==1
    @test t["tolerance"]==1e-12 && t["poisson_tolerance"]==1e-7
    @test !usage["field"]["extended_mass_available"] && !usage["field"]["extended_mass_recorded"]
    @test usage["field"]["field_steps"]==1
    @test TOML.parse(sprint(io->TOML.print(io,usage)))==usage
    @test R._equilibrium_methods(cfg,point;lower_only=true)["field"]["field_radial_order"]==0
end

@testset "Число точек сплайна и способ передачи Γ по этапам" begin
    stages = R._zero_route(0)
    op(i) = R._equilibrium_plain(stages[i].options)
    seed = R._bdd_causal_methods(op(1),:seed,0)
    base = R._bdd_causal_methods(op(2),:centres,2)
    prepared = R._bdd_causal_methods(op(3),:area,2)
    @test op(1)["interpolation"]=="hermite5" && seed["interpolation"]=="linear"
    @test seed["limiter"]=="unused" && !haskey(seed,"area_stencil")
    @test base["interpolation"]=="hermite5" && base["limiter"]=="continuous"
    @test op(2)["area_stencil"]==7 && base["area_stencil"]==5
    @test prepared["area_stencil"]==7 && prepared["radial_order"]==2
    @test R._bdd_replay_methods(:tails,0,:thermal)["response"]=="pole_sum"
end

@testset "Справка и несовместимые явные параметры повтора" begin
    redirect_stdout(devnull) do
        @test R.main(["--help"])==0
    end
    for flag in ("--source-steps","--source-history","--source-budget","--zero-steps",
            "--reclose-steps","--cell-continuation","--cell-restart","--profile","--direct-lo-displacement")
        @test occursin(flag,R._CLI_USAGE)
    end
    for (key,value) in (("--control","unused"),("--drive-boundary","window_paired"))
        err = try
            R._equilibrium_replay_cli(["in","source","out","--mode","poisson",key,value])
            nothing
        catch e
            e
        end
        @test err isa ArgumentError && occursin(key,err.msg)
    end
    for mode in ("feedback","tails","basis")
        @test_throws ArgumentError R._equilibrium_replay_cli(["in","source","out",
            "--mode",mode,"--state","prepared"])
    end
end
end
