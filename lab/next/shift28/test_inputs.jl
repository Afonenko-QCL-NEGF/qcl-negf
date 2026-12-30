using Test, TOML
include(joinpath(@__DIR__, "../../../runner/examples/13_v843_phase_inputs.jl"))
const profile = joinpath(@__DIR__, "../../../examples/v843-spectrum/phases-140K.toml")
const models = ("S3", "S4", "S5", "M6", "M7", "M8")

@testset "Профиль V843 и явный выбор алгоритма" begin
    mktempdir() do root
        # Рабочая копия профиля и относительных ссылок, как при прямом запуске генератора.
        src = joinpath(root,"examples","v843-spectrum")
        for file in ("modular-140K.toml","zero-140K.yaml","devices.yaml","dupont-v843.yaml",
                     "../../runner/examples/config/reference-2019-70k.yaml")
            dst = normpath(joinpath(src,file))
            mkpath(dirname(dst))
            cp(normpath(joinpath(dirname(profile),file)),dst)
        end
        input = joinpath(src,basename(profile))
        write_profile(c) = open(io->TOML.print(io,c),input,"w")
        c = TOML.parsefile(profile)
        for (section,key,value) in (("","phase_laa","overlap"),("S3","charge_method","metric"),
                                   ("M6","field_history",20.),("S3","thermal_steps",true),
                                   ("","balance_flux",1),("","offgrid",3.),("","phase_la",false),
                                   ("","charge_method","unsupported"),("","thermal_free",5.))
            bad = deepcopy(c)
            table = isempty(section) ? bad : bad[section]
            table[key] = value
            write_profile(bad)
            @test_throws ArgumentError V843PhaseInputs.inputs(input,joinpath(root,"bad"))
            @test !ispath(joinpath(root,"bad"))
        end
        settings = (;phase_la="overlap",charge_method="metric",balance_flux=false)
        write_profile(merge(c,Dict(string(k)=>v for (k,v) in pairs(settings))))
        for conflict in ((;phase_la="aligned"),(;charge_method="legacy"),(;balance_flux=true))
            @test_throws ArgumentError V843PhaseInputs.inputs(input,joinpath(root,"bad");conflict...)
            @test !ispath(joinpath(root,"bad"))
        end
        direct = V843PhaseInputs.inputs(input,joinpath(root,"direct"))
        explicit = V843PhaseInputs.inputs(input,joinpath(root,"explicit");settings...)
        for id in ("S3","M6")
            folder(base) = joinpath(base,id,"examples","v843-spectrum")
            index = TOML.parsefile(joinpath(folder(direct),"index.toml"))
            @test index==TOML.parsefile(joinpath(folder(explicit),"index.toml"))
            @test index["profile_sha256"]==V843PhaseInputs.digest(input)
            cards = index["cards"]
            @test cards["p01-H"]["sha256"] != cards["p01-C"]["sha256"]
            @test cards["p01-H"]["parent"]=="p01-F"
            @test cards["p01-C"]["parent"]=="p01-C0"
            for (name,stage) in cards
                file = joinpath(folder(direct),name*".toml")
                @test stage["sha256"]==V843PhaseInputs.digest(file)
                data = TOML.parsefile(file)
                @test data["series_stage"]==name
                rule = data["phase_rule"]
                @test rule["phase_la"]=="overlap" && rule["flux_steps"]==0
                if data["prepare"]=="transfer"
                    @test rule["charge_method"]=="metric" && rule["number_metric"]===true
                else
                    @test !haskey(rule,"charge_method") && !haskey(rule,"number_metric")
                end
            end
        end
    end
end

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
                    @test r["phase_rule"]["charge_method"]=="legacy"
                    @test r["phase_rule"]["phase_la"]=="aligned"
                    @test r["history"] == (startswith(id,"S") ? 16 : 20)
                    @test r["phase_rule"]["flux_steps"] == (opt && !(field in ("m01","p80")) ? 16 : 0)
                    r
                end
                @test all(==(first(cards)), cards)
            end
        end
        series = V843PhaseInputs.iv_inputs(profile,joinpath(root,"iv"))
        @test Set(readdir(series)) == Set(models)
        for id in models
            dir = joinpath(series,id,"examples","v843-spectrum")
            idx = TOML.parsefile(joinpath(dir,"index.toml"))
            base = TOML.parsefile(joinpath(dir,"expanded.toml"))
            s = idx["settings"]
            n,m,h,t = startswith(id,"S") ? (192,12,16,224) : (256,9,20,256)
            @test idx["model"]==id && !idx["preview"] && idx["series_version"]==1
            @test (s["lo_steps"],s["midpoints"],s["field_history"],s["thermal_steps"])==(n,m,h,t)
            @test (base["lo_steps"],base["energy_lo_min"],base["energy_lo_max"])==(n,-8,36)
            @test s["phase_la"]=="overlap" && s["charge_method"]=="legacy" && s["balance_flux"]
            @test Set(v["index"] for v in values(idx["cards"]))==Set((0,-1,1,27,35))
            @test length(idx["cards"])==34
            for (stage,entry) in idx["cards"]
                card = joinpath(dir,stage*".toml")
                @test V843PhaseInputs.digest(card)==entry["sha256"]
                r = TOML.parsefile(card)
                @test r["model"]==id && r["shift"]==entry["index"]*div(n,64)
                @test r["offgrid"]==3 && r["phase_rule"]["gamma_degree"]==7
                @test r["phase_rule"]["nodes"]==[(j-.5)/m-.5 for j in 1:m]
                @test r["phase_rule"]["weights"]==fill(1.0/m,m)
            end
        end
        @test_throws ArgumentError V843PhaseInputs.iv_inputs(profile,joinpath(root,"unsupported");models=["M9"])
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
