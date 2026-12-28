using QCLNEGF.LinkedTransport: linked_fresh_map, project_linked, project_linked_uniform, project_linked_economical,
    LinkedEnergyRefinement, LinkedEnergyQuadrature, advance_linked, transfer_linked_radial_source,
    LinkedRadialRefinement, select_linked_radial, restrict_linked_radial,
    linked_spatial_probe, select_linked_spatial_target, transfer_linked_spatial_source, linked_energy_transfers,
    LinkedDysonCounter, linked_dyson_count

# Major arrays at the planned energy-node limit. Adaptive quadrature, LAPACK
# workspaces, output metadata and Julia runtime memory are additional.
function _linked_storage(ne,nk,nz,r,nb,periods;recipe=Dict(),workers=1,voltage=nothing,nfaces=0)
    dims = (ne,nk,nz,r,nb,periods)
    all(x->x isa Int && x>0,dims) && nb <= r <= nz && isodd(periods) && periods>=3 &&
        nfaces isa Int && nfaces>=0 && workers>=1 ||
        throw(ArgumentError("invalid linked dimensions"))
    ne,nk,nz,r,nb,periods = big.(dims)
    nfaces = big(nfaces)
    modes = periods * nb
    axis_limit = big(get(recipe,"max_nodes",1 + (ne-1)*get(recipe,"storage_subdivisions",1)))
    axis_limit >= ne || throw(ArgumentError("linked energy budget is below the input axis size"))
    # One packed L/G pair per ring and energy, then all source channels.
    pair = 16r^2 * nk * axis_limit
    source = length(COLLISION_CHANNELS) * pair
    covariance = 24nz^2 * nk^2
    geometry = 16(modes^2 * nk + nz * periods * modes + nz * r + r*nfaces)
    # Packed input, two dense LO transfers in the packed file and cold builder.
    input = covariance + geometry + 16ne^2 + 16r^2 * nk * ne * length(COLLISION_CHANNELS)
    # CausalRows shares the PV rows across periods at exactly zero bias.
    shifted = !isnothing(voltage) && iszero(voltage) ? 1 : periods
    pv = 8shifted * axis_limit^2
    nodal = 72r^2 * shifted * axis_limit
    collision = min(8,workers,axis_limit) * (
        16(nz^2*nk + nz^2 + nz*r + 2r^2 + nfaces*r) + 8(nz + nfaces*nk + nfaces + 2r^2))
    residual = min(5nk,workers) * 16r^2 * axis_limit
    workspace = pv + source + 8pair + 16(18nb^2 + modes*r) * nk * axis_limit +
        max(nodal,collision,residual)
    maximum((input,workspace,source)) <= typemax(Int) ||
        throw(ArgumentError("linked dimensions exceed addressable storage"))
    return (;input=Int(input),workspace=Int(workspace),action=Int(pair),checkpoint=Int(source),
        pv=Int(pv),nodal=Int(nodal),collision=Int(collision),residual=Int(residual))
end

function _linked_output_directory(path)
    directory = dirname(abspath(path))
    while !isdir(directory)
        parent = dirname(directory)
        parent == directory && throw(ArgumentError("linked output volume is unavailable"))
        directory = parent
    end
    return directory
end

function _linked_map_admission(p,recipe,options;before_loading=false)
    growth = before_loading || isnothing(options.resume) ? recipe :
        filter(kv->first(kv)!="storage_subdivisions",recipe)
    workers = min(max(options.workers,options.chunks),Threads.nthreads(:default))
    nfaces = hasproperty(p,:nfaces) ? p.nfaces : size(p.v.interface_probes,1)
    storage = _linked_storage(p.ne,p.nk,p.nz,p.r,p.nb,length(p.geo.offsets);
        recipe=growth,workers,voltage=p.geo.voltage,nfaces)
    memory_bytes = before_loading ? Base.checked_add(storage.input,storage.workspace) : storage.workspace
    observed = _admit_execution_resources(;memory_bytes,blas_threads=1)
    # Independent volumes must be checked at their own destination.
    required = Dict{String,Int}()
    for (path,bytes) in ((options.checkpoint,storage.checkpoint),(options.action,storage.action))
        isnothing(path) && continue
        directory = _linked_output_directory(path)
        required[directory] = Base.checked_add(get(required,directory,0),bytes)
    end
    for (directory,bytes) in required
        _admit_execution_resources(;disk_bytes=bytes,directory,blas_threads=1)
    end
    return merge(observed,Dict("linked_major_arrays_bytes"=>storage))
end

const _LINKED_USAGE =
    "run-linked INPUT OUTPUT [--strict-build true] [--action HDF5] [--direct-lo-displacement D] [--historical-recipe TOML] [--layer-passport TOML] [--projector fixed|uniform|resonance|distance] [--solve full|selected] " *
    "[--collision-measure projected|normalized-nodal] [--order N] [--subdivisions N] " *
    "[--workers N | --chunk-workers N] [--reference ARCHIVE ...] " *
    "[--quadrature-rtol R --quadrature-kinetic-atol A --quadrature-seam-atol A --quadrature-depth N] " *
    "[--checkpoint FILE --mixing ALPHA [--lo-displacement D --shape-rtol R --shape-atol A --max-energy-nodes N] " *
    "| --checkpoint FILE --mixing ALPHA --uniform-storage-subdivisions N --lo-displacement D " *
    "| --checkpoint FILE --resume FILE [--kernel-target ARCHIVE | --radial-target ARCHIVE " *
    "[--radial-shape-rtol R --radial-shape-atol A --max-radial-nodes N] | " *
    "--spatial-target ARCHIVE [--spatial-target ARCHIVE ...] --spatial-loss-tol L " *
    "[--spatial-density-rtol R --spatial-density-atol A --spatial-current-rtol R " *
    "--spatial-current-atol A --max-spatial-cells N]]]"

function _linked_lo_displacement(recipe; quantum=nothing)
    displacement = quantum
    for key in ("lo_displacement","direct_lo_displacement")
        haskey(recipe,key) || continue
        value = recipe[key]
        value isa Real && !(value isa Bool) && isfinite(value) && value > 0 ||
            throw(ArgumentError("linked $key must be positive and finite"))
        isnothing(displacement) || isapprox(value,displacement; rtol=64eps(Float64)) ||
            throw(ArgumentError("linked $key differs from the physical LO displacement"))
        isnothing(displacement) && (displacement = value)
    end
    return displacement
end

function _check_linked_recipe(p,recipe; quantum=nothing)
    get(recipe,"max_nodes",p.ne) >= p.ne ||
        throw(ArgumentError("linked energy node budget is below the input axis size"))
    displacement = _linked_lo_displacement(recipe;quantum)
    isnothing(displacement) && return nothing
    # A shift reaching beyond the full band produces two empty matrices.
    # They cannot identify a requested shift on a legacy archive.
    isnothing(quantum) && displacement >= last(p.en)-first(p.en) &&
        throw(ArgumentError("archived energy band cannot identify the requested LO shift"))
    transfers = linked_energy_transfers(p.en,displacement)
    isapprox(transfers.weights,p.we;rtol=1e-12,atol=1e-14) &&
        isapprox(transfers.plus,p.v.lo_plus;rtol=1e-12,atol=1e-14) &&
        isapprox(transfers.minus,p.v.lo_minus;rtol=1e-12,atol=1e-14) ||
        throw(ArgumentError("linked input has incompatible base energy measure or LO operators"))
    return displacement
end

function _linked_recipe_controls(recipe)
    if haskey(recipe,"mixing")
        mixing = recipe["mixing"]
        isfinite(mixing) && 0 < mixing <= 1 || throw(ArgumentError("linked mixing must be in (0, 1]"))
    end
    _linked_lo_displacement(recipe)
    refinement = haskey(recipe,"max_nodes") ? LinkedEnergyRefinement(recipe["lo_displacement"];
        relative_tolerance=recipe["shape_rtol"],absolute_tolerance=recipe["shape_atol"],
        max_nodes=recipe["max_nodes"]) : nothing
    quadrature = haskey(recipe,"quadrature_rtol") ? LinkedEnergyQuadrature(
        relative_tolerance=recipe["quadrature_rtol"],kinetic_atol=recipe["quadrature_kinetic_atol"],
        seam_atol=recipe["quadrature_seam_atol"],max_depth=recipe["quadrature_depth"]) : nothing
    return (;refinement,quadrature)
end

function _linked_options(arguments)
    recipe_keys = ("--projector","--solve","--collision-measure","--order","--subdivisions")
    refinement_keys = ("--lo-displacement","--shape-rtol","--shape-atol","--max-energy-nodes")
    quadrature_keys = ("--quadrature-rtol","--quadrature-kinetic-atol","--quadrature-seam-atol","--quadrature-depth")
    radial_keys = ("--radial-shape-rtol","--radial-shape-atol","--max-radial-nodes")
    spatial_keys = ("--spatial-density-rtol","--spatial-density-atol","--spatial-current-rtol",
        "--spatial-current-atol","--max-spatial-cells")
    supported = (recipe_keys...,refinement_keys...,quadrature_keys...,radial_keys...,spatial_keys...,
        "--spatial-loss-tol","--historical-recipe","--layer-passport",
        "--workers","--chunk-workers","--checkpoint","--resume","--mixing","--radial-target",
        "--uniform-storage-subdivisions","--action","--direct-lo-displacement","--strict-build","--kernel-target")
    iseven(length(arguments)) || throw(ArgumentError(_LINKED_USAGE))
    options = Dict{String,String}()
    references = String[]
    spatial_targets = String[]
    for index in 1:2:length(arguments)
        key,value = arguments[index],arguments[index+1]
        if key == "--reference"
            push!(references,value)
        elseif key == "--spatial-target"
            value in spatial_targets && throw(ArgumentError("duplicate spatial target"))
            push!(spatial_targets,value)
        else
            key in supported || throw(ArgumentError("unknown run-linked option $key"))
            haskey(options,key) && throw(ArgumentError("duplicate run-linked option $key"))
            options[key] = value
        end
    end
    projector = get(options,"--projector","resonance")
    solver = get(options,"--solve","full")
    measure = get(options,"--collision-measure","projected")
    projector in ("fixed","uniform","resonance","distance") || throw(ArgumentError("invalid linked projector $projector"))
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
    projector == "fixed" && subdivisions != 1 &&
        throw(ArgumentError("fixed linked projection uses one panel per translated-knot interval"))
    projector == "uniform" && subdivisions < 2 &&
        throw(ArgumentError("uniform linked projection requires at least two subdivisions"))
    projector == "distance" && order != 18 &&
        throw(ArgumentError("the distance-tiered GL9/13/18 projector uses order 18 near the poles"))
    checkpoint, resume = get(options,"--checkpoint",nothing), get(options,"--resume",nothing)
    radial_target = get(options,"--radial-target",nothing)
    kernel_target = get(options,"--kernel-target",nothing)
    isnothing(kernel_target) || (!isnothing(resume) && isnothing(radial_target) && isempty(spatial_targets)) ||
        throw(ArgumentError("kernel target requires a restart and the same radial and spatial grids"))
    isnothing(radial_target) || !isnothing(resume) ||
        throw(ArgumentError("--radial-target requires a linked restart"))
    radial_refinement = nothing
    if any(k->haskey(options,k),radial_keys)
        !isnothing(radial_target) && all(k->haskey(options,k),radial_keys) ||
            throw(ArgumentError("radial selection requires a target and all three selection controls"))
        radial_refinement = LinkedRadialRefinement(;
            relative_tolerance=parse(Float64,options["--radial-shape-rtol"]),
            absolute_tolerance=parse(Float64,options["--radial-shape-atol"]),
            max_nodes=parse(Int,options["--max-radial-nodes"]))
    end
    spatial_selection = nothing
    spatial_loss = nothing
    has_spatial_controls = any(k->haskey(options,k),spatial_keys)
    if !isempty(spatial_targets)
        !isnothing(resume) && isnothing(radial_target) && haskey(options,"--spatial-loss-tol") ||
            throw(ArgumentError("spatial transfer requires a linked restart and loss tolerance, with unchanged radial mesh"))
        spatial_loss = parse(Float64,options["--spatial-loss-tol"])
        isfinite(spatial_loss) && 0 < spatial_loss < 1 ||
            throw(ArgumentError("spatial loss tolerance must be in (0,1)"))
        if has_spatial_controls
            all(k->haskey(options,k),spatial_keys) ||
                throw(ArgumentError("spatial selection requires all five selection controls"))
            spatial_selection = (;
                density_rtol=parse(Float64,options["--spatial-density-rtol"]),
                density_atol=parse(Float64,options["--spatial-density-atol"]),
                current_rtol=parse(Float64,options["--spatial-current-rtol"]),
                current_atol=parse(Float64,options["--spatial-current-atol"]),
                max_cells=parse(Int,options["--max-spatial-cells"]))
            all(x->isfinite(x) && x>0,(spatial_selection.density_rtol,spatial_selection.density_atol,
                spatial_selection.current_rtol,spatial_selection.current_atol)) &&
                spatial_selection.max_cells>=2 ||
                throw(ArgumentError("invalid spatial selection tolerances or cell limit"))
        elseif length(spatial_targets) != 1
            throw(ArgumentError("multiple spatial targets require selection controls"))
        end
    elseif has_spatial_controls || haskey(options,"--spatial-loss-tol")
        throw(ArgumentError("spatial controls require at least one target archive"))
    end
    uniform_storage = haskey(options,"--uniform-storage-subdivisions")
    any_refinement = any(k->haskey(options,k),refinement_keys)
    if uniform_storage
        isset = haskey(options,"--lo-displacement") && !isnothing(checkpoint) &&
            isnothing(resume) && !any(k->haskey(options,k),refinement_keys[2:end])
        isset && measure == "projected" ||
            throw(ArgumentError("uniform storage requires a checkpoint, LO displacement, and projected collisions"))
    end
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
    if any_refinement && !uniform_storage
        all(k->haskey(options,k),refinement_keys) && measure == "projected" ||
            throw(ArgumentError("energy refinement requires all four refinement options and projected collisions"))
    end
    if !isnothing(checkpoint) && !isempty(references)
        throw(ArgumentError("linked reference comparisons currently require a single map without checkpoint"))
    end
    historical_recipe = get(options,"--historical-recipe",nothing)
    isnothing(historical_recipe) || isempty(references) ||
        throw(ArgumentError("linked reference comparisons require the existing directory archive format"))
    recipe = Dict{String,Any}("projector"=>projector,"solve"=>solver,"collision_measure"=>measure,
        "order"=>order,"subdivisions"=>subdivisions)
    if haskey(options,"--direct-lo-displacement")
        isnothing(resume) || throw(ArgumentError("linked resume inherits the LO reference rule"))
        recipe["direct_lo_displacement"] = parse(Float64,options["--direct-lo-displacement"])
    end
    if haskey(options,"--mixing")
        recipe["mixing"] = parse(Float64,options["--mixing"])
    end
    if uniform_storage
        parts = parse(Int,options["--uniform-storage-subdivisions"])
        2 <= parts <= 16 || throw(ArgumentError("uniform storage subdivisions must be in 2:16"))
        recipe["storage_subdivisions"] = parts
        recipe["lo_displacement"] = parse(Float64,options["--lo-displacement"])
    elseif any_refinement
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
    _linked_recipe_controls(recipe)
    strict_option = get(options,"--strict-build","false")
    strict_option in ("true","false") || throw(ArgumentError("strict build option must be true or false"))
    return (;recipe,workers,chunks,references,checkpoint,resume,radial_target,radial_refinement,kernel_target,
        spatial_targets,spatial_selection,spatial_loss,historical_recipe,layer_passport=get(options,"--layer-passport",nothing),
        action=get(options,"--action",nothing),strict_build=strict_option=="true")
end

function _linked_current_state(p, current_midpoints, projected)
    isnothing(projected.seam_lesser) && error("Linked projection did not retain both lesser seam moments")
    energy_moments = zeros(Float64,p.r^2,2,p.nk)
    @views for k in 1:p.nk, e in 1:p.ne, component in 1:2
        energy_moments[:,component,k] .+= p.we[e].*projected.occupation[:,component,e,k]
    end
    q = p.v.coordinate_frame
    return (;
        schema="qcl-negf-linked-current-state/v1",
        current_midpoints_nm=current_midpoints,
        coordinate_frame_real=[real.(row) for row in eachrow(q)],
        coordinate_frame_imag=[imag.(row) for row in eachrow(q)],
        packed_lesser_energy_moment_by_ring=collect(eachcol(@view energy_moments[:,1,:])),
        packed_greater_energy_moment_by_ring=collect(eachcol(@view energy_moments[:,2,:])),
        seam_real_lesser_energy_moment_by_ring=collect(eachcol(projected.seam_lesser)),
        hopping_by_ring=collect(eachcol(p.hops)),
        radial_weights=p.wk,
        spin_degeneracy=p.spin_degeneracy,
        current_scale_A_cm2=p.current_scale,
    )
end

function _linked_target_on_energy(target, active, recipe)
    _require_linked_archive_model(target)
    _require_linked_archive_model(active)
    target.energy_scale_eV == active.energy_scale_eV ||
        throw(ArgumentError("mesh target changes the energy scale"))
    if target.en == active.en
        target.we == active.we && target.v.lo_plus == active.v.lo_plus &&
            target.v.lo_minus == active.v.lo_minus && target.v.bose == active.v.bose ||
            throw(ArgumentError("mesh target changes the energy measure or LO operators"))
        return target
    end
    haskey(recipe,"lo_displacement") ||
        throw(ArgumentError("mesh target cannot reconstruct the active energy grid"))
    displacement = _check_linked_recipe(target,recipe)
    target.v.bose == active.v.bose || throw(ArgumentError("mesh target changes the LO Bose factor"))
    return regrid_linked_energy(target,active.en,displacement)
end

function _linked_radial_transition(directory, original, p, seed, recipe, old_nodes, options; counter=nothing, layer_passport=nothing)
    target = _admit_linked_input(_read_linked_checkpoint(directory;load_seed=false),layer_passport)
    new_nodes = target.radial_nodes
    !isnothing(old_nodes) && !isnothing(new_nodes) ||
        throw(ArgumentError("radial transfer requires physical radial nodes in both archives"))
    length(new_nodes) > length(old_nodes) ||
        throw(ArgumentError("radial target must insert at least one ring"))
    source_keys = ("source_geometry_model_sha256","device","temperature_K")
    all(k->original.identity[k] == target.identity[k],source_keys) &&
        original.current_midpoints == target.current_midpoints && original.spatial == target.spatial ||
        throw(ArgumentError("radial source and target must have identical devices and spatial cuts"))
    refined = _linked_target_on_energy(target.problem,p,recipe)
    chosen = if isnothing(options)
        transferred = transfer_linked_radial_source(p,refined,seed,old_nodes,new_nodes)
        (;problem=refined,seed=transferred,nodes=new_nodes,diagnostics=nothing)
    else
        select_linked_radial(p,refined,seed,old_nodes,new_nodes,options;counter)
    end
    accepted = chosen.nodes != old_nodes
    evidence = Dict{String,Any}("from_input_id"=>original.identity["id"],
        "candidate_archive"=>directory,"candidate_input_id"=>target.identity["id"],"target_input_id"=>(accepted ? target : original).identity["id"],
        "from_radial_nodes_per_nm"=>old_nodes,"target_radial_nodes_per_nm"=>chosen.nodes,
        "representation"=>"conservative-annular-cell-overlap","selected"=>accepted)
    if !isnothing(options)
        evidence["selection"] = Dict("relative_tolerance"=>options.relative_tolerance,
            "absolute_tolerance"=>options.absolute_tolerance,"max_nodes"=>options.max_nodes)
        evidence["diagnostics"] = Dict(string(k)=>v for (k,v) in pairs(chosen.diagnostics))
    end
    accepted || return original,p,seed,old_nodes,evidence
    return target,chosen.problem,chosen.seed,chosen.nodes,evidence
end

function _linked_spatial_selection(options, p, seed, spatial, candidates, map_options)
    isnothing(options) && return 1, nothing
    options.max_cells >= p.nz || throw(ArgumentError("spatial cell limit is below the active grid"))
    (;projector,order,subdivisions,selected_rows,workers,chunk_workers,quadrature,counter) = map_options
    probe = linked_spatial_probe(p,seed,spatial.faces;
        projector,order,subdivisions,selected_rows,workers,chunk_workers,quadrature,counter)
    decision = select_linked_spatial_target(spatial.faces,spatial.interfaces,probe,
        [c.faces for c in candidates];options...)
    diagnostics = Dict{String,Any}(
        "status"=>string(decision.status),"flagged_cells"=>decision.flagged_cells,
        "selected_cells"=>decision.selected_cells,"uncovered_cells"=>decision.uncovered_cells,
        "density_tested"=>decision.density_tested,
        "density_probe_ratios"=>collect.(eachrow(decision.probe_ratios.density)),
        "current_probe_ratios"=>collect.(eachrow(decision.probe_ratios.current)),
        "candidate_faces_nm"=>[c.faces for c in candidates],
        "candidate_rejections"=>Dict(string(k)=>v for (k,v) in decision.candidate_rejections))
    return decision.candidate_index,diagnostics
end

function _linked_spatial_transition(directories, original, p, seed, recipe, radial_nodes, options, loss, map_options;layer_passport=nothing)
    spatial = original.spatial
    isnothing(spatial) && throw(ArgumentError("spatial transfer requires archived physical faces and interfaces"))
    isnothing(radial_nodes) &&
        throw(ArgumentError("spatial transfer requires physical radial nodes in both archives"))
    candidates = map(directories) do directory
        spec = TOML.parsefile(joinpath(directory,"spec.toml"))
        cuts = _linked_current_cuts(spec)
        origin = first(original.required_spatial_faces)
        _check_spatial_interfaces(cuts .- origin, original.required_spatial_faces .- origin)
        candidate = _linked_spatial_metadata(spec,cuts)
        if haskey(spec,"cold_origin_json")
            cold = YAML.load(spec["cold_origin_json"];dicttype=Dict{String,Any})
            candidate = _linked_cold_spatial(candidate,Dict("cold_origin"=>cold);
                legacy=!haskey(spec,"energy_scale_eV"))
        end
        return candidate
    end
    all(c->!isnothing(c) && c.model == spatial.model && c.interfaces == spatial.interfaces,candidates) ||
        throw(ArgumentError("spatial target archives must preserve the physical model and heterointerfaces"))
    admitted_spatial = merge(spatial,(;interfaces=original.required_spatial_faces))
    chosen,diagnostics = _linked_spatial_selection(options,p,seed,admitted_spatial,candidates,map_options)
    evidence = Dict{String,Any}("from_input_id"=>original.identity["id"],
        "target_input_id"=>original.identity["id"],"from_spatial_faces_nm"=>spatial.faces,
        "target_spatial_faces_nm"=>spatial.faces,"selected"=>false,"loss_tolerance"=>loss,
        "representation"=>"nested-cell-overlap-and-basis-congruence")
    if !isnothing(options)
        evidence["selection"] = Dict(string(k)=>v for (k,v) in pairs(options))
        evidence["diagnostics"] = diagnostics
    end
    isnothing(chosen) && return original,p,seed,evidence
    target = _admit_linked_input(_read_linked_checkpoint(directories[chosen];load_seed=false),layer_passport)
    target.spatial == candidates[chosen] ||
        throw(ArgumentError("linked spatial candidate changed after selection"))
    from_faces, target_faces = original.required_spatial_faces, target.required_spatial_faces
    tolerance = _spatial_face_tolerance(last(from_faces)-first(from_faces))
    length(from_faces) == length(target_faces) && all(abs.(from_faces .- target_faces) .<= tolerance) ||
        throw(ArgumentError("spatial target must preserve every passport layer boundary and interface"))
    target.identity["device"] == original.identity["device"] &&
        target.identity["temperature_K"] == original.identity["temperature_K"] ||
        throw(ArgumentError("spatial target must preserve the device and temperature"))
    length(target.spatial.faces) > length(spatial.faces) ||
        throw(ArgumentError("spatial target must add cells"))
    isnothing(target.radial_nodes) &&
        throw(ArgumentError("spatial transfer requires physical radial nodes in both archives"))
    refined = target.radial_nodes == radial_nodes ? target.problem :
        restrict_linked_radial(target.problem,target.radial_nodes,radial_nodes)
    refined = _linked_target_on_energy(refined,p,recipe)
    moved = transfer_linked_spatial_source(p,refined,seed,spatial.faces,target.spatial.faces;
        interfaces_nm=from_faces,loss_tolerance=loss)
    merge!(evidence,Dict("target_input_id"=>target.identity["id"],"target_spatial_faces_nm"=>target.spatial.faces,
        "selected_candidate_index"=>chosen,"target_archive"=>directories[chosen],
        "selected"=>true,"subspace_loss"=>moved.subspace_loss,"mode_subspace_loss"=>moved.mode_subspace_loss,
        "max_weighted_trace_loss"=>moved.max_weighted_trace_loss,
        "weighted_trace_loss"=>collect.(eachrow(moved.weighted_trace_loss))))
    return target,refined,moved.seed,evidence
end

function _linked_kernel_target(directory, original, active, recipe, radial_nodes;layer_passport=nothing)
    _require_linked_archive_model(active)
    target = _admit_linked_input(_read_linked_checkpoint(directory;load_seed=false),layer_passport)
    identity_fields = ("source_geometry_model_sha256","device","temperature_K")
    all(key -> original.identity[key] == target.identity[key], identity_fields) &&
        original.current_midpoints == target.current_midpoints && original.spatial == target.spatial &&
        radial_nodes == target.radial_nodes ||
        throw(ArgumentError("kernel target differs in physical point or geometry"))
    candidate = _linked_target_on_energy(target.problem,active,recipe)
    actual = (active.en,active.we,active.wk,active.support,active.geo.modes,active.v.coordinate_frame,
        active.h,active.hops,active.const_by_channel,active.v.bose,active.v.lo_plus,active.v.lo_minus,
        active.geo.offsets,active.geo.voltage,active.geo.reach,active.nb,
        active.v.acoustic,active.v.alloy,active.v.interface_probes,
        active.spin_degeneracy,active.current_scale,active.density_scale,active.target_dimless)
    expected = (candidate.en,candidate.we,candidate.wk,candidate.support,candidate.geo.modes,candidate.v.coordinate_frame,
        candidate.h,candidate.hops,candidate.const_by_channel,candidate.v.bose,candidate.v.lo_plus,candidate.v.lo_minus,
        candidate.geo.offsets,candidate.geo.voltage,candidate.geo.reach,candidate.nb,
        candidate.v.acoustic,candidate.v.alloy,candidate.v.interface_probes,
        candidate.spin_degeneracy,candidate.current_scale,candidate.density_scale,candidate.target_dimless)
    actual == expected ||
        throw(ArgumentError("kernel target must preserve the Green input, bands, measures, LO translations and physical scales"))
    return target,candidate
end

# При прямом сдвиге LO Solver повторно строит только первый канал.
# Сверяем ответ с параметрами фактического вызова, включая унаследованный рецепт.
function _linked_collision_usage(options,summary)
    projected = options.projection_for_collision
    direct = !isnothing(options.direct_lo_displacement)
    expected = projected ? "positive adaptive hat projection" :
        "nodal occupation with adaptive charge coefficients"
    transfer = direct ? "direct shifted Dyson arguments" : "standard Bose-weighted adjoint pair"
    haskey(summary,"projected_input") && haskey(summary,"projected_fresh") &&
        get(summary,"collision_occupation",nothing)==expected &&
        get(summary,"LO_occupation_transfer",nothing)==transfer ||
        error("linked map used a different projection or LO occupation transfer")
    measure = projected ? "projected" : "normalized-nodal"
    return (;normalization="projected",other_channels=measure,
        LO=direct ? "direct_shifted_dyson" : measure,stored_current="projected_fresh")
end

function _execute_linked_run(directory, options; prepared_input=nothing)
    start = time_ns()
    counter = LinkedDysonCounter()
    return _with_execution_threads() do
        event = Dict{String,Any}(
            "schema"=>"qcl-negf-linked-run/v1",
            "input"=>Dict{String,Any}("directory"=>abspath(directory)),
            "core"=>_package_revision(QCLNEGF),"runner"=>_package_revision(@__MODULE__),
            "source_identity"=>_linked_package_identity(),
            "environment"=>_runtime_toolchain_provenance(),
            "convergence_status"=>"not_assessed","physical_validation_status"=>"not_assessed",
            "mode"=>merge(copy(options.recipe),Dict("requested_workers"=>options.workers,
                "requested_chunk_workers"=>options.chunks)),
            "archive_comparisons"=>[], "metrics"=>nothing, "state"=>nothing, "error"=>nothing,
        )
        try
            event["admission"] = _admit_execution_resources()
            checkpoint = if !isnothing(prepared_input)
                prepared_input
            elseif isnothing(options.historical_recipe)
                _read_linked_checkpoint(directory;load_seed=isnothing(options.resume))
            else
                _read_linked_historical_checkpoint(directory,options.historical_recipe)
            end
            merge!(event["input"],checkpoint.identity)
            layer_passport = _read_linked_layer_passport(options.layer_passport)
            checkpoint = _admit_linked_input(checkpoint,layer_passport)
            passport_sha = checkpoint.layer_passport_sha
            event["input"]["required_spatial_faces_nm"] = checkpoint.required_spatial_faces
            event["input"]["layer_device_binding"] = checkpoint.layer_device_binding
            if !isnothing(passport_sha)
                event["input"]["layer_passport_sha256"] = passport_sha
                event["input"]["layer_passport_file_sha256"] = layer_passport.digest
            end
            strict_build = options.strict_build ? _production_build_record(;strict=true) : nothing
            options.strict_build && (event["strict_build"] = strict_build)
            restored = isnothing(options.resume) ? nothing :
                _restore_linked_restart(options.resume,checkpoint;strict_build,layer_passport_sha=passport_sha,
                    required_spatial_faces=checkpoint.required_spatial_faces)
            p, seed, previous_step, recipe = isnothing(restored) ?
                (checkpoint.problem,checkpoint.seed,get(checkpoint.identity,"historical_map_number",0),options.recipe) :
                (restored.p,restored.seed,restored.step,restored.recipe)
            (;refinement,quadrature) = _linked_recipe_controls(recipe)
            quantum = get(checkpoint.identity,"lo_displacement",nothing)
            _check_linked_recipe(p,recipe;quantum)
            radial_nodes = isnothing(restored) ? checkpoint.radial_nodes : restored.radial_nodes
            radial_transition = nothing
            radial_history = isnothing(restored) ? Dict{String,Any}[] : restored.radial_history
            if !isnothing(options.radial_target)
                checkpoint,p,seed,radial_nodes,radial_transition = _linked_radial_transition(
                    options.radial_target,checkpoint,p,seed,recipe,radial_nodes,options.radial_refinement;counter,layer_passport)
                radial_transition["source_step"] = previous_step
                push!(radial_history,radial_transition)
            end
            if !isnothing(options.kernel_target)
                target,p = _linked_kernel_target(options.kernel_target,checkpoint,p,recipe,radial_nodes;layer_passport)
                event["kernel_transition"] = Dict(
                    "from_input_id"=>checkpoint.identity["id"],"target_input_id"=>target.identity["id"],
                    "source_step"=>previous_step,
                    "target_asset_sha256"=>target.identity["asset_sha256"],
                )
                checkpoint = target
            end
            merge!(event["mode"],recipe)
            observed = event["admission"]
            cpu_limit = min(observed["julia_threads"],observed["effective_logical_cpus"])
            workers = min(options.workers,cpu_limit)
            chunk_workers = min(options.chunks,cpu_limit)
            event["mode"]["workers"] = workers
            event["mode"]["chunk_workers"] = chunk_workers
            projector = Dict("fixed"=>project_linked_uniform, "uniform"=>project_linked_uniform,
                "resonance"=>project_linked, "distance"=>project_linked_economical)[recipe["projector"]]
            map_options = (;projector, quadrature, counter, selected_rows=recipe["solve"]=="selected",
                projection_for_collision=recipe["collision_measure"]=="projected",
                order=recipe["order"], subdivisions=recipe["subdivisions"],workers,chunk_workers,
                direct_lo_displacement=get(recipe,"direct_lo_displacement",nothing))
            spatial_transition = nothing
            spatial_history = isnothing(restored) ? Dict{String,Any}[] : restored.spatial_history
            if !isempty(options.spatial_targets)
                checkpoint,p,seed,spatial_transition = _linked_spatial_transition(
                    options.spatial_targets,checkpoint,p,seed,recipe,radial_nodes,
                    options.spatial_selection,options.spatial_loss,map_options;layer_passport)
                spatial_transition["source_step"] = previous_step
                push!(spatial_history,spatial_transition)
            end
            event["map_admission"] = _linked_map_admission(p,recipe,options)
            if !isnothing(radial_transition) || !isnothing(spatial_transition) || !isnothing(options.kernel_target)
                _check_linked_recipe(p,recipe;quantum=get(checkpoint.identity,"lo_displacement",nothing))
            end
            next = nothing
            if isnothing(options.checkpoint)
                result = linked_fresh_map(p,seed;map_options...)
            else
                uniform_storage = isnothing(restored) && haskey(recipe,"storage_subdivisions") ?
                    (;subdivisions=recipe["storage_subdivisions"],lo_displacement=recipe["lo_displacement"]) : nothing
                advanced = advance_linked(p,seed;mixing=recipe["mixing"],energy_refinement=refinement,
                    uniform_storage,map_options...)
                p, result = advanced.problem, advanced.result
                adaptation = isnothing(advanced.adaptation) ? nothing :
                    Dict(string(key)=>value for (key,value) in pairs(advanced.adaptation))
                next = advanced.next
                event["linked_step"] = Dict{String,Any}(
                    "energy_axis"=>p.en,"energy_weights"=>p.we,"energy_adaptation"=>adaptation,
                    "radial_transition"=>radial_transition,"spatial_transition"=>spatial_transition)
            end
            if !isnothing(restored)
                event["continuation"] = (;source_step=restored.step, producer=restored.producer,
                    state_sha256=restored.state_sha256,previous_confirmations_reused=false)
            end
            event["collision_usage"] = _linked_collision_usage(map_options,result.summary)
            event["metrics"] = result.summary
            width = max(workers,chunk_workers)
            event["mode"]["phase_worker_limits"] = (;projection_rings=min(workers,p.nk),
                projection_chunks=chunk_workers,nodal=min(width,p.ne),collision=min(8,width,p.ne),
                residual=min(width,length(COLLISION_CHANNELS)*p.nk))
            event["axis_units"] = _linked_axis_units(p,checkpoint.identity)
            event["active_input_id"] = checkpoint.identity["id"]
            event["active_spatial_mesh"] = (;faces_nm=checkpoint.current_midpoints,
                required_faces_nm=checkpoint.required_spatial_faces,
                layer_passport_sha256=checkpoint.layer_passport_sha,device_binding=checkpoint.layer_device_binding)
            event["state"] = _linked_current_state(p,checkpoint.current_midpoints,result.projected)
            if !isnothing(options.action)
                event["lo_action"] = _write_linked_action(options.action,p,result.source,
                    checkpoint.identity["id"];identity=checkpoint.identity)
            end
            comparison = [_linked_compare_archive(path,result,p,checkpoint.identity) for path in options.references]
            event["archive_comparisons"] = comparison
            if !isnothing(next)
                receipt = _write_linked_restart(options.checkpoint,checkpoint,p,next,
                    previous_step+1,recipe;producer_core=event["core"],producer_runner=event["runner"],strict_build,
                    source_identity=event["source_identity"],
                    radial_history,radial_nodes,spatial_history,layer_passport_sha=checkpoint.layer_passport_sha,
                    required_spatial_faces=checkpoint.required_spatial_faces)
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
        event["dyson_node_solves"] = linked_dyson_count(counter)
        return event
    end
end

function _check_linked_destinations(options,output=nothing)
    paths = filter(!isnothing,[output,options.checkpoint,options.action])
    allunique(abspath.(paths)) || throw(ArgumentError("linked output, action and checkpoint must use distinct paths"))
    for path in paths
        (ispath(path) || islink(path)) && throw(ArgumentError("linked output already exists: $path"))
    end
end

"""Run one linked map on a sealed source. Returns the event, including any execution failure."""
function run_linked_map(input::AbstractString,arguments::AbstractVector{<:AbstractString}=String[])
    options = _linked_options(arguments)
    _check_linked_destinations(options)
    return _execute_linked_run(input,options)
end
public run_linked_map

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
    options = _linked_options(arguments[3:end])
    _check_linked_destinations(options,output)
    event = _execute_linked_run(input,options)
    path = _write_linked_event(output,event)
    isnothing(event["error"]) || println(stderr,event["error"])
    println(path)
    return event["exit_code"]
end
