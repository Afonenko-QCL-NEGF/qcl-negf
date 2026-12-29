# Стандартный план, допуск и две прямые подстановки в одной сессии Julia.
using Pkg, TOML, SHA, LinearAlgebra, Test
import QCLNEGF, QCLNEGFRunner
const R30 = QCLNEGFRunner
BLAS.set_num_threads(1)
QCLNEGF.FFTW.set_num_threads(1)
@assert realpath(dirname(pathof(R30))) == realpath("runner/src")
@assert startswith(realpath(pathof(QCLNEGF)), realpath("packages/QCLNEGF") * "/")
const versions30 = R30._bdd_versions()
@assert versions30["tree_verified"]
@assert versions30["core_revision"] == readchomp("core.rev")
@assert versions30["core_git_tree_sha1"] == readchomp("tree.rev")
@assert Threads.nthreads(:default) == parse(Int,ENV["QCL_SLOT_CPUS"])
const cap30 = parse(Int, ENV["QCL_SLOT_MEMORY_BYTES"])
open(io -> TOML.print(io, versions30; sorted=true), "result/versions.toml", "w")

function direct30(card, model, nk, ne, shift)
    stage = "result/point"
    plan = R30.run_modular(card,stage; check=true)
    @assert plan["diagnostic_only"] && plan["physical_validation"]=="pending"
    @assert plan["versions"] == versions30 && plan["model"]["id"] == model
    @assert plan["plan"]["nz"] == 11 && plan["plan"]["modes"] == 0
    @assert plan["plan"]["nk"] == parse(Int,nk) && plan["plan"]["ne"] == parse(Int,ne)
    @assert plan["shift"] == parse(Int,shift)
    @assert plan["request"]["free"] == 2 && plan["request"]["save_free"]
    @assert plan["execution_route"]["start"] == "seed" && plan["execution_route"]["steps"] == 0
    @assert plan["environment"]["required_memory_bytes"] < cap30
    @assert plan["environment"]["required_disk_bytes"] < parse(Int,ENV["QCL_SLOT_DISK_BYTES"])
    p = plan["passport"]
    @assert p["lattice_K"] == p["lo_K"] == 140 && p["sheet_cm2"] == 3.25e10
    @assert p["donor_center_nm"] == 2.2 && p["error_nm"] <= p["tolerance_nm"]
    faces = [0.,4.4,10.65,11.74,18.39,20.67,29.15,30.06,36.16]
    for v in (p["faces_nm"][1 .+ [0;cumsum(plan["configuration"]["cells"])]], p["required_faces_nm"])
        @assert maximum(abs,v - faces) <= p["tolerance_nm"]
    end
    @assert maximum(abs,p["interfaces_nm"] - faces[1:8]) <= p["tolerance_nm"]
    open(io->TOML.print(io,plan; sorted=true),"result/plan.toml","w")
    function progress(row)
        println("QCL_STEP ",row.step," ",row.mode," ",time()," ",Sys.maxrss()," ",R30._bdd_cpu_seconds())
        flush(stdout)
    end
    result = R30.run_modular(card,stage; observe=progress)
    @assert result["process"] == "completed" && length(result["checks"]) == 2
    for key in ("versions","input_sha256","base_sha256","execution_route","model","plan","discretization")
        @assert isequal(result[key],plan[key])
    end
    @assert haskey(result,"method_usage")
    @assert length(result["free_files"]) == 1
end

kind = popfirst!(ARGS)
if kind == "card"
    direct30(ARGS...)
else
    @assert kind in ("solver","runner")
    files = copy(ARGS)
    empty!(ARGS)
    folder = kind == "solver" ? dirname(dirname(pathof(QCLNEGF))) : abspath("runner")
    sub = kind == "solver" ? "numerics" : "integration"
    cd(folder) do
        for file in files
            println("TEST ", file)
            flush(stdout)
            section = file == "route_inventory" ? "contracts" : sub
            Base.include(Main, joinpath(folder,"test",section,file*".jl"))
        end
    end
end
@assert Sys.maxrss() < cap30
