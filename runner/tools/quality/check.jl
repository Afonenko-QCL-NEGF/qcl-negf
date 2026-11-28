using Aqua
using ExplicitImports
using JET
using QCLNEGF
using QCLNEGFRunner
using Test

JET.JET_AVAILABLE || error("JET is unavailable for this Julia build")

# Analyze concrete entry points without executing a transport calculation.
@testset "JET selected solver and authoring entry points" begin
    JET.@test_call QCLNEGF.QCLDomain.current_density_A_per_cm2(1.0)
    JET.@test_call target_modules=(JET.LastFrameModule(QCLNEGF),) QCLNEGF.LinkedTransport.linked_energy_transfers([-1.,0.,1.],0.35)
    JET.@test_call QCLNEGFRunner.VoltageContinuation(:independent,:stop_branch)
    JET.@test_call QCLNEGFRunner._linked_upper_bound(2.,0.5,3.)
end

# QCLConfiguration is the Runner boundary between resolved inputs and Core
# types. ExplicitImports prints its findings, including analysis limitations;
# this is a baseline rather than an assumed-clean regression gate.
println("ExplicitImports: Runner QCLConfiguration boundary")
ExplicitImports.print_explicit_imports(QCLNEGFRunner.QCLConfiguration, pathof(QCLNEGFRunner))

@testset "Core/Runner selected ownership and Aqua checks" begin
    @test parentmodule(QCLNEGFRunner.PhysicalParameters) === QCLNEGF.QCLDomain
    @test parentmodule(QCLNEGFRunner.ScaleSystem) === QCLNEGF.QCLDomain
    @test !isdefined(QCLNEGF.QCLDomain, :YAML)
    @test !isdefined(QCLNEGF.QCLNumerics, :HDF5)
    ExplicitImports.check_no_implicit_imports(QCLNEGFRunner.QCLConfiguration, pathof(QCLNEGFRunner))
    ExplicitImports.check_all_explicit_imports_are_public(QCLNEGFRunner.QCLConfiguration, pathof(QCLNEGFRunner))
    for target in (QCLNEGF, QCLNEGFRunner)
        Aqua.test_undefined_exports(target)
        Aqua.test_unbound_args(target)
    end
end
