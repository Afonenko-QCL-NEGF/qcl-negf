using QCLNEGFRunner

# Берём проверенное поколение примера 04. Повторного решения уравнений нет.
function render_tutorial(directory)
    current = QCLNEGFRunner._current_point_commit(directory)
    isnothing(current) && error("run examples/04_closed_tutorial.jl first")
    commit = QCLNEGFRunner.verify_point_artifacts(current.path)
    analysis = only(item for item in commit["artifacts"] if item["role"] == "physics.analysis")
    generation = dirname(current.path)
    return render_saved_snapshot(
        joinpath(generation, analysis["path"]), joinpath(directory, "figures", basename(generation)),
    )
end

if abspath(PROGRAM_FILE) == @__FILE__
    foreach(println, render_tutorial(isempty(ARGS) ? "results/reference2019_tutorial" : only(ARGS)))
end
