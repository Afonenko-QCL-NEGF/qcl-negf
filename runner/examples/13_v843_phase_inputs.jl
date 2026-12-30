# Только подготовка карточек. Никаких подач, решения или изменения основной меры.
module V843PhaseInputs

using SHA, TOML

digest(f) = bytes2hex(open(sha256,f))

function publish(path,card)
    ispath(path) && throw(ArgumentError("existing file $path"))
    open(io->TOML.print(io,card;sorted=true),path,"w")
    return digest(path)
end

include("../src/composition/modular_phase_reference.jl")
profile(path) = _v843_phase_profile(TOML.parsefile(path))

# Умолчание применимо только при отсутствии выбора в обоих источниках.
function option(c,key,arg,default)
    isnothing(arg) && return get(c,key,default)
    haskey(c,key) && c[key]!=arg && throw(ArgumentError("conflicting profile and argument: $key"))
    return arg
end

function inputs(path,directory; models=("S3","M6"), points=nothing, phase_la=nothing,
                preview=false, balance_flux=nothing, preview_midpoints=nothing, charge_method=nothing)
    profile_file = abspath(path)
    profile_sha = digest(profile_file)
    c = profile(profile_file)
    phase_la = option(c,"phase_la",phase_la,"aligned")
    charge_method = option(c,"charge_method",charge_method,"legacy")
    balance_flux = option(c,"balance_flux",balance_flux,true)
    points = isnothing(points) ? c["points"] : collect(points)
    # Обе меры v1 используют координатную БДД. Ранги Ванье выбирают
    # в обычной карточке modular. Внутри семейства меняются только каналы.
    allowed = preview === true ? _V843_PREVIEW_MODELS : _V843_IV_MODELS
    isnothing(preview_midpoints) || (preview===true && preview_midpoints isa Int &&
        preview_midpoints in (2,3,4)) || throw(ArgumentError("expected 2, 3 or 4 preview midpoints"))
    !isempty(models) && allunique(models) && all(id->id in allowed,models) &&
        allunique(points) && 0 in points && all(i->i isa Int && -1<=i<=136, points) &&
        _v843_phase_methods(phase_la,charge_method) && preview isa Bool && balance_flux isa Bool ||
        throw(ArgumentError("invalid V843 series"))
    src = dirname(profile_file)
    root = abspath(directory)
    (ispath(root) || islink(root)) && throw(ArgumentError("expected a new directory"))
    base = TOML.parsefile(joinpath(src,c["base"]))
    _v843_phase_base(base,64;expanded=false)
    for id in models
        m = preview ? Dict("midpoints"=>something(preview_midpoints,2),"lo_steps"=>64,"thermal_steps"=>224,
                          "field_history"=>startswith(id,"S") ? 16 : 20) : c[_v843_phase_family(id)]
        target = joinpath(root,id,"examples","v843-spectrum")
        mkpath(target)
        cp(profile_file,joinpath(target,"profile.toml");follow_symlinks=true)
        digest(joinpath(target,"profile.toml"))==profile_sha ||
            throw(ArgumentError("changed V843 profile during copy"))
        for k in ("zero-140K.yaml","devices.yaml","dupont-v843.yaml",
                  "../../runner/examples/config/reference-2019-70k.yaml")
            dest = normpath(joinpath(target,k))
            mkpath(dirname(dest))
            cp(normpath(joinpath(src,k)),dest)
        end
        en = merge(base,Dict("lo_steps"=>m["lo_steps"],"energy_lo_max"=>c["energy_lo_max"]))
        background = publish(joinpath(target,"expanded.toml"),en)
        a = m["midpoints"]
        index = Dict{String,Any}()
        function card(name,i,mode,steps,n;parent="",from="fresh",swap=false,repeat=false)
            shift = i*div(m["lo_steps"],64)
            transfer = mode=="transfer"
            flux = balance_flux && transfer && 0<shift<=m["lo_steps"] ? c["positive_flux_steps"] : 0
            rule = _v843_phase_rule(a,phase_la,charge_method,steps,transfer,flux,swap)
            r = Dict{String,Any}("schema"=>"qcl-modular-phase-input/v1","base"=>"expanded.toml",
                "series_stage"=>name,"phase_rule"=>rule,"model"=>id,"backend"=>"band","dispersion"=>"causal",
                "phases"=>17,"tails"=>0,"accelerator"=>"diagonal","la_sampling"=>"resolved",
                "offgrid"=>c["offgrid"],"shift"=>shift,"check_pairs"=>true,"prepare"=>mode,
                "steps"=>steps,"blend"=>.5,"history"=>(transfer ? m["field_history"] : c["thermal_history"]),
                "free"=>n,"save_free"=>true)
            startswith(id,"S") && (r["representation"]="bdd_coordinates")
            h = publish(joinpath(target,name*".toml"),r)
            index[name] = Dict("sha256"=>h,"index"=>i,"mV"=>i*c["unit_mV"],"shift"=>shift,
                "parent"=>parent,"from"=>from,"repeat"=>repeat)
        end
        card("Z",0,"thermal",m["thermal_steps"],c["thermal_free"])
        card("Zr",0,"none",0,1;parent="Z",from="used",repeat=true)
        for i in points
            iszero(i) && continue
            prefix = (i<0 ? "m" : "p")*lpad(string(abs(i)),2,'0')*"-"
            f = prefix*"F"
            card(f,i,"none",0,1;parent="Z")
            # Это отдельные диагностики первого переноса. При подготовке H
            # и C исходной парой по-прежнему служит F.used.
            card(prefix*"Fr",i,"none",0,1;parent=f,from="used",repeat=true)
            card(prefix*"D2",i,"none",0,2;parent=f)
            card(prefix*"C0",i,"none",0,1;parent=f,from="used",swap=true)
            for start in ("H","C")
                parent = start=="H" ? f : prefix*"C0"
                k = prefix*start
                card(k,i,"transfer",c["transfer_steps"],c["field_free"];parent,from="used")
                card(k*"r",i,"none",0,1;parent=k,from="used",repeat=true)
            end
        end
        digest(profile_file)==profile_sha || throw(ArgumentError("changed V843 profile"))
        settings = Dict("phase_la"=>phase_la,"charge_method"=>charge_method,"balance_flux"=>balance_flux,
            "positive_flux_steps"=>c["positive_flux_steps"],"transfer_steps"=>c["transfer_steps"],
            "thermal_history"=>c["thermal_history"],"thermal_steps"=>m["thermal_steps"],
            "field_history"=>m["field_history"],"midpoints"=>a,"lo_steps"=>m["lo_steps"])
        record = Dict("schema"=>"qcl-v843-phase-cards/v1","series_version"=>1,
            "model"=>id,"preview"=>preview,"settings"=>settings,
            "profile_sha256"=>profile_sha,"base_sha256"=>background,"cards"=>index)
        publish(joinpath(target,"index.toml"),record)
    end
    return root
end

"""
    iv_inputs(path, directory; models, points)

Диагностические ВАХ V843 при 140 К. По умолчанию шесть моделей и пять
точек профиля. У S4/S5 и M7/M8 оси семейства ещё требуют проверки.
"""
function iv_inputs(path,directory; models=_V843_IV_MODELS, points=nothing)
    return inputs(path,directory;models,points,preview=false,phase_la="overlap",
                  charge_method="legacy",balance_flux=true)
end

if abspath(PROGRAM_FILE)==@__FILE__
    iv = length(ARGS)==3 && first(ARGS)=="--iv"
    iv || (length(ARGS)==2 && !startswith(first(ARGS),"--")) ||
        error("usage: 13_v843_phase_inputs.jl [--iv] PROFILE.toml NEW_DIRECTORY")
    println(iv ? iv_inputs(ARGS[2],ARGS[3]) : inputs(ARGS...))
end

end
