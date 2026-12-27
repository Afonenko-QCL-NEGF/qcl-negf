module EquilibriumFieldProbeTests
using Test, TOML
import QCLNEGFRunner as R

@testset "Два родителя полевой подстановки" begin
    ctrl=(:pair,"Z","A",:driven,:shared_paired,true)
    @test R._bdd_probe_control(ctrl...)
    @test !R._bdd_probe_control(nothing,nothing,nothing,:neutral,:window,false)
    for (i,v) in ((1,:both),(1,nothing),(2,nothing),(2,"A"),(3,nothing),(4,:free),(5,:shared),(6,false))
        @test_throws ArgumentError R._bdd_probe_control(Base.setindex(ctrl,v,i)...)
    end
    for extra in (["--probe-zero","Z"],["--probe-role","pair"],["--probe-zero","Z","--probe-role","pair"])
        @test_throws ArgumentError R._equilibrium_causal_cli(["c","s","d",extra...])
    end
    op=Dict{String,Any}("mode"=>"driven","drive_boundary"=>"shared_paired","drive_shift"=>-2,
        "voltage"=>-0.25,"verify_transfer"=>true)
    function files(n,p,U)
        t=Dict("bdd_used_n"=>n,"bdd_used_p"=>p,"bdd_used_U"=>U,
            "bdd_fresh_n"=>n+1,"bdd_fresh_p"=>p+1,"bdd_fresh_U"=>U+1)
        merge!(t,Dict("file$i"=>i for i in 1:6))
    end
    z=Dict{String,Any}("mode_files"=>files(1,2,3),"fresh_mu"=>0.14,"transfer"=>Dict(),
        "causal"=>Dict{String,Any}("mode"=>"free","verify_transfer"=>true))
    a=Dict{String,Any}("mode_files"=>files(2,3,4),"previous_sha256"=>"z","causal"=>op,
        "used_mu"=>0.14,"transfer"=>Dict())
    @test isnothing(R._bdd_probe_parents(z,a,op,"z"))
    @test_throws ArgumentError R._bdd_probe_parents(z,a,op,"other")
    @test_throws ArgumentError R._bdd_probe_parents(z,a,merge(op,Dict("drive_shift"=>2)),"z")
    @test_throws ArgumentError R._bdd_probe_parents(z,merge(a,Dict("used_mu"=>0.15)),op,"z")
    b=Dict("mode_files"=>files(3,4,4))
    d=Dict("mode_files"=>files(2,3,5))
    @test isnothing(R._bdd_probe_inputs(b,a,z))
    @test isnothing(R._bdd_probe_inputs(d,z,a))
    @test_throws ArgumentError R._bdd_probe_inputs(b,z,a)
    @test_throws ArgumentError R._bdd_probe_inputs(d,z,z)
    a["mode_files"]["bdd_used_p"]+=1
    @test_throws ArgumentError R._bdd_probe_parents(z,a,op,"z")
    mktempdir() do dir
        open(joinpath(dir,"summary.toml"),"w") do io
            TOML.print(io,Dict("field_probe"=>Dict("role"=>"pair")))
        end
        @test_throws ArgumentError R._bdd_causal_restart(dir,Dict())
    end
end
end
