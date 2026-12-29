"""Проверка этапов causal-zero на планах. Не запускает решение."""
module TestZeroPlan
using Test
include("../iv50_zero.jl")
@testset "Планы нуля БДД для исходных колец и GL2" begin
    mktempdir() do d
        # Умышленно недостаточный бюджет. Полный координатный вход IV50
        # существенно превышает ресурсы пула уже на этапе оценки памяти.
        @test_throws ArgumentError iv50_zero_plan(joinpath(d,"limited");cpus=4,
            memory_bytes=64*1024^3,disk_bytes=256*1024^3)
        for order in (0,2)
            # Условный большой бюджет только для расчёта плана, без допуска
            # к вычислению и без изменения аппаратного профиля узла.
            p = iv50_zero_plan(joinpath(d,string(order)); cpus=4,
                memory_bytes=2^46, disk_bytes=2^46, radial_order=order)
            stages=p["method_usage"]["stages"]
            origin=TOML.parsefile(joinpath(d,string(order),"origin.toml"))
            @test origin["input_sha256"]==p["input_sha256"]
            @test origin["radial_order"]==order && origin["prepare_history"]==0
            @test origin["lattice_K"]==50 && origin["voltage_per_period_V"]==0
            @test stages["centre"]["interpolation"]=="linear"
            @test stages["centre"]["radial_order"]==0
            @test stages["base"]["area_stencil"]==5
            @test stages["fine"]["area_stencil"]==7
            @test stages["fine"]["radial_order"]==order
        end
    end
end
end
