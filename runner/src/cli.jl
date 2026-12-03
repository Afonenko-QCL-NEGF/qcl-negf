"""Выполнить команду `qcl-negf` и вернуть код выхода процесса."""
function main(arguments::AbstractVector{<:AbstractString}=ARGS)
    try
        isempty(arguments) && throw(ArgumentError(
            "usage: qcl-negf plan CONFIG [--max-runs N] | run-plan PLAN OUTPUT [--execution-id ID] [--scratch-root DIRECTORY] | compare-plans LEFT RIGHT | run-linked INPUT OUTPUT [OPTIONS] | linked-study CARD OUTPUT [--case ID] [--input PATH] [--historical-recipe TOML] [--check true] | linked-freeze CARD OUTPUT | analyze RESULTS [OUTPUT]"))
        command = first(arguments)
        strict_build = command in ("plan", "run-plan") && "--strict-build" in arguments[2:end]
        if strict_build
            count(==("--strict-build"), arguments) == 1 ||
                throw(ArgumentError("duplicate --strict-build"))
            arguments = filter(!=("--strict-build"), arguments)
        end
        if command == "plan"
            length(arguments) in (2, 4) || throw(ArgumentError("plan expects CONFIG [--max-runs N]"))
            maximum = 10000
            if length(arguments) == 4
                arguments[3] == "--max-runs" || throw(ArgumentError("expected --max-runs"))
                maximum = parse(Int, arguments[4])
            end
            write_scientific_plan(stdout, resolve_scientific_plan(arguments[2]; maximum_solver_runs=maximum, strict_build))
        elseif command == "compare-plans"
            length(arguments) == 3 || throw(ArgumentError("compare-plans expects LEFT RIGHT"))
            left, right = _load_yaml_mapping.(arguments[2:3])
            _light_json(stdout, compare_scientific_plans(left, right))
            println()
        elseif command == "run-plan"
            length(arguments) >= 3 && isodd(length(arguments)) ||
                throw(ArgumentError("run-plan expects PLAN OUTPUT [--execution-id ID] [--scratch-root DIRECTORY]"))
            options = Dict{String,String}()
            for index in 4:2:length(arguments)
                flag = arguments[index]
                flag in ("--execution-id", "--scratch-root") || throw(ArgumentError("unknown run-plan option $flag"))
                haskey(options, flag) && throw(ArgumentError("duplicate option $flag"))
                options[flag] = arguments[index+1]
            end
            result = execute_scientific_plan_staged(load_scientific_plan(arguments[2]; strict_build), arguments[3];
                strict_build,
                execution_id=get(options, "--execution-id", nothing),
                scratch_root=get(options, "--scratch-root", nothing))
            write_scientific_result(stdout, result)
        elseif command == "run-linked"
            return _run_linked_cli(arguments[2:end])
        elseif command == "linked-study"
            length(arguments) >= 3 && isodd(length(arguments)) ||
                throw(ArgumentError("linked-study expects CARD OUTPUT [--case ID] [--input PATH] [--historical-recipe TOML]"))
            overrides = Dict{String,String}()
            for i in 4:2:length(arguments)
                key = arguments[i]
                key in ("--input","--historical-recipe","--check","--case") && !haskey(overrides,key) ||
                    throw(ArgumentError("unknown or duplicate linked study option: $key"))
                overrides[key] = key in ("--input","--historical-recipe") ? abspath(arguments[i+1]) : arguments[i+1]
            end
            plan = resolve_linked_study(arguments[2];output_directory=arguments[3],
                input_override=get(overrides,"--input",nothing),
                recipe_override=get(overrides,"--historical-recipe",nothing),
                case_id=get(overrides,"--case",nothing))
            if haskey(overrides,"--check")
                overrides["--check"] == "true" || throw(ArgumentError("--check only accepts true"))
                print(stdout, preflight_linked_study(plan))
                return 0
            end
            return run_linked_study(plan)
        elseif command == "linked-freeze"
            length(arguments) == 3 || throw(ArgumentError("linked-freeze expects CARD OUTPUT"))
            println(freeze_linked_input(arguments[2],arguments[3]))
        elseif command == "analyze"
            length(arguments) in (2, 3) || throw(ArgumentError("analyze expects RESULTS [OUTPUT]"))
            output = length(arguments) == 3 ? arguments[3] : joinpath(arguments[2], "analysis")
            postprocess_series(arguments[2]; output_directory=output)
            println(joinpath(abspath(output), "report.md"))
        else
            throw(ArgumentError("unknown command: $command"))
        end
        # Scientific gates are recorded in the result independently of process success.
        return 0
    catch error
        if error isa Union{ArgumentError,ConfigurationError}
            println(stderr, sprint(showerror, error))
            return 2
        end
        rethrow()
    end
end
