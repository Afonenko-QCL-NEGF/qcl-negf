module EquilibriumModularCandidateLimitTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

const LIMIT = "cell_candidate_limit"
digest(file) = bytes2hex(open(sha256,file))

# Та же малая БДД и тот же первый шаг в нуле, что в контроле 9851.
# Значение nothing означает отсутствие ключа, в том числе в старой карточке.
function card(root,name,limit;options...)
    r = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml",
        "model"=>"M5","shift"=>0,"offgrid"=>3,"la_sampling"=>"resolved",
        "accelerator"=>"diagonal","check_pairs"=>true,"save_free"=>true,
        "quadrature"=>"adaptive","cell_rule"=>"resonance","cell_moments"=>true,
        "cell_level"=>5,"guard_order"=>32,"cell_support"=>"refine")
    isnothing(limit) || (r[LIMIT]=limit)
    for (k,v) in pairs(options)
        isnothing(v) ? delete!(r,String(k)) : (r[String(k)]=v)
    end
    file = joinpath(root,name*".toml")
    open(io->TOML.print(io,r;sorted=true),file,"w")
    return file
end

function check_plan(t,file,limit)
    @test t["input_sha256"]==digest(file) && t["request"]==TOML.parsefile(file)
    for key in ("request","iteration","operator")
        @test haskey(t[key],LIMIT)==!isnothing(limit)
        @test get(t[key],LIMIT,nothing)===limit
    end
    p = t["plan"]
    c = p["cell"]
    z,e,k = p["nz"],p["ne"],p["nk"]
    @test (z,e,k)==(7,147,2) && (3z+2)*e*k==6762
    cap = min(something(limit,4096),6762)
    @test !haskey(c,LIMIT) && c["candidate_capacity"]===cap
    @test c["candidate_bytes"]==2^20+16*(64z^2+512z)+1024cap
    @test c["level"]==5 && c["guard_order"]==32 && c["max_complex"]==192
    @test c["max_nodes"]==31 && c["max_real"]==81 && c["pilot_nodes"]==15
    @test c["pilot_bytes"]==2*8*(z+1)*e*k*c["pilot_nodes"]+256cap+2^21
    return cap
end

function check_cost(before,after)
    a,b = before["plan"],after["plan"]
    x,y = a["cell"],b["cell"]
    delta = y["candidate_capacity"]-x["candidate_capacity"]
    @test y["candidate_bytes"]-x["candidate_bytes"]==1024delta
    @test y["pilot_bytes"]-x["pilot_bytes"]==256delta
    @test y["extra_bytes"]-x["extra_bytes"]==1280delta
    @test b["required_bytes"]-a["required_bytes"]==1280delta
    @test b["joint_la"]==a["joint_la"] && b["la_sampling"]==a["la_sampling"]
    @test b["offgrid"]==a["offgrid"]
    x,y = before["environment"],after["environment"]
    @test y["required_memory_bytes"]-x["required_memory_bytes"]==1280delta
    copies = before["iteration"]["free"]
    @test y["required_disk_bytes"]-x["required_disk_bytes"]==48delta*copies
end

function observations(dir,t)
    c = t["plan"]["cell"]
    data = only(t["checks"])["cell"]
    h = only(data["history"])
    s = data["panels"]["summary"]
    n = s["retained"]
    @test 4096<s["count"]<=6762 && n==min(s["count"],c["candidate_capacity"])
    @test s["dropped"]==s["count"]-n && ((s["status"] & 8)!=0)==(s["dropped"]>0)
    @test !data["coverage_verified"] && data["count"]==h["count"]<=c["max_real"]
    @test length(data["nodes"])<=c["max_nodes"] && data["guard"]["points"]==192
    @test ("panel_resolution" in h["failures"])==(s["status"]!=0 || data["panels"]["reason"]!="planned")
    # Шесть чисел на отметку. На диске только удержанные столбцы,
    # в плане зарезервирована полная вместимость по двум ограничениям.
    file = joinpath(dir,"cell","pilot_candidates.bin")
    record = only(t["cell_files"])["pilot"]["candidates"]
    @test record==Dict("shape"=>[6,n],"element"=>"Float64","sha256"=>digest(file))
    @test filesize(file)==48n
    table = read!(file,Matrix{Float64}(undef,6,n))
    @test all(isfinite,table) && issorted(view(table,3,:);rev=true)
    @test length(s["top"])==min(n,8)
    for (j,p) in enumerate(s["top"])
        kind = findfirst(==(p["kind"]),("line","split","edge"))
        @test table[:,j]==[p["phase"],p["spread"],p["score"],p["e"],p["k"],kind]
    end
    return (;table,summary=s)
end

function reject(f,check,dir,t;file=nothing)
    summary,seal = joinpath(dir,"summary.toml"),joinpath(dir,"modular.toml")
    backups = [summary,seal]
    isnothing(file) || push!(backups,file)
    saved = read.(backups)
    try
        u = deepcopy(t)
        f(u)
        R._equilibrium_publish(dir,R._modular_seal(u),"modular.toml")
        u["seal_sha256"] = digest(seal)
        R._equilibrium_publish(dir,u)
        @test_throws ArgumentError check(dir)
    finally
        foreach(write,backups,saved)
    end
end

@testset "Ёмкость отбора фаз на неизменной БДД" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        unused = joinpath(root,"unused")
        check(c,dir=nothing) = R.run_modular(c,unused;restart=dir,check=true)
        for bad in (0,-1,true,false,4096.0,"8192",[4096],Int128(typemax(Int))+1)
            @test_throws ArgumentError check(card(root,"bad",bad))
        end
        for bad in ((;cell_rule="fejer2",cell_support=nothing),
                (;cell_rule="edge_cubic",cell_support=nothing),
                (;cell_moments=nothing,cell_support=nothing),
                (;cell_rule=nothing,cell_moments=nothing,cell_support=nothing,quadrature="centres",
                    cell_level=nothing,guard_order=nothing))
            @test_throws ArgumentError check(card(root,"bad",4096;bad...))
        end
        for n in (1,19,6762,140000,typemax(Int))
            c = card(root,"other",n)
            check_plan(check(c),c,n)
        end
        for support in ("audit",nothing)
            c = card(root,"plain",8192;cell_support=support)
            p = check(c)["plan"]["cell"]
            @test p["candidate_capacity"]==6762 && !haskey(p,"pilot_nodes")
        end

        limits = (nothing,4096,8192,8193)
        cards = [card(root,"case"*string(j),n) for (j,n) in enumerate(limits)]
        plans = check.(cards)
        @test all(r->r["process"]=="checked",plans)
        @test length(unique([p["input_sha256"] for p in plans]))==4
        @test [check_plan(plans[j],cards[j],limits[j]) for j in eachindex(cards)]==[4096,4096,6762,6762]
        @test plans[1]["plan"]==plans[2]["plan"] && plans[3]["plan"]==plans[4]["plan"]
        check_cost(plans[2],plans[3])
        # Бюджет на несколько сохранённых шагов включает по таблице
        # на каждый free. Для подготовки дополнительная копия не пишется.
        longer(n) = check(card(root,"long",n;prepare="thermal",steps=2,free=8))
        check_cost(longer(4096),longer(8192))
        @test !ispath(unused)

        dirs = [joinpath(root,"run"*string(j)) for j in 1:3]
        results = [R.run_modular(cards[j],dirs[j]) for j in eachindex(dirs)]
        for (j,t) in enumerate(results)
            @test t["process"]=="completed" && t["plan"]==plans[j]["plan"]
            check_plan(t,cards[j],limits[j])
            @test check(cards[j],dirs[j])["process"]=="checked"
        end
        old,short,full = results
        a,b,c = observations.(dirs,results)
        @test old["mode_files"]==short["mode_files"] && old["checks"]==short["checks"]
        @test old["cell_files"]==short["cell_files"] && a==b
        @test b.summary["dropped"]>0 && c.summary["dropped"]==0
        @test b.table==c.table[:,1:4096]
        for key in ("count","invalid","ambiguous","edge","score_sum","score_max","top")
            @test b.summary[key]==c.summary[key]
        end
        @test b.summary["status"]==c.summary["status"]+8
        # На первом шаге вход и дуги совпадают независимо от того,
        # изменилась ли результирующая геометрия панелей.
        for key in ("used_n","used_p","used_U")
            @test short["mode_files"][key]==full["mode_files"][key]
        end
        for key in ("mode_files","low","high")
            @test only(short["cell_files"])[key]==only(full["cell_files"])[key]
        end

        # Запрошенная граница принадлежит оператору и тогда, когда
        # на этих осях обе границы дают одинаковую фактическую ёмкость.
        for (i,j) in ((1,2),(2,1),(2,3),(3,2),(4,3))
            @test_throws ArgumentError check(cards[i],dirs[j])
        end
        d = dirs[3]
        large = card(root,"large",140000)
        @test check(large)["plan"]==plans[3]["plan"] && digest(large)!=digest(cards[3])
        @test_throws ArgumentError check(large,d)
        confirm(dir) = check(cards[3],dir)
        again = R.run_modular(cards[3],joinpath(root,"repeat");restart=d,from=:used)
        @test again["previous_sha256"]==digest(joinpath(d,"summary.toml"))
        @test again["mode_files"]==full["mode_files"] && again["cell_files"]==full["cell_files"]
        @test again["checks"]==full["checks"]
        large_limit = card(root,"maxlimit",typemax(Int))
        large_dir = joinpath(root,"max_output")
        R.run_modular(large_limit,large_dir)
        @test check(large_limit,large_dir)["process"]=="checked"
        @test_throws ArgumentError check(large,large_dir)
        for key in ("request","iteration","operator")
            reject(confirm,d,full) do u
                u[key][LIMIT] = 8193
            end
            reject(confirm,d,full) do u
                delete!(u[key],LIMIT)
            end
        end
        for key in ("candidate_capacity","candidate_bytes","pilot_bytes")
            reject(confirm,d,full) do u
                u["plan"]["cell"][key] -= 1
            end
        end
        for key in ("required_memory_bytes","required_disk_bytes")
            reject(confirm,d,full) do u
                u["environment"][key] -= 1
            end
        end
        reject(confirm,d,full) do u
            s = only(u["checks"])["cell"]["panels"]["summary"]
            s["retained"] -= 1
            s["dropped"] += 1
            s["status"] += 8
        end
        file = joinpath(d,"cell","pilot_candidates.bin")
        reject(confirm,d,full;file) do u
            # Изменён последний столбец вне top, контрольная сумма верна.
            table = copy(c.table)
            table[3,end] *= .5
            write(file,table)
            only(u["cell_files"])["pilot"]["candidates"]["sha256"] = digest(file)
        end
        @test confirm(d)["process"]=="checked" && !ispath(unused)
    end
end
end
