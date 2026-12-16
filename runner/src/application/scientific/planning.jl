const SCIENTIFIC_PLAN_SCHEMA = "qcl-negf-scientific-plan-v3"
const SCIENTIFIC_MODEL_REVISION = "transport-contract-v3"

function _scientific_implementation(;strict_build=false, executing=false)
    identity(package) = strict_build ? _package_source_identity(package) :
        merge(_package_revision(package), _package_source_identity(package))
    implementation = Dict{String,Any}(
        "core" => identity(QCLNEGF),
        "runner" => identity(parentmodule(@__MODULE__)),
    )
    if strict_build
        toolchain = _runtime_toolchain_provenance()
        if !executing
            # Planning must not alter the caller's global thread pools.
            # The executor checks both values inside _with_execution_threads.
            toolchain["blas_threads"] = toolchain["fftw_threads"] = 1
        end
        implementation["toolchain"] = toolchain
    end
    return implementation
end

_policies_dict(p::ScientificPolicies) = Dict(
    "scba_to_poisson"=>String(p.scba_to_poisson),
    "voltage"=>Dict(
        "mode"=>String(p.voltage.mode),
        "invalid_predecessor"=>String(p.voltage.invalid_predecessor),
    ),
    "on_child_failure"=>String(p.on_child_failure),
)
_outputs_dict(o::ScientificOutputs) = Dict(
    "full_state"=>o.full_state,
    "optical"=>o.optical,
    "projections"=>o.projections,
    "intermediate_history"=>o.intermediate_history,
)
_point_dict(p::ScientificPoint) = Dict(
    "id"=>p.id,
    "execution_id"=>p.execution_id,
    "temperature_K"=>p.temperature_K,
    "lo_temperature_K"=>p.lo_temperature_K,
    "voltage_per_period_V"=>p.voltage_per_period_V,
    "branch"=>p.branch,
    "branch_id"=>p.branch_id,
    "order"=>p.order,
    "predecessor_id"=>p.predecessor_id,
    "initialization"=>String(p.initialization),
)
_inclusion_dict(i::ScientificInclusion) = Dict(
    "id"=>i.id,
    "definition_id"=>i.definition_id,
    "parent_id"=>i.parent_id,
    "path"=>i.path,
    "execution_ids"=>i.execution_ids,
    "label"=>i.label,
)

function _node_dict(n::ScientificExecutionNode)
    return Dict{String,Any}(
        String(k)=>(getfield(n, k) isa Symbol ? String(getfield(n, k)) : getfield(n, k)) for
        k in fieldnames(ScientificExecutionNode)
    )
end
function _effective_scientific_inputs(configuration; spatial_mesh=true)
    seed=effective_seed_parameters(configuration.numerical, configuration.scales)
    inputs = Dict{String,Any}(
        "seed"=>Dict(String(k)=>(v isa Symbol ? String(v) : v) for (k, v) in pairs(seed)),
        "energy_shift"=>String(configuration.algorithms.energy_shift),
        "energy_nodes"=>configuration.numerical.N_E,
        "energy_min_eV"=>Float64(ustrip(u"eV", configuration.numerical.E_min)),
        "energy_max_eV"=>Float64(ustrip(u"eV", configuration.numerical.E_max)),
    )
    spatial_mesh && (inputs["spatial_mesh"] = _effective_spatial_mesh(configuration))
    return inputs
end

function _validate_point_method(config, operation, voltages, continuation)
    operation === :stationary || return
    config.algorithms.embedding === :periodic_surface && !all(iszero, voltages) &&
        throw(ArgumentError("periodic_surface requires zero voltage at every executed point"))
    continuation && config.execution.solver_backend === :educational &&
        throw(ArgumentError("educational solves require independent cold starts"))
end

function _resolved_lo_temperature(definition, configuration, temperature, index)
    definition.lo_temperatures === nothing || return definition.lo_temperatures[index]
    physical = configuration.physical
    definition.lo_thermostat === :fixed && return _kelvin(physical.Tᴸᴼ)
    tied = definition.lo_thermostat === :lattice || physical.Tᴸᴼ == physical.Tᴸ
    return tied ? temperature : _kelvin(physical.Tᴸᴼ)
end

"""Собрать паспорт точки по физическим осям. Шаблон запуска может охватывать всю ветвь."""
function _point_resolved_raw(configuration, point::ScientificPoint)
    raw=_freeze_configuration(configuration)
    physical=get!(raw, "physical", Dict{String,Any}())
    delete!(physical, "field_bias")
    physical["voltage_per_period"]="$(point.voltage_per_period_V) V"
    physical["lattice_temperature"]="$(point.temperature_K) K"
    physical["lo_temperature"]="$(point.lo_temperature_K) K"
    study=get!(raw, "study", Dict{String,Any}())
    study["voltages_per_period"]=["$(point.voltage_per_period_V) V"]
    study["temperatures"]=["$(point.temperature_K) K"]
    return raw
end
function _point_passport(configuration, point::ScientificPoint, operation)
    physical_axes = operation in (:stationary, :structure_spectrum)
    period_m = Float64(ustrip(u"m", period_length(configuration.physical)))
    return Dict{String,Any}(
        "temperature_K"=>point.temperature_K,
        "lo_temperature_K"=>point.lo_temperature_K,
        "voltage_per_period_V"=>point.voltage_per_period_V,
        "period_length_m"=>period_m,
        "field_V_per_m"=>point.voltage_per_period_V / period_m,
        "configuration_hash"=>bytes2hex(
            sha256(canonical_bytes(_point_resolved_raw(configuration, point))),
        ),
        "hash_encoding"=>"qcl-negf-canonical-bytes-v1",
        "axes_applied"=>physical_axes,
        "axis_source"=>physical_axes ? "study_point" : "fixed_operator_fixture",
    )
end

function scientific_plan_dict(plan::ScientificPlan)
    executions=[
        Dict(
            "id"=>e.id,
            "definition_id"=>e.definition_id,
            "variant_id"=>e.variant_id,
            "method_id"=>e.method_id,
            "point_ids"=>e.point_ids,
            "resolved_configuration"=>_freeze_configuration(e.configuration),
            "author_inputs"=>deepcopy(e.author_inputs),
            "author_device"=>e.author_device,
            "effective_inputs"=>_effective_scientific_inputs(e.configuration; spatial_mesh=plan.records_spatial_mesh),
            "provenance"=>Dict("sources"=>e.configuration.provenance.sources),
            "policies"=>_policies_dict(e.policies),
            "outputs"=>_outputs_dict(e.outputs),
            "estimated_peak_bytes"=>e.estimated_peak_bytes,
            "purpose"=>String(e.purpose),
            "repetition"=>e.repetition,
            "operation"=>String(e.operation),
            "label"=>e.label,
        ) for e in plan.executions
    ]
    resources=Dict(
        "scheduling"=>"scheduler_execution_dag",
        "maximum_active_executions"=>length(plan.executions),
        "estimated_peak_bytes"=>maximum(
            (e.estimated_peak_bytes for e in plan.executions);
            init = 0,
        ),
        "minimum_output_bytes"=>_minimum_scientific_output_bytes(plan),
        "output_estimate_basis"=>"uncompressed native physical arrays; local full state is independent of the analytical archive budget",
    )
    data=Dict{String,Any}(
        "schema"=>SCIENTIFIC_PLAN_SCHEMA,
        "model_revision"=>SCIENTIFIC_MODEL_REVISION,
        "implementation"=>deepcopy(plan.implementation),
        "root_definition_id"=>plan.root_definition_id,
        "root_kind"=>String(plan.root_kind),
        "name"=>plan.name,
        "fingerprint"=>plan.fingerprint,
        "maximum_solver_runs"=>plan.maximum_solver_runs,
        "computation_count"=>length(plan.points),
        "inclusions"=>_inclusion_dict.(plan.inclusions),
        "executions"=>executions,
        "points"=>[
            merge(
                _point_dict(p),
                Dict(
                    "effective_inputs"=>_point_passport(
                        only(
                            e.configuration for e in plan.executions if e.id==p.execution_id
                        ),
                        p,
                        only(e.operation for e in plan.executions if e.id==p.execution_id),
                    ),
                ),
            ) for p in plan.points
        ],
        "science_archive_preflight"=>nothing,
        "resources"=>resources,
        "campaign"=>nothing,
        "nodes"=>_node_dict.(plan.nodes),
    )
    data["scientific_fingerprint"]=_scientific_fingerprint(data)
    return data
end

function _plan_fingerprint(data::AbstractDict)
    canonical=deepcopy(data)
    pop!(canonical, "fingerprint", nothing)
    return bytes2hex(sha256(canonical_bytes(canonical)))
end

function _controlled_key(container::AbstractDict, part, path)
    haskey(container, part) || throw(ArgumentError("unknown controlled leaf: $path"))
    return part
end
function _controlled_key(container::AbstractVector, part, path)
    index = tryparse(Int, part)
    index !== nothing && checkbounds(Bool, container, index) ||
        throw(ArgumentError("invalid controlled array index: $path"))
    return index
end
_controlled_key(_, _, path) = throw(ArgumentError("unknown controlled leaf: $path"))

function _comparison_inputs(configuration, controlled_paths::Vector{String})
    data = _canonical_scientific_numbers(_scientific_configuration(_freeze_configuration(configuration)))
    for path in controlled_paths
        occursin(r"^[a-z][a-z0-9_]*(\.(?:[a-z][a-z0-9_]*|[1-9][0-9]*))+$", path) ||
            throw(ArgumentError("controlled path must name a leaf: $path"))
        parts = split(path, '.')
        current = data
        for part in parts[1:(end - 1)]
            current = current[_controlled_key(current, part, path)]
        end
        key = _controlled_key(current, last(parts), path)
        current[key] isa Union{AbstractDict,AbstractVector} &&
            throw(ArgumentError("controlled path must name a leaf: $path"))
        current[key] = nothing
    end
    return data
end
function _comparable_fingerprint(configuration, paths)
    return bytes2hex(sha256(canonical_bytes(_comparison_inputs(configuration, paths))))
end
function _validate_controlled_variant(base, config, variant)
    variant.comparison_kind in (
        :controlled_axis,
        :discretization,
        :representation,
        :boundary_model,
        :physical_model,
        :physical_parameter,
        :initialization,
    ) || throw(ArgumentError("unknown variant comparison kind"))
    _comparison_inputs(base, variant.controlled_paths)==_comparison_inputs(
        config,
        variant.controlled_paths,
    ) || throw(
        ArgumentError(
            "variant $(variant.id) changes undeclared physical, numerical or acceptance inputs",
        ),
    )
end
function _validate_execution_nodes(nodes, executions)
    ids=Set(e.id for e in executions)
    Set(n.execution_id for n in nodes)==ids && length(nodes)==length(ids) ||
        throw(ArgumentError("every execution requires exactly one execution record"))
    for n in nodes
        n.stage_id == "standalone" && isempty(n.depends_on) &&
        isempty(n.required_evidence) && isempty(n.forbidden_evidence) &&
        n.priority == 0 && !n.reserve && n.comparison_reference === nothing ||
            throw(ArgumentError("Runner plans require independent execution nodes"))
    end
    return nothing
end

"""Сформировать неизменяемые независимые запуски через интерфейсы репозитория
и конфигураций. Повторные включения сохраняют собственные идентификаторы.
Запуски объединяются в пределах одного корневого задания при совпадении
итоговых входов, политик, вывода, начального состояния, порядка точек
и зависимостей продолжения. Явно заданные повторы запускаются отдельно.
"""
function resolve_scientific_plan(
    repository::AbstractScientificDefinitionRepository,
    source::AbstractString;
    maximum_solver_runs::Int = 10000,
    strict_build::Bool = false,
)
    root=read_scientific_definition(repository, String(source))
    return _resolve_scientific_plan(repository, root; maximum_solver_runs, strict_build)
end

function _resolve_scientific_plan(
    repository::AbstractScientificDefinitionRepository,
    root::ScientificDefinition;
    maximum_solver_runs::Int = 10000,
    strict_build::Bool = false,
)
    maximum_solver_runs>0 || throw(ArgumentError("maximum_solver_runs must be positive"))
    inclusions=ScientificInclusion[]
    executions=ScientificExecution{ResolvedRunConfiguration}[]
    points=ScientificPoint[]
    owners=Dict{String,String}()
    specs=Dict{String,ScientificVariant}()
    function expand(
        definition,
        parent,
        path,
        active,
        inherited_overrides = Dict{String,Any}(),
    )
        key=definition.source
        key in active &&
            throw(ArgumentError("meta inclusion cycle: "*join(vcat(active, key), " -> ")))
        inclusion_id="inclusion-$(length(inclusions)+1)"
        inclusion_path=vcat(path, definition.id)
        inclusion=ScientificInclusion(
            inclusion_id,
            definition.id,
            parent,
            inclusion_path,
            String[],
            definition.name,
        )
        push!(inclusions, inclusion)
        if definition.kind===:meta
            for child in definition.children
                child_definition=read_scientific_definition(repository, child.source)
                overrides=deepcopy(inherited_overrides)
                _merge_scientific!(overrides, child.overrides)
                before=length(inclusions)
                expand(
                    child_definition,
                    inclusion_id,
                    inclusion_path,
                    vcat(active, key),
                    overrides,
                )
                append!(inclusion.execution_ids, inclusions[before+1].execution_ids)
            end
            unique!(inclusion.execution_ids)
            return
        end
        base_variant=ScientificVariant(
            "comparison-baseline",
            "configured",
            Dict{String,Any}(),
            String[],
            :controlled_axis,
        )
        base=resolve_scientific_configuration(
            repository,
            definition,
            base_variant,
            inherited_overrides,
        )
        # A queue unit is one independent point or one complete continuation branch.
        independent = definition.policies.voltage.mode === :independent
        units = independent ?
            [(b, i, [v]) for b in definition.branches for (i,v) in enumerate(b.voltages)] :
            [(b, 1, b.voltages) for b in definition.branches]
        for variant in definition.variants,
            repeat = 1:definition.repetitions,
            (temperature_index, T) in enumerate(definition.temperatures),
            (branch, first_order, voltages) in units

            author_inputs = Dict{String,String}[]
            config=resolve_scientific_configuration(
                repository,
                definition,
                variant,
                inherited_overrides;
                author_inputs,
            )
            _validate_controlled_variant(base, config, variant)
            T_LO = _resolved_lo_temperature(definition, config, T, temperature_index)
            _validate_point_method(config, definition.operation, voltages,
                !independent && length(voltages)>1)
            policies = ScientificPolicies(config.solver.convergence.mode,
                definition.policies.voltage, definition.policies.on_child_failure)
            identity=Dict(
                "configuration"=>_freeze_configuration(config),
                "policies"=>_policies_dict(policies),
                "outputs"=>_outputs_dict(definition.outputs),
                "branch"=>Dict("id"=>branch.id, "voltages"=>branch.voltages),
                "temperature"=>T,
                "lo_temperature"=>T_LO,
                "purpose"=>String(definition.purpose),
                "operation"=>String(definition.operation),
            )
            identity["configuration"]["run"]["name"]="scientific-execution"
            identity["configuration"]["run"]["description"]=""
            identity["configuration"]["output"]["directory"]="result"
            definition.repetitions>1 && (identity["explicit_repeat"]=[inclusion_id, repeat])
            # Requested sub-grid seeds can name the same actual numerical state.
            # Keep requested inputs in the frozen execution, but share work only
            # after canonicalizing the effective seed used by the solver.
            effective=effective_seed_parameters(config.numerical, config.scales)
            identity["configuration"]["numerical"]["seed_broadening"]="$(effective.effective_eV) eV"
            # Define the physical curve before splitting it into queue jobs.
            branch_key = Dict{String,Any}(
                "inputs"=>_scientific_point_configuration(identity["configuration"]),
                "device"=>definition.device, "variant"=>variant.id, "repeat"=>repeat,
                "operation"=>String(definition.operation), "branch"=>identity["branch"],
                "temperature_K"=>T, "lo_temperature_K"=>T_LO,
                "continuation"=>String(policies.voltage.mode),
            )
            definition.repetitions>1 && (branch_key["inclusion"]=inclusion_id)
            branch_id=bytes2hex(sha256(canonical_bytes(_canonical_scientific_numbers(branch_key))))
            identity["branch_id"]=branch_id
            identity["first_order"]=first_order
            fingerprint=bytes2hex(sha256(canonical_bytes(_canonical_scientific_numbers(identity))))
            if haskey(owners, fingerprint)
                push!(inclusion.execution_ids, owners[fingerprint])
                continue
            end
            execution_id="execution-$(length(executions)+1)"
            ids=String[]
            previous=nothing
            for (index, V) in enumerate(voltages)
                point_id="point-$(length(points)+1)"
                predecessor=definition.policies.voltage.mode===:independent ? nothing :
                            previous
                push!(
                    points,
                    ScientificPoint(
                        point_id,
                        execution_id,
                        T,
                        T_LO,
                        V,
                        "T$(temperature_index)/"*branch.id,
                        first_order+index-1,
                        predecessor,
                        predecessor===nothing ? :cold : :predecessor,
                        branch_id,
                    ),
                )
                push!(ids, point_id)
                previous=point_id
                length(points)<=maximum_solver_runs || throw(
                    ArgumentError(
                        "scientific plan exceeds maximum_solver_runs=$maximum_solver_runs",
                    ),
                )
            end
            push!(
                executions,
                ScientificExecution(
                    execution_id,
                    definition.id,
                    variant.id,
                    variant.method_id,
                    ids,
                    config,
                    author_inputs,
                    definition.device,
                    policies,
                    definition.outputs,
                    definition.operation===:stationary ?
                    scientific_memory_estimate(repository, config) :
                    _operator_memory_estimate(definition.operation, config),
                    definition.purpose,
                    repeat,
                    definition.operation,
                    definition.name*" / "*variant.id,
                ),
            )
            owners[fingerprint]=execution_id
            specs[execution_id]=variant
            push!(inclusion.execution_ids, execution_id)
        end
    end
    expand(root, nothing, String[], String[])
    nodes=ScientificExecutionNode[]
    for e in executions
        variant=specs[e.id]
        push!(
            nodes,
            ScientificExecutionNode(
                e.id,
                "standalone",
                String[],
                String[],
                String[],
                0,
                false,
                e.estimated_peak_bytes,
                nothing,
                variant.comparison_kind,
                variant.controlled_paths,
                _comparable_fingerprint(e.configuration, variant.controlled_paths),
            ),
        )
    end
    _validate_execution_nodes(nodes, executions)
    provisional=ScientificPlan(
        root.id,
        root.kind,
        root.name,
        "",
        _scientific_implementation(;strict_build),
        maximum_solver_runs,
        inclusions,
        executions,
        points,
        nodes,
        true,
    )
    return ScientificPlan(
        root.id,
        root.kind,
        root.name,
        _plan_fingerprint(scientific_plan_dict(provisional)),
        provisional.implementation,
        maximum_solver_runs,
        inclusions,
        executions,
        points,
        nodes,
        true,
    )
end


function _minimum_scientific_output_bytes(plan::ScientificPlan)
    total=0
    for execution in plan.executions
        execution.operation===:stationary || continue
        n=execution.configuration.numerical
        count=length(execution.point_ids)
        if execution.outputs.full_state
            # Four complex Green arrays, Hartree/density and explicit axes are required.
            total=Base.checked_add(
                total,
                Base.checked_mul(count, 64*n.N_E*n.N_k*n.N_b^2+8*(3n.N_z+n.N_E+n.N_k)),
            )
        end
        if execution.outputs.projections
            # JSON has at least one byte per scalar; this is a lower bound, not a forecast.
            output=execution.configuration.output
            nz=min(n.N_z, output.light_max_space_points)
            ne=min(n.N_E, output.light_max_energy_points)
            nk=min(n.N_k, output.light_max_momentum_points)
            total=Base.checked_add(total, Base.checked_mul(count, 8nz+2ne*nk+4nz*n.N_b))
        end
    end
    return total
end


# Preserve solver selection and mathematical options in the scientific identity.
# Placement and observation settings stay in the complete plan fingerprint.
function _scientific_configuration(frozen_configuration)
    data = deepcopy(frozen_configuration)
    for field in ("run", "output", "study")
        delete!(data, field)
    end
    data["execution"] = Dict("solver_backend" => data["execution"]["solver_backend"])
    data["production"] = Dict("verify_fft_roundoff" => data["production"]["verify_fft_roundoff"])
    return data
end

function _scientific_point_configuration(frozen_configuration)
    data = _scientific_configuration(frozen_configuration)
    physical = data["physical"]
    for field in ("field_bias", "voltage_per_period", "lattice_temperature", "lo_temperature")
        pop!(physical, field, nothing)
    end
    return data
end

# Julia's validated numerical inputs use both real and integer fields. Equal
# integral spellings of a real value get one scientific identity.
_canonical_scientific_numbers(value) = value
_canonical_scientific_numbers(value::AbstractDict) = Dict{String,Any}(
    String(key) => _canonical_scientific_numbers(child) for (key, child) in value
)
_canonical_scientific_numbers(value::AbstractVector) =
    Any[_canonical_scientific_numbers(child) for child in value]
function _canonical_scientific_numbers(value::AbstractFloat)
    isinteger(value) && typemin(Int64) <= value < 2.0^63 || return value
    return Int64(value)
end

function _scientific_document(data::AbstractDict)
    executions = [
        Dict(
            "id" => execution["id"],
            "inputs" => _scientific_point_configuration(execution["resolved_configuration"]),
            "effective_inputs" => execution["effective_inputs"],
            "policies" => Dict(
                field => execution["policies"][field] for field in ("scba_to_poisson", "voltage")
            ),
            "purpose" => execution["purpose"],
            "repetition" => execution["repetition"],
            "operation" => execution["operation"],
        ) for execution in data["executions"]
    ]
    points = [
        Dict(key => value for (key, value) in point if key ∉ ("effective_inputs", "branch", "branch_id"))
        for point in data["points"]
    ]
    return _canonical_scientific_numbers(Dict(
        "model_revision" => data["model_revision"], "executions" => executions, "points" => points,
    ))
end

function _scientific_fingerprint(data::AbstractDict)
    return bytes2hex(sha256(canonical_bytes(_scientific_document(data))))
end

"""Compare frozen science and implementation by leaf values, without executing a plan."""
function compare_scientific_plans(left::AbstractDict, right::AbstractDict)
    for plan in (left, right)
        get(plan, "schema", nothing) == SCIENTIFIC_PLAN_SCHEMA ||
            throw(ArgumentError("unsupported scientific plan schema"))
        get(plan, "fingerprint", nothing) == _plan_fingerprint(plan) &&
            get(plan, "scientific_fingerprint", nothing) == _scientific_fingerprint(plan) ||
            throw(ArgumentError("frozen scientific plan fingerprint mismatch"))
    end
    return Dict(
        "science" => _plan_leaf_changes(_scientific_document(left), _scientific_document(right)),
        "implementation" => _plan_leaf_changes(left["implementation"], right["implementation"]),
        "same_frozen_plan" => left["fingerprint"] == right["fingerprint"],
    )
end

function _plan_leaf_changes(left, right)
    changes = Dict{String,Any}[]
    function visit(a, b, path)
        isequal(a, b) && return
        if a isa AbstractDict && b isa AbstractDict
            for key in sort!(collect(union(keys(a), keys(b))))
                if haskey(a, key) && haskey(b, key)
                    visit(a[key], b[key], "$path/$key")
                else
                    push!(changes, Dict(
                        "path" => "$path/$key", "left" => get(a, key, nothing),
                        "right" => get(b, key, nothing), "presence" => haskey(a, key) ? "left" : "right",
                    ))
                end
            end
        elseif a isa AbstractVector && b isa AbstractVector && length(a) == length(b)
            for i in eachindex(a, b)
                visit(a[i], b[i], "$path/$i")
            end
        else
            push!(changes, Dict("path" => path, "left" => a, "right" => b))
        end
    end
    visit(left, right, "")
    return changes
end
