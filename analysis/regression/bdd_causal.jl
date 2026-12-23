# При каждой сетке подстановки строится собственное правило, исходная
# сетка БДД одна. В отчёте --check нет выгрузки матриц.
function check_causal(card,source,base)
    for (prefix,method) in (("m","linear"),("h","hermite5")), m in (1,2,4)
        out = joinpath(base,"$prefix$m")
        options = ["--subdivisions",string(m),"--interpolation",method]
        args = ["equilibrium-causal",card,source,out,options...]
        open(out*".toml","w") do io
            redirect_stdout(io) do
                iszero(Runner.main([args...,"--check","true"])) || error("causal plan")
            end
        end
        @assert !ispath(out)
        m==2 || continue
        iszero(Runner.main(args)) || error("causal neutral")
        next = out*"-free"
        iszero(Runner.main(["equilibrium-causal",card,source,next,options...,
            "--restart",out,"--mode","free"])) || error("causal free")
        plan = TOML.parsefile(out*".toml")
        initial = TOML.parsefile(joinpath(out,"summary.toml"))
        free = TOML.parsefile(joinpath(next,"summary.toml"))
        for k in ("required_memory_bytes","required_disk_bytes","field_storage")
            @assert plan["environment"][k]==initial["environment"][k]==free["environment"][k]
        end
        @assert initial["causal"]["interpolation"]==free["causal"]["interpolation"]==method
        @assert initial["metrics"]["roots"]>0 && free["metrics"]["roots"]==0
        @assert initial["fresh_mu"]==free["used_mu"]
        for key in ("n","p","U")
            @assert initial["mode_files"]["bdd_fresh_"*key]==free["mode_files"]["bdd_used_"*key]
        end
        other = method=="linear" ? :hermite5 : :linear
        rejected = try
            Runner.causal_equilibrium_step(card,source,out*"-invalid";subdivisions=m,mode=:free,
                interpolation=other,restart=out,check=true)
            false
        catch err
            err isa ArgumentError && occursin("incompatible BDD causal restart",sprint(showerror,err))
        end
        @assert rejected && !ispath(out*"-invalid")
        flush(stdout)
    end
    state(name) = TOML.parsefile(joinpath(base,name,"summary.toml"))["mode_files"]
    @assert state("m2")==state("h2")
    a,b = state("m2-free"),state("h2-free")
    for k in ("n","p","U")
        @assert a["bdd_used_"*k]==b["bdd_used_"*k]
    end
    @assert a["bdd_used_r"]!=b["bdd_used_r"] && a["bdd_used_h"]!=b["bdd_used_h"]
    check_area(card,source,base,"a2",String[])
    center=joinpath(base,"c2")
    iszero(Runner.main(["equilibrium-causal",card,source,center,"--subdivisions","2",
        "--interpolation","hermite5","--limiter","continuous"])) || error("continuous centre")
    @assert state("h2")==state("c2")
    check_area(card,source,base,"u2",["--area-rule","midpoint","--area-stencil","7","--limiter","continuous"])
end

function check_area(card,source,base,name,options)
    centre,area,free = (joinpath(base,step) for step in (isempty(options) ? "h2" : "c2",name,name*"-free"))
    common = ["--subdivisions","2","--interpolation","hermite5","--area-order","2",options...]
    cases = [(area,centre,"neutral"),(free,area,"free")]
    if !isempty(options)
        push!(cases,(area*"-mix",area,"neutral"),(area*"-resume",area*"-mix","free"),
            (area*"-double",area,"neutral"),(area*"-next",area*"-double","free"),
            (area*"-plain",area,"neutral"),(area*"-history",area,"neutral"),
            (area*"-direct",area*"-history","free"))
    end
    for (out,prior,mode) in cases
        args = ["equilibrium-causal",card,source,out,common...,"--restart",prior,"--mode",mode]
        order=out in (area*"-double",area*"-next") ? 4 : 2
        args[findfirst(==("--area-order"),args)+1]=string(order)
        out==area*"-double" && append!(args,["--area-refine","true"])
        out==area*"-mix" && append!(args,["--width-mix","0.5","--thermal-scattering","real"])
        if out in (area*"-plain",area*"-history")
            append!(args,["--prepare-steps","3","--prepare-history",out==area*"-plain" ? "0" : "3"])
        end
        open(out*".toml","w") do io
            redirect_stdout(io) do
                iszero(Runner.main([args...,"--check","true"])) || error("area plan")
            end
        end
        @assert !ispath(out)
        iszero(Runner.main(args)) || error("area step")
        plan = TOML.parsefile(out*".toml")
        result = TOML.parsefile(joinpath(out,"summary.toml"))
        @assert get(result["causal"],"thermal_scattering","direct")==(out==area*"-mix" ? "real" : "direct")
        @assert get(result["causal"],"width_mix",1.)==(out==area*"-mix" ? .5 : 1.)
        @assert get(result["causal"],"area_refine",false)==(out==area*"-double")
        @assert result["nodes"]==plan["nodes"] && length(result["nodes"])==2order
        @assert result["causal"]==plan["causal"] && result["causal"]["area_order"]==order
        @assert get(result["causal"],"area_rule","gauss")==(isempty(options) ? "gauss" : "midpoint")
        @assert get(result["causal"],"area_stencil",5)==(isempty(options) ? 5 : 7)
        @assert result["environment"]["field_storage"]==plan["environment"]["field_storage"]
        @assert !haskey(plan,"preparation")
        @assert haskey(result,"preparation")==(out in (area*"-plain",area*"-history"))
        if haskey(result,"preparation")
            @assert length(result["preparation"]["log"])==3
            @assert result["causal"]["prepare_history"]==(out==area*"-plain" ? 0 : 3)
            @assert haskey(result["mode_files"],"bdd_width")
            @assert first(result["preparation"]["log"])["c"]==[1.]
        end
        @assert result["metrics"]["roots"]>0 ? mode=="neutral" : mode=="free"
        if mode=="free"
            old = TOML.parsefile(joinpath(prior,"summary.toml"))
            @assert result["used_mu"]==old["fresh_mu"]
            for key in ("n","p","U")
                @assert result["mode_files"]["bdd_used_"*key]==old["mode_files"]["bdd_fresh_"*key]
            end
        end
        flush(stdout)
    end
end
