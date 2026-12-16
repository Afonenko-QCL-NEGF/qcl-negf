#!/usr/bin/env julia
# Compatibility entry point for the two archived replay recipes.
using QCLNEGFRunner
using TOML

# The map includes named records and optional metadata without a TOML null.
toml_value(x) = x
toml_value(x::Symbol) = string(x)
toml_value(x::Union{AbstractDict,NamedTuple}) =
    Dict(string(k)=>toml_value(v) for (k,v) in pairs(x) if !isnothing(v))
toml_value(x::Union{AbstractArray,Tuple}) = [toml_value(v) for v in x]

function write_replay_summary(output,recipe,event)
    if !isnothing(event["error"])
        TOML.print(output,Dict("exit_code"=>event["exit_code"],"error"=>event["error"]);sorted=true)
    else
        summary = merge(event["metrics"],event["input"],Dict(
            "status"=>event["status"],"exit_code"=>event["exit_code"],
            "projection_recipe"=>recipe,
            "threads"=>event["environment"]["julia_threads"],
            "BLAS_threads"=>event["environment"]["blas_threads"],
            "peak_rss_bytes"=>event["peak_rss_bytes"],
            "archive_comparisons"=>event["archive_comparisons"]))
        TOML.print(output,toml_value(summary);sorted=true)
    end
    return event["exit_code"]
end

function linked_archive_replay(arguments=ARGS, output=stdout)
    length(arguments) >= 2 ||
        error("usage: linked_archive_replay.jl {fath-x9|v3} INPUT_CHECKPOINT [--layer-passport TOML] [REFERENCE_RUN ...]")
    options = if arguments[1] == "fath-x9"
        ["--projector","distance","--solve","selected","--collision-measure","normalized-nodal"]
    elseif arguments[1] == "v3"
        String[]
    else
        throw(ArgumentError("Unknown linked replay recipe $(arguments[1])"))
    end
    references = arguments[3:end]
    if !isempty(references) && first(references) == "--layer-passport"
        length(references) >= 2 || throw(ArgumentError("--layer-passport requires a path"))
        append!(options,references[1:2])
        references = references[3:end]
    end
    append!(options,Iterators.flatten(("--reference",path) for path in references))

    event = QCLNEGFRunner.run_linked_map(arguments[2],options)
    return write_replay_summary(output,arguments[1],event)
end

if abspath(PROGRAM_FILE) == @__FILE__
    exit(linked_archive_replay())
end
