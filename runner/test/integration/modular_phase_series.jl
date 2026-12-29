module ModularPhaseSeriesTests
using Test, TOML
import QCLNEGFRunner as R
include("../../examples/13_v843_phase_inputs.jl")
const V = V843PhaseInputs
const profile = normpath(joinpath(@__DIR__,"../../../examples/v843-spectrum/phases-140K.toml"))

@testset "Явные контроли примеси на обзорной мере" begin
    mktempdir() do root
        models = ("S3IIAngle","S3IIArea","S3IIPairs","M6IIAngle","M6IIArea","M6IIPairs")
        folder = V.inputs(profile,joinpath(root,"preview");models=("S3","M6",models...),preview=true,points=[0])
        path(id,k) = joinpath(folder,id,"examples/v843-spectrum",k*".toml")
        # Как и у исходной серии, проверяем только происхождение родителя.
        function parent(id)
            input = path(id,"Z")
            r = TOML.parsefile(input)
            summary = Dict("request"=>r,"input_sha256"=>V.digest(input),"checks"=>collect(1:r["free"]))
            dir = mkpath(joinpath(root,id))
            return (dir,V.publish(joinpath(dir,"summary.toml"),summary))
        end
        prior = Dict(id=>parent(id) for id in ("S3","M6",models...))
        for id in models
            @test_throws ArgumentError V.inputs(profile,joinpath(root,"fine",id);models=(id,))
            card = path(id,"Z")
            req = R._modular_request(card;phase_card=true)
            @test req.model.id===Symbol(id)
            @test req.model.representation===:bdd_coordinates
            @test R._phase_series(card,req).plan["preview"]
            @test R._modular_expected_groups(req.model,"LO",4)==
                (startswith(id,"S") ? [1,1,1,1] : [1,1,2,2])
            @test R._modular_expected_groups(req.model,"acoustic",4)==[1,1,1,1]
            @test R._modular_expected_groups(req.model,"impurity",4)==
                (endswith(id,"Pairs") ? [1,2,3,4] : [1,1,1,1])
            repeat = path(id,"Zr")
            child = R._modular_request(repeat;phase_card=true)
            @test isnothing(R._phase_series_restart(repeat,child,prior[id],:used,:last))
            for other in keys(prior)
                id==other && continue
                @test_throws ArgumentError R._phase_series_restart(repeat,child,prior[other],:used,:last)
            end
        end
        # Ранги Ванье доступны в обычном modular. Смена представления
        # не превращает фазовую карточку в такой расчёт.
        for rank in (11,14,17)
            r = TOML.parsefile(path("S3","Z"))
            r["representation"] = "wannier_$rank"
            card = path("S3","W$rank")
            V.publish(card,r)
            @test_throws "incompatible modular geometry" R._modular_request(card;phase_card=true)
        end
    end
end

@testset "V843 · подпись этапа и родитель до расчёта" begin
    mktempdir() do root
        folder = V.inputs(profile,joinpath(root,"cards"))
        for model in ("S3","M6")
            dir = joinpath(folder,model,"examples/v843-spectrum")
            path(k) = joinpath(dir,k*".toml")
            request(k) = R._modular_request(path(k);phase_card=true)
            index = TOML.parsefile(path("index"))
            entries = index["cards"]
            # Минимальная сводка для проверки цепочки. Физические массивы
            # и допуски независимо проверяет _phase_parent перед решением.
            function source(k)
                name = joinpath(root,model,k)
                mkpath(name)
                entry = entries[k]
                t = Dict{String,Any}("request"=>TOML.parsefile(path(k)),
                    "input_sha256"=>entry["sha256"],"checks"=>collect(1:TOML.parsefile(path(k))["free"]))
                isempty(entry["parent"]) || (t["restart_mode"]=entry["from"])
                endswith(k,"-C0") && (t["exchange"]=Dict("fraction"=>.01))
                file = joinpath(name,"summary.toml")
                isfile(file) || V.publish(file,t)
                return (name,V.digest(file))
            end
            for (k,v) in entries
                prior = v["parent"]=="" ? nothing : source(v["parent"])
                @test isnothing(R._phase_series_restart(path(k),request(k),prior,
                    Symbol(v["from"]),v["repeat"] ? :last : nothing))
            end
            guard(k,p,m,replay=nothing) = R._phase_series_restart(path(k),request(k),p,m,replay)
            f,c = source("p01-F"),source("p01-C0")
            @test_throws ArgumentError guard("Z",f,:fresh)
            @test_throws ArgumentError guard("p01-H",c,:used)
            @test_throws ArgumentError guard("p01-C",f,:used)
            @test_throws ArgumentError guard("p01-H",f,:fresh)
            @test_throws ArgumentError guard("p01-Hr",source("p01-H"),:used)
            @test_throws ArgumentError guard("p01-Fr",f,:used,[(f...,2)])
            out = joinpath(root,"unexpected")
            @test_throws ArgumentError R.run_modular_phase_card(path("p01-H"),out;check=true)
            @test_throws ArgumentError R.run_modular_phase_card(path("p01-C"),out;restart=f,from=:used)
            @test !ispath(out)
            stage = "p01-C"
            orig = read(path("index"),String)
            @test index["preview"]===false
            open(io->TOML.print(io,merge(index,Dict("preview"=>true))),path("index"),"w")
            @test_throws ArgumentError guard(stage,c,:used)
            for (key,value) in (("transfer_steps",77),("phase_la","overlap"),("balance_flux",false),
                                ("field_history",2),("charge_method","metric"),("thermal_history",true))
                changed = deepcopy(index)
                changed["settings"][key] = value
                open(io->TOML.print(io,changed),path("index"),"w")
                @test_throws ArgumentError guard(stage,c,:used)
            end
            for (key,value) in (("index",-1),("mV",1.0),("shift",0),("repeat",true),
                                ("parent","p01-F"),("from","fresh"),("sha256","bad"))
                broken = deepcopy(index)
                broken["cards"][stage][key] = value
                open(io->TOML.print(io,broken),path("index"),"w")
                @test_throws ArgumentError guard(stage,c,:used)
            end
            write(path("index"),orig)
            saved = read(path("profile"))
            write(path("profile"),"")
            @test_throws ArgumentError guard(stage,c,:used)
            write(path("profile"),saved)
            cp(path(stage),path("unlisted"))
            @test_throws ArgumentError guard("unlisted",c,:used)
            no_role = TOML.parsefile(path(stage))
            delete!(no_role,"series_stage")
            open(io->TOML.print(io,no_role),path(stage),"w")
            @test_throws ArgumentError guard(stage,c,:used)
            mv(path("index"),path("moved"))
            @test_throws ArgumentError guard("p01-H",f,:used)
        end
    end
end
end
