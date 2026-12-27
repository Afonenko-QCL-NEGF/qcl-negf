module EquilibriumModularJointLATests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

const MATRICES = ("G","L","P","used_n","used_p","fresh_n","fresh_p")
const REFERENCES = ("centres","transfer","rebuilt","retained","held")
const TRANSITIONS = (
    ("integral","centres","transfer"),("exchange","transfer","rebuilt"),
    ("sources","rebuilt","direct"),("exchange_actual","retained","direct"),
    ("sources_inherited","transfer","retained"),("within","direct","result"),
    ("within_inherited","retained","held"),("exchange_integrated","held","result"))
digest(path) = bytes2hex(open(sha256,path))

function card(root,name;adaptive=true,resolved=true,options...)
    c = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml",
        "model"=>"M5","shift"=>1,"offgrid"=>3,"check_pairs"=>true)
    adaptive && merge!(c,Dict("quadrature"=>"adaptive","cell_level"=>2,"guard_order"=>2))
    resolved && (c["la_sampling"]="resolved")
    for (k,v) in pairs(options)
        c[String(k)] = v
    end
    file = joinpath(root,name*".toml")
    open(io->TOML.print(io,c;sorted=true),file,"w")
    return file
end

function check_plan(t,inherited,centres)
    p,op,it = t["plan"],t["operator"],t["iteration"]
    z,e,k,m = p["nz"],p["ne"],p["nk"],p["matrix"]
    s,la,j = p["offgrid"]["factor"],p["la_sampling"],p["joint_la"]
    @test t["request"]["la_sampling"]==op["la_sampling"]=="resolved"
    @test op["quadrature"]==it["quadrature"]=="adaptive" && !haskey(it,"offgrid")
    @test t["shift"]==s*t["request"]["shift"] && e==49s && m==16z^2*e*k
    @test filter(x->!(first(x) in ("la_sampling","joint_la")),p)==inherited["plan"]
    @test !haskey(centres["plan"],"cell") && !haskey(centres["plan"],"joint_la")
    @test la==centres["plan"]["la_sampling"] && la["fine_shifts"]==(s==3 ? 4 : 6)
    @test j==Dict("version"=>1,"extra_bytes"=>12m+2^20)
    # Обе меры LA используют прежний расчёт хранения. Поверх него
    # нужна ещё одна запись полных средних с унаследованной LA.
    record = 7m+8*(z+1)*e*k+32z+2^16
    @test t["environment"]["required_memory_bytes"]==p["required_bytes"]+la["extra_bytes"]+j["extra_bytes"]
    disk = inherited["environment"]["required_disk_bytes"]+3record+la["disk_bytes"]+2^20
    @test t["environment"]["required_disk_bytes"]==disk
end

function read_arrays(folder,files,a,ne=a["ne"])
    z,k = a["nz"],a["nk"]
    x = Dict{String,Any}()
    @test length(files)==12
    for name in (MATRICES...,"used_U","fresh_U","current","profile","face_current")
        shape = name in MATRICES ? (z,z,ne,k) : name=="face_current" ? (z+1,ne,k) :
            name=="current" ? (z+1,) : (z,)
        T = name in MATRICES ? ComplexF64 : Float64
        path = joinpath(folder,name*".bin")
        @test files[name]==Dict("shape"=>collect(shape),"element"=>string(T),"sha256"=>digest(path))
        @test filesize(path)==sizeof(T)*prod(shape)
        x[name] = read!(path,Array{T}(undef,shape))
        @test all(isfinite,x[name])
    end
    return x
end

# Самостоятельно приводим каждый из восьми переходов к одной оси.
# Только исходные центры повторяются на s подъячеек до интегрирования.
function check_gap(g,x,y,left,right,a,stride)
    @test keys(g)==Set((MATRICES...,"number","profile","current","potential","power"))
    @test g["number"]==right["metrics"]["I"]-left["metrics"]["I"]
    @test g["power"]==abs(right["metrics"]["fresh"]-left["metrics"]["fresh"])
    @test g["current"]==maximum(abs,y["current"]-x["current"])
    @test g["potential"]==maximum(abs,y["fresh_U"]-x["fresh_U"])
    wk = a["wk"]
    squared(A) = sum(wk[k]*sum(abs2,selectdim(A,4,k)) for k in eachindex(wk))
    for key in MATRICES
        X = stride==1 ? x[key] : repeat(x[key];inner=(1,1,stride,1))
        Y = y[key]
        change = sqrt(squared(Y-X)/max(squared(X),squared(Y),floatmin(Float64)))
        @test g[key]≈change rtol=2.e-12
        if key=="L"
            profile = sum(wk[k]*abs(real(Y[i,i,e,k]-X[i,i,e,k]))
                for k in eachindex(wk), e in axes(Y,3), i in axes(Y,1))
            @test g["profile"]≈profile*a["step"]*a["spin"]/(2π*a["target_dimless"]) rtol=2.e-12
        end
    end
end

function check_exchange(g,x,y,left,right,t)
    for name in keys(x)
        @test (x[name]!=y[name])==(name in ("fresh_n","fresh_p"))
    end
    @test left["window"]==right["window"]
    for key in keys(t["channels"])
        @test (left["channels"][key]!=right["channels"][key])==(key=="acoustic")
    end
    @test all(k->iszero(g[k]),("number","profile","current","potential","G","L","P","used_n","used_p"))
    # Проверяем знак по обеим разностям до взятия модуля в gap.
    a = t["axes"]
    energy = a["energy_scale_eV"]*(maximum(abs,a["en"])+abs(t["voltage"])/2)
    activity(v) = sum(max(c["gain"],c["loss"]) for c in values(v["channels"]))
    la(v) = v["channels"]["acoustic"]["power"]
    delta = right["metrics"]["fresh"]-left["metrics"]["fresh"]
    @test abs(delta-(la(right)-la(left)))<=1.e-9+1.e-10*energy*max(activity(left),activity(right))
end

function verify(d,t)
    @test t["process"]=="completed" && t["diagnostic_only"] && t["physical_validation"]=="pending"
    @test t["seal_sha256"]==digest(joinpath(d,"modular.toml"))
    a,f,r,g = t["axes"],t["offgrid_files"],t["offgrid_controls"],t["offgrid"]
    @test keys(r)==keys(f)==Set(REFERENCES)==Set(readdir(joinpath(d,"offgrid")))
    @test keys(g)==Set(["dispersion";first.(collect(TRANSITIONS))])
    @test t["inherited_kernels"]["acoustic"]["shifts"]==[0,3,6]
    @test t["kernel_witness"]["acoustic"]["shifts"]==collect(0:4)
    @test t["kernel_witness"]["LO"]==t["inherited_kernels"]["LO"]
    @test t["kernel_witness"]["LO"]["shifts"]==[24] && t["groups"]["groups"]==1
    refs = Dict{String,Any}(r)
    refs["direct"],refs["result"] = last(t["cell_files"]),t
    data = Dict(k=>read_arrays(joinpath(d,"offgrid",k),f[k],a,k=="centres" ? 49 : 147)
        for k in REFERENCES)
    data["direct"] = read_arrays(joinpath(d,"cell","centres"),refs["direct"]["mode_files"],a)
    data["result"] = read_arrays(d,t["mode_files"],a)
    for (name,l,h) in TRANSITIONS
        x,y = data[l],data[h]
        @test x["used_U"]==y["used_U"]
        check_gap(g[name],x,y,refs[l],refs[h],a,name=="integral" ? 3 : 1)
        if startswith(name,"exchange")
            check_exchange(g[name],x,y,refs[l],refs[h],t)
        elseif startswith(name,"within")
            @test x["used_n"]==y["used_n"] && x["used_p"]==y["used_p"]
            @test all(k->g[name][k]>0.,("G","L","P","fresh_n","fresh_p"))
        end
    end
    for rec in values(refs),channel in values(rec["channels"])
        u = channel["pairs"]
        @test u["power"]≈u["absorption_power"]-u["emission_power"] rtol=2.e-12 atol=1.e-9
        @test channel["power"]-u["power"]==u["power_error"]
        @test min(u["absorption"],u["emission"])>=0
    end
    return data
end

function check_eight(d,t)
    a = t["axes"]
    @test t["steps"]==length(t["checks"])==length(t["cell_files"])==8
    @test length(t["free_files"])==7 && isempty(t["preparation"])
    previous = nothing
    different = false
    for (i,row) in pairs(t["checks"])
        folder = i==8 ? d : joinpath(d,"free_"*string(i))
        files = i==8 ? t["mode_files"] : t["free_files"][i]
        x = read_arrays(folder,files,a)
        centres = t["cell_files"][i]["mode_files"]
        for key in ("n","p","U")
            @test centres["used_"*key]==files["used_"*key]
            if !isnothing(previous)
                @test files["used_"*key]==previous["fresh_"*key]
            end
        end
        previous = files
        # Знак шва и ток на каждой грани, профиль и число из одной
        # меры подъячеек до сравнения с усреднёнными фазовыми строками.
        profile,current = zeros(a["nz"]),zeros(a["nz"]+1)
        for k in 1:a["nk"],e in 1:a["ne"]
            w = a["wk"][k]*a["step"]*a["spin"]/(2π)
            for z in eachindex(profile)
                profile[z] += w*real(x["L"][z,z,e,k])/a["target_dimless"]
            end
            current .+= (w*a["current_scale"]).*view(x["face_current"],:,e,k)
        end
        @test row["mode"]=="free" && row["step"]==t["cell_files"][i]["step"]==i
        @test x["profile"]==row["profile"] && x["current"]==row["current"]
        @test profile≈x["profile"] rtol=2.e-12
        @test current≈x["current"] rtol=2.e-12 atol=1.e-6
        @test sum(profile)≈row["metrics"]["I"] rtol=2.e-12
        @test row["metrics"]["field"]≈t["voltage"]*a["energy_scale_eV"]*current[1] rtol=2.e-12 atol=1.e-8
        cell = row["cell"]
        @test !cell["coverage_verified"] && cell["count"]==7 && length(cell["rows"])==3
        phased = sum(s["weight"]*s["balance"]["fresh"] for s in cell["rows"])
        @test phased≈cell["energy"]["balance"]["fresh"] rtol=2.e-12 atol=1.e-9
        different |= phased!=row["metrics"]["fresh"]
    end
    @test different
end

function tamper(check,input,d,t)
    summary,seal = joinpath(d,"summary.toml"),joinpath(d,"modular.toml")
    bytes = read(summary),read(seal)
    function reject(u)
        R._equilibrium_publish(d,R._modular_seal(u),"modular.toml")
        u["seal_sha256"] = digest(seal)
        R._equilibrium_publish(d,u)
        @test_throws ArgumentError check(input;restart=d)
    end
    try
        for kind in (:plan,:version,:disk,:missing,:within,:held,:direct,:matrix,:used,:channel)
            u = deepcopy(t)
            info = u["offgrid"]
            kind===:plan && (u["plan"]["joint_la"]["extra_bytes"]-=1)
            kind===:version && (u["plan"]["joint_la"]["version"]=2)
            kind===:disk && (u["environment"]["required_disk_bytes"]-=1)
            kind===:missing && delete!(info,"exchange_integrated")
            kind===:within && (info["within_inherited"]["used_p"]=.01)
            kind===:held && (u["offgrid_controls"]["held"]=u["offgrid_controls"]["retained"])
            kind===:direct && (last(u["cell_files"])["metrics"]=u["metrics"])
            kind===:matrix && (info["exchange_integrated"]["P"]=1.)
            kind===:used && (info["exchange_actual"]["used_n"]=.01)
            kind===:channel && (u["offgrid_controls"]["held"]["channels"]["LO"]["power"]+=1.)
            reject(u)
        end
        for (name,_,_) in TRANSITIONS
            u = deepcopy(t)
            u["offgrid"][name]["power"]+=1.
            reject(u)
        end
        # Реальный массив G из retained с собственной правильной подписью
        # всё равно непригоден для held, где требуется среднее по фазе.
        path = joinpath(d,"offgrid","held","G.bin")
        saved = read(path)
        try
            write(path,read(joinpath(d,"offgrid","retained","G.bin")))
            u = deepcopy(t)
            @test digest(path)!=u["offgrid_files"]["held"]["G"]["sha256"]
            u["offgrid_files"]["held"]["G"]["sha256"] = digest(path)
            reject(u)
        finally
            write(path,saved)
        end
    finally
        write(summary,bytes[1])
        write(seal,bytes[2])
    end
    @test check(input;restart=d)["process"]=="checked"
end

@testset "Уточнённая LA и общая фазовая мера на одной малой БДД" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        unused = joinpath(root,"unused")
        check(c;restart=nothing,from=:fresh) = R.run_modular(c,unused;restart,from,check=true)
        for bad in ((;model="M4"),(;model="M9"),(;offgrid=7),(;la_sampling="inherited"),
                (;backend="direct"),(;dispersion="truncated"),(;free=2),(;check_pairs=false),
                (;history=2),(;offset=true),(;mass_order=2),(;phase_power=true),
                (;start_fraction=.2),(;radial_rule="gauss"),(;accelerator="block"),
                (;prepare="transfer_newton",steps=250,accelerator="diagonal"))
            @test_throws ArgumentError check(card(root,"bad";bad...))
        end
        one = card(root,"one")
        inherited = card(root,"inherited";resolved=false)
        centres = card(root,"centres";adaptive=false)
        check_plan(check(one),check(inherited),check(centres))
        # В нуле проверяем только план. Заполнение внутри подъячеек
        # требует отдельной проверки на истинной энергии каждой фазы.
        for (model,shift,s) in (("M5",0,5),("M6",1,3),("M7",1,3),("M8",1,3))
            opts = (;model,shift,offgrid=s)
            plan = check(card(root,"joint";opts...))
            check_plan(plan,check(card(root,"fixed";resolved=false,opts...)),
                check(card(root,"direct";adaptive=false,opts...)))
            m = plan["model"]
            @test m["id"]==model && m["impurity"]==(model!="M5")
            @test m["alloy"]==(model in ("M7","M8")) && m["ifr"]==(model=="M8")
        end

        # Одинаковая пара на старте. Два самостоятельных решения
        # дают контрольные данные для трёх опор совместного шага.
        d,h,c = joinpath(root,"J"),joinpath(root,"H"),joinpath(root,"C")
        t = R.run_modular(one,d)
        data = verify(d,t)
        a = R.run_modular(inherited,h)
        b = R.run_modular(centres,c)
        check_plan(t,a,b)
        @test t["axes"]==a["axes"]==b["axes"] && t["storage"]==a["storage"]
        @test t["inherited_kernels"]==a["kernel_witness"]
        @test t["kernel_witness"]==b["kernel_witness"] && t["la_pairs"]==b["la_pairs"]
        @test t["offgrid_files"]["held"]==a["mode_files"]
        @test t["offgrid_files"]["retained"]==only(a["cell_files"])["mode_files"]
        @test t["offgrid"]["within_inherited"]==a["offgrid"]["within"]
        @test all(k->t["offgrid_controls"]["held"][k]==a[k],("metrics","channels","window"))
        direct = read_arrays(c,b["mode_files"],b["axes"])
        for k in keys(direct)
            @test data["direct"][k]≈direct[k] rtol=2.e-12
        end
        for k in ("centres","transfer","rebuilt")
            @test t["offgrid_files"][k]==b["offgrid_files"][k]
        end
        @test_throws ArgumentError check(one;restart=h)
        @test_throws ArgumentError check(one;restart=c)
        @test_throws ArgumentError check(inherited;restart=d)
        @test_throws ArgumentError check(centres;restart=d)
        @test_throws ArgumentError check(card(root,"change";offgrid=5);restart=d)
        tamper(check,one,d,t)

        eight = card(root,"eight";free=8,save_free=true)
        run8 = joinpath(root,"series")
        series = R.run_modular(eight,run8;restart=d,from=:used)
        @test series["restart_mode"]=="used" && first(series["free_files"])==t["mode_files"]
        @test first(series["cell_files"])==only(t["cell_files"])
        check_eight(run8,series)
        verify(run8,series)
        @test check(one;restart=run8)["process"]=="checked"

        reverse = card(root,"reverse";shift=-1)
        minus = joinpath(root,"negative")
        v = R.run_modular(reverse,minus;restart=d,from=:fresh)
        @test v["restart_mode"]=="fresh" && v["shift"] == -t["shift"] == -3
        @test v["previous_sha256"]==series["previous_sha256"]==digest(joinpath(d,"summary.toml"))
        @test v["voltage"] == -t["voltage"] && v["kernel_witness"]==t["kernel_witness"]
        for key in ("n","p","U")
            @test v["mode_files"]["used_"*key]==t["mode_files"]["fresh_"*key]
            @test v["mode_files"]["used_"*key]==series["free_files"][2]["used_"*key]
        end
        verify(minus,v)
        @test check(one;restart=minus)["process"]=="checked"
        @test !ispath(unused)
    end
end
end
