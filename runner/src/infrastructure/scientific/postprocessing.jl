"""
Строит научные проекции по сохранённым данным без повторного решения NEGF.

Доступны операции `iv`, `differential_conductance`, `gain_voltage`,
`populations`, `density_map`, `potential_map`, `energy_density_map`,
`optical_map` и `optical_recompute`. Для `optical_recompute` требуются
сохранённое полное состояние и значения `photon_energies` с единицами Unitful.
Нехватка обязательных данных отражается в статусе операции. Проекции для
отображения сохраняют описание использованной выборки.
"""
function postprocess_series(
    directory::AbstractString;
    operations = [
        "iv",
        "gain_voltage",
        "populations",
        "density_map",
        "potential_map",
        "energy_density_map",
        "optical_map",
    ],
    output_directory::AbstractString = joinpath(directory, "analysis"),
    photon_energies = nothing,
)
    series, root=_read_series(directory)
    output=abspath(output_directory)
    mkpath(output)
    supported=Set((
        "iv",
        "differential_conductance",
        "gain_voltage",
        "populations",
        "density_map",
        "potential_map",
        "energy_density_map",
        "optical_map",
        "optical_recompute",
    ))
    all(x->x in supported, operations) ||
        throw(ArgumentError("unsupported postprocessing operation"))
    derived=Dict{String,Any}(
        "schema"=>"qcl-negf-derived-result-v2",
        "source_plan_fingerprint"=>series["plan_fingerprint"],
        "stationary_result"=>relpath(joinpath(root, "series_result.json"), output),
        "operations"=>Dict{String,Any}(),
        "figures"=>Any[],
    )
    rows=series["points"]
    projections=_projection_index(operations)
    for operation in operations
        try
            value=if operation=="optical_recompute"
                photon_energies===nothing && throw(
                    ArgumentError(
                        "optical_recompute requires an explicit Unitful photon_energies vector and saved full state",
                    ),
                )
                _recompute_optics(rows, root, output, photon_energies)
            elseif operation in ("iv", "gain_voltage", "differential_conductance")
                _scalar_series(rows, operation)
            elseif operation=="optical_map"
                _optical_series(rows, root, projections)
            else
                _projection_series(rows, root, operation, projections)
            end
            derived["operations"][operation]=Dict("status"=>"completed", "data"=>value)
            if operation in ("iv", "gain_voltage", "differential_conductance")
                field=operation=="iv" ? "current_density_A_per_m2" :
                      operation=="gain_voltage" ? "gain_peak_per_cm" :
                      "differential_conductance_A_per_m2_V"
                ylabel=operation=="iv" ? "Current density" :
                       operation=="gain_voltage" ? "Peak gain" :
                       "Differential conductance density"
                unit=operation=="iv" ? "A/m²" :
                     operation=="gain_voltage" ? "cm⁻¹" : "A/(m² V)"
                curves=Any[]
                for selected in _continuous_segments(value)
                    first_row=first(selected)
                    key=_curve_key(first_row)
                    push!(
                        curves,
                        Dict(
                            "id"=>join(string.(key), "/")*"/$(first_row["order"])",
                            "label"=>"$(key[2]), T=$(key[3]) K, LO=$(key[4]) K",
                            "x"=>[item["voltage_per_period_V"] for item in selected],
                            "y"=>[item[field] for item in selected],
                            "quality"=>[item["quality"] for item in selected],
                            "scientific_status"=>[item["scientific_status"] for item in selected],
                            "connect"=>[_stationary_candidate(item) for item in selected],
                        ),
                    )
                end
                push!(
                    derived["figures"],
                    Dict(
                        "id"=>operation,
                        "title"=>ylabel*" versus voltage per period",
                        "x"=>Dict("label"=>"Voltage per period", "unit"=>"V"),
                        "y"=>Dict("label"=>ylabel, "unit"=>unit),
                        "series"=>curves,
                    ),
                )
            end
        catch error
            error isa InterruptException && rethrow()
            derived["operations"][operation]=Dict(
                "status"=>"insufficient_data",
                "message"=>sprint(showerror, error),
            )
        end
    end
    derived=_finite_scientific_value(derived)
    derived["fingerprint"]=bytes2hex(sha256(canonical_bytes(derived)))
    _scientific_json(joinpath(output, "derived_result.json"), derived)
    _observability_atomic_text(joinpath(output, "report.md")) do io
        println(
            io,
            "# ",
            series["name"],
            "\n\nSaved-data analysis; no solver was executed.\n",
        )
        println(io, "Result status: `", series["status"], "`")
        println(io, "\nFrozen plan: `", series["plan_fingerprint"], "`\n")
        println(io, "| Point | T (K) | Bias per period (V) | Process | Iterative convergence | Physical candidate | Discretization | Operator | Campaign verdict |")
        println(io, "|---|---|---|---|---|---|---|---|---|")
        for row in rows
            coordinates = row["coordinates"]
            status = row["scientific_status"]
            println(
                io,
                "| `", row["id"], "` | ", coordinates["temperature_K"],
                " | ", coordinates["voltage_per_period_V"], " | ", status["process"],
                " | ", status["iterative_convergence"], " | ", status["physical_candidate"],
                " | ", status["discretization"], " | ", status["operator"],
                " | ", status["campaign_verdict"], " |",
            )
        end
        println(io)
        println(io, "| Operation | Status |\n|---|---|")
        for op in operations
            item=derived["operations"][op]
            println(io, "| ", op, " | ", item["status"], " |")
        end
        println(
            io,
            "\nThe primary current is J(V_period,T). No contacts, series resistance or device geometry were inferred.\n\n## Research notes\n\n_Add manual interpretation and model validation here._",
        )
    end
    return derived
end
_stationary_candidate(row) =
    row["scientific_status"]["process"] == "completed" &&
    row["scientific_status"]["physical_candidate"] == "passed"

# Historical files do not describe the relation between queue units.
_curve_key(p) = (get(p,"branch_id",p["execution_id"]), p["branch"], p["temperature_K"],
                 get(p,"lo_temperature_K",nothing))

function _continuous_segments(rows)
    segments = Vector{Vector{Any}}()
    for key in unique(_curve_key(p) for p in rows)
        group = sort!([p for p in rows if _curve_key(p)==key]; by=p->p["order"])
        last_order = 0
        for p in group
            order = p["order"]
            order > last_order || throw(ArgumentError("duplicate or invalid voltage order"))
            (last_order==0 || order!=last_order+1) && push!(segments, Any[])
            push!(last(segments),p)
            last_order=order
        end
    end
    return segments
end

function _scalar_series(rows, operation)
    field=operation=="gain_voltage" ? "gain_peak_per_cm" : "current_density_A_per_m2"
    output=Any[]
    for point in rows
        operation=="gain_voltage" && !_stationary_candidate(point) && continue
        haskey(point["observables"], field) || continue
        value=point["observables"][field]
        value isa Real && isfinite(value) || continue
        coordinates=point["coordinates"]
        push!(
            output,
            Dict{String,Any}(
                "point_id"=>point["id"],
                "execution_id"=>point["execution_id"],
                "branch"=>coordinates["branch"],
                "branch_id"=>get(coordinates,"branch_id",point["execution_id"]),
                "lo_temperature_K"=>get(coordinates,"lo_temperature_K",nothing),
                "order"=>coordinates["order"],
                "temperature_K"=>coordinates["temperature_K"],
                "voltage_per_period_V"=>coordinates["voltage_per_period_V"],
                field=>value,
                "quality"=>point["quality"],
                "scientific_status"=>point["scientific_status"],
            ),
        )
    end
    isempty(output) && throw(ArgumentError("saved point observables do not contain $field"))
    if operation=="differential_conductance"
        measured=filter(_stationary_candidate,output)
        output=Any[]
        for selected in _continuous_segments(measured)
            length(selected) >= 2 || continue
            append!(output, selected)
            derivative=differential_conductance(
                Float64[p["voltage_per_period_V"] for p in selected],
                Float64[p[field] for p in selected],
            )
            for (point, value) in zip(selected, derivative)
                point["differential_conductance_A_per_m2_V"]=value
            end
        end
        isempty(output) && throw(ArgumentError("dJ/dV requires adjacent stationary points"))
    end
    return output
end

function _projection_datasets(operation)
    operation=="energy_density_map" &&
        return ["axes/z_nm", "axes/energy_eV", "observables/spatial_energy_density"]
    operation=="populations" && return ["basis/sheet_density_matrix_per_m2"]
    operation=="density_map" && return ["axes/z_nm", "observables/density_per_m3"]
    operation=="optical_map" && return ["optical"]
    operation=="potential_map" || return String[]
    return [
        "axes/z_nm",
        (
            "observables/potential_"*kind*"_eV" for
            kind in ("structure", "external", "hartree", "total")
        )...,
    ]
end

function _projection_index(operations)
    datasets=Set(dataset for op in operations for dataset in _projection_datasets(op))
    return (; datasets, generations=Dict{String,Union{NamedTuple,Exception}}())
end

# Индекс действует в пределах одного postprocess_series. Фиксируем свойства
# файлов до проверки SHA, чтобы заметить замену и при чтении наборов HDF5,
# и при последующих обращениях к тому же поколению.
function _inspect_generation(path, bytes, digest, stamps, datasets)
    directory=dirname(path)
    manifest=YAML.load(String(bytes); dicttype = Dict{String,Any})
    for artifact in manifest["artifacts"]
        file=_result_path(directory, artifact["path"])
        stamps[file]=lstat(file)
        if artifact["role"]=="recovery"
            physical=joinpath(dirname(file), "physics.h5")
            stamps[physical]=lstat(physical)
        end
    end
    commit=verify_point_artifacts(path)
    candidates=[a for a in commit["artifacts"] if a["role"]=="physics.analysis"]
    length(candidates)<=1 ||
        throw(ArgumentError("point has no unambiguous native analysis artifact"))
    analysis=if !isempty(candidates)
        record=only(candidates)
        file=_result_path(directory, record["path"])
        available=h5open(file, "r") do io
            Set(name for name in datasets if haskey(io, name))
        end
        (; path=file, sha256=record["sha256"], available)
    end
    return (; digest, stamps, analysis, parent=get(commit, "science_parent_commit", nothing))
end

function _projection_generation(index, path, parent=nothing)
    check(digest) = parent===nothing || digest==parent["sha256"] ||
        throw(ArgumentError("science parent digest differs"))
    generation=get!(index.generations, path) do
        stamps=Dict(path=>lstat(path))
        isfile(stamps[path]) || throw(ArgumentError("expected a regular point commit"))
        bytes=read(path)
        digest=bytes2hex(sha256(bytes))
        check(digest)
        try
            _inspect_generation(path, bytes, digest, stamps, index.datasets)
        catch error
            error isa InterruptException && rethrow()
            error
        end
    end
    generation isa Exception && throw(generation)
    check(generation.digest)
    all(lstat(file)==stamp for (file, stamp) in generation.stamps) ||
        throw(ArgumentError("committed generation changed during postprocessing"))
    return generation
end

function _analysis_artifact(point, root, index)
    commit_path=get(point["data"], "result_commit", nothing)
    commit_path===nothing &&
        throw(ArgumentError("point has no committed scientific artifacts"))
    absolute=_result_path(root, commit_path)
    generation=_projection_generation(index, absolute)
    if generation.analysis===nothing && generation.parent!==nothing
        parent=generation.parent
        directory=dirname(dirname(absolute))
        path=_result_path(directory, parent["path"])
        _result_path(realpath(root), realpath(path))
        generation=_projection_generation(index, path, parent)
    end
    generation.analysis===nothing &&
        throw(ArgumentError("point has no unambiguous native analysis artifact"))
    return generation.analysis
end

function _projection_series(rows, root, operation, index)
    datasets=_projection_datasets(operation)
    result=Any[]
    for point in rows
        get(point["data"], "result_commit", nothing)===nothing && continue
        analysis=_analysis_artifact(point, root, index)
        issubset(datasets, analysis.available) ||
            throw(ArgumentError("required native $(operation) datasets absent"))
        push!(
            result,
            Dict(
                "point_id"=>point["id"],
                "execution_id"=>point["execution_id"],
                "coordinates"=>point["coordinates"],
                "quality"=>point["quality"],
                "native_grid"=>true,
                "data"=>Dict(
                    "artifact"=>replace(relpath(analysis.path, root), '\\'=>'/'),
                    "sha256"=>analysis.sha256,
                    "datasets"=>datasets,
                ),
            ),
        )
    end
    isempty(result) &&
        throw(ArgumentError("$(operation) requires committed native physics"))
    return result
end

function _optical_series(rows, root, index)
    result=Any[]
    for point in rows
        get(point["data"], "optical", nothing)===nothing && continue
        analysis=_analysis_artifact(point, root, index)
        "optical" in analysis.available ||
            throw(ArgumentError("saved native optical response is absent"))
        push!(
            result,
            Dict(
                "point_id"=>point["id"],
                "coordinates"=>point["coordinates"],
                "quality"=>point["quality"],
                "artifact"=>replace(relpath(analysis.path, root), '\\'=>'/'),
                "dataset"=>"optical",
            ),
        )
    end
    isempty(result) &&
        throw(ArgumentError("optical_map requires a saved annotated optical spectrum"))
    return result
end

"""Строит SVG по неизменяемым наборам HDF5 с метаданными осей."""
function render_saved_snapshot(path::AbstractString, output_directory::AbstractString)
    mkpath(output_directory)
    paths=String[]
    h5open(path, "r") do file
        _require_native_metadata(file, "qcl-negf-physics-analysis-v4")
        haskey(file, "diagnostics") ||
            throw(ArgumentError("native v3 rendering requires diagnostics"))
        _require_native_scba_tables(file["diagnostics"])
        z=read(file["axes/z_nm"])
        energy=read(file["axes/energy_eV"])
        k=read(file["axes/k_per_nm"])
        quality=String(read_attribute(file["metadata"], "quality"))
        function line(id, x, curves, title, xlabel, ylabel)
            target=joinpath(output_directory, id*".svg")
            _light_svg_series(target, x, curves; title, xlabel, ylabel)
            push!(paths, abspath(target))
        end
        line(
            "potential",
            z,
            [
                (kind, read(file["observables/potential_"*kind*"_eV"])) for
                kind in ("structure", "external", "hartree", "total")
            ],
            "Potential components",
            "z [nm]",
            "E [eV]",
        )
        line(
            "density",
            z,
            [("electron density", read(file["observables/density_per_m3"]))],
            "Electron density",
            "z [nm]",
            "n [m^-3]",
        )
        waves=_read_complex(file["basis"], "effective_wavefunctions")
        line(
            "wavefunctions",
            z,
            [("state $(i)", real.(waves[:, i])) for i in axes(waves, 2)],
            "Effective wavefunctions",
            "z [nm]",
            "amplitude [nm^-1/2]",
        )
        populations=real.(diag(_read_complex(file["basis"], "sheet_density_matrix_per_m2")))
        line(
            "populations",
            collect(1:length(populations)),
            [("population", populations)],
            "Localized state populations",
            "state",
            "sheet density [m^-2]",
        )
        for (id, dataset, x, y, xlabel, ylabel, unit, transpose) in (
            ("spectral", "spectral", energy, k, "Energy", "Momentum", "eV^-1", true),
            (
                "occupied-spectral",
                "occupied_spectral",
                energy,
                k,
                "Energy",
                "Momentum",
                "eV^-1",
                true,
            ),
            (
                "energy-density",
                "spatial_energy_density",
                z,
                energy,
                "Position",
                "Energy",
                "m^-3/eV",
                false,
            ),
        )
            values=_read_array(file["observables"], dataset)
            rows=transpose ? [values[:, i] for i in axes(values, 2)] :
                 [values[i, :] for i in axes(values, 1)]
            spec=Dict(
                "title"=>id,
                "x"=>Dict("label"=>xlabel, "unit"=>transpose ? "eV" : "nm"),
                "y"=>Dict("label"=>ylabel, "unit"=>transpose ? "nm^-1" : "eV"),
                "heatmap"=>Dict(
                    "x"=>x,
                    "y"=>y,
                    "values"=>rows,
                    "unit"=>unit,
                    "quality"=>quality,
                ),
            )
            target=joinpath(output_directory, id*".svg")
            _scientific_heatmap_svg(target, spec)
            push!(paths, abspath(target))
        end
    end
    return paths
end


function _recompute_optics(rows, root, output, photon_energies)
    all(energy->isfinite(energy) && energy>0u"eV", photon_energies) ||
        throw(ArgumentError("photon energies must be finite and positive"))
    plan=load_scientific_plan(joinpath(root, "scientific_plan.json"))
    execution_map=Dict(e.id=>e for e in plan.executions)
    result=Any[]
    for point in rows
        path=get(point["data"], "full_state", nothing)
        path===nothing && throw(
            ArgumentError(
                "point $(point["id"]) has no full_state; arbitrary optical grid requires full Green matrices, basis and grids",
            ),
        )
        execution=execution_map[point["execution_id"]]
        config=execution.configuration
        actual_inputs=replace(
            relpath(
                joinpath(dirname(_result_path(root, path)), "resolved_configuration.json"),
                root,
            ),
            '\\'=>'/',
        )
        if actual_inputs!==nothing
            raw=_mapping_input(
                load_resolved_configuration_envelope(_result_path(root, actual_inputs)),
                "state configuration",
            )
            config=_resolve_configuration(
                raw,
                ConfigurationProvenance(String[], String[], Dict{String,Vector{String}}()),
            )
        end
        built=build_configured_problem(config)
        coordinates=point["coordinates"]
        problem=retarget_problem(
            built.problem;
            V_period = coordinates["voltage_per_period_V"]*u"V",
            Tᴸ = coordinates["temperature_K"]*u"K",
            Tᴸᴼ = config.physical.Tᴸᴼ,
            energy_shift = config.algorithms.energy_shift,
        )
        commit_path = _result_path(root,point["data"]["result_commit"])
        commit = verify_point_artifacts(commit_path)
        physical = only(a for a in commit["artifacts"] if a["role"] == "physics.full")
        saved_path = _result_path(root,path)
        normpath(joinpath(dirname(commit_path),physical["path"])) == saved_path ||
            throw(ArgumentError("optical input differs from its committed native state"))
        saved=load_production_restart(
            saved_path,
            problem;
            for_analysis = true,
            archive_sha256 = physical["sha256"],
            algorithms = config.algorithms,
            solver_options = config.solver,
        )
        response=bare_bubble_optical_response(
            problem,
            saved.scba.green,
            photon_energies;
            edge_tolerance = config.study.optical_edge_tolerance,
        )
        destination=joinpath(output, "optical-"*point["id"]*".h5")
        save_optical_physics(
            destination,
            response;
            source_sha256 = bytes2hex(open(sha256, _result_path(root, path))),
        )
        eligible = _stationary_candidate(point) && any(response.trusted)
        peak = eligible ? peak_gain(response) : nothing
        push!(
            result,
            Dict(
                "point_id"=>point["id"],
                "stationary_quality"=>point["quality"],
                "photon_energy_eV"=>Float64.(ustrip.(u"eV", photon_energies)),
                "optical_hdf5"=>relpath(destination, output),
                "optical_method"=>"bare_bubble",
                "peak_status"=>!_stationary_candidate(point) ? "diagnostic_source" :
                    !eligible ? "empty_trusted_interval" : "stationary_candidate",
                "gain_peak_per_cm"=>eligible ? Float64(ustrip(u"cm^-1", peak.gain)) : nothing,
                "initial_data_sha256"=>bytes2hex(open(sha256, _result_path(root, path))),
            ),
        )
    end
    return result
end

_finite_scientific_value(value::AbstractDict) =
    Dict{String,Any}(String(k)=>_finite_scientific_value(v) for (k, v) in value)
_finite_scientific_value(value::AbstractVector) =
    [_finite_scientific_value(v) for v in value]
_finite_scientific_value(value::AbstractFloat) = isfinite(value) ? value : nothing
_finite_scientific_value(value) = value
