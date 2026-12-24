using Pkg, TOML, YAML
import QCLNEGFRunner as Runner
include("../../runner/test/support/equilibrium_pair.jl")

length(ARGS) in (3,4) || error("expected ROOT INTERFACE HISTORY [RADIAL_ORDER]")
root, interface, depth = ARGS
settings = Dict{String,Any}(
    "rings"=>4, "kmax_nm_inv"=>0.4, "max_dress"=>300, "poisson_steps"=>40,
    "la_cutoff_meV"=>19.0, "bdd_periods"=>9, "field_steps"=>1050, "bdd_start"=>"first-map-v2",
    "angles"=>64, "qz_nodes"=>129, "gauss_edges"=>[0.,1/36,1/4,25/36,1.],
    "gauss_orders"=>ones(Int,4), "bdd_coordinates"=>true, "bdd_interface"=>interface)
length(ARGS)==4 && (settings["bdd_radial_order"]=parse(Int,ARGS[4]))
card = small_card(root;temperature=300,settings)
out = joinpath(root,"zero")
options = ["equilibrium-causal-zero",card,out,"--prepare-history",depth]
open(joinpath(root,"plan.toml"),"w") do io
    redirect_stdout(io) do
        @assert iszero(Runner.main([options...,"--check","true"]))
    end
end
@assert !ispath(out)
@assert iszero(Runner.main(options))
index = TOML.parsefile(joinpath(out,"summary.toml"))
@assert index["process"]=="completed" && index["replayed"]
@assert TOML.parsefile(joinpath(out,"check.toml"))["zero"]==TOML.parsefile(joinpath(root,"plan.toml"))["zero"]
# Повтор с полными матрицами на диске из того же поколения, без смешивания.
dense = Runner.causal_equilibrium_step(card,joinpath(out,"seed"),joinpath(root,"dense");
    restart=joinpath(out,"fine"),subdivisions=2,interpolation=:hermite5,limiter=:continuous,
    area_rule=:midpoint,area_order=24,area_stencil=7,mode=:free,packed_area=false)
free = TOML.parsefile(joinpath(out,"free","summary.toml"))
if haskey(settings,"bdd_radial_order")
    @assert !haskey(TOML.parsefile(joinpath(out,"centre","summary.toml")),"radial")
    @assert free["radial"]["order"]==settings["bdd_radial_order"]
    for stage in ("base","prepared","fine","replay")
        @assert isequal(TOML.parsefile(joinpath(out,stage,"summary.toml"))["radial"],free["radial"])
    end
    @assert isequal(dense["radial"],free["radial"])
end
for key in ("metrics","currents","transfer","used_mu","fresh_mu","previous_sha256","nodes")
    @assert isequal(dense[key],free[key])
end
shape = Tuple(dense["mode_files"]["bdd_fresh_n"]["shape"])
readfull = Runner._bdd_area_store(joinpath(root,"dense"),shape;previous=true,mixed=true)
readpack = Runner._bdd_area_store(joinpath(out,"free"),shape;previous=true,packed=true,mixed=true)
for j in 1:48, k in 1:4
    for name in (:n,:p,:fresh_n,:fresh_p)
        @assert readfull(name,j,k)==readpack(name,j,k)
    end
end

# На том же входе сравниваем два последовательных прямых действия.
# У последнего пакета другая длина. Эталонные файлы не изменяются.
check_blocks = depth=="0" || haskey(settings,"bdd_radial_order")
if interface=="local_product" && check_blocks
    target = joinpath(root,"batches")
    blocks = Runner.replay_causal_batches(card,out,target;batch=10)
    @assert isequal(TOML.parsefile(joinpath(target,"summary.toml")),blocks)
    @assert blocks["process"]=="completed" && blocks["physical_validation"]=="pending"
    @assert blocks["index_sha256"]==Runner._linked_file_digest(joinpath(out,"summary.toml"))
    @assert blocks["axes"]["disk_bytes"]<filesize(joinpath(out,"fine","bdd_used_h.bin"))
    @assert !isfile(joinpath(target,"bdd_fresh_n.bin"))
end

if check_blocks
    # Рабочие полосы 127 и остаток, отдельно второй проход переноса.
    # Обрыв посреди пары инжекций не должен создавать готовую сводку.
    function interrupt(e)
        if e.stage=="fine" && e.j==1 && first(e.rows)==128 && e.key===:n && e.k==2
            error("intentional strip interruption")
        end
    end
    function replay(folder,observe)
        Runner.replay_causal_batches(card,out,joinpath(root,folder);
            batch=10,strip=127,fresh=interface=="local_product" ? :position : :reference,
            cache=interface=="local_product" ? :disk : :memory,observe_strip=observe)
    end
    try
        replay("partial",interrupt)
        error("missed interruption")
    catch err
        err isa ErrorException && err.msg=="intentional strip interruption" || rethrow()
    end
    @assert !ispath(joinpath(root,"partial","summary.toml"))
    @assert all(startswith("gamma-24-"),readdir(joinpath(root,"partial")))
    maxima=zeros(5)
    function check(e)
        q=e.optical
        @assert q.passed
        maxima .= max.(maxima,(q.replay,q.reciprocity,q.identity,q.jump.residual,q.width.residual))
        if last(e.rows)==shape[3] && e.key===:p && e.k==shape[4] && e.j%8==0
            @show e.stage e.j maxima Sys.maxrss()
            flush(stdout)
        end
    end
    run=@timed replay("strips",check)
    @show run.time run.bytes run.gctime maxima Sys.maxrss()
    @assert isequal(TOML.parsefile(joinpath(root,"strips","summary.toml")),run.value)
    @assert all(run.value["strips"][s]["count"]==48cld(shape[3],127) for s in ("fine","free"))
end
