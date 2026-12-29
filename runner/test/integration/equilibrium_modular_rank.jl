module ModularRankTests
using Test, TOML
import QCLNEGFRunner as R
include("../support/modular_s.jl")
const S = EquilibriumModularSTests

@testset "Размер сетки и ранг проекции в плане и на рестарте" begin
    mktempdir() do root
        S.fixture(root)
        unused = joinpath(root,"unused")
        input(id,rep;kw...) = S.card(root,id*rep,id;representation=rep,kw...)
        plan(id,rep;kw...) = R.run_modular(input(id,rep;kw...),unused;check=true)
        # Нельзя получить 11 состояний из семи исходных координат.
        @test_throws ArgumentError plan("S3","wannier_11")
        base = joinpath(root,"base.toml")
        cfg = TOML.parsefile(base)
        # Оставляем ячейки донорного слоя и исходный modes=2.
        cfg["cells"] = [2,5,1,5,2,3]
        cfg["rank"] = sum(cfg["cells"])
        open(io->TOML.print(io,cfg),base,"w")
        for id in ("E0","S0","S1","S2","S3"), rank in (11,14,17)
            rep = "wannier_$rank"
            t = plan(id,rep)
            @test t["configuration"]["modes"]==2
            @test t["plan"]["nz"]==18 && t["plan"]["modes"]==rank
            @test t["model"]["representation"]==t["execution_route"]["representation"]==rep
            d = t["discretization"]
            @test d["coordinates"]==18 && d["wannier_modes"]==d["states_per_period"]==rank
            @test d["bloch_phases"]==17 && d["tails"]==1
        end
        @test plan("S3","wannier_17";accelerator="wannier",prepare="thermal",
            steps=1)["iteration"]["accelerator"]=="wannier"
        @test_throws ArgumentError plan("E0","wannier_12")
        for id in ("S4","S5","M6","M6IIArea","S3IIPairs")
            @test_throws ArgumentError plan(id,"wannier_11")
        end
        card = input("S3","wannier_11")
        saved = joinpath(root,"W11")
        a = R.run_modular(card,saved)
        @test a["plan"]["modes"]==11 && a["plan"]["nz"]==18
        b = R.run_modular(card,joinpath(root,"repeat");restart=saved,from=:used)
        @test a["mode_files"]==b["mode_files"]
        @test a["kernel_witness"]==b["kernel_witness"]
        @test_throws ArgumentError R.run_modular(input("S3","wannier_14"),unused;
            restart=saved,check=true)
        S.reject(x->R.run_modular(card,unused;check=true,restart=x),saved,a) do u
            u["plan"]["modes"] = 14
        end
        S.reject(x->R.run_modular(card,unused;check=true,restart=x),saved,a) do u
            u["discretization"]["wannier_modes"] = u["configuration"]["modes"]
        end
        @test !ispath(unused)
    end
end
end
