module EquilibriumAuditTests
using Test
import QCLNEGFRunner as R

@testset "Границы повторных измерений на сохранённой опоре" begin
    plan = Dict("environment"=>Dict("additional_safe_bytes"=>120,"required_memory_bytes"=>20,
            "available_disk_bytes"=>140),"replay"=>Dict("required_disk_bytes"=>40),
        "dimensions"=>Dict("rings"=>2),"configuration"=>Dict("max_dress"=>210))
    parse_control(mode;kw...) = R._bdd_audit_options(mode,(;max_bytes=100,kw...),plan)
    @test parse_control(:basis;ring=2)==(;max_bytes=100,ring=2,frequency=1)
    @test parse_control(:joint).max_upper==72
    @test parse_control(:joint;max_steps=0).max_steps==0
    @test parse_control(:tails;max_nodes=1024,lower=[[-10,2]]).lower==[(-10.,2)]
    @test_throws ArgumentError parse_control(:basis;ring=3)
    @test_throws ArgumentError parse_control(:basis;frequency=0)
    @test_throws ArgumentError parse_control(:joint;max_upper=0)
    @test_throws ArgumentError parse_control(:joint;max_nodes=32)
    @test_throws ArgumentError parse_control(:step)
    @test_throws ArgumentError parse_control(:tails;max_nodes=32,frequencies=[1,1])
    @test_throws ArgumentError parse_control(:tails;max_nodes=32,lower=[-10,2])
    # Литерал [true,2] в Julia становится Int[1,2] ещё до разбора.
    @test_throws ArgumentError parse_control(:tails;max_nodes=32,upper=[Any[true,2]])
    @test_throws ArgumentError parse_control(:tails;max_nodes=32,frequencies=2)
    plan["environment"]["additional_safe_bytes"] -= 1
    @test_throws ArgumentError parse_control(:basis)
    plan["environment"]["additional_safe_bytes"] += 1
    plan["environment"]["available_disk_bytes"] -= 1
    @test_throws ArgumentError parse_control(:joint)
end
end
