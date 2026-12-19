# Включается bootstrap.jl после проверки переданных файлов, слота и потоков.
module V843Pair
using Pkg, TOML, QCLNEGFRunner

function main(args)
    check = args==["--check"]
    check || (isempty(args) && haskey(ENV,"QCL_SLOT_CPUS") && isfile("job.toml") && isdir("result")) ||
        error("Use --check outside the batch bootstrap")
    frozen = TOML.parsefile("check.toml")
    observe(row) = (println("QCL_STEP ",row); flush(stdout))
    pair = run_equilibrium_pair(joinpath("inputs","v843","case.toml"),joinpath("result","bdd");
        check,observe,frozen,evidence=frozen["free_evidence"])
    if check
        println("QCL_CHECK ",pair["input_sha256"])
        return
    end
    # Даже неполная пара должна вернуться с квитанцией для разбора первого отказа.
    status = Dict("process"=>pair["process"],"comparison"=>pair["comparison"]["verdict"],
        "physical_validation"=>pair["physical_validation"],"input_sha256"=>pair["input_sha256"],
        "report"=>"bdd/pair.toml")
    open(io->TOML.print(io,status;sorted=true),joinpath("result","status.toml"),"w")
    println("QCL_PAIR ",status)
end

main(ARGS)
end
