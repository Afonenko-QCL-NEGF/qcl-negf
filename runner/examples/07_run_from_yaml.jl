using QCLNEGFRunner

isempty(ARGS) && error(
    "usage: julia --threads=auto --project=. examples/07_run_from_yaml.jl " *
    "CONFIG.yaml [OVERRIDE.yaml ...] " *
    "[--report-template REPORT.yaml]",
)

arguments = configured_report_arguments(ARGS)
configuration = load_run_configuration(arguments.configuration_sources)
result = run_from_configuration(configuration)
records = result.sweep.records
expected = length(configuration.study.voltages_per_period) * length(configuration.study.temperatures)
println("configuration=", configuration.name)
println("output=", result.output_directory)
println("points=", length(records), "/", expected)
println("converged=", count(point -> point.converged, records))
if configuration.study.calculate_optical_response
    available = count(point -> get(point.metrics, :optical_trusted_fraction, 0) > 0, records)
    println("optical_with_trusted_frequencies=", available, "/", expected)
end
isempty(result.sweep.summary_path) || println("summary=", result.sweep.summary_path)
isempty(result.progress_csv) || println("progress=", result.progress_csv)
isempty(result.live_dashboard) || println("Live/final dashboard: $(result.live_dashboard)")
length(records) == expected || error("incomplete sweep")
if arguments.report_template !== nothing
    report = render_configured_report(arguments.report_template, result)
    println("Markdown report: $report")
end
for point in records
    location = "T=$(point.temperature_K) K, V=$(point.voltage_per_period_V) V"
    if point.status in (:failed, :execution_failed)
        messages = [get(warning, "message", "") for warning in point.warnings]
        error("point failed at $location, $(join(messages, ", "))")
    end
    if configuration.study.calculate_optical_response && !(get(point.metrics, :optical_trusted_fraction, 0) > 0)
        error("requested optical response unavailable at $location, status=$(point.status)")
    end
end
