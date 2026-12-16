"""
Определяет путь к ресурсу установленного пакета при обращении к нему.

Путь вычисляется относительно загруженного пакета, чтобы учитывать место
установки даже при переносе скомпилированного образа Julia. Макросы исходного
кода в таком образе могут указывать на каталог сборки.
"""
function _package_path(parts::AbstractString...)
    root = pkgdir(@__MODULE__)
    root === nothing && throw(ArgumentError("cannot locate the loaded QCLNEGFRunner package"))
    return joinpath(root, parts...)
end

"""Фиксирует происхождение окружения выполнения для каждого самостоятельного научного артефакта."""
function _runtime_toolchain_provenance()
    digest(path) = isfile(path) ? bytes2hex(SHA.sha256(read(path))) : nothing
    root = _package_path()
    active_project = something(Base.active_project(), joinpath(root, "Project.toml"))
    binary = joinpath(Sys.BINDIR, "julia")
    preference_files = Dict{String,Any}[]
    projects = unique(vcat([joinpath(root, "Project.toml")], Base.load_path()))
    for (index, project) in enumerate(projects)
        isfile(project) || continue
        preference = joinpath(dirname(project), "LocalPreferences.toml")
        isfile(preference) || continue
        push!(
            preference_files,
            Dict{String,Any}("load_path_index" => index, "sha256" => digest(preference)),
        )
    end
    # The executable and each loaded preference file are hashed directly.
    # Their paths are deliberately absent: relocating an identical installation
    # must not change its scientific identity.
    return Dict{String,Any}(
        "schema" => "qcl-negf-toolchain-provenance/v1",
        "julia_version" => string(VERSION),
        "runtime_binary_sha256" => digest(binary),
        "manifest_sha256" => digest(joinpath(dirname(active_project), "Manifest.toml")),
        "project_sha256" => digest(active_project),
        "core_project_sha256" => digest(joinpath(pkgdir(QCLNEGF), "Project.toml")),
        "runner_project_sha256" => digest(joinpath(root, "Project.toml")),
        "preferences" => preference_files,
        "architecture" => string(Sys.ARCH),
        "kernel" => string(Sys.KERNEL),
        "julia_threads" => Threads.nthreads(:default),
        "gc_threads" => Threads.ngcthreads(),
        "blas_threads" => BLAS.get_num_threads(),
        "blas_backend" => string(BLAS.get_config()),
        "fftw_provider" => string(FFTW.get_provider()),
        "fftw_threads" => FFTW.get_num_threads(),
    )
end

"""Content identity of the package on disk, independent of paths and file modes."""
function _source_tree_identity(package::Module)
    root = pkgdir(package)
    paths = ["Project.toml"]
    for directory in ("src", "ext", "schema")
        source = joinpath(root, directory)
        isdir(source) || continue
        for (dir, _, files) in walkdir(source), file in files
            push!(paths, replace(relpath(joinpath(dir, file), root), '\\' => '/'))
        end
    end
    context = SHA.SHA2_256_CTX()
    for path in sort!(paths)
        digest = bytes2hex(open(sha256, joinpath(root, path)))
        SHA.update!(context, codeunits(path * "\0" * digest * "\n"))
    end
    return Dict(
        "version" => string(Base.pkgversion(package)),
        "uuid" => string(Base.PkgId(package).uuid),
        "source_tree_sha256" => bytes2hex(SHA.digest!(context)),
    )
end

# Resolve package roots in the launched process, never while building a
# relocatable cache. Editing the checkout later does not replace Julia's
# loaded methods and must not silently relabel a running calculation.
const _LOADED_SOURCE_IDENTITIES = IdDict{Module,Dict{String,String}}()

function __init__()
    for package in (QCLNEGF, @__MODULE__)
        _LOADED_SOURCE_IDENTITIES[package] = _source_tree_identity(package)
    end
    return nothing
end

function _package_source_identity(package::Module)
    loaded = get(_LOADED_SOURCE_IDENTITIES, package, nothing)
    # During precompilation __init__ has not run. Do not retain this fallback.
    return loaded === nothing ? _source_tree_identity(package) : copy(loaded)
end

function _package_revision(package)
    identity = Dict("version"=>string(Base.pkgversion(package)), "uuid"=>string(Base.PkgId(package).uuid),
        "source_status"=>"unknown")
    directory = pkgdir(package)
    try
        if !isnothing(Sys.which("git")) && success(pipeline(`git -C $directory ls-files --error-unmatch Project.toml`;stdout=devnull,stderr=devnull))
            identity["commit"] = readchomp(`git -C $directory rev-parse HEAD`)
            identity["source_status"] = "working_copy_unverified"
            return identity
        end
    catch error
        error isa Base.IOError || error isa SystemError || error isa ProcessFailedException || rethrow()
    end
    project = Base.active_project()
    isnothing(project) && return identity
    manifest_path = joinpath(dirname(project),"Manifest.toml")
    isfile(manifest_path) || return identity
    entries = get(get(TOML.parsefile(manifest_path),"deps",Dict()),string(nameof(package)),[])
    if length(entries) == 1
        commit = get(only(entries),"repo-rev","")
        occursin(r"^[0-9a-fA-F]{40}$",commit) && (identity["commit"]=commit)
    end
    return identity
end
