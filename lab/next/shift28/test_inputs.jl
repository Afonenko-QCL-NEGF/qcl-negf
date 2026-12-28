using Test, TOML
include(joinpath(@__DIR__, "../../../runner/examples/13_v843_phase_inputs.jl"))
const profile = joinpath(@__DIR__, "../../../examples/v843-spectrum/phases-140K.toml")
const models = ("S3", "S4", "S5", "M6", "M7", "M8")

@testset "V843 · сравнение каналов в S и M" begin
    mktempdir() do root
        for opt in (true, false)
            base = V843PhaseInputs.inputs(profile, joinpath(root, string(opt));
                models, points=[0,-1,1,27,35,64,80], preview=true, balance_flux=opt)
            for family in (models[1:3], models[4:6]), field in ("m01","p01","p27","p35","p64","p80"),
                    start in ("H","C")
                cards = map(family) do id
                    path = joinpath(base, id, "examples", "v843-spectrum", field*"-"*start*".toml")
                    r = TOML.parsefile(path)
                    @test pop!(r,"model") == id
                    @test get(r,"representation","bdd_coordinates") == "bdd_coordinates"
                    @test r["history"] == (startswith(id,"S") ? 16 : 20)
                    @test r["phase_rule"]["flux_steps"] == (opt && !(field in ("m01","p80")) ? 16 : 0)
                    r
                end
                @test all(==(first(cards)), cards)
            end
        end
        for id in ("S4","S5","M7","M8")
            @test_throws ArgumentError V843PhaseInputs.inputs(profile, joinpath(root,id); models=[id])
        end
    end
end

@testset "Независимые нули на двух дополнительных мерах и трёх правилах II" begin
    mktempdir() do root
        for n in (2,3,4)
            ids = ("S3","S3IIArea","S3IIPairs")
            base = V843PhaseInputs.inputs(profile,joinpath(root,string(n));
                models=ids,points=[0,38],preview=true,preview_midpoints=n)
            for id in ids, stage in ("Z","p38-H","p38-C","p38-Hr","p38-Cr")
                data = TOML.parsefile(joinpath(base,id,"examples","v843-spectrum",stage*".toml"))
                @test data["model"]==id
                @test data["phase_rule"]["nodes"]==[(j-.5)/n-.5 for j in 1:n]
                @test data["phase_rule"]["weights"]==fill(1/n,n)
                @test data["phase_rule"]["transfer"]=="resolved"
            end
        end
        for n in (true,0,1,5,3.0)
            @test_throws ArgumentError V843PhaseInputs.inputs(profile,joinpath(root,"bad");preview=true,preview_midpoints=n)
        end
        @test_throws ArgumentError V843PhaseInputs.inputs(profile,joinpath(root,"bad");preview_midpoints=2)
    end
end
