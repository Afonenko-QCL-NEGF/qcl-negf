using QCLNEGF.LinkedTransport: linked_fresh_map, project_linked, project_linked_economical,
    LinkedEnergyRefinement, LinkedEnergyQuadrature, advance_linked

const _LINKED_USAGE =
    "run-linked INPUT OUTPUT [--projector resonance|distance] [--solve full|selected] " *
    "[--collision-measure projected|normalized-nodal] [--order N] [--subdivisions N] " *
    "[--workers N | --chunk-workers N] [--reference ARCHIVE ...] " *
    "[--quadrature-rtol R --quadrature-kinetic-atol A --quadrature-seam-atol A --quadrature-depth N] " *
    "[--checkpoint FILE --mixing ALPHA [--lo-displacement D --shape-rtol R --shape-atol A --max-energy-nodes N] " *
    "| --checkpoint FILE --resume FILE]"

function _linked_options(arguments)
    recipe_keys = ("--projector","--solve","--collision-measure","--order","--subdivisions")
    refinement_keys = ("--lo-displacement","--shape-rtol","--shape-atol","--max-energy-nodes")
    quadrature_keys = ("--quadrature-rtol","--quadrature-kinetic-atol","--quadrature-seam-atol","--quadrature-depth")
    supported = (recipe_keys...,refinement_keys...,quadrature_keys...,
        "--workers","--chunk-workers","--checkpoint","--resume","--mixing")
    iseven(length(arguments)) || throw(ArgumentError(_LINKED_USAGE))
    options = Dict{String,String}()
    references = String[]
    for index in 1:2:length(arguments)
        key,value = arguments[index],arguments[index+1]
        if key == "--reference"
            push!(references,value)
        else
            key in supported || throw(ArgumentError("unknown run-linked option $key"))
            haskey(options,key) && throw(ArgumentError("duplicate run-linked option $key"))
            options[key] = value
        end
    end
    projector = get(options,"--projector","resonance")
    solver = get(options,"--solve","full")
    measure = get(options,"--collision-measure","projected")
    projector in ("resonance","distance") || throw(ArgumentError("invalid linked projector $projector"))
    solver in ("full","selected") || throw(ArgumentError("invalid linked solve $solver"))
    measure in ("projected","normalized-nodal") || throw(ArgumentError("invalid linked collision measure $measure"))
    default_order,default_subdivisions = projector == "distance" ? (18,2) : (12,1)
    order = parse(Int,get(options,"--order",string(default_order)))
    subdivisions = parse(Int,get(options,"--subdivisions",string(default_subdivisions)))
    chunks = parse(Int,get(options,"--chunk-workers","1"))
    workers = parse(Int,get(options,"--workers",string(chunks == 1 ? Threads.nthreads(:default) : 1)))
    chunks >= 1 && (chunks == 1 || workers == 1) ||
        throw(ArgumentError("use either ring workers or chunk workers"))
    order >= 2 && subdivisions >= 1 && workers >= 1 ||
        throw(ArgumentError("linked order must be at least two, with positive subdivisions and worker count"))
    projector == "distance" && order != 18 &&
        throw(ArgumentError("the distance-tiered GL9/13/18 projector uses order 18 near the poles"))
    checkpoint, resume = get(options,"--checkpoint",nothing), get(options,"--resume",nothing)
    any_refinement = any(k->haskey(options,k),refinement_keys)
    measured_quadrature = any(k->haskey(options,k),quadrature_keys)
    if measured_quadrature
        all(k->haskey(options,k),quadrature_keys) && projector == "resonance" ||
            throw(ArgumentError("measured quadrature requires all four tolerances/depth options and the resonance projector"))
    end
    if !isnothing(resume)
        !isnothing(checkpoint) && !any(k->haskey(options,k),(recipe_keys...,refinement_keys...,quadrature_keys...,"--mixing")) ||
            throw(ArgumentError("linked resume requires a new checkpoint and inherits the calculation recipe"))
    elseif isnothing(checkpoint)
        !any_refinement && !haskey(options,"--mixing") ||
            throw(ArgumentError("linked mixing and refinement require --checkpoint"))
    else
        haskey(options,"--mixing") || throw(ArgumentError("a linked checkpoint requires --mixing"))
    end
    if any_refinement
        all(k->haskey(options,k),refinement_keys) && measure == "projected" ||
            throw(ArgumentError("energy refinement requires all four refinement options and projected collisions"))
    end
    if !isnothing(checkpoint) && !isempty(references)
        throw(ArgumentError("linked reference comparisons currently require a single map without checkpoint"))
    end
    recipe = Dict{String,Any}("projector"=>projector,"solve"=>solver,"collision_measure"=>measure,
        "order"=>order,"subdivisions"=>subdivisions)
    if haskey(options,"--mixing")
        recipe["mixing"] = parse(Float64,options["--mixing"])
    end
    if any_refinement
        recipe["lo_displacement"] = parse(Float64,options["--lo-displacement"])
        recipe["shape_rtol"] = parse(Float64,options["--shape-rtol"])
        recipe["shape_atol"] = parse(Float64,options["--shape-atol"])
        recipe["max_nodes"] = parse(Int,options["--max-energy-nodes"])
    end
    if measured_quadrature
        recipe["quadrature_rtol"] = parse(Float64,options["--quadrature-rtol"])
        recipe["quadrature_kinetic_atol"] = parse(Float64,options["--quadrature-kinetic-atol"])
        recipe["quadrature_seam_atol"] = parse(Float64,options["--quadrature-seam-atol"])
        recipe["quadrature_depth"] = parse(Int,options["--quadrature-depth"])
    end
    return (;recipe,workers,chunks,references,checkpoint,resume)
end

function _linked_current_state(p, current_midpoints, projected)
    isnothing(projected.seam_lesser) && error("Linked projection did not retain both lesser seam moments")
    energy_moment = zeros(Float64,p.r^2,p.nk)
    @views for k in 1:p.nk, e in 1:p.ne
        energy_moment[:,k] .+= p.we[e].*projected.occupation[:,1,e,k]
    end
    q = p.v.coordinate_frame
    return (;
        schema="qcl-negf-linked-current-state/v1",
        current_midpoints_nm=current_midpoints,
        coordinate_frame_real=[real.(row) for row in eachrow(q)],
        coordinate_frame_imag=[imag.(row) for row in eachrow(q)],
        packed_lesser_energy_moment_by_ring=collect(eachcol(energy_moment)),
        seam_real_lesser_energy_moment_by_ring=collect(eachcol(projected.seam_lesser)),
        hopping_by_ring=collect(eachcol(p.hops)),
        radial_weights=p.wk,
        spin_degeneracy=p.spin_degeneracy,
        current_scale_A_cm2=p.current_scale,
    )
end

function _linked_package_revision(package)
    identity = Dict("version"=>string(Base.pkgversion(package)))
    directory = pkgdir(package)
    try
        if success(pipeline(`git -C $directory ls-files --error-unmatch Project.toml`;stdout=devnull,stderr=devnull))
            identity["commit"] = readchomp(`git -C $directory rev-parse HEAD`)
            return identity
        end
    catch error
        error isa Base.IOError || error isa ProcessFailedException || rethrow()
    end
    project = Base.active_project()
    isnothing(project) && return identity
    manifest_path = joinpath(dirname(project),"Manifest.toml")
    isfile(manifest_path) || return identity
    entries = get(get(TOML.parsefile(manifest_path),"deps",Dict()),string(nameof(package)),[])
    if length(entries) == 1
        commit = get(only(entries),"repo-rev","")
        occursin(r"^[0-9a-fA-F]{40}$",commit) && (identity["commit"]=commit)
    end
    return identity
end

function _execute_linked_run(directory, options)
    start = time_ns()
    former_blas_threads = BLAS.get_num_threads()
    BLAS.set_num_threads(1)
    try
        event = Dict{String,Any}(
            "schema"=>"qcl-negf-linked-run/v1",
            "input"=>Dict{String,Any}("directory"=>abspath(directory)),
            "core"=>_linked_package_revision(QCLNEGF),
            "runner"=>_linked_package_revision(@__MODULE__),
            "environment"=>Dict("julia_version"=>string(VERSION),"architecture"=>string(Sys.ARCH),
                "julia_threads"=>Threads.nthreads(:default),"blas_backend"=>string(BLAS.get_config())),
            "mode"=>merge(copy(options.recipe),Dict("requested_workers"=>options.workers,
                "requested_chunk_workers"=>options.chunks)),
            "archive_comparisons"=>[], "metrics"=>nothing, "state"=>nothing, "error"=>nothing,
        )
        try
            checkpoint = _read_linked_checkpoint(directory)
            merge!(event["input"],checkpoint.identity)
            restored = isnothing(options.resume) ? nothing :
                _restore_linked_restart(options.resume,checkpoint)
            p, seed, previous_step, recipe = isnothing(restored) ?
                (checkpoint.problem,checkpoint.seed,0,options.recipe) :
                (restored.p,restored.seed,restored.step,restored.recipe)
            merge!(event["mode"],recipe)
            workers = min(options.workers,Threads.nthreads(:default),p.nk)
            chunk_workers = min(options.chunks,Threads.nthreads(:default))
            event["mode"]["workers"] = workers
            event["mode"]["chunk_workers"] = chunk_workers
            projector = recipe["projector"] == "distance" ? project_linked_economical : project_linked
            quadrature = haskey(recipe,"quadrature_rtol") ? LinkedEnergyQuadrature(
                relative_tolerance=recipe["quadrature_rtol"],kinetic_atol=recipe["quadrature_kinetic_atol"],
                seam_atol=recipe["quadrature_seam_atol"],max_depth=recipe["quadrature_depth"]) : nothing
            map_options = (;projector, quadrature, selected_rows=recipe["solve"]=="selected",
                projection_for_collision=recipe["collision_measure"]=="projected",
                order=recipe["order"], subdivisions=recipe["subdivisions"], workers,chunk_workers)
            next = nothing
            if isnothing(options.checkpoint)
                result = linked_fresh_map(p,seed;map_options...)
            else
                refinement = haskey(recipe,"lo_displacement") ? LinkedEnergyRefinement(recipe["lo_displacement"];
                    relative_tolerance=recipe["shape_rtol"],absolute_tolerance=recipe["shape_atol"],
                    max_nodes=recipe["max_nodes"]) : nothing
                advanced = advance_linked(p,seed;mixing=recipe["mixing"],energy_refinement=refinement,map_options...)
                p, result = advanced.problem, advanced.result
                adaptation = isnothing(advanced.adaptation) ? nothing :
                    Dict(string(key)=>value for (key,value) in pairs(advanced.adaptation))
                next = advanced.next
                event["linked_step"] = Dict(
                    "energy_axis"=>p.en,"energy_weights"=>p.we,"energy_adaptation"=>adaptation)
            end
            event["metrics"] = result.summary
            event["state"] = _linked_current_state(p,checkpoint.current_midpoints,result.projected)
            comparison = [_linked_compare_archive(path,result,p,checkpoint.identity) for path in options.references]
            event["archive_comparisons"] = comparison
            if !isnothing(next)
                receipt = _write_linked_restart(options.checkpoint,checkpoint,p,next,
                    previous_step+1,recipe;producer_core=event["core"])
                event["linked_step"]["receipt"] = receipt
            end
            passed = all(report["transfer_gate_passed"] for report in comparison)
            event["status"] = passed ? "completed" : "reference_mismatch"
            event["exit_code"] = passed ? 0 : 1
        catch problem
            event["status"] = problem isa InterruptException ? "cancelled" : "failed"
            event["exit_code"] = problem isa InterruptException ? 130 : 1
            event["error"] = sprint(showerror,problem)
        end
        event["elapsed_seconds"] = (time_ns()-start)*1e-9
        event["peak_rss_bytes"] = Int(Sys.maxrss())
        return event
    finally
        BLAS.set_num_threads(former_blas_threads)
    end
end

function _write_linked_event(path, event)
    event["result_size_bytes"] = 0
    payload = ""
    # The size includes the result's own size field and terminal newline.
    while true
        payload = sprint(io->_light_json(io,event)) * "\n"
        ncodeunits(payload) == event["result_size_bytes"] && break
        event["result_size_bytes"] = ncodeunits(payload)
    end
    target = abspath(path)
    mkpath(dirname(target))
    temporary,stream = mktemp(dirname(target))
    try
        write(stream,payload)
        close(stream)
        chmod(temporary,0o640)
        hardlink(temporary,target)
    finally
        isopen(stream) && close(stream)
        rm(temporary;force=true)
    end
    return target
end

function _run_linked_cli(arguments)
    if arguments == ["--help"]
        println(_LINKED_USAGE)
        return 0
    end
    length(arguments) >= 2 || throw(ArgumentError(_LINKED_USAGE))
    input,output = arguments[1:2]
    (ispath(output) || islink(output)) && throw(ArgumentError("linked output already exists: $output"))
    options = _linked_options(arguments[3:end])
    if !isnothing(options.checkpoint)
        abspath(options.checkpoint) != abspath(output) ||
            throw(ArgumentError("linked result and checkpoint require distinct paths"))
        (ispath(options.checkpoint) || islink(options.checkpoint)) &&
            throw(ArgumentError("linked checkpoint already exists: $(options.checkpoint)"))
    end
    event = _execute_linked_run(input,options)
    path = _write_linked_event(output,event)
    isnothing(event["error"]) || println(stderr,event["error"])
    println(path)
    return event["exit_code"]
end
