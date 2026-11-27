using Pkg

function runtime()
    core = Pkg.dependencies()[Base.PkgId(QCLNEGF).uuid]
    actual = realpath(dirname(dirname(pathof(QCLNEGF))))
    realpath(core.source) == actual || error("Loaded Core differs from selected dependency")
    string(core.tree_hash) == CORE_TREE || error("Core tree differs from DAG 154")
    manifest = joinpath(dirname(Base.active_project()),"Manifest.toml")
    Dict("core_commit"=>CORE_COMMIT,"core_tree_sha1"=>CORE_TREE,
        "core_source_path"=>actual,"runner_manifest_sha256"=>sha(manifest),
        "julia_version"=>string(VERSION),"julia_threads"=>Threads.nthreads(:default),
        "blas_threads"=>BLAS.get_num_threads(),"kernel"=>string(Sys.KERNEL),
        "architecture"=>string(Sys.ARCH),"blas"=>string(BLAS.get_config()))
end

function write_complex(file, path, value)
    write(file,path*"_real",real.(value))
    write(file,path*"_imag",imag.(value))
end

function write_hdf5(callback, path)
    temp = path*".partial"
    ispath(path) && error("Existing output: $path")
    h5open(callback,temp,"w")
    mv(temp,path)
end

function write_reference(output, plan, basis)
    start = time_ns()
    wall_inputs = @elapsed m = model(plan,basis)
    wall_reference = @elapsed data = references(m)
    file_path = joinpath(output,"references.h5")
    write_hdf5(file_path) do file
        file["schema"] = "v843-fullq-reference-pairs/1"
        file["plan_sha256"] = HISTORICAL_PLAN
        file["basis_sha256"] = HISTORICAL_BASIS
        file["coordinate_frame_sha256"] = m.input["coordinate_frame_sha256"]
        for field in ("local_diagonal_frames_sha256","local_coherent_frames_sha256")
            file[field] = m.input[field]
        end
        file["core_tree_sha1"] = CORE_TREE
        file["node_counts"] = collect(REFERENCE_COUNTS)
        file["radial_weights_core"] = m.c.grids.wᵏ
        file["radial_k_nm_inverse"] = m.input["radial_k_nm_inverse"]
        file["order_julia"] = "q row,q column,outgoing ring,incoming ring,field,reference node count"
        write_complex(file,"pair_action",data)
    end
    stats = Dict(
        "schema"=>"v843-fullq-reference/1","science_status"=>"pass",
        "input"=>m.input,"runtime"=>runtime(),
        "reference_nodes"=>collect(REFERENCE_COUNTS),"references_h5_sha256"=>sha(file_path),
        "reference_shape_julia"=>collect(size(data)),"actual_distinct_kernel_evaluations_per_pair"=>last(REFERENCE_COUNTS),
        "coordinate_block_angles"=>COORDINATE_BLOCK,
        "reference_wall_seconds"=>wall_reference,"input_wall_seconds"=>wall_inputs,
        "wall_seconds"=>(time_ns()-start)/1e9,"artifact_bytes"=>filesize(file_path))
    write_toml(joinpath(output,"measurement.toml"),stats)
end

function load_reference(path,m)
    h5open(path,"r") do f
        read(f["schema"]) == "v843-fullq-reference-pairs/1" || error("Invalid Q reference schema")
        read(f["plan_sha256"]) == HISTORICAL_PLAN || error("Q reference plan mismatch")
        read(f["basis_sha256"]) == HISTORICAL_BASIS || error("Q reference basis mismatch")
        read(f["core_tree_sha1"]) == CORE_TREE || error("Q reference Core mismatch")
        read(f["radial_weights_core"]) == m.c.grids.wᵏ || error("Q reference radial weights differ")
        read(f["radial_k_nm_inverse"]) == m.input["radial_k_nm_inverse"] || error("Q reference radial nodes differ")
        for field in ("coordinate_frame_sha256","local_diagonal_frames_sha256","local_coherent_frames_sha256")
            read(f[field]) == m.input[field] || error("Q reference input frame mismatch for $field")
        end
        read(f["node_counts"]) == collect(REFERENCE_COUNTS) || error("Unexpected Q reference nodes")
        r,_,nk,_ = size(m.frames)
        expected = (r,r,nk,nk,2,length(REFERENCE_COUNTS))
        all(==(expected),(size(f["pair_action_real"]),size(f["pair_action_imag"]))) ||
            error("Wrong Q reference pair-action shape")
        reference = complex.(read(f["pair_action_real"]),read(f["pair_action_imag"]))
        all(isfinite,reference) || error("Nonfinite Q reference")
        return reference
    end
end

function pair_metrics(candidate, reference, coarse)
    _,_,nk,_,nf = size(candidate)
    metric(fn) = [fn(view(candidate,:,:,o,i,f),view(reference,:,:,o,i,f),view(coarse,:,:,o,i,f))
        for o in 1:nk, i in 1:nk, f in 1:nf]
    abs_error = metric((a,b,c)->norm(a-b))
    reference_norm = metric((a,b,c)->norm(b))
    refine_absolute = metric((a,b,c)->norm(c-b))
    denominator = max.(reference_norm,FLOOR)
    return Dict("absolute"=>abs_error,"reference_norm"=>reference_norm,
        "relative"=>abs_error./denominator,"refinement_absolute"=>refine_absolute,
        "refinement_relative"=>refine_absolute./denominator,"floor_used"=>UInt8.(reference_norm .< FLOOR))
end

function pair_row(metrics, m, o, i, f)
    k = m.input["radial_k_nm_inverse"]
    row = Dict{String,Any}(key=>v[o,i,f] for (key,v) in metrics)
    row["floor_used"] = Bool(row["floor_used"])
    row["outgoing_index"] = o
    row["incoming_index"] = i
    row["outgoing_nm_inverse"] = k[o]
    row["incoming_nm_inverse"] = k[i]
    row["status"] = decision(row["relative"],row["refinement_relative"])
    return row
end

function action_comparison(result,ref,coarse,wk,f)
    refnorm = weighted_norm(ref,wk,f)
    err = weighted_norm(result-ref,wk,f)
    refine = weighted_norm(coarse-ref,wk,f)
    relative, refine_relative = err/max(refnorm,FLOOR),refine/max(refnorm,FLOOR)
    return Dict("absolute"=>err,"reference_norm"=>refnorm,"relative"=>relative,
        "refinement_absolute"=>refine,"refinement_relative"=>refine_relative,
        "floor_used"=>refnorm<FLOOR,"status"=>decision(relative,refine_relative))
end

function measure(case_file, plan, basis, output, archive_ref=nothing)
    start = time_ns()
    c, rule = read_case(case_file)
    runtime_row = runtime()
    wall_inputs = @elapsed m = model(plan,basis)
    wall_reference = @elapsed refs = isnothing(archive_ref) ? references(m) : load_reference(archive_ref,m)
    wall_candidate = @elapsed candidate = evaluate_candidate(m,rule)
    wk = m.c.grids.wᵏ
    nk = length(wk)
    historical, coarse, fine = (view(refs,:,:,:,:,:,j) for j in eachindex(REFERENCE_COUNTS))
    metric_updated = pair_metrics(candidate.production,fine,coarse)
    metric_historical = pair_metrics(candidate.production,coarse,historical)
    metric_algebra = pair_metrics(candidate.production,candidate.direct,candidate.direct)
    ragg = [weighted_action(view(refs,:,:,:,:,:,j),wk) for j in eachindex(REFERENCE_COUNTS)]
    oracle, reconstructed = [weighted_action(p,wk) for p in (candidate.direct,candidate.production)]
    field_rows = map(1:2) do f
        full = candidate.core
        same_abs = weighted_norm(full-oracle,wk,f)
        same = same_abs/max(weighted_norm(oracle,wk,f),FLOOR)
        assembled = weighted_norm(full-reconstructed,wk,f)/max(weighted_norm(reconstructed,wk,f),FLOOR)
        # Inspect the unsymmetrized pair and final coordinate actions in
        # addition to the inherently Hermitian unpacked Core representation.
        audit = (view(full,:,:,:,f),view(oracle,:,:,:,f),view(reconstructed,:,:,:,f),
            reshape(view(candidate.production,:,:,:,:,f),size(full,1),size(full,2),nk^2),
            reshape(view(candidate.direct,:,:,:,:,f),size(full,1),size(full,2),nk^2))
        herm = maximum(norm(A-A')/max(norm(A),FLOOR) for matrices in audit for A in eachslice(matrices;dims=3))
        psd = minimum(eigmin(Hermitian(A))/max(norm(A),FLOOR)
            for matrices in audit for A in eachslice(matrices;dims=3))
        same_pair = maximum(view(metric_algebra["relative"],:,:,f))
        alg_ok = max(same,assembled,herm,same_pair,-psd) <= ALGEBRA
        hist = action_comparison(full,ragg[2],ragg[1],wk,f)
        updated = action_comparison(full,ragg[3],ragg[2],wk,f)
        max_o,max_i = Tuple(argmax(view(metric_updated["relative"],:,:,f)))
        old_o,old_i = Tuple(argmax(view(metric_historical["relative"],:,:,f)))
        row = Dict("name"=>FIELD_NAMES[f],"same_discretization_absolute"=>same_abs,
            "same_discretization_relative"=>same,"same_discretization_worst_pair_relative"=>same_pair,
            "packed_vs_sum_pairs_relative"=>assembled,"hermiticity_relative"=>herm,
            "minimum_psd_relative"=>psd,"algebra_status"=>(alg_ok ? "pass" : "reject"),
            "status"=>(alg_ok ? updated["status"] : "reject"),
            "historical"=>hist,"updated"=>updated,"worst_pair"=>pair_row(metric_updated,m,max_o,max_i,f),
            "endpoint_pair"=>pair_row(metric_updated,m,nk,nk,f),
            "historical_worst_pair"=>pair_row(metric_historical,m,old_o,old_i,f),
            "historical_endpoint_pair"=>pair_row(metric_historical,m,nk,nk,f))
        if c["rule"] == "uniform" && c["nodes"] == 128
            original = HISTORICAL_ERRORS[f]
            row["dag154_archived_relative"] = original
            row["dag154_reproduction_absolute_difference"] = abs(hist["relative"]-original)
            row["dag154_reproduction_status"] = row["dag154_reproduction_absolute_difference"] <= ALGEBRA ? "pass" : "reject"
            row["dag154_reproduction_status"] == "pass" || (row["status"]="reject")
        end
        row
    end
    file_path = joinpath(output,"measurement.h5")
    write_hdf5(file_path) do file
        file["schema"] = "v843-fullq-observables/1"
        file["case_id"] = c["id"]
        file["case_sha256"] = sha(case_file)
        file["field_names"] = collect(FIELD_NAMES)
        file["radial_k_nm_inverse"] = m.input["radial_k_nm_inverse"]
        file["radial_weights_core"] = wk
        file["energy_eV"] = m.c.grids.ε .* m.c.scales.E₀_eV
        file["energy_weights_core"] = m.c.grids.wᴱ
        file["coordinate_z_nm"] = m.c.grids.x .* m.input["length_scale_nm"]
        file["coordinate_weights_core"] = m.c.grids.wˣ
        file["donor_sheet_profile_m2"] = m.donor_sheet
        file["donor_volume_profile_core"] = m.c.profiles.Nᴰ
        file["angular_nodes_rad"] = rule.angles
        file["angular_weights_normalized"] = rule.weights
        file["kernel_evaluations_by_pair"] = candidate.evaluated
        file["pair_axes_julia"] = "outgoing ring,incoming ring,field"
        file["action_axes_julia"] = "q row,q column,outgoing ring,field"
        write_complex(file,"coordinate_projection_Q",m.b.Q)
        write_complex(file,"test_fields_local_Q",m.frames)
        action = create_group(file,"action")
        write_complex(action,"core",candidate.core)
        write_complex(action,"same_nodes_oracle",oracle)
        write_complex(action,"sum_production_pairs",reconstructed)
        for (reference_count,values) in zip(REFERENCE_COUNTS,ragg)
            write_complex(action,"reference_uniform_$reference_count",values)
        end
        group = create_group(file,"pairs")
        for (name,stats) in (("updated",metric_updated),("historical",metric_historical),("same_nodes",metric_algebra))
            subgroup = create_group(group,name)
            for (key,values) in stats
                subgroup[key] = values
            end
        end
    end
    statuses = [f["status"] for f in field_rows]
    status = any(==("reject"),statuses) ? "reject" : all(==("pass"),statuses) ? "pass" : "unresolved"
    summary = Dict{String,Any}(
        "schema"=>"v843-fullq-measurement/1","case_id"=>c["id"],"case_sha256"=>sha(case_file),
        "input"=>m.input,"runtime"=>runtime_row,"quadrature"=>rule_record(c,rule;evaluated=first(candidate.evaluated)),
        "reference"=>Dict("historical_uniform_nodes"=>[1024,2048],"updated_uniform_nodes"=>[2048,4096],
            "coordinate_block_angles"=>COORDINATE_BLOCK,"locally_recomputed"=>isnothing(archive_ref)),
        "criteria"=>Dict("full_action_relative"=>ACTION_LIMIT,"worst_pair_relative"=>ACTION_LIMIT,
            "reference_unresolved_at_relative"=>REFINEMENT_LIMIT,"algebra_relative"=>ALGEBRA,"floor_core"=>FLOOR),
        "wall_seconds"=>(time_ns()-start)/1e9,"input_wall_seconds"=>wall_inputs,
        "candidate_wall_seconds"=>wall_candidate,"reference_wall_seconds"=>wall_reference,
        "measurement_h5_sha256"=>sha(file_path),"measurement_h5_bytes"=>filesize(file_path),
        "science_status"=>status,"fields"=>field_rows,"two_point_control"=>two_point_control(m))
    if !isnothing(archive_ref)
        summary["reference"]["references_h5_sha256"] = sha(archive_ref)
    end
    write_toml(joinpath(output,"measurement.toml"),summary)
end
