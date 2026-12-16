using QCLNEGFRunner

# Учебный решатель с одним каналом. Критерии tutorial_options годятся
# для проверки программы, физическую сходимость здесь не устанавливаем.
function closed_tutorial(directory)
    numerical = tutorial_numerics()
    scattering = ScatteringOptions(
        LO=false, acoustic=true, impurity=false, IFR=false, alloy=false,
    )
    algorithms = AlgorithmOptions(;
        solver_backend=:educational, kernel_build=:direct, QCLNEGFRunner._REFERENCE_OPERATORS...,
    )
    return QCLNEGFRunner._with_execution_threads() do
        # Рабочий запас для фиксированного учебного примера с 49 энергиями.
        QCLNEGFRunner._admit_execution_resources(;
            directory=mkpath(directory), memory_bytes=64 * 1024^2, disk_bytes=8 * 1024^2,
        )
        inputs = (; physical=reference_parameters(), numerical, scales=ScaleSystem())
        mesh = QCLNEGFRunner._effective_spatial_mesh(inputs)
        problem = build_problem(; inputs..., scattering)
        faces = QCLNEGFRunner._spatial_grid_faces_nm(problem.grids, problem.scales)
        faces == mesh["faces_nm"] || error("assembled tutorial mesh differs from preflight")
        settings = (; algorithms, solver=tutorial_options(), domain_adaptation=DomainAdaptationPolicy())
        solution = QCLNEGFRunner._solve_configured_reference(problem, settings)
        commit = QCLNEGFRunner.commit_point_artifacts(
            directory, solution; identity=Dict("example" => "closed_tutorial", "spatial_mesh" => mesh),
        )
        println("quality=", solution_quality(solution))
        println("converged=", solution.converged)
        println("commit=", abspath(commit))
        return commit
    end
end

if abspath(PROGRAM_FILE) == @__FILE__
    closed_tutorial(isempty(ARGS) ? "results/reference2019_tutorial" : only(ARGS))
end
