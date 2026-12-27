module EquilibriumModularFillTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

function card(root,name,shift;fraction=nothing,free=1,save_free=true,steps=0)
    cfg = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml","model"=>"M5",
        "shift"=>shift,"steps"=>steps,"prepare"=>iszero(steps) ? "none" : "transfer",
        "free"=>free,"save_free"=>save_free)
    isnothing(fraction) || (cfg["start_fraction"]=fraction)
    path = joinpath(root,name*".toml")
    open(io->TOML.print(io,cfg;sorted=true),path,"w")
    return path
end

read_pair(d,key) = reinterpret(ComplexF64,read(joinpath(d,key*".bin")))

@testset "Отдельный перенос доли начального заполнения из нуля" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        z = joinpath(root,"Z")
        zero_card = card(root,"zero",0)
        t = R.run_modular(zero_card,z)
        unused = joinpath(root,"unused")
        check(c;restart=z,from=:fresh) = R.run_modular(c,unused;restart,from,check=true)
        for f in (0,-1.,1.001,NaN,true,"0.5")
            @test_throws ArgumentError check(card(root,"bad",1;fraction=f))
        end
        @test_throws ArgumentError check(card(root,"bad",0;fraction=.5))
        half = card(root,"half",-1;fraction=.5,free=2)
        @test_throws ArgumentError check(half;restart=nothing)
        @test_throws ArgumentError check(half;from=:used)
        ordinary = card(root,"field",-1)
        plain = check(card(root,"unfilled",-1;free=2))
        plan = check(half)
        for k in ("required_disk_bytes","required_memory_bytes")
            @test plan["environment"][k]>plain["environment"][k]
        end
        n,p = (read_pair(z,"fresh_"*k) for k in ("n","p"))
        for (f,c) in ((.5,half),(1,card(root,"copy",-1;fraction=1)),
                      (.75,card(root,"prepared",2;fraction=.75,steps=2)),
                      (.25,card(root,"short",2;fraction=.25,free=2,save_free=false)))
            d = joinpath(root,"start"*string(f))
            a = R.run_modular(c,d;restart=z)
            @test a["mu"]==t["mu"]
            @test a["fill_start"]["fraction"]===Float64(f)
            @test a["previous_sha256"]==bytes2hex(open(sha256,joinpath(z,"summary.toml")))
            side = joinpath(d,"fill_start")
            x,y = (read_pair(side,k) for k in ("n","p"))
            @test x==f.*n
            @test y==p.+(1-f).*n
            @test x+y≈n+p rtol=2e-15
            @test a["fill_start"]["files"]["U"]==t["mode_files"]["fresh_U"]
            if f==1
                @test all(k->a["fill_start"]["files"][k]==t["mode_files"]["fresh_"*k],("n","p"))
            elseif f==.5
                @test all(k->a["free_files"][1]["used_"*k]==a["fill_start"]["files"][k],("n","p","U"))
            end
            @test_throws ArgumentError check(half;restart=d)
            @test check(ordinary;restart=d,from=:used)["process"]=="checked"
            if f==.5
                again = R.run_modular(ordinary,joinpath(root,"repeat");restart=d,from=:used)
                @test !haskey(again,"fill_start") && again["mode_files"]==a["mode_files"]
            end
            path = joinpath(side,"n.bin")
            data = read(path)
            damaged = copy(data)
            damaged[1] ⊻= 0x01
            write(path,damaged)
            @test_throws ArgumentError check(ordinary;restart=d)
            write(path,data)
            broken = TOML.parsefile(joinpath(d,"summary.toml"))
            broken["fill_start"]["fraction"] = f/2
            R._equilibrium_publish(d,R._modular_seal(broken),"modular.toml")
            broken["seal_sha256"] = bytes2hex(open(sha256,joinpath(d,"modular.toml")))
            R._equilibrium_publish(d,broken)
            @test_throws ArgumentError check(ordinary;restart=d)
        end
        @test !ispath(unused)
    end
end
end
