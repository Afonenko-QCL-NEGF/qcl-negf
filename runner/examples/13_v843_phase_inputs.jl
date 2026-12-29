# Только подготовка карточек. Никаких подач, решения или изменения основной меры.
module V843PhaseInputs

using SHA, TOML

digest(f) = bytes2hex(open(sha256,f))

function publish(path,card)
    ispath(path) && throw(ArgumentError("existing file $path"))
    open(io->TOML.print(io,card;sorted=true),path,"w")
    return digest(path)
end

function profile_keys(c,section,required,optional=())
    c isa AbstractDict || throw(ArgumentError("expected a table for $section"))
    for k in keys(c)
        k in required || k in optional || throw(ArgumentError("unknown $section key: $k"))
    end
    for k in required
        haskey(c,k) || throw(ArgumentError("missing $section key: $k"))
    end
end

function profile(path)
    c = TOML.parsefile(path)
    counts = ("energy_lo_min","energy_lo_max","offgrid","gamma_degree","thermal_history",
              "thermal_free","transfer_steps","field_free","positive_flux_steps")
    profile_keys(c,"profile",("schema","base","points","unit_mV","exchange","S3","M6",counts...),
                 ("phase_la","charge_method","balance_flux"))
    all(k->c[k] isa Int,counts) && c["thermal_history"] in 2:24 &&
        c["schema"]=="qcl-v843-phase-profile/v1" && c["base"]=="modular-140K.toml" &&
        c["points"]==[0,-1,1,27,35] && all(x->x isa Int,c["points"]) &&
        c["unit_mV"]==0.5734375 && (c["energy_lo_min"],c["energy_lo_max"])==(-8,36) &&
        c["offgrid"]==3 && c["gamma_degree"]==7 && c["exchange"]==.01 &&
        c["thermal_free"]==5 && c["field_free"]==8 &&
        0<c["positive_flux_steps"]<c["transfer_steps"]<=1050-c["field_free"]-2 ||
        throw(ArgumentError("inconsistent diagnostic profile"))
    get(c,"phase_la","") isa String && get(c,"charge_method","") isa String &&
        get(c,"balance_flux",true) isa Bool || throw(ArgumentError("invalid profile options"))
    for id in ("S3","M6")
        m = c[id]
        profile_keys(m,id,("lo_steps","midpoints","thermal_steps","field_history"))
        all(x->x isa Int && x>0,values(m)) &&
            big(m["lo_steps"])*c["offgrid"]*m["midpoints"]==6912 && m["lo_steps"]%64==0 &&
            m["thermal_steps"] in 1:1045 &&
            m["field_history"] in 2:24 || throw(ArgumentError("invalid measure or budget for $id"))
    end
    return c
end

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
    # в обычной карточке modular. Для уточнённой меры есть два профиля.
    allowed = preview === true ? ("S3","S4","S5","M6","M7","M8",
        "S3IIAngle","S3IIArea","S3IIPairs","M6IIAngle","M6IIArea","M6IIPairs") : ("S3","M6")
    isnothing(preview_midpoints) || (preview===true && preview_midpoints isa Int &&
        preview_midpoints in (2,3,4)) || throw(ArgumentError("expected 2, 3 or 4 preview midpoints"))
    !isempty(models) && allunique(models) && all(id->id in allowed,models) &&
        allunique(points) && 0 in points && all(i->i isa Int && -1<=i<=136, points) &&
        phase_la in ("aligned","overlap") && preview isa Bool && balance_flux isa Bool &&
        charge_method in ("legacy","anderson","metric","constrained","krylov","drift_krylov","filling") &&
        (phase_la=="aligned" || !(charge_method in ("krylov","drift_krylov","filling"))) ||
        throw(ArgumentError("invalid V843 series"))
    src = dirname(profile_file)
    root = abspath(directory)
    (ispath(root) || islink(root)) && throw(ArgumentError("expected a new directory"))
    base = TOML.parsefile(joinpath(src,c["base"]))
    base["bdd_coordinates"] && base["rank"]==sum(base["cells"])==11 &&
        base["study"]=="zero-140K.yaml" && base["lo_steps"]==64 && base["eta_meV"]==0 &&
        base["bdd_periods"]==9 && base["energy_lo_min"]==c["energy_lo_min"] ||
        throw(ArgumentError("expected the V843 BDD input"))
    for id in models
        m = preview ? Dict("midpoints"=>something(preview_midpoints,2),"lo_steps"=>64,"thermal_steps"=>224,
                          "field_history"=>startswith(id,"S") ? 16 : 20) : c[id]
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
        nodes = [(j-.5)/a-.5 for j in 1:a]
        weights = fill(1.0/a,a)
        index = Dict{String,Any}()
        function card(name,i,mode,steps,n;parent="",from="fresh",swap=false,repeat=false)
            shift = i*div(m["lo_steps"],64)
            transfer = mode=="transfer"
            flux = balance_flux && transfer && 0<shift<=m["lo_steps"] ? c["positive_flux_steps"] : 0
            rule = Dict{String,Any}("nodes"=>nodes,"weights"=>weights,
                "transfer"=>"resolved","phase_la"=>phase_la,"gamma_degree"=>c["gamma_degree"],
                "real_history"=>steps>0,"regularize"=>transfer,"flux_steps"=>flux,
                "reduce_la"=>steps>0,"grouped_free_la"=>true)
            swap && (rule["exchange"]=c["exchange"])
            if transfer
                rule["charge_method"] = charge_method
                charge_method=="metric" && (rule["number_metric"]=true)
            end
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
        record = Dict("schema"=>"qcl-v843-phase-cards/v1","model"=>id,"preview"=>preview,"settings"=>settings,
            "profile_sha256"=>profile_sha,"base_sha256"=>background,"cards"=>index)
        publish(joinpath(target,"index.toml"),record)
    end
    return root
end

if abspath(PROGRAM_FILE)==@__FILE__
    length(ARGS)==2 || error("usage: 13_v843_phase_inputs.jl PROFILE.toml NEW_DIRECTORY")
    println(inputs(ARGS...))
end

end
