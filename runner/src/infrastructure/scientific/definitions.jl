struct FilesystemScientificDefinitions <: AbstractScientificDefinitionRepository end

_mapping_input(value, label) =
    value isa AbstractDict ? Dict{String,Any}(String(k)=>v for (k, v) in value) :
    throw(ArgumentError("$label must be a mapping"))
_vector_input(value, label) =
    value isa AbstractVector ? value : throw(ArgumentError("$label must be a list"))
_string_input(value, label) =
    value isa AbstractString && !isempty(value) ? String(value) :
    throw(ArgumentError("$label must be a nonempty string"))
function _keys_input(value, allowed, label)
    unknown=setdiff(Set(String.(keys(value))), Set(allowed))
    isempty(unknown) || throw(
        ArgumentError("$label has unknown fields: "*join(sort!(collect(unknown)), ", ")),
    )
    return value
end
function _identifier_input(value, label)
    id=_string_input(value, label)
    occursin(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$", id) ||
        throw(ArgumentError("$label must be a portable identifier"))
    return id
end
function _boolean_input(value, label)
    value isa Bool || throw(ArgumentError("$label must be boolean"))
    return value
end
function _positive_integer(value, label)
    value isa Integer && !(value isa Bool) && value>0 ||
        throw(ArgumentError("$label must be a positive integer"))
    return Int(value)
end
function _axis_values(value, kind)
    data=_keys_input(
        _mapping_input(value, "$kind axis"),
        ("values", "start", "stop", "step", "unit", "question"),
        "$kind axis",
    )
    unit=_string_input(get(data, "unit", nothing), "$kind.unit")
    factor=kind===:temperature ?
           (unit=="K" ? 1.0 : throw(ArgumentError("temperature unit must be K"))) :
           (
        unit=="V" ? 1.0 :
        unit=="mV" ? 0.001 : throw(ArgumentError("voltage unit must be V or mV"))
    )
    values=if haskey(data, "values")
        any(haskey(data, k) for k in ("start", "stop", "step")) &&
            throw(ArgumentError("axis values and range are exclusive"))
        _vector_input(data["values"], "axis.values")
    else
        a, b, step=(get(data, k, nothing) for k in ("start", "stop", "step"))
        all(x->x isa Real && !(x isa Bool) && isfinite(x), (a, b, step)) ||
            throw(ArgumentError("range needs finite start, stop and step"))
        step!=0 && (b-a)*step>=0 ||
            throw(ArgumentError("axis range step has wrong direction"))
        abs((b-a)/step)<=100000 || throw(ArgumentError("axis range exceeds 100001 points"))
        collect(Float64(a):Float64(step):Float64(b))
    end
    !isempty(values) && all(x->x isa Real && !(x isa Bool) && isfinite(x), values) ||
        throw(ArgumentError("axis values must be nonempty finite numbers"))
    result=Float64.(values) .* factor
    all(x->kind===:temperature ? x>0 : x>=0, result) ||
        throw(ArgumentError("axis values outside physical range"))
    return result
end
function _parse_scientific_policies(raw)
    data=_keys_input(
        _mapping_input(raw, "policies"),
        ("scba_to_poisson", "voltage", "on_child_failure"),
        "policies",
    )
    voltage=_keys_input(
        _mapping_input(get(data, "voltage", Dict()), "policies.voltage"),
        ("mode", "invalid_predecessor"),
        "policies.voltage",
    )
    return ScientificPolicies(
        Symbol(get(data, "scba_to_poisson", "inherit")),
        VoltageContinuation(
            Symbol(get(voltage, "mode", "independent")),
            Symbol(get(voltage, "invalid_predecessor", "stop_branch")),
        ),
        Symbol(get(data, "on_child_failure", "continue")),
    )
end
function _parse_scientific_outputs(raw)
    data=_keys_input(
        _mapping_input(raw, "outputs"),
        ("full_state", "optical", "projections", "intermediate_history"),
        "outputs",
    )
    return ScientificOutputs(
        _boolean_input(get(data, "full_state", false), "full_state"),
        _boolean_input(get(data, "optical", false), "optical"),
        _boolean_input(get(data, "projections", true), "projections"),
        _positive_integer(get(data, "intermediate_history", 16), "intermediate_history"),
    )
end

function _scientific_children(source, data)
    children=ScientificChild[]
    for item in _vector_input(get(data, "includes", Any[]), "includes")
        child=item isa AbstractString ? Dict{String,Any}("source"=>item) :
              _mapping_input(item, "include")
        _keys_input(child, ("source", "overrides"), "include")
        path=abspath(
            joinpath(
                dirname(source),
                _string_input(get(child, "source", nothing), "include.source"),
            ),
        )
        isfile(path) || throw(ArgumentError("missing inclusion: $source -> $path"))
        push!(
            children,
            ScientificChild(
                path,
                _mapping_input(get(child, "overrides", Dict()), "include.overrides"),
            ),
        )
    end
    selector=get(data, "select", nothing)
    if selector!==nothing
        selection=_keys_input(
            _mapping_input(selector, "select"),
            ("directory", "recursive", "include_tags", "exclude_tags", "exclude_ids"),
            "select",
        )
        directory=abspath(
            joinpath(
                dirname(source),
                _string_input(get(selection, "directory", nothing), "select.directory"),
            ),
        )
        isdir(directory) ||
            throw(ArgumentError("selection directory does not exist: $directory"))
        include_tags=Set(
            String.(_vector_input(get(selection, "include_tags", Any[]), "include_tags")),
        )
        exclude_tags=Set(
            String.(_vector_input(get(selection, "exclude_tags", Any[]), "exclude_tags")),
        )
        exclude_ids=Set(
            String.(_vector_input(get(selection, "exclude_ids", Any[]), "exclude_ids")),
        )
        recursive=_boolean_input(get(selection, "recursive", true), "recursive")
        paths=String[]
        for (root, dirs, files) in walkdir(directory)
            recursive || empty!(dirs)
            for file in files
                endswith(file, ".yaml") || endswith(file, ".yml") || continue
                path=joinpath(root, file)
                realpath(path)==realpath(source) && continue
                document=YAML.load_file(path; dicttype = Dict{String,Any})
                document isa AbstractDict &&
                get(document, "schema", nothing)=="qcl-negf-study-v2" || continue
                get(document, "kind", nothing) in ("study", "meta") || continue
                tags=Set(String.(get(document, "tags", Any[])))
                isempty(include_tags) || !isempty(intersect(tags, include_tags)) || continue
                isempty(intersect(tags, exclude_tags)) || continue
                get(document, "id", nothing) in exclude_ids && continue
                push!(paths, path)
            end
        end
        append!(children, [ScientificChild(p, Dict{String,Any}()) for p in sort!(paths)])
    end
    isempty(children) &&
        throw(ArgumentError("meta definition $source has no executable children"))
    return children
end

function read_scientific_definition(::FilesystemScientificDefinitions, requested::String)
    isfile(requested) || throw(ArgumentError("scientific definition not found: $requested"))
    source=realpath(requested)
    document = YAML.load_file(source; dicttype = Dict{String,Any})
    return _parse_scientific_definition(document, source)
end

function _named_device_sources(configuration, definition_path)
    name = _identifier_input(get(configuration, "device", nothing), "configuration.device")
    catalog_path = joinpath(
        dirname(definition_path),
        _string_input(get(configuration, "catalog", nothing), "configuration.catalog"),
    )
    catalog = _keys_input(_load_yaml_mapping(catalog_path), ("schema", "devices"), "device catalog")
    get(catalog, "schema", nothing) == "qcl-negf-device-catalog-v1" ||
        throw(ArgumentError("unsupported device catalog schema"))
    devices = _mapping_input(get(catalog, "devices", nothing), "device catalog devices")
    haskey(devices, name) || throw(ArgumentError("unknown device: $name"))
    sources = _vector_input(devices[name], "device $name")
    isempty(sources) && throw(ArgumentError("device $name requires configuration sources"))
    paths = String[]
    digests = Dict{String,String}()
    for raw in sources
        entry = _keys_input(_mapping_input(raw, "device $name source"), ("path", "sha256"), "device source")
        path = abspath(dirname(catalog_path), _string_input(get(entry, "path", nothing), "device source path"))
        expected = _string_input(get(entry, "sha256", nothing), "device source SHA-256")
        occursin(r"^[0-9a-f]{64}$", expected) ||
            throw(ArgumentError("invalid device source SHA-256: $name"))
        isfile(path) || throw(ArgumentError("missing device $name source: $(basename(path))"))
        path = realpath(path)
        haskey(digests, path) && throw(ArgumentError("duplicate device $name source: $(basename(path))"))
        digests[path] = expected
        push!(paths, path)
    end
    return paths, digests, name
end

function _parse_scientific_definition(document, source)
    data=_keys_input(
        _mapping_input(document, source),
        (
            "schema",
            "kind",
            "id",
            "name",
            "description",
            "tags",
            "configuration",
            "variants",
            "axes",
            "policies",
            "outputs",
            "includes",
            "select",
            "purpose",
            "repetitions",
            "operation",
        ),
        source,
    )
    get(data, "schema", nothing)=="qcl-negf-study-v2" ||
        throw(ArgumentError("unsupported scientific definition schema at $source"))
    kind=Symbol(get(data, "kind", "study"))
    kind in (:study, :meta) || throw(ArgumentError("kind must be study or meta"))
    id=_identifier_input(get(data, "id", nothing), "id")
    name=_string_input(get(data, "name", id), "name")
    tags=String.(_vector_input(get(data, "tags", Any[]), "tags"))
    policies=_parse_scientific_policies(get(data, "policies", Dict()))
    outputs=_parse_scientific_outputs(get(data, "outputs", Dict()))
    if kind===:meta
        any(
            haskey(data, key) for
            key in ("configuration", "variants", "axes", "repetitions")
        ) && throw(ArgumentError("meta cannot define solver axes or variants"))
        return ScientificDefinition(
            source,
            id,
            name,
            kind,
            tags,
            _scientific_children(source, data),
            String[],
            Dict{String,String}(),
            nothing,
            Dict(),
            ScientificVariant[],
            Float64[],
            nothing,
            :inferred,
            ScientificBranch[],
            policies,
            outputs,
            :research,
            1,
            :stationary,
        )
    end
    any(haskey(data, key) for key in ("includes", "select")) &&
        throw(ArgumentError("study cannot include studies; use kind: meta"))
    configuration=_keys_input(
        _mapping_input(get(data, "configuration", Dict()), "configuration"),
        ("sources", "catalog", "device", "overrides"),
        "configuration",
    )
    sources, expected_source_sha256, device = if haskey(configuration, "device") || haskey(configuration, "catalog")
        haskey(configuration, "sources") &&
            throw(ArgumentError("configuration.sources and named device are exclusive"))
        _named_device_sources(configuration, source)
    else
        paths = [
            abspath(joinpath(dirname(source), _string_input(item, "source"))) for
            item in _vector_input(get(configuration, "sources", Any[]), "sources")
        ]
        paths, Dict{String,String}(), nothing
    end
    isempty(sources) && throw(ArgumentError("study requires configuration sources or a named device"))
    operation = Symbol(get(data, "operation", "stationary"))
    operation in SCIENTIFIC_OPERATIONS || throw(ArgumentError("unsupported scientific operation"))
    overrides=_mapping_input(
        get(configuration, "overrides", Dict()),
        "configuration.overrides",
    )
    variants=ScientificVariant[]
    for item in _vector_input(
        get(data, "variants", [Dict("id"=>"baseline")]),
        "variants",
    )
        variant=_keys_input(
            _mapping_input(item, "variant"),
            ("id", "method_id", "overrides", "controlled_paths", "comparison_kind"),
            "variant",
        )
        method = _identifier_input(get(variant, "method_id", String(operation)), "variant.method_id")
        method in ("configured", String(operation)) ||
            throw(ArgumentError("method $method is unavailable for operation $operation"))
        push!(
            variants,
            ScientificVariant(
                _identifier_input(get(variant, "id", nothing), "variant.id"),
                String(operation),
                _mapping_input(get(variant, "overrides", Dict()), "variant.overrides"),
                String.(
                    _vector_input(
                        get(variant, "controlled_paths", Any[]),
                        "controlled_paths",
                    ),
                ),
                Symbol(get(variant, "comparison_kind", "controlled_axis")),
            ),
        )
    end
    isempty(variants) && throw(ArgumentError("study variants must not be empty"))
    length(unique(v.id for v in variants))==length(variants) ||
        throw(ArgumentError("duplicate variant id"))
    axes=_keys_input(
        _mapping_input(get(data, "axes", Dict()), "axes"),
        ("temperatures", "lo_temperatures", "lo_thermostat", "voltages", "branches"),
        "axes",
    )
    temperatures=_axis_values(
        get(axes, "temperatures", nothing),
        :temperature,
    )
    lo_thermostat = Symbol(get(axes,"lo_thermostat","inferred"))
    lo_thermostat in (:fixed,:lattice,:inferred) ||
        throw(ArgumentError("unknown LO thermostat mode"))
    haskey(axes,"lo_thermostat") && haskey(axes,"lo_temperatures") &&
        throw(ArgumentError("choose either LO thermostat mode or an explicit LO temperature axis"))
    lo_temperatures = if haskey(axes, "lo_temperatures")
        values = _axis_values(axes["lo_temperatures"], :temperature)
        length(values) in (1, length(temperatures)) ||
            throw(ArgumentError("lo_temperatures needs one value or one per lattice temperature"))
        length(values) == 1 ? fill(only(values), length(temperatures)) : values
    else
        nothing
    end
    branches=ScientificBranch[]
    if haskey(axes, "branches")
        haskey(axes, "voltages") &&
            throw(ArgumentError("axes branches and voltages are exclusive"))
        for item in _vector_input(axes["branches"], "branches")
            branch=_keys_input(_mapping_input(item, "branch"), ("id", "voltages"), "branch")
            push!(
                branches,
                ScientificBranch(
                    _identifier_input(get(branch, "id", nothing), "branch.id"),
                    _axis_values(get(branch, "voltages", nothing), :voltage),
                ),
            )
        end
    else
        push!(
            branches,
            ScientificBranch(
                "forward",
                _axis_values(
                    get(axes, "voltages", nothing),
                    :voltage,
                ),
            ),
        )
    end
    isempty(branches) && throw(ArgumentError("branches must not be empty"))
    length(unique(b.id for b in branches))==length(branches) ||
        throw(ArgumentError("duplicate branch id"))
    purpose=Symbol(get(data, "purpose", "research"))
    purpose in (:research, :diagnostic, :reproducibility, :benchmark) ||
        throw(ArgumentError("unknown study purpose"))
    repetitions=_positive_integer(get(data, "repetitions", 1), "repetitions")
    repetitions>1 &&
        !(purpose in (:reproducibility, :benchmark)) &&
        throw(
            ArgumentError(
                "explicit repetitions require reproducibility or benchmark purpose",
            ),
        )
    return ScientificDefinition(
        source,
        id,
        name,
        kind,
        tags,
        ScientificChild[],
        sources,
        expected_source_sha256,
        device,
        overrides,
        variants,
        temperatures,
        lo_temperatures,
        lo_thermostat,
        branches,
        policies,
        outputs,
        purpose,
        repetitions,
        operation,
    )
end

function resolve_scientific_configuration(
    ::FilesystemScientificDefinitions,
    definition,
    variant,
    inherited_overrides;
    author_inputs = nothing,
)
    source = _validate_configuration_sources(
        definition.configuration_sources;
        expected_sha256 = definition.expected_source_sha256,
        receipts = author_inputs,
    )
    base = _resolve_configuration(source.data, source.provenance)
    raw=deepcopy(base.raw)
    provenance=deepcopy(base.provenance.sources)
    for (override, origin) in (
        (definition.overrides, definition.source),
        (variant.overrides, definition.source*"#"*variant.id),
        (inherited_overrides, definition.source*"#inclusion"),
    )
        if haskey(override,"output")
            aliases=_mapping_input(override["output"],"$origin.output")
            haskey(aliases,"save_full_state") && aliases["save_full_state"]!=true &&
                throw(ArgumentError("scientific archive full_final conflicts with output.save_full_state override at $origin"))
            any(haskey(aliases,key) for key in ("archive","recovery","telemetry")) &&
                throw(ArgumentError("scientific output policy belongs to the definition output, not configuration overrides"))
        end
        _deep_merge!(raw, override, provenance, origin)
    end
    # Generated labels identify the assigning policy, not physical data sources.
    _deep_merge!(raw, Dict{String,Any}(
        "run"=>Dict{String,Any}("name"=>definition.id*"-"*variant.id),
    ), provenance, definition.source*"#generated:run-identity")
    raw["study"]=_scientific_single_study(raw["study"], definition, provenance)
    if definition.policies.scba_to_poisson !== :inherit
        _deep_merge!(raw, Dict{String,Any}(
            "solver"=>Dict{String,Any}("convergence"=>Dict{String,Any}(
                "mode"=>String(definition.policies.scba_to_poisson),
            )),
        ), provenance, definition.source*"#generated:convergence-policy")
    end
    physical = raw["physical"]
    lattice = _untyped_quantity(physical["lattice_temperature"], "physical.lattice_temperature")
    phonon = _untyped_quantity(physical["lo_temperature"], "physical.lo_temperature")
    tied = definition.lo_thermostat === :lattice ||
        (definition.lo_thermostat === :inferred && lattice == phonon)
    if definition.lo_temperatures !== nothing || tied
        lo_K = definition.lo_temperatures === nothing ?
               first(definition.temperatures) : first(definition.lo_temperatures)
        _deep_merge!(raw, Dict{String,Any}(
            "physical"=>Dict{String,Any}(
                "lattice_temperature"=>"$(first(definition.temperatures)) K",
                "lo_temperature"=>"$lo_K K",
            ),
        ), provenance, definition.source*"#generated:temperature-axis")
    end
    _deep_merge!(raw, Dict{String,Any}(
        "output"=>Dict{String,Any}(
            "resume"=>false,
            "save_full_state"=>definition.outputs.full_state,
            "save_csv"=>true,
            "save_plots"=>false,
            "live_visualization"=>false,
            "progress"=>Dict{String,Any}("terminal"=>false),
            "light_max_snapshots"=>definition.outputs.intermediate_history,
        ),
    ), provenance, definition.source*"#generated:output-policy")
    return _resolve_configuration(
        raw,
        ConfigurationProvenance(
            copy(base.provenance.manifests),
            copy(base.provenance.files),
            provenance,
        ),
    )
end
function _scientific_single_study(study, definition, provenance)
    value=deepcopy(study)
    # Merge only assigned leaves so copied photon-energy controls keep their origins.
    _deep_merge!(value, Dict{String,Any}(
        "mode"=>"single",
        "voltages_per_period"=>["$(first(first(definition.branches).voltages)) V"],
        "temperatures"=>["$(first(definition.temperatures)) K"],
        "methods"=>Any[],
        "reference_profile"=>nothing,
        "comparison_profiles"=>Any[],
        "repetitions"=>1,
        "calculate_optical_response"=>false,
        "convergence"=>Dict{String,Any}(
            key=>Int[] for
            key in ("spatial_nodes", "energy_nodes", "momentum_nodes", "angular_nodes")
        ),
    ), provenance, definition.source*"#generated:single-study", "study")
    return value
end
function scientific_memory_estimate(
    ::FilesystemScientificDefinitions,
    c::ResolvedRunConfiguration,
)
    mechanisms=count(name->getfield(c.scattering, name), fieldnames(typeof(c.scattering)))
    mechanisms+=c.physical_models.electron_electron.mode===:none ? 0 : 1
    estimate(n) = estimate_production_memory(
        n,
        mechanisms;
        dense_mechanism_count = mechanisms,
        lo_kernel = c.scattering.LO ? :dense : :absent,
        options = c.production,
        worker_capacity = Sys.CPU_THREADS,
    )
    initial=estimate(c.numerical)
    policy=c.domain_adaptation
    (policy.mode===:none || policy.maximum_expansions==0) && return initial.peak_bytes
    # Preflight spectral coverage can request the entire declared node cap.
    # Evaluate the estimator there: dense shifts are quadratic and FFT sizes jump.
    n=c.numerical
    nodes=max(n.N_E, policy.maximum_energy_nodes)
    bounded=typeof(n)(;
        (
            name=>(name===:N_E ? nodes : getfield(n, name)) for
            name in fieldnames(typeof(n))
        )...,
    )
    largest=estimate(bounded)
    # Retain initial problem/cache, preceding voltage problem and previous domain
    # while the next domain is built. Counting full residents is conservative.
    return Base.checked_add(
        largest.peak_bytes,
        Base.checked_add(
            Base.checked_mul(2, largest.resident_bytes),
            initial.resident_bytes,
        ),
    )
end
resolve_scientific_plan(source::AbstractString; kwargs...) =
    resolve_scientific_plan(FilesystemScientificDefinitions(), source; kwargs...)

"""Определяет, какую научную постановку можно выполнить. Отдельные фрагменты конфигурации не считаются заданиями."""
function is_scientific_definition(path::AbstractString)
    isfile(path) || return false
    document=YAML.load_file(path; dicttype = Dict{String,Any})
    return document isa AbstractDict &&
           get(document, "schema", nothing)=="qcl-negf-study-v2" &&
           get(document, "kind", nothing) in ("study", "meta")
end

"""
    resolve_scientific_plan(definition::AbstractDict; base_directory, maximum_solver_runs)

Resolve an in-memory Julia study definition with the same rules as an authored
YAML study. Resolve relative external sources against `base_directory`.
"""
function resolve_scientific_plan(
    definition::AbstractDict;
    base_directory::AbstractString,
    maximum_solver_runs::Int = 10000,
    strict_build::Bool = false,
)
    source = joinpath(realpath(base_directory), "in-memory-study.yaml")
    root = _parse_scientific_definition(_string_keyed_yaml(definition, source), source)
    return _resolve_scientific_plan(FilesystemScientificDefinitions(), root; maximum_solver_runs, strict_build)
end
