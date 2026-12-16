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
        slot = ad("_CONDOR_MACHINE_AD",name)
        request = ad("_CONDOR_JOB_AD","Request"*name)
        0 < request * scale == config[key] <= slot * scale || error("Budget mismatch: $name")
        result[key] = request * scale
        result["allocated_" * key] = slot * scale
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

function execute()
    config = verify_inputs()
    slot = capacity(config)
    if haskey(config["sha256"], "portable.tar")
        Tar.extract("portable.tar", "portable")
    end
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
    slot["free_disk_bytes"] = Int(diskstat(pwd()).available)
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
QCLBatch.execute()
