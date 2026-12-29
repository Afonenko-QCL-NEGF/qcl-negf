const _LINKED_STUDY_SCHEMA = "qcl-negf-linked-study/v1"

function _linked_study_name(value)
    value isa String && occursin(r"^[A-Za-z0-9][A-Za-z0-9_-]*$", value) ||
        throw(ArgumentError("linked study case needs a portable identifier"))
    return value
end

function _linked_study_options(source)
    arguments = String[]
    for (key, value) in source
        key isa String && occursin(r"^[a-z][a-z0-9-]*$", key) ||
            throw(ArgumentError("invalid linked study option: $key"))
        key in ("checkpoint", "resume", "action", "historical-recipe", "layer-passport", "reference",
            "spatial-target", "radial-target","kernel-target") &&
            throw(ArgumentError("linked study sets $key through declared input or dependencies"))
        value isa Union{AbstractString,Integer,AbstractFloat} && !(value isa Bool) ||
            throw(ArgumentError("linked study option $key requires a scalar value"))
        append!(arguments, ["--" * key, string(value)])
    end
    return arguments
end

function _linked_cold_settings(raw)
    raw isa AbstractDict || throw(ArgumentError("linked cold input must be a table"))
    allowed = ("study","causal_anchor","localization","local_rank","projection_tolerance",
        "roughness","angular_tolerance","angular_depth","longitudinal_tolerance","lo_longitudinal","numerical")
    all(in(allowed),keys(raw)) || throw(ArgumentError("unknown linked cold input field"))
    get(raw,"causal_anchor",nothing) == "zero" ||
        throw(ArgumentError("linked cold study must explicitly declare the zero causal anchor"))
    rank = get(raw,"local_rank",nothing)
    rank isa Int && rank>0 || throw(ArgumentError("linked cold study requires a positive local rank"))
    tolerance = get(raw,"projection_tolerance",nothing)
    tolerance isa Real && !(tolerance isa Bool) && 0 <= tolerance < 1 ||
        throw(ArgumentError("linked cold study requires a valid basis projection tolerance"))
    quadrature = _linked_quadrature(raw)
    localization = Symbol(get(raw,"localization","pzp_tails"))
    roughness = Symbol(get(raw,"roughness","gaussian"))
    localization in (:pzp_tails,:wannier_stark) ||
        throw(ArgumentError("unsupported linked localization"))
    roughness in (:gaussian,:exponential) ||
        throw(ArgumentError("unsupported linked interface roughness"))
    numerical = get(raw,"numerical",Dict{String,Any}())
    numerical isa AbstractDict && all(in(("spatial_nodes","spatial_layer_cells",
        "momentum_nodes","radial_fractions","angular_nodes","longitudinal_momentum_nodes")),keys(numerical)) ||
        throw(ArgumentError("linked cold mesh overrides may only change declared discretization sizes"))
    return (;numerical=Dict{String,Any}(numerical),local_rank=rank,projection_tolerance=Float64(tolerance),
        localization,roughness,quadrature...)
end

"""
    resolve_linked_study(definition; base_directory, output_directory, input_override=nothing, case_id=nothing)

Resolve named cases on a shared linked source. A case can consume the mixed
checkpoint of a preceding case through `resume`. Saved actions and results
have one path per case. An optional case_id selects one independent case after
validating the whole card. The same resolver accepts a parsed TOML or Julia map.
"""
function resolve_linked_study(definition::AbstractDict; base_directory::AbstractString,
        output_directory::AbstractString, input_override=nothing, recipe_override=nothing, case_id=nothing)
    get(definition, "schema", nothing) == _LINKED_STUDY_SCHEMA ||
        throw(ArgumentError("unsupported linked study schema"))
    all(in(("schema","input","cold","historical_recipe","layer_passport","common","cases")), keys(definition)) ||
        throw(ArgumentError("unknown linked study field"))
    raw_cold = get(definition,"cold",nothing)
    cold = isnothing(raw_cold) ? nothing : _linked_cold_settings(raw_cold)
    if !isnothing(cold)
        !haskey(definition,"input") && isnothing(input_override) &&
            !haskey(definition,"historical_recipe") && isnothing(recipe_override) ||
            throw(ArgumentError("linked cold input is exclusive with a saved source"))
    end
    input = if !isnothing(cold)
        get(raw_cold,"study",nothing)
    else
        input_override === nothing ? get(definition,"input",nothing) : input_override
    end
    input isa AbstractString && !isempty(input) || throw(ArgumentError("linked study requires an input"))
    input = abspath(base_directory,input)
    recipe = isnothing(recipe_override) ? get(definition,"historical_recipe",nothing) : recipe_override
    recipe isa Union{Nothing,AbstractString} || throw(ArgumentError("invalid historical recipe path"))
    historical = recipe === nothing ? String[] : ["--historical-recipe",abspath(base_directory,recipe)]
    layer_passport = get(definition,"layer_passport",nothing)
    if !isnothing(layer_passport)
        isnothing(cold) || throw(ArgumentError(
            "linked cold input already declares its layers, layer_passport requires a saved input"))
        layer_passport isa AbstractString || throw(ArgumentError("linked layer_passport must be a TOML path"))
        append!(historical, ["--layer-passport",abspath(base_directory,layer_passport)])
    end
    cases = get(definition,"cases",nothing)
    cases isa AbstractVector && !isempty(cases) || throw(ArgumentError("linked study requires cases"))
    common = get(definition,"common",Dict())
    common isa AbstractDict || throw(ArgumentError("linked study common options must be a table"))
    seen = Dict{String,Bool}()
    gates = Dict{String,String}()
    recipes = Dict{String,Dict{String,Any}}()
    output = abspath(output_directory)
    plan = map(cases) do item
        item isa AbstractDict || throw(ArgumentError("linked study case must be a table"))
        all(in(("id","options","checkpoint","resume","current_gate","assertion","requires")), keys(item)) ||
            throw(ArgumentError("unknown linked study case field"))
        id = _linked_study_name(get(item,"id",nothing))
        haskey(seen,id) && throw(ArgumentError("duplicate linked study case $id"))
        parent = get(item,"resume",nothing)
        checkpoint = get(item,"checkpoint",!isnothing(parent))
        checkpoint isa Bool || throw(ArgumentError("linked study checkpoint must be Boolean"))
        resume_options = if parent === nothing
            String[]
        else
            get(seen,_linked_study_name(parent),false) && checkpoint ||
                throw(ArgumentError("linked study resume must refer to a preceding checkpoint"))
            ["--resume",joinpath(output,parent*".h5")]
        end
        gate = get(item,"current_gate",nothing)
        if !isnothing(gate)
            gate isa AbstractDict &&
                Set(keys(gate)) == Set(("reference","reference_check","tolerance_A_cm2")) ||
                throw(ArgumentError("current gate requires reference, reference_check and tolerance_A_cm2"))
            reference, check = gate["reference"], gate["reference_check"]
            reference != check && haskey(seen,reference) && haskey(seen,check) ||
                throw(ArgumentError("current gate requires two distinct preceding reference cases"))
            tolerance = gate["tolerance_A_cm2"]
            tolerance isa Real && !(tolerance isa Bool) && isfinite(tolerance) && tolerance > 0 ||
                throw(ArgumentError("current gate tolerance must be positive in A/cm²"))
        end
        assertion = get(item,"assertion",nothing)
        if !isnothing(assertion)
            isnothing(gate) || throw(ArgumentError("declare one linked gate per case"))
            assertion isa AbstractDict &&
                Set(keys(assertion)) == Set(("measurement","unit","maximum")) ||
                throw(ArgumentError("linked assertion needs a named measurement, unit and maximum"))
            maximum = assertion["maximum"]
            _linked_study_name(assertion["measurement"])
            assertion["unit"] isa String && !isempty(assertion["unit"]) &&
                maximum isa Real && !(maximum isa Bool) && isfinite(maximum) ||
                throw(ArgumentError("linked assertion needs a measurement unit and a finite maximum"))
        end
        condition = get(item,"requires",nothing)
        if !isnothing(condition)
            condition isa AbstractDict && Set(keys(condition)) == Set(("case","status")) &&
                haskey(gates,condition["case"]) && condition["status"] in ("pass","fail","uncertain") ||
                throw(ArgumentError("linked study dependency requires a prior gate and expected status"))
        end
        seen[id] = checkpoint
        isnothing(gate) || (gates[id] = "current_gate")
        isnothing(assertion) || (gates[id] = "assertion")
        settings = get(item,"options",Dict())
        settings isa AbstractDict || throw(ArgumentError("linked study case options must be a table"))
        defaults = isnothing(parent) ? common : filter(p -> first(p) in ("workers","chunk-workers","strict-build"), common)
        args = _linked_study_options(merge(defaults,settings))
        checkpoint_options = checkpoint ? ["--checkpoint",joinpath(output,id*".h5")] : String[]
        action = joinpath(output,id*".lo.h5")
        result = joinpath(output,id*".json")
        options = _linked_options([args;historical;checkpoint_options;resume_options;["--action",action]])
        recipe = isnothing(parent) ? options.recipe : copy(recipes[parent])
        recipes[id] = recipe
        options = merge(options, (;recipe))
        condition_field = isnothing(condition) ? nothing : gates[condition["case"]]
        return (;id,parent,input,cold,result,options,gate,assertion,condition,condition_field)
    end
    isnothing(case_id) && return plan
    index = findfirst(case -> case.id == case_id, plan)
    isnothing(index) && throw(ArgumentError("unknown linked study case: $case_id"))
    chosen = plan[index]
    if any(!isnothing, (chosen.parent, chosen.condition, chosen.gate, chosen.assertion))
        throw(ArgumentError("case $case_id declares a dependency or a gate; execute the complete study"))
    end
    return [chosen]
end

function resolve_linked_study(path::AbstractString; kwargs...)
    return resolve_linked_study(TOML.parsefile(path);base_directory=dirname(abspath(path)),kwargs...)
end

function _linked_gate_profile(event)
    get(event,"status",nothing) == "completed" || return nothing
    metrics = get(event,"metrics",nothing)
    state = get(event,"state",nothing)
    (isnothing(metrics) || isnothing(state)) && return nothing
    profile = metrics["projected_fresh"]["raw_profile_A_cm2"]
    length(profile) == length(state.current_midpoints_nm) || return nothing
    return (;cuts=state.current_midpoints_nm,profile)
end

function _linked_current_gate(gate, candidate, outcomes)
    reference = _linked_gate_profile(outcomes[gate["reference"]])
    check = _linked_gate_profile(outcomes[gate["reference_check"]])
    proposed = _linked_gate_profile(candidate)
    if any(isnothing,(reference,check,proposed)) || reference.cuts != check.cuts ||
            reference.cuts != proposed.cuts || !all(isfinite,proposed.profile) ||
            !all(isfinite,reference.profile) || !all(isfinite,check.profile)
        return (;status="technical_error", reason="comparable finite current profiles are absent")
    end
    error = maximum(abs,proposed.profile-reference.profile)
    uncertainty = maximum(abs,reference.profile-check.profile)
    tolerance = Float64(gate["tolerance_A_cm2"])
    status = _linked_upper_bound(error,uncertainty,tolerance)
    return (;status,error,uncertainty,tolerance,unit="A/cm²",
        reference=gate["reference"],reference_check=gate["reference_check"])
end

function _linked_upper_bound(value,uncertainty,maximum)
    value + uncertainty <= maximum && return "pass"
    value - uncertainty > maximum && return "fail"
    return "uncertain"
end

function _linked_named_assertion(assertion,event,observations)
    name = assertion["measurement"]
    get(event,"status",nothing) == "completed" ||
        return (;status="technical_error", measurement=name, reason="no completed solver result")
    haskey(observations,name) ||
        return (;status="technical_error", measurement=name, reason="observation callback is missing")
    measurement = try
        observations[name](event)
    catch error
        error isa InterruptException && rethrow()
        return (;status="technical_error", measurement=name, reason=sprint(showerror,error))
    end
    numerically_valid(x) = x isa Real && !(x isa Bool) && isfinite(x)
    measurement isa NamedTuple && hasproperty(measurement,:value) &&
        hasproperty(measurement,:uncertainty) && hasproperty(measurement,:unit) &&
        numerically_valid(measurement.value) && numerically_valid(measurement.uncertainty) &&
        measurement.uncertainty >= 0 && measurement.unit == assertion["unit"] ||
        return (;status="technical_error", measurement=name, reason="invalid value, uncertainty or unit")
    maximum = Float64(assertion["maximum"])
    return (;status=_linked_upper_bound(measurement.value,measurement.uncertainty,maximum),
        measurement=name,measurement.value,measurement.uncertainty,measurement.unit,maximum)
end

function _check_linked_study(plan,observations)
    isempty(plan) && throw(ArgumentError("linked study requires at least one case"))
    source = first(plan)
    parents = Dict{String,Any}()
    for case in plan
        # Both the header check and execution prepare the common input once.
        # Julia callers can also pass a vector assembled from multiple cards.
        case.input == source.input && isequal(case.cold,source.cold) &&
            case.options.historical_recipe == source.options.historical_recipe &&
            case.options.layer_passport == source.options.layer_passport ||
            throw(ArgumentError("all cases require the same shared linked input"))
        haskey(parents,case.id) && throw(ArgumentError("duplicate linked study case"))
        if isnothing(case.parent)
            isnothing(case.options.resume) || throw(ArgumentError("unexpected linked restart"))
        else
            parent = get(parents,case.parent,nothing)
            !isnothing(parent) && !isnothing(parent.checkpoint) &&
                parent.checkpoint == case.options.resume && isequal(parent.recipe,case.options.recipe) ||
                throw(ArgumentError("linked restart differs from its declared parent or recipe"))
        end
        parents[case.id] = case.options
    end
    for case in plan
        assertion = get(case,:assertion,nothing)
        isnothing(assertion) && continue
        name = assertion["measurement"]
        callback = get(observations,name,nothing)
        applicable(callback,Dict{String,Any}()) ||
            throw(ArgumentError("linked case $(case.id) requires an observation callback for $name"))
    end
end

"""
Run resolved cases and preserve failures. A study may register a Julia
observation callback by its declared name. It receives the result event
and returns `(; value, uncertainty, unit)` for a predeclared upper bound.
"""

function run_linked_study(plan::AbstractVector; observations=Dict{String,Function}())
    return _with_execution_threads() do
        _run_linked_study(plan,_execute_linked_run,observations)
    end
end

function _run_linked_study(plan,execute,observations)
    _check_linked_study(plan,observations)
    paths = reduce(vcat, ([case.result,case.options.action,case.options.checkpoint] for case in plan))
    for path in filter(!isnothing, paths)
        (ispath(path) || islink(path)) && throw(ArgumentError("linked study output already exists: $path"))
    end
    source = first(plan)
    prepared = isnothing(source.cold) ? nothing : _linked_cold_checkpoint(source.input,source.cold;cases=plan)
    outcomes = Dict{String,Dict{String,Any}}()
    for case in plan
        condition = case.condition
        event = if !isnothing(condition) &&
                outcomes[condition["case"]][case.condition_field].status != condition["status"]
            Dict{String,Any}("status"=>"skipped", "exit_code"=>0,
                "required_gate"=>condition, "actual_gate"=>outcomes[condition["case"]][case.condition_field])
        elseif !isnothing(case.parent) && outcomes[case.parent]["status"] != "completed"
            Dict{String,Any}("status"=>"blocked", "exit_code"=>1,
                "error"=>"checkpoint producer failed", "parent"=>case.parent)
        else
            execute(case.input,case.options;prepared_input=prepared)
        end
        if event["status"] == "skipped"
            skipped = (;status="not_evaluated",reason="case was skipped")
            isnothing(case.gate) || (event["current_gate"] = skipped)
            isnothing(case.assertion) || (event["assertion"] = skipped)
        elseif event["status"] != "cancelled"
            isnothing(case.gate) || (event["current_gate"] = _linked_current_gate(case.gate,event,outcomes))
            isnothing(case.assertion) ||
                (event["assertion"] = _linked_named_assertion(case.assertion,event,observations))
        end
        outcomes[case.id] = event
        println(_write_linked_event(case.result,event))
        event["status"] == "cancelled" && return 130
    end
    passed = all(values(outcomes)) do event
        iszero(event["exit_code"]) && all(("current_gate","assertion")) do field
            !haskey(event,field) || event[field].status != "technical_error"
        end
    end
    return passed ? 0 : 1
end

"""Check headers, layer geometry, resource requirements and recipes without building a cold solver."""
function preflight_linked_study(plan::AbstractVector;observations=Dict{String,Function}())
    _check_linked_study(plan,observations)
    return _with_execution_threads() do
        _preflight_linked_study(plan)
    end
end

function _preflight_linked_study(plan)
    first_case = first(plan)
    input = first_case.input
    recipe = first_case.options.historical_recipe
    original = if !isnothing(first_case.cold)
        _linked_cold_checkpoint(input,first_case.cold;header_only=true,cases=plan)
    elseif isnothing(recipe)
        _read_linked_checkpoint(input;header_only=true)
    else
        _read_linked_historical_checkpoint(input,recipe;header_only=true)
    end
    if isnothing(first_case.cold)
        original = _admit_linked_input(original,_read_linked_layer_passport(first_case.options.layer_passport))
    end
    p = original.problem
    cases = map(plan) do case
        policy = case.options.recipe
        isnothing(first_case.cold) &&
            _check_linked_recipe(p,policy;quantum=get(original.identity,"lo_displacement",nothing))
        admission = _linked_map_admission(p,policy,case.options;before_loading=true)
        return (;id=case.id,parent=case.parent,recipe=policy,admission,
            result=case.result,checkpoint=case.options.checkpoint)
    end
    return sprint() do io
        _light_json(io, (;
            input=original.identity,
            check_scope="headers, recipes, physical faces and resource estimates",
            spatial_mesh=(;faces_nm=original.current_midpoints,required_faces_nm=original.required_spatial_faces,
                layer_passport_sha256=original.layer_passport_sha,device_binding=original.layer_device_binding),
            core=_package_revision(QCLNEGF),
            runner=_package_revision(@__MODULE__),
            dimensions=(energy=p.ne,radial=p.nk,rank=p.r,cuts=p.nz+1),
            cases,
        ))
        println(io)
    end
end

"""Generate a sealed linked input directory from a declarative cold study."""
function freeze_linked_input(card::AbstractString, output_directory::AbstractString)
    plan = resolve_linked_study(card;output_directory)
    source = first(plan)
    isnothing(source.cold) && throw(ArgumentError("linked-freeze requires a declared cold source"))
    return _with_execution_threads() do
        input = _linked_cold_checkpoint(source.input,source.cold;cases=plan,destination=output_directory)
        _write_linked_cold_archive(output_directory,input)
    end
end
