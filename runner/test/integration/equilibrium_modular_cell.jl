module EquilibriumModularCellTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

function card(root,name,shift;options...)
    cfg = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml",
        "model"=>"M5","shift"=>shift,"quadrature"=>"adaptive",
        "cell_level"=>2,"guard_order"=>2,"save_free"=>true)
    for (k,v) in pairs(options)
        cfg[String(k)] = v
    end
    path = joinpath(root,name*".toml")
    open(io->TOML.print(io,cfg;sorted=true),path,"w")
    return path
end

function reseal(root,t)
    R._equilibrium_publish(root,R._modular_seal(t),"modular.toml")
    t["seal_sha256"] = bytes2hex(open(sha256,joinpath(root,"modular.toml")))
    R._equilibrium_publish(root,t)
end

@testset "Общая мера в Solver и при повторе подстановки" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        unused = joinpath(root,"unused")
        check(c;restart=nothing,from=:fresh) = R.run_modular(c,unused;restart,from,check=true)
        for option in ((;quadrature="centres"),(;quadrature="unknown"),(;cell_level=true),
                (;cell_rule="bad"),(;cell_rule=true),
                (;cell_level=1),(;cell_level=9),(;guard_order=1),(;guard_order=65),
                (;mass_order=4),(;offset=true),(;dispersion="truncated"),
                (;accelerator="diagonal",prepare="transfer_newton",steps=250))
            @test_throws ArgumentError check(card(root,"bad",1;option...))
        end
        zero_card = card(root,"zero",0;prepare="thermal",accelerator="diagonal",steps=1)
        plan = check(zero_card)
        @test plan["plan"]["cell"]["max_nodes"]==3
        @test plan["plan"]["cell"]["max_complex"]==12
        @test plan["plan"]["cell"]["max_real"]==7
        @test plan["plan"]["required_bytes"]==plan["environment"]["required_memory_bytes"]
        @test !ispath(unused)
        z = joinpath(root,"Z")
        a = R.run_modular(zero_card,z)
        @test a["preparation"][1]["cell"]["compact"]
        @test a["checks"][1]["metrics"]["maximum_current"]==maximum(abs,a["checks"][1]["current"])
        @test !a["checks"][1]["cell"]["compact"]
        @test a["operator"]["quadrature"]=="adaptive"
        @test length(a["cell_files"])==1
        @test_throws ArgumentError check(card(root,"different",1;cell_level=3);restart=z)
        @test_throws ArgumentError check(card(root,"different",1;guard_order=4);restart=z)
        edge = card(root,"edge",0;cell_rule="edge_cubic",accelerator="diagonal")
        @test_throws ArgumentError check(edge;restart=z)
        edir = joinpath(root,"edge0")
        t0 = R.run_modular(edge,edir)
        @test t0["plan"]["cell"]["rule"]==t0["operator"]["cell_rule"]=="edge_cubic"
        @test t0["checks"][1]["cell"]["nodes"]!=a["checks"][1]["cell"]["nodes"]
        @test_throws ArgumentError check(zero_card;restart=edir)
        reread = R.run_modular(edge,joinpath(root,"edge1");restart=edir,from=:used)
        @test t0["checks"]==reread["checks"] && t0["mode_files"]==reread["mode_files"]
        for flag in (false,true)
            c = card(root,"field",1;prepare="damped",steps=1,free=2,save_free=flag)
            d = joinpath(root,string(flag))
            t = R.run_modular(c,d;restart=z)
            @test t["physical_validation"]=="pending"
            @test t["cell_files"][end]["step"]==2
            @test length(t["cell_files"])==(flag ? 2 : 1)
            @test !t["preparation"][1]["cell"]["compact"]
            @test t["checks"][2]["cell"]["coverage_verified"]===false
            @test isdir(joinpath(d,"free_1","cell"))==flag
            @test isdir(joinpath(d,"cell","centres"))
            @test t["cell_files"][end]["mode_files"]["used_n"]==t["mode_files"]["used_n"]
            replay = card(root,"used",1)
            @test check(replay;restart=d,from=:used)["process"]=="checked"
            r = R.run_modular(replay,joinpath(root,"R"*string(flag));restart=d,from=:used)
            @test r["mode_files"]==t["mode_files"]
            @test r["checks"][1]["cell"]==t["checks"][end]["cell"]
            for key in ("high","low","mode_files")
                @test r["cell_files"][1][key]==t["cell_files"][end][key]
            end
            area = flag ? joinpath(d,"free_1","cell") : joinpath(d,"cell")
            for path in (joinpath(area,"low.bin"),joinpath(area,"high.bin"),
                    joinpath(area,"centres","L.bin"))
                saved = read(path)
                changed = copy(saved)
                changed[1] ⊻= 0x01
                write(path,changed)
                @test_throws ArgumentError check(replay;restart=d)
                write(path,saved)
            end
            @test check(replay;restart=d)["process"]=="checked"
            broken = TOML.parsefile(joinpath(d,"summary.toml"))
            broken["checks"][1]["cell"]["weights"][1] *= .5
            reseal(d,broken)
            @test_throws ArgumentError check(replay;restart=d)
        end
        @test !ispath(unused)
    end
end
end
