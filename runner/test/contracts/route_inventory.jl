module RouteInventory
using Test, TOML, SHA
import QCLNEGFRunner as R
const root = normpath(joinpath(@__DIR__, "../../.."))
const v843 = joinpath(root, "examples/v843-spectrum")
include("../../examples/13_v843_phase_inputs.jl")

@testset "Публичные команды и входы Runner" begin
    # При добавлении нового маршрута включить его в проверку и описать в docs/routes.md.
    commands = split("validate-config plan compare-plans run-plan run-linked linked-study linked-freeze " *
        "modular modular-phases equilibrium equilibrium-replay equilibrium-causal " *
        "equilibrium-bdd-observable equilibrium-causal-zero equilibrium-pair equilibrium-profile " *
        "equilibrium-compare analyze")
    @test Set(keys(R._CLI_COMMANDS)) == Set(commands)
    for name in commands
        @test any(startswith(strip(line),name*" ") for line in split(R._CLI_USAGE,'\n'))
        @test_throws ArgumentError R._CLI_COMMANDS[name](String[])
    end
    for (name,options) in (("modular", ["--from","used"]), ("modular-phases", ["--repeat","true"]),
            ("modular-phases",["--restart","old"]), ("modular-phases",["--sha256","abc"]),
            ("equilibrium-pair",["--evidence","true","--evidence","false"]))
        redirect_stderr(devnull) do
            @test R.main([name,"absent","unused",options...]) == 2
        end
    end
end

@testset "Каталог V843 на фактических парсерах Runner" begin
    fields = Dict("field-m01-50K"=>-1,"field-p01-50K"=>1,"field-p27-50K"=>27,
                  "field-p35-50K"=>35,"iv50-default"=>27)
    common = ["matsubara-50K","modular-140K","thermal","thermal-la","thermal-la-h64-s05",
              "thermal-la-h64-s05-guarded","thermal-la-h64-s20","thermal-poisson","thermal-refined"]
    modular = ["modular-"*id*"-"*stage for id in ("m1","m8","s1","s3")
               for stage in (startswith(id,"m") ? ("zero","p01") :
                             ("zero","p01","field","p01-exchange","zero-replay"))]
    expected = [collect(keys(fields));common;modular;"phases-140K"]
    @test sort(filter(f->endswith(f,".toml"),readdir(v843))) == sort(expected .* ".toml")
    for name in expected
        path = joinpath(v843,name*".toml")
        raw = TOML.parsefile(path)
        if name=="phases-140K"
            @test V843PhaseInputs.profile(path)==raw
        elseif name in modular
            req = R._modular_request(path)
            @test isequal(req.r,raw) && req.digest==bytes2hex(sha256(read(path)))
            @test lowercase(String(req.model.id))==split(name,"-")[2]
            @test req.options.shift==(occursin("zero",name) ? 0 : 1)
            @test req.input.cfg["study"]=="zero-140K.yaml"
            @test req.iteration.prepare==Symbol(raw["prepare"])
            @test (req.iteration.steps,req.iteration.free)==(raw["steps"],raw["free"])
            @test req.options.periods==req.input.cfg["bdd_periods"]
        else
            input = R._equilibrium_card(path)
            @test isequal(input.requested,raw) && input.digest==bytes2hex(sha256(read(path)))
            @test isfile(input.study)
            @test basename(input.study)==(haskey(fields,name) || name=="matsubara-50K" ?
                "zero-50K.yaml" : "zero-140K.yaml")
            @test get(input.cfg,"field_stride",0)==get(fields,name,0)
        end
    end
end

module Resources
include("../../scripts/resource_plan.jl")
end
module GeneratedProfiles
include("../../../lab/next/shift28/test_inputs.jl")
end
@testset "Явные точки входа примеров и сценариев" begin
    scripts = joinpath(root,"runner","scripts")
    examples = joinpath(root,"runner","examples")
    julia_files(dir) = Set(filter(f->endswith(f,".jl"),readdir(dir)))
    @test julia_files(scripts)==Set(["resource_plan.jl","calibrate_production_kernels.jl",
        "linked_archive_replay.jl","scientific_workflow.jl","validate_configuration.jl"])
    @test julia_files(examples)==Set(["04_closed_tutorial.jl","05_visualization.jl",
        "06_reference2019_production.jl","07_run_from_yaml.jl","08_reference2019_expert_report.jl",
        "09_reference2019_production_study.jl","11_scientific_plan.jl","12_saved_series_analysis.jl",
        "13_v843_phase_inputs.jl"])
end
@testset "Параметры оценки ресурсов" begin
    base = ["--configuration","source","--output","report"]
    @test Resources.parse_arguments(base).benchmark===false
    @test Resources.parse_arguments([base;"--benchmark";"--repetitions";"7"]).repetitions==7
    for extra in (["--configuration","other"],["--maximum-seconds","1"],["--benchmark","--benchmark"],
                  ["--benchmark","--maximum-seconds","NaN"],["--benchmark","--repetitions","0"])
        @test_throws ArgumentError Resources.parse_arguments([base;extra])
    end
end
end
