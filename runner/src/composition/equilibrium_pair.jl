# На Windows в слоте HTCondor Sys.isexecutable может возвращать true
# даже для Project.toml. Только для такого тома пробуем строгое дерево
# пакета с обычными файлами. Имена, содержимое и структура сравниваются
# с тем же git-tree-sha1. Ревизия с исполняемым файлом так не пройдёт.
function _bdd_regular_tree(pkg,root;executable=Sys.isexecutable)
    body = IOBuffer()
    for name in sort(readdir(root);by=s->isdir(joinpath(root,s)) ? s*"/" : s)
        file = joinpath(root,name)
        islink(file) && throw(ArgumentError("unexpected Solver symlink"))
        if isdir(file)
            hash = _bdd_regular_tree(pkg,file;executable)
            isnothing(hash) && continue
            mode = "40000"
        else
            isfile(file) && executable(file) || throw(ArgumentError("mixed Solver file modes"))
            hash = pkg.GitTools.blob_hash(file)
            mode = "100644"
        end
        write(body,mode," ",name,UInt8(0),hash)
    end
    len = position(body)
    len==0 && return nothing
    return sha1(vcat(codeunits("tree $len\0"),take!(body)))
end

# Два обычных запуска equilibrium. Никаких альтернативных сборок модели
# или параметров расчёта для профилирования и повтора.
function _bdd_versions()
    project = TOML.parsefile(_package_path("Project.toml"))
    manifest = TOML.parsefile(joinpath(dirname(Base.active_project()),"Manifest.toml"))
    core = only(manifest["deps"]["QCLNEGF"])
    source = project["sources"]["QCLNEGF"]
    revision = source["rev"]
    tree = get(core,"git-tree-sha1","")
    all(x->occursin(r"^[0-9a-f]{40}$",x),(revision,tree)) && get(core,"repo-rev","")==revision &&
        source["url"]==get(core,"repo-url","") && core["uuid"]==string(Base.PkgId(QCLNEGF).uuid) &&
        core["version"]==string(Base.pkgversion(QCLNEGF)) ||
        throw(ArgumentError("BDD pair requires the pinned Solver"))
    for package in (QCLNEGF,@__MODULE__)
        _source_tree_identity(package)==_package_source_identity(package) ||
            throw(ArgumentError("changed sources of loaded $package"))
    end
    # Скрипт bin/qcl-negf загружает Pkg до активации проекта. В сессии
    # Julia без Pkg не выдаём запись из Manifest за проверенное дерево.
    pkg = get(Base.loaded_modules,Base.PkgId(Base.UUID("44cfe95a-1eb2-52ea-b672-e2afdf69b78f"),"Pkg"),nothing)
    regular = false
    if !isnothing(pkg)
        root = pkgdir(QCLNEGF)
        actual = bytes2hex(pkg.GitTools.tree_hash(root))
        if actual!=tree
            Sys.iswindows() && bytes2hex(_bdd_regular_tree(pkg,root))==tree ||
                throw(ArgumentError("loaded Solver differs from pinned tree"))
            regular = true
        end
    end
    versions = Dict("core_revision"=>revision,"core_git_tree_sha1"=>tree,
        "tree_verified"=>!isnothing(pkg),"runner"=>_package_revision(@__MODULE__),
        "julia"=>string(VERSION))
    regular && (versions["tree_method"]="windows-regular-files")
    return versions
end

# Процессное время включает потоки Julia и BLAS. Пик RSS накопительный.
function _bdd_cpu_seconds()
    if Sys.iswindows()
        handle = ccall((:GetCurrentProcess,"kernel32"),stdcall,Ptr{Cvoid},())
        born,ended,kernel,user = ntuple(_->Ref{UInt64}(0),4)
        ccall((:GetProcessTimes,"kernel32"),stdcall,Int32,
            (Ptr{Cvoid},Ref{UInt64},Ref{UInt64},Ref{UInt64},Ref{UInt64}),
            handle,born,ended,kernel,user)!=0 || error("GetProcessTimes")
        return (kernel[]+user[])*1e-7
    end
    ticks = ccall(:clock,Clong,())
    ticks>=0 || error("process CPU clock unavailable")
    return ticks/1e6
end

function _bdd_profiled_run(card,path,plan,observe;restart=nothing)
    intervals = Dict{String,Any}[]
    bytes = Ref{Int64}(0)
    stamp() = (time_ns(),Base.gc_time_ns(),(Base.gc_bytes(bytes);bytes[]),_bdd_cpu_seconds())
    previous = stamp()
    function progress(row)
        if row.stage===:field
            now = stamp()
            push!(intervals,Dict("step"=>row.step,"mode"=>String(row.mode),
                "seconds"=>(now[1]-previous[1])/1e9,"gc_seconds"=>(now[2]-previous[2])/1e9,
                "allocated_bytes"=>now[3]-previous[3],"cpu_seconds"=>now[4]-previous[4],
                "process_peak_rss_bytes"=>Sys.maxrss()))
        end
        observe(row)
        previous = stamp()
    end
    observer = plan["free_evidence"] ?
        _BDDEvidence(progress,path*"_free",Int[],Dict{String,Any}()) : progress
    cpu = _bdd_cpu_seconds()
    run = @timed _run_equilibrium(card,path;expected=plan,observe=observer,restart)
    observer isa _BDDEvidence && _bdd_publish_capture(observer,path,run.value)
    b = run.value["matsubara"]["continuation"]
    length(intervals)==length(get(b,"history",[])) ||
        throw(ArgumentError("missing BDD field observations"))
    return Dict("seconds"=>run.time,"gc_seconds"=>run.gctime,"allocated_bytes"=>run.bytes,
        "cpu_seconds"=>_bdd_cpu_seconds()-cpu,"process_peak_rss_bytes"=>Sys.maxrss(),
        "field_intervals"=>intervals),run.value
end

function _bdd_pair(card,directory,check,observe,primary;evidence=false,budget=nothing,frozen=nothing)
    isnothing(budget) || (check && isnothing(primary)) ||
        throw(ArgumentError("budget is for planning a fresh pair only"))
    started = time_ns()
    root = abspath(directory)
    (ispath(root) || islink(root)) && throw(ArgumentError("BDD pair requires a new output directory"))
    fresh = isnothing(primary)
    plan = _run_equilibrium(card,root;check=true,restart=primary,budget)
    cfg = plan["configuration"]
    _is_matsubara(cfg) && haskey(cfg,"field_steps") ||
        throw(ArgumentError("expected a Matsubara BDD field card"))
    _bdd_match_plan(plan,plan)
    if !fresh
        path = joinpath(primary,"summary.toml")
        prior = TOML.parsefile(path)
        prior["process"]=="completed" && !prior["matsubara"]["continuation"]["resume"] &&
            !haskey(prior,"restart_sha256") && _linked_file_digest(path)==plan["restart_sha256"] ||
            throw(ArgumentError("BDD profile requires an original completed primary"))
        _bdd_route(prior)
    end
    versions = plan["versions"] = _bdd_versions()
    env = plan["environment"]
    copies = fresh ? 2 : 1
    extra = evidence ? _bdd_capture_disk(plan)*copies : 0
    disk = big(env["required_disk_bytes"])*copies+extra
    disk<=env["available_disk_bytes"] || throw(ArgumentError("insufficient disk for BDD pair"))
    plan["pair_disk_bytes"] = Int(disk)
    plan["pair_storage"] = Dict("primary_bytes"=>fresh ? env["required_disk_bytes"] : 0,
        "replay_bytes"=>env["required_disk_bytes"],"evidence_bytes"=>Int(extra),
        "memory_bytes"=>env["required_memory_bytes"],"concurrent_runs"=>1)
    plan["free_evidence"] = evidence
    plan["evidence_disk_bytes"] = Int(extra)
    isnothing(frozen) || _bdd_match_frozen(frozen,plan)
    check && return plan
    mkpath(dirname(root))
    mkdir(root)
    _equilibrium_publish(root,plan,"check.toml")
    profiles = Dict{String,Any}()
    result = Dict{String,Any}("schema"=>"qcl-negf-equilibrium-pair/v1",
        "versions"=>versions,"process"=>"started","physical_validation"=>"pending",
        "profile"=>profiles,"source_identity"=>plan["source_identity"],
        "input_sha256"=>plan["input_sha256"])
    try
        if fresh
            primary = joinpath(root,"primary")
            profiles["primary"],report = _bdd_profiled_run(card,primary,plan,observe)
            result["primary"] = _bdd_route(report)
            if !result["primary"]["checkpoint"]
                result["comparison"] = Dict("verdict"=>"incomplete","issues"=>["no_checkpoint"])
                result["process"] = "completed"
                return result
            end
            # До повторного допуска по памяти освободить буферы подготовки.
            GC.gc(true)
        end
        versions==_bdd_versions() || throw(ArgumentError("BDD software changed before replay"))
        profiles["replay"],_ = _bdd_profiled_run(card,joinpath(root,"replay"),plan,observe;restart=primary)
        merge!(result,compare_equilibrium_pair(root;primary))
        result["process"] = "completed"
        return result
    catch error
        result["process"] = error isa InterruptException ? "cancelled" : "failed"
        result["error"] = sprint(showerror,error)
        rethrow()
    finally
        result["elapsed_seconds"] = (time_ns()-started)/1e9
        _equilibrium_publish(root,result,"pair.toml")
    end
end

"""
    run_equilibrium_pair(card, directory; check=false, observe=identity, evidence=false)

Проверить карточку поля БДД, выполнить первичный расчёт и прямой повтор
из подготовленного состояния в новом каталоге. При отсутствии контрольной
точки сравнение остаётся неполным. С check=true вернуть план без записи.
При evidence=true сохранять промежуточные свободные состояния для Analysis.
"""
run_equilibrium_pair(card::AbstractString,directory::AbstractString;check::Bool=false,observe=identity,
        evidence::Bool=false,budget=nothing,frozen=nothing) =
    _bdd_pair(card,directory,check,observe,nothing;evidence,budget,frozen)

"""
    profile_equilibrium(card, primary, directory; check=false, observe=identity)

Повторить прямые подстановки из готового primary и сопоставить результаты
с исходными. Измеряются весь запуск и интервалы между событиями Solver.
"""
profile_equilibrium(card::AbstractString,primary::AbstractString,directory::AbstractString;
        check::Bool=false,observe=identity,evidence::Bool=false) =
    _bdd_pair(card,directory,check,observe,abspath(primary);evidence)

function _bdd_cli(arguments,n,run)
    length(arguments)>=n || throw(ArgumentError("expected $n paths and optional --check true"))
    options = _cli_options(arguments[n+1:end],("--check","--evidence"))
    evidence = haskey(options,"--evidence")
    evidence && options["--evidence"]!="true" && throw(ArgumentError("--evidence only accepts true"))
    check = haskey(options,"--check")
    check && options["--check"]!="true" && throw(ArgumentError("--check only accepts true"))
    observe(row) = (println("QCL_STEP ",row); flush(stdout))
    report = run(arguments[1:n]...;check,observe,evidence)
    if check
        TOML.print(stdout,report;sorted=true)
        return 0
    end
    verdict = report["comparison"]["verdict"]
    println("QCL_PAIR process=",report["process"]," comparison=",verdict,
        " elapsed_seconds=",report["elapsed_seconds"]," physical_validation=pending")
    return verdict=="matched" ? 0 : 1
end

_equilibrium_pair_cli(args) = _bdd_cli(args,2,run_equilibrium_pair)
_equilibrium_profile_cli(args) = _bdd_cli(args,3,profile_equilibrium)

function _equilibrium_compare_cli(args)
    isempty(args) && throw(ArgumentError("expected OUTPUT [--primary PRIMARY]"))
    options = _cli_options(args[2:end],("--primary",))
    primary = get(options,"--primary",joinpath(args[1],"primary"))
    report = compare_equilibrium_pair(args[1];primary)
    TOML.print(stdout,report;sorted=true)
    return report["comparison"]["verdict"]=="matched" ? 0 : 1
end
