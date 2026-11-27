using LinearAlgebra
using Pkg
using QCLNEGF
using QCLNEGFRunner
using SHA
using TOML

# This published Core Git tree contains only ordinary 100644 file entries.
# Win32 may classify ordinary files as executable. Reconstruct the
# published mode while hashing every file byte and path in the directory.
function ordinary_git_tree(path)
    body = IOBuffer()
    for entry in sort(readdir(path);by=name->isdir(joinpath(path,name)) ? name*"/" : name)
        entry == ".git" && continue
        file = joinpath(path,entry)
        islink(file) && error("Unexpected symlink in the loaded Core tree: $entry")
        if isdir(file)
            digest = ordinary_git_tree(file)
            isnothing(digest) && continue
            write(body,"40000 $entry\0",digest)
        elseif isfile(file)
            write(body,"100644 $entry\0",Pkg.GitTools.blob_hash(file))
        else
            error("Unexpected entry in the loaded Core tree: $entry")
        end
    end
    body_size = position(body)
    body_size == 0 && return nothing
    ctx = SHA.SHA1_CTX()
    SHA.update!(ctx,codeunits("tree $body_size\0"))
    SHA.update!(ctx,take!(body))
    return SHA.digest!(ctx)
end

function check_core(expected)
    VERSION == v"1.13.4" || error("Wrong Julia runtime")
    root = pkgdir(QCLNEGF)
    manifest = Pkg.dependencies()[Base.PkgId(QCLNEGF).uuid]
    manifest.tree_hash == expected || error("Core Manifest does not match the submitted composition")
    tree = Sys.iswindows() ? ordinary_git_tree(root) : Pkg.GitTools.tree_hash(root)
    actual = bytes2hex(tree)
    actual == expected || error("Loaded Core tree $actual differs from Manifest $expected")
    return actual
end

function campaign_runtime()
    expected = ENV["QCL_V843_CORE_TREE"]
    actual = check_core(expected)
    project = dirname(Base.active_project())
    runner = pkgdir(QCLNEGFRunner)
    realpath(project) == realpath(runner) || error("Loaded Runner does not match the transferred source")
    requested_julia = parse(Int,ENV["QCL_V843_JULIA_THREADS"])
    requested_blas = parse(Int,ENV["QCL_V843_BLAS_THREADS"])
    BLAS.set_num_threads(requested_blas)
    blas = BLAS.get_num_threads()
    threads = Threads.nthreads()
    blas == requested_blas || error("Unexpected BLAS thread count $blas")
    threads == requested_julia || error("Unexpected Julia thread count $threads")
    manifest = joinpath(project,"Manifest.toml")
    open(ENV["QCL_V843_RUNTIME_OBSERVATION"],"w") do io
        TOML.print(io, Dict(
            "julia_version" => string(VERSION),
            "core_git_tree_expected" => expected,
            "core_git_tree_observed" => actual,
            "core_source_path" => pkgdir(QCLNEGF),
            "runner_source_path" => runner,
            "runner_manifest_sha256" => bytes2hex(open(sha256,manifest)),
            "julia_threads" => threads, "blas_threads" => blas,
            "blas_configuration" => string(BLAS.get_config()),
            "kernel" => string(Sys.KERNEL), "arch" => string(Sys.ARCH),
        ); sorted=true)
    end
end

campaign_runtime()
