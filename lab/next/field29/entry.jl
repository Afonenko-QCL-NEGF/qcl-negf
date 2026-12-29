include("lab/next/shift28/run.jl")
const spec29=String.(split(readchomp("controls")))
@assert Sys.iswindows() && gethostname()=="QC"
if length(spec29)==1
    test=only(spec29)
    mkpath("batch")
    if test=="solver"
        for name in ("linked_modular_phase_charge","linked_modular_phase_krylov")
            include(joinpath(pkgdir(QCLNEGF),"test","numerics",name*".jl"))
            println("PASSED ",name)
            flush(stdout)
        end
    elseif test=="runner"
        include("runner/test/integration/equilibrium_modular_phase_card.jl")
    elseif test=="integration"
        include("analysis/integration/modular_phase_fixture.jl")
        PhaseFixture.produce("batch/phase")
        @assert isdir("batch/phase/Xdrift_krylov")
    else
        error("unknown check")
    end
    write("batch/passed",test*"\n")
    V843Shift.seal(abspath("batch"),Dict("stages"=>Dict()))
elseif length(spec29)==5 && spec29[3]=="bridge"
    spec29[2]=="aligned" || throw(ArgumentError("warm bridge requires aligned LA"))
    include("bridge.jl")
    R._with_execution_threads() do
        WarmBridge.run(spec29...)
    end
else
    include("field.jl")
    DriftField.run(spec29...)
end
