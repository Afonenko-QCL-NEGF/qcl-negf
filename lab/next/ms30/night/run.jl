# Стандартный план, допуск и расчёт точки в одной сессии Julia.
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

function zero_plan30(t, steps, free)
    a, r, it, route, d, env = (t[k] for k in
        ("plan","request","iteration","execution_route","discretization","environment"))
    @assert r["model"] in ("S3","M6","S3IIArea","M6IIArea")
    @assert d["representation"] == "bdd_coordinates" && d["covariance"] == "D"
    @assert d["cells"] == [1,2,1,1,1,2,1,2] && d["bdd_periods"] == 9
    @assert a["nk"] in (4,8,16) && a["ne"] == 1793 && d["lo_steps"] == 64
    @assert t["shift"] === r["shift"] === a["shift"] === 0 && iszero(t["voltage"])
    @assert r["quadrature"] == d["energy_rule"] == "centres"
    if endswith(r["model"],"IIArea")
        @assert d["impurity"]["rule"] == "cell_pair"
        @assert d["impurity"]["order"] === r["impurity_pair_order"] in (24,48)
    else
        @assert d["impurity"]["rule"] == "node"
    end
    @assert r["steps"] === it["steps"] === route["steps"] === steps === 224
    @assert r["free"] === it["free"] === route["free"] === free === 5
    @assert r["history"] === route["history"] === a["history"] === 10
    @assert r["prepare"] == it["prepare"] == route["prepare"] == "thermal"
    @assert r["accelerator"] == it["accelerator"] == route["accelerator"] == "diagonal"
    @assert r["seed_factor"] === route["origin_seed_factor"] === 1.0 && route["seed_meV"] == 0.5
    @assert r["blend"] === it["blend"] === 0.5 && r["check_pairs"] === true
    @assert r["save_free"] === true && route["start"] == "seed"
    @assert a["required_bytes"] == env["required_memory_bytes"] <= env["additional_safe_bytes"]
    @assert env["required_memory_bytes"] + env["safety_margin_bytes"] < cap30
    @assert R30._modular_base_disk(a,steps,free,true) == env["required_disk_bytes"] <= env["available_disk_bytes"]
    @assert env["required_disk_bytes"] < parse(Int,ENV["QCL_SLOT_DISK_BYTES"])
    R30._modular_check_discretization(t)
end

function zero_result30(t, steps, free)
    zero_plan30(t,steps,free)
    rows, usage = t["preparation"], t["method_usage"]
    n = length(rows)
    @assert usage["requested_steps"] == steps && usage["inherited"] == 0
    @assert 1 <= n == usage["preparation_steps"] == usage["history_steps"] <= steps
    @assert t["storage"]["history"] == usage["history_depth"] == 10
    @assert t["storage"]["required_bytes"] <= t["plan"]["required_bytes"]
    # 224 — потолок подготовки. Раньше него остановиться может только сам Solver.
    for (i,row) in enumerate(rows)
        @assert row["mode"] == "thermal" && row["step"] == i
        @assert length(row["mixing"]["coeff"]) == min(i,10)
        m = (; (Symbol(k)=>v for (k,v) in row["metrics"])...)
        @assert i == steps || R30.LinkedCore._modular_preready(m) == (i == n)
    end
    @assert t["steps"] == n + free && usage["free_steps"] == length(t["checks"]) == free
    for (i,row) in enumerate(t["checks"])
        @assert row["mode"] == "free" && row["step"] == n+i && row["mu"] == t["mu"]
        i == 1 && continue
        files = i == free ? t["mode_files"] : t["free_files"][i]
        prev = t["free_files"][i-1]
        @assert all(k->files["used_"*k] == prev["fresh_"*k], ("n","p","U"))
    end
    R30._modular_check_usage(t)
end

function require_replay30(card, zero)
    root = isnothing(zero) ? "cards" : "zeros"
    marker = "replay-ms30.sha256"
    isfile(marker) && isfile("sources.sha256") || throw(ArgumentError(
        "Требуется пакет --replay-ms30. Для новой серии используйте examples/v843-spectrum/phases-140K.toml"))
    function listed(path, inventory)
        isfile(path) && !islink(path) && (bytes2hex(open(sha256,path))*"  "*path) in inventory ||
            throw(ArgumentError("Вход $path не отмечен в пакете --replay-ms30"))
    end
    listed(marker, readlines("sources.sha256"))
    entries = readlines(marker)
    listed(joinpath(root,"plan.json"), entries)
    dirname(card) == joinpath(root,"examples","v843-spectrum") ||
        throw(ArgumentError("Карточка вне исходного набора MS30"))
    listed(card, entries)
    listed(joinpath(dirname(card),TOML.parsefile(card)["base"]), entries)
end

function direct30(card, model, nk, ne, shift; zero=nothing)
    require_replay30(card, zero)
    stage = "result/point"
    plan = R30.run_modular(card,stage; check=true,allow_centres=true)
    if startswith(model,"S3") || startswith(model,"M6")
        @assert plan["centre_control"] == Dict("explicit"=>true,"reference"=>false)
    end
    @assert plan["diagnostic_only"] && plan["physical_validation"]=="pending"
    @assert plan["versions"] == versions30 && plan["model"]["id"] == model
    @assert plan["plan"]["nz"] == 11 && plan["plan"]["modes"] == 0
    @assert plan["plan"]["nk"] == parse(Int,nk) && plan["plan"]["ne"] == parse(Int,ne)
    @assert plan["shift"] == parse(Int,shift)
    if isnothing(zero)
        @assert plan["request"]["free"] == 2 && plan["request"]["save_free"]
        @assert plan["execution_route"]["start"] == "seed" && plan["execution_route"]["steps"] == 0
    else
        @assert plan["process"] == "checked"
        zero_plan30(plan,zero...)
    end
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
    result = R30.run_modular(card,stage; observe=progress,allow_centres=true)
    @assert isequal(get(result,"centre_control",nothing),get(plan,"centre_control",nothing))
    free = isnothing(zero) ? 2 : last(zero)
    @assert result["process"] == "completed" && length(result["checks"]) == free
    for key in ("versions","input_sha256","base_sha256","execution_route","model","plan","discretization")
        @assert isequal(result[key],plan[key])
    end
    @assert haskey(result,"method_usage")
    @assert length(result["free_files"]) == free-1
    if !isnothing(zero)
        for key in ("request","iteration","operator","configuration","passport")
            @assert isequal(result[key],plan[key])
        end
        zero_result30(result,zero...)
    end
end

kind = popfirst!(ARGS)
if kind == "card"
    direct30(ARGS...)
elseif kind == "zero"
    @assert length(ARGS) == 7
    direct30(ARGS[1:5]...; zero=(parse(Int,ARGS[6]),parse(Int,ARGS[7])))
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
