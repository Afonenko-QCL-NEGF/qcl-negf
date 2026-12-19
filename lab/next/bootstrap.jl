module QCLBatch
using SHA, Tar, TOML, LinearAlgebra

digest(path) = bytes2hex(open(sha256, path))

function cpu_seconds()
    if Sys.iswindows()
        h = ccall((:GetCurrentProcess, "kernel32"), stdcall, Ptr{Cvoid}, ())
        born, ended, kernel, user = ntuple(_ -> Ref{UInt64}(0), 4)
        ccall((:GetProcessTimes, "kernel32"), stdcall, Int32,
              (Ptr{Cvoid}, Ref{UInt64}, Ref{UInt64}, Ref{UInt64}, Ref{UInt64}),
              h, born, ended, kernel, user) != 0 || error("GetProcessTimes")
        return (kernel[] + user[]) * 1e-7
    end
    # Linux clock() counts process CPU time across threads in microseconds.
    return ccall(:clock, Clong, ()) / 1e6
end

function stamp(state)
    # A task may redirect stdout (including fd 1) to a machine-readable file.
    println(stderr, "QCL_PROGRESS ", state, " unix_s=", time(), " cpu_s=", cpu_seconds(),
            " peak_rss_bytes=", Sys.maxrss())
    flush(stderr)
end

function verify_inputs()
    config = TOML.parsefile("job.toml")
    for (path, expected) in config["sha256"]
        digest(path) == expected || error("Input SHA-256 mismatch: $path")
    end
    return config
end

function ad(key, name)
    text = read(ENV[key], String)
    m = match(Regex("(?mi)^\\s*" * name * "\\s*=\\s*(\\d+)\\s*\$"), text)
    m === nothing && error("Missing integer $name ($key)")
    parse(Int, m[1])
end

function capacity(config)
    result = Dict{String,Any}()
    for (key, name, scale) in (("cpus","Cpus",1),("memory_bytes","Memory",2^20),("disk_bytes","Disk",2^10))
        slot = Base.checked_mul(ad("_CONDOR_MACHINE_AD",name),scale)
        request = Base.checked_mul(ad("_CONDOR_JOB_AD","Request"*name),scale)
        0 < request == config[key] <= slot || error("Budget mismatch: $name")
        result[key] = request
        result["allocated_" * key] = slot
        ENV["QCL_SLOT_" * uppercase(key)] = string(result[key])
    end
    result["julia_threads"] = Threads.nthreads(:default)
    result["interactive_threads"] = Threads.nthreads(:interactive)
    result["julia_threads"] == result["cpus"] && result["interactive_threads"] == 0 ||
        error("Unexpected Julia thread count")
    result["julia"] = string(VERSION)
    opts = Base.JLOptions()
    result["check_bounds"] = opts.check_bounds == 1
    result["cpu_target"] = unsafe_string(opts.cpu_target)
    result["cpu_name"] = string(Sys.CPU_NAME)
    result["opt_level"] = Int(opts.opt_level)
    result["opt_level_min"] = Int(opts.opt_level_min)
    result["math_mode"] = Int(opts.fast_math)
    result["pkgimages"] = Int(opts.use_pkgimages)
    result["compiled_modules"] = Int(opts.use_compiled_modules)
    result["pkg_cpu_target"] = get(ENV, "JULIA_CPU_TARGET", "unset")
    result["sysimage_target"] = Sys.sysimage_target()
    result["cpu_target"] == config["cpu_target"] && result["opt_level"] == config["opt_level"] ||
        error("Julia compiler options mismatch")
    config["check_bounds"] && !result["check_bounds"] && error("Julia bounds checks disabled")
    return result
end

function link_bytes(files,directories,links)
    # Tar.extract may copy an internal link when the volume cannot create it.
    isempty(links) && return 0
    children = Dict(dir=>String[] for dir in directories)
    for path in union(keys(files),keys(links),directories)
        isempty(path) || push!(children[dirname(path)],path)
    end
    sizes = Dict{String,BigInt}()
    visiting = Set{String}()
    function cost(path)
        haskey(sizes,path) && return sizes[path]
        path in visiting && return 4096
        push!(visiting,path)
        size = if haskey(links,path)
            cost(links[path])
        elseif haskey(children,path)
            sum(cost,sort!(children[path]);init=big(4096))
        else
            get(files,path,4096)
        end
        delete!(visiting,path)
        return sizes[path] = size
    end
    return sum(cost,sort!(collect(keys(links)));init=big(0))
end

function extraction_bytes(path)
    # Same allocation estimate as storage.py. Count implied directories too.
    directories = Set([""])
    files = Dict{String,BigInt}()
    links = Dict{String,String}()
    total = big(0)
    parts(name) = filter(p->!isempty(p) && p!=".",split(name,'/'))
    Tar.list(path) do entry
        pathparts = parts(entry.path)
        for i in 1:length(pathparts)-1
            push!(directories,join(pathparts[1:i],'/'))
        end
        name = join(pathparts,'/')
        if entry.type === :directory
            push!(directories,name)
            return
        end
        if entry.type === :symlink
            target = replace(normpath(joinpath(dirname(name),entry.link)), '\\'=>'/')
            target = isabspath(target) ? "" : join(parts(target),'/')
            if !isempty(target) && !startswith(name,target*"/")
                links[name] = target
                return
            end
            bytes = 4096
        elseif entry.type === :hardlink
            bytes = files[join(parts(entry.link),'/')]
        elseif entry.type === :file && entry.size>=0
            bytes = 4096max(1,cld(big(entry.size),4096))
        else
            error("Invalid portable.tar entry: $name")
        end
        files[name] = bytes
        total += bytes
    end
    return total + 4096length(directories) + link_bytes(files,directories,links)
end

function package_storage(config,portable)
    hashes = config["sha256"]
    plan = haskey(hashes,"check.toml") ? TOML.parsefile("check.toml") : nothing
    if !haskey(config,"storage")
        isnothing(plan) || !haskey(plan,"pair_storage") || error("Missing BDD package storage")
        return nothing
    end
    s = config["storage"]
    sizes = ("primary_bytes","replay_bytes","evidence_bytes","pair_disk_bytes",
        "portable_bytes","input_bytes","launcher_bytes","wrapper_bytes","package_bytes",
        "extracted_bytes","required_disk_bytes")
    length(s)==length(sizes)+1 && s["schema"]=="qcl-bdd-storage/v1" &&
        all(k->s[k] isa Int && s[k]>=0,sizes) || error("Invalid BDD package storage")
    isnothing(plan) && error("Missing BDD check.toml")
    p,env = plan["pair_storage"],plan["environment"]
    plan["process"]=="checked" && env["source"]=="planned_slot" &&
        env["julia_threads"]==config["cpus"] && env["memory_budget_bytes"]==config["memory_bytes"] &&
        env["available_disk_bytes"]==config["disk_bytes"] &&
        p["concurrent_runs"]==1 && p["memory_bytes"]==env["required_memory_bytes"] &&
        env["safety_margin_bytes"]>=0 &&
        0<p["memory_bytes"]<=config["memory_bytes"]-env["safety_margin_bytes"] &&
        0<p["primary_bytes"]==p["replay_bytes"]==env["required_disk_bytes"] &&
        p["evidence_bytes"]==plan["evidence_disk_bytes"] &&
        (p["evidence_bytes"]>0)===plan["free_evidence"] &&
        all(k->s[k]===p[k],("primary_bytes","replay_bytes","evidence_bytes")) &&
        s["pair_disk_bytes"]==plan["pair_disk_bytes"]==
            big(s["primary_bytes"])+s["replay_bytes"]+s["evidence_bytes"] ||
        error("Inconsistent BDD pair_storage")
    inputs = sum(big(filesize(k)) for k in keys(hashes) if k ∉ ("bootstrap.jl","launch.ps1"))
    # On Linux HTCondor can rename the transferred executable.
    launcher = config["os"]=="WINDOWS" ? "launch.ps1" : "launch.sh"
    if isfile(launcher)
        s["launcher_bytes"]==filesize(launcher) || error("BDD launcher size mismatch")
    end
    wrapper = big(filesize("bootstrap.jl"))+filesize("job.toml")+s["launcher_bytes"]
    inputs==s["input_bytes"] && wrapper==s["wrapper_bytes"] &&
        inputs+wrapper==s["package_bytes"] &&
        s["portable_bytes"]==(portable ? filesize("portable.tar") : 0) &&
        s["extracted_bytes"]==(portable ? extraction_bytes("portable.tar") : 0) ||
        error("BDD transferred files or portable.tar size mismatch")
    inputs+wrapper+s["extracted_bytes"]+s["pair_disk_bytes"]==s["required_disk_bytes"]<=config["disk_bytes"] ||
        error("Insufficient requested disk for BDD package, extraction and pair")
    return s
end

free_disk() = Int(diskstat(pwd()).available)

function unpack!(config,slot; available=free_disk)
    portable = haskey(config["sha256"],"portable.tar")
    s = package_storage(config,portable)
    # The transferred tar and job are already on this filesystem.
    remaining = if isnothing(s)
        portable ? extraction_bytes("portable.tar") : 0
    else
        slot["storage"] = s
        s["extracted_bytes"] + s["pair_disk_bytes"]
    end
    actual = slot["free_disk_before_extract_bytes"] = available()
    println(stderr,"QCL_DISK before_extract_bytes=",actual," required_free_bytes=",remaining)
    actual >= remaining || error("Insufficient free disk before extraction: $actual < $remaining bytes")
    portable && Tar.extract("portable.tar","portable")
    return nothing
end

function check_task_disk!(slot; available=free_disk)
    actual = slot["free_disk_bytes"] = available()
    if haskey(slot,"storage")
        need = slot["storage"]["pair_disk_bytes"]
        actual >= need || error("Insufficient free disk before BDD pair: $actual < $need bytes")
    end
    return nothing
end

function execute()
    config = verify_inputs()
    slot = capacity(config)
    unpack!(config,slot)
    BLAS.set_num_threads(1)
    if Base.find_package("FFTW") !== nothing
        @eval import FFTW
        Base.invokelatest() do
            FFTW.set_num_threads(1)
            slot["fftw_threads"] = FFTW.get_num_threads()
        end
    end
    slot["blas_threads"] = BLAS.get_num_threads()
    slot["blas_threads"] == get(slot,"fftw_threads",1) == 1 || error("Nested threading")
    slot["free_memory_bytes"] = Int(Sys.free_memory())
    check_task_disk!(slot)
    if Sys.iswindows()
        m = zeros(UInt64,8)
        m[1] = sizeof(m)
        ccall((:GlobalMemoryStatusEx,"kernel32"),stdcall,Int32,(Ptr{UInt64},), m) != 0 ||
            error("GlobalMemoryStatusEx")
        slot["free_commit_bytes"] = Int(m[5])
    end
    println("QCL_SLOT ", slot)
    flush(stdout)
    started = time()
    cpu_start = cpu_seconds()
    stamp("start")
    timer = Timer(_ -> stamp("running"), 60; interval=60)
    t = try
        @elapsed Base.include(Main,"task.jl")
    catch
        stamp("failed")
        rethrow()
    finally
        close(timer)
    end
    done = time()
    task_cpu = cpu_seconds() - cpu_start
    stamp("returned")
    files = Dict{String,String}()
    for (root, _, names) in walkdir("result")
        for file in names
            path = joinpath(root,file)
            islink(path) && error("Output symlink: $path")
            files[replace(relpath(path,"result"), '\\'=>'/')] = digest(path)
        end
    end
    haskey(files, "receipt.toml") && error("Reserved receipt.toml already exists")
    haskey(files, config["require"]) || error("Missing expected result")
    receipt = Dict("job_sha256"=>digest("job.toml"), "slot"=>slot, "outputs"=>files,
                   "started_unix_s"=>started, "returned_unix_s"=>done,
                   "task_cpu_seconds"=>task_cpu, "elapsed_task_seconds"=>t,
                   "maxrss_bytes"=>Int(Sys.maxrss()))
    open("result/receipt.toml","w") do io
        TOML.print(io,receipt,sorted=true)
    end
    println("QCL_RECEIPT ", digest("result/receipt.toml"))
end

end
if abspath(PROGRAM_FILE) == @__FILE__
    QCLBatch.execute()
end
