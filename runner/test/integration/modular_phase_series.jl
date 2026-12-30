module ModularPhaseSeriesTests
using Test, TOML
import QCLNEGFRunner as R
include("../../examples/13_v843_phase_inputs.jl")
const V = V843PhaseInputs
const profile = normpath(joinpath(@__DIR__,"../../../examples/v843-spectrum/phases-140K.toml"))

stamp(index) = Dict(k=>index[k] for k in ("profile_sha256","preview","settings"))

@testset "V843 · оси именованного профиля не заменяют друг друга" begin
    src = TOML.parsefile(profile)
    @test_throws ArgumentError V._v843_phase_profile(merge(src,Dict("charge_method"=>"invalid")))
    @test_throws ArgumentError V._v843_phase_profile(
        merge(src,Dict("phase_la"=>"overlap","charge_method"=>"krylov")))
    for (id,n,m) in (("S3",256,9),("M6",192,12),("S3",64,36))
        bad = deepcopy(src)
        bad[id]["lo_steps"],bad[id]["midpoints"] = n,m
        @test n*bad["offgrid"]*m==6912
        @test_throws ArgumentError V._v843_phase_profile(bad)
    end
    base = TOML.parsefile(joinpath(dirname(profile),src["base"]))
    fine = merge(base,Dict("lo_steps"=>192,"energy_lo_max"=>36))
    for (key,value) in ("cells"=>[2,1,1,1,1,2,1,2],"bdd_periods"=>7,"phase"=>.5,
            "energy_lo_min"=>-6,"energy_lo_max"=>20,"la_nangle"=>8,"la_order"=>8,
            "la_vertex"=>"point","la_phase_limit"=>16.,"seed_meV"=>.25,
            "angles"=>32,"la_cutoff_meV"=>12.,"gauss_edges"=>[0.,.1,.2,.3,1.],
            "kmax_nm_inv"=>.5,"gauss_orders"=>[1,2,1,1])
        @test_throws ArgumentError R._v843_phase_base(merge(fine,Dict(key=>value)),192;expanded=true)
    end
    more = merge(fine,Dict("rings"=>16,"gauss_orders"=>fill(4,4),"la_nangle"=>64,"la_phase_limit"=>4.))
    @test isnothing(R._v843_phase_base(more,192;expanded=true))
    # Вне именованной серии более широкая полоса или более частые узлы разрешены.
    p = Dict{String,Any}("device"=>"dupont-v843","lattice_K"=>140.,"lo_K"=>140.)
    rule = Dict{String,Any}("nodes"=>zeros(12),"gamma_degree"=>7)
    op = Dict{String,Any}("rule"=>rule,"offgrid"=>3,"la_sampling"=>"resolved")
    t = Dict{String,Any}("passport"=>p,"configuration"=>more,"request"=>Dict("model"=>"S3"),"operator"=>op)
    more["energy_lo_max"] = 44
    more["lo_steps"] = 384
    @test_logs R._phase_diagnostic_measure(t)
    rule["nodes"] = zeros(6)
    @test_logs (:warn,r"V843 S3") R._phase_diagnostic_measure(t)
    rule["nodes"] = zeros(12)
    more["energy_lo_max"] = 20
    @test_logs (:warn,r"V843 S3") R._phase_diagnostic_measure(t)
    p["lattice_K"] = 50.
    @test_logs R._phase_diagnostic_measure(t)
end

@testset "V843 · сверка трёх подписанных входов и расширение списка полей" begin
    mktempdir() do root
        folder = V.inputs(profile,joinpath(root,"cards");points=[0])
        extension = V.inputs(profile,joinpath(root,"extended");points=[0,1,35])
        for id in ("S3","M6")
            dir = joinpath(folder,id,"examples/v843-spectrum")
            file(k) = joinpath(dir,k*".toml")
            data(k) = TOML.parsefile(file(k))
            function replace_card(k,v)
                open(io->TOML.print(io,v;sorted=true),file(k),"w")
                return V.digest(file(k))
            end
            z = file("Z")
            spec() = R._phase_series(z,R._modular_request(z;phase_card=true))
            index = data("index")
            @test index["series_version"]===1 && spec().stamp==stamp(index)
            # Контроль ресурсов напрямую из _phase_admission остаётся
            # возможным и не выдаёт отметки проверки родителя.
            raw = R._modular_request(z;phase_card=true)
            req = (;raw...,series=spec().stamp)
            layers = [0.,4.4,10.65,11.74,18.39,20.67,29.15,30.06,36.16]
            passport = Dict{String,Any}("lo_steps"=>raw.input.cfg["lo_steps"],
                "device"=>"dupont-v843","lattice_K"=>140.,"lo_K"=>140.,"lo_meV"=>36.7,
                "spin"=>2,"sheet_cm2"=>3.25e10,"donor_center_nm"=>2.2,
                "error_nm"=>0.,"tolerance_nm"=>1.e-13,"voltage_per_period_V"=>0.,"E0_eV"=>1.,
                "interfaces_nm"=>layers[1:8],
                "faces_nm"=>[0.,4.4,7.,10.65,11.74,18.39,20.67,25.,29.15,30.06,33.,36.16])
            t = Dict{String,Any}("request"=>raw.r,"passport"=>passport,
                "configuration"=>raw.input.cfg,"shift"=>0,"voltage"=>0.)
            @test isnothing(R._phase_series_plan(t,raw)) && !haskey(t,"series")
            @test isnothing(R._phase_series_plan(t,req)) && t["series"]==stamp(index)
            @test isnothing(R._phase_series_unchanged(req,nothing,:fresh,nothing))
            @test isnothing(R._phase_series_unchanged(raw,nothing,:fresh,nothing))
            @test_throws ArgumentError R._phase_series_unchanged(
                (;req...,series=merge(req.series,Dict("preview"=>true))),nothing,:fresh,nothing)
            parent = Dict("series"=>stamp(index),"request"=>data("Z"),
                "input_sha256"=>V.digest(z),"checks"=>collect(1:5))
            prior = mkpath(joinpath(root,id))
            child = joinpath(extension,id,"examples/v843-spectrum","p01-F.toml")
            function check_parent(t)
                f = joinpath(prior,"summary.toml")
                open(io->TOML.print(io,t),f,"w")
                return R._phase_series_restart(child,R._modular_request(child;phase_card=true),
                    (prior,V.digest(f)),:fresh,nothing)
            end
            @test isnothing(check_parent(parent))
            restart = (prior,V.digest(joinpath(prior,"summary.toml")))
            next = (;R._modular_request(child;phase_card=true)...,series=req.series)
            @test isnothing(R._phase_series_unchanged(next,restart,:fresh,nothing))
            parent_file = joinpath(dirname(child),"Z.toml")
            original = read(parent_file)
            open(io->println(io,"# changed during execution"),parent_file,"a")
            @test_throws ArgumentError R._phase_series_unchanged(next,restart,:fresh,nothing)
            write(parent_file,original)
            for change in (x->delete!(x,"series"),x->x["series"]["profile_sha256"]="0"^64,
                    x->x["series"]["preview"]=true,x->x["series"]["settings"]["thermal_history"]=2)
                bad = deepcopy(parent)
                change(bad)
                @test_throws ArgumentError check_parent(bad)
            end
            replace_card("index",delete!(deepcopy(index),"series_version"))
            @test_throws ArgumentError spec()
            # Подменяющий пересчитывает все подписи. Проверка только
            # SHA-256 пропустила бы и узкое окно, и чужую пару шагов.
            b,c,r = data("expanded"),data("profile"),data("Z")
            replacement = deepcopy(index)
            replacement["cards"]["Z"]["sha256"] = replace_card("Z",merge(r,Dict("seed_factor"=>.5)))
            replace_card("index",replacement)
            @test_throws ArgumentError spec()
            replacement["cards"]["Z"]["sha256"] = replace_card("Z",r)
            replacement["base_sha256"] = replace_card("expanded",merge(b,Dict("energy_lo_max"=>20)))
            replace_card("index",replacement)
            @test_throws ArgumentError spec()
            n,m = id=="S3" ? (256,9) : (192,12)
            for section in (c[id],replacement["settings"])
                section["lo_steps"],section["midpoints"] = n,m
            end
            b["lo_steps"] = n
            r["phase_rule"]["nodes"] = [(j-.5)/m-.5 for j in 1:m]
            r["phase_rule"]["weights"] = fill(1.0/m,m)
            replacement["base_sha256"] = replace_card("expanded",b)
            replacement["profile_sha256"] = replace_card("profile",c)
            replacement["cards"]["Z"]["sha256"] = replace_card("Z",r)
            replace_card("index",replacement)
            @test_throws ArgumentError spec()
        end
    end
end

@testset "Явные контроли примеси на обзорной мере" begin
    mktempdir() do root
        models = ("S3IIAngle","S3IIArea","S3IIPairs","M6IIAngle","M6IIArea","M6IIPairs")
        folder = V.inputs(profile,joinpath(root,"preview");models=("S3","M6",models...),preview=true,points=[0])
        path(id,k) = joinpath(folder,id,"examples/v843-spectrum",k*".toml")
        # Как и у исходной серии, проверяем только происхождение родителя.
        function parent(id)
            input = path(id,"Z")
            r = TOML.parsefile(input)
            summary = Dict("request"=>r,"input_sha256"=>V.digest(input),"checks"=>collect(1:r["free"]),
                "series"=>stamp(TOML.parsefile(path(id,"index"))))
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
        folder = V.iv_inputs(profile,joinpath(root,"cards"))
        for model in ("S3","S4","S5","M6","M7","M8")
            dir = joinpath(folder,model,"examples/v843-spectrum")
            path(k) = joinpath(dir,k*".toml")
            request(k) = R._modular_request(path(k);phase_card=true)
            index = TOML.parsefile(path("index"))
            entries = index["cards"]
            expected = Set([:acoustic,:LO,:impurity])
            model in ("S4","S5","M7","M8") && push!(expected,:alloy)
            model in ("S5","M8") && push!(expected,:IFR)
            @test Set(R._modular_diagonal_channels(request("Z").model))==expected
            @test R._modular_expected_groups(request("Z").model,"LO",4)==
                (startswith(model,"S") ? [1,1,1,1] : [1,1,2,2])
            # Минимальная сводка для проверки цепочки. Физические массивы
            # и допуски независимо проверяет _phase_parent перед решением.
            function source(k)
                name = joinpath(root,model,k)
                mkpath(name)
                entry = entries[k]
                t = Dict{String,Any}("request"=>TOML.parsefile(path(k)),"series"=>stamp(index),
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
            if model in ("S4","S5","M7","M8")
                other = joinpath(root,startswith(model,"S") ? "S3" : "M6","Z")
                @test_throws ArgumentError guard("Zr",(other,V.digest(joinpath(other,"summary.toml"))),:used,:last)
            end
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
            for (key,value) in (("transfer_steps",77),("phase_la","aligned"),("balance_flux",false),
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
            # Допустимые в явной диагностике опции не должны менять
            # именованную подготовку даже после обновления подписи.
            transfer = read(path(stage))
            for (key,value) in ("number_transfer"=>"odds","spaced_history"=>true,
                    "regularize"=>false,"real_history"=>false,"reduce_la"=>false,
                    "grouped_free_la"=>false,"number_metric"=>false,"reuse_pairs"=>true)
                edited = TOML.parse(String(copy(transfer)))
                edited["phase_rule"][key] = value
                @test !isnothing(R._modular_phase_settings(edited))
                open(io->TOML.print(io,edited),path(stage),"w")
                changed = deepcopy(index)
                changed["cards"][stage]["sha256"] = V.digest(path(stage))
                open(io->TOML.print(io,changed),path("index"),"w")
                @test_throws ArgumentError guard(stage,c,:used)
            end
            write(path(stage),transfer)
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
