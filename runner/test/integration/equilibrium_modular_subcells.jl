module EquilibriumModularSubcellsTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

const MATRICES = ("G","L","P","used_n","used_p","fresh_n","fresh_p")
digest(path) = bytes2hex(open(sha256,path))

function card(root,name;adaptive=true,options...)
    c = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml",
        "model"=>"M8","shift"=>1,"offgrid"=>3,"check_pairs"=>true)
    if adaptive
        merge!(c,Dict("quadrature"=>"adaptive","cell_level"=>2,"guard_order"=>2))
    end
    for (k,v) in pairs(options)
        isnothing(v) ? delete!(c,String(k)) : (c[String(k)]=v)
    end
    path = joinpath(root,name*".toml")
    open(io->TOML.print(io,c;sorted=true),path,"w")
    return path
end

function check_plan(t,old)
    p,q,it = t["plan"],old["plan"],t["iteration"]
    c,o = p["cell"],p["offgrid"]
    s,z,e,k = o["factor"],p["nz"],p["ne"],p["nk"]
    @test t["request"]["offgrid"]==t["operator"]["offgrid"]==s
    @test t["request"]["quadrature"]==t["operator"]["quadrature"]==it["quadrature"]=="adaptive"
    @test !haskey(it,"offgrid") && it["check_pairs"] && t["operator"]["dispersion"]=="causal"
    @test old["operator"]["quadrature"]=="centres" && !haskey(q,"cell")
    @test p["shift"]==s*t["request"]["shift"] && p["step"]==o["step"]/s
    @test all(key->p[key]==s*o[key],("ne","matrix","classes","pad","shift"))
    @test all(key->key=="required_bytes" || p[key]==q[key],keys(q))
    expected = R.LinkedCore.linked_modular_cell_plan(z,e,k,p["pad"],t["environment"]["julia_threads"];
        level=2,guard_order=2)
    @test c==R._equilibrium_plain(expected)
    # Обе опоры offgrid уже включены в старый план. Для каждой
    # подстановки добавляется прямая опора на оси s·ne и обе дуги.
    record = 7*p["matrix"]+8*(z+1)*e*k+32z+2^16
    free = it["free"]
    logs = (it["steps"]+free)*3*2^14+free*3*(2^14+256z)
    @test p["required_bytes"]==q["required_bytes"]+c["extra_bytes"]+3logs
    @test t["environment"]["required_memory_bytes"]==p["required_bytes"]
    @test t["environment"]["required_disk_bytes"]-old["environment"]["required_disk_bytes"]==
        free*(record+2*p["matrix"])+2logs
end

function arrays(folder,files,a,ne)
    z,k = a["nz"],a["nk"]
    @test length(files)==12
    data = Dict{String,Any}()
    for name in (MATRICES...,"current","face_current","profile","used_U","fresh_U")
        T = name in MATRICES ? ComplexF64 : Float64
        shape = name in MATRICES ? (z,z,ne,k) : name=="face_current" ? (z+1,ne,k) :
            name=="current" ? (z+1,) : (z,)
        path = joinpath(folder,name*".bin")
        @test files[name]==Dict("shape"=>collect(shape),"element"=>string(T),"sha256"=>digest(path))
        @test filesize(path)==sizeof(T)*prod(shape)
        data[name] = read!(path,Array{T}(undef,shape))
        @test all(isfinite,data[name])
    end
    return data
end

function compare(g,x,y,left,right,a,stride)
    @test keys(g)==Set((MATRICES...,"number","profile","power","current","potential"))
    @test g["number"]==right["metrics"]["I"]-left["metrics"]["I"]
    @test g["power"]==abs(right["metrics"]["fresh"]-left["metrics"]["fresh"])
    @test g["current"]==maximum(abs,y["current"]-x["current"])
    @test g["potential"]==maximum(abs,y["fresh_U"]-x["fresh_U"])
    wk = a["wk"]
    squared(A) = sum(wk[k]*sum(abs2,selectdim(A,4,k)) for k in eachindex(wk))
    for key in MATRICES
        X = stride==1 ? x[key] : repeat(x[key];inner=(1,1,stride,1))
        Y = y[key]
        d = sqrt(squared(Y-X)/max(squared(X),squared(Y),floatmin(Float64)))
        @test g[key]≈d rtol=2.e-12
        if key=="L"
            # У профиля модуль берётся до суммирования по трём осям.
            diff = sum(wk[k]*abs(real(Y[i,i,e,k]-X[i,i,e,k]))
                for k in eachindex(wk), e in axes(Y,3), i in axes(Y,1))
            @test g["profile"]≈diff*a["step"]*a["spin"]/(2π*a["target_dimless"]) rtol=2.e-12
        end
    end
end

function verify(d,t)
    @test t["process"]=="completed" && t["diagnostic_only"] && t["physical_validation"]=="pending"
    @test t["seal_sha256"]==digest(joinpath(d,"modular.toml"))
    a,p = t["axes"],t["passport"]
    @test a["ne"]==147 && a["step"]==t["plan"]["step"] && t["shift"]==t["plan"]["pad"]==3
    coarse = p["energy_meV"]./(1000*p["E0_eV"])
    @test a["en"]≈[E+r*a["step"] for E in coarse for r in -1:1] rtol=64eps()
    @test a["faces_nm"]==p["faces_nm"] && a["wk"]==p["radial_weights"]
    @test t["kernel_witness"]["LO"]["shifts"]==[3*p["lo_steps"]]
    @test t["kernel_witness"]["acoustic"]["shifts"]==3 .* collect(0:p["acoustic"]["shifts"])
    @test length(t["checks"])==length(t["cell_files"])==t["iteration"]["free"]
    for row in t["checks"]
        cell = row["cell"]
        @test cell["count"]==7 && length(cell["nodes"])==3 && !cell["coverage_verified"]
        @test all(>(0.),cell["weights"]) && abs(sum(cell["weights"])-1.)<2.e-13
    end
    f,c,g = t["offgrid_files"],t["offgrid_controls"],t["offgrid"]
    @test keys(f)==keys(c)==Set(("centres","transfer"))
    @test keys(g)==Set(("dispersion","integral","sources","within")) && 0<=g["dispersion"]<Inf
    # Четыре отклика, один потенциал. Смена сетки, смена инжекций
    # и интегрирование внутри подъячеек образуют три отдельные разности.
    direct = last(t["cell_files"])
    x = arrays(joinpath(d,"offgrid","centres"),f["centres"],a,49)
    y = arrays(joinpath(d,"offgrid","transfer"),f["transfer"],a,147)
    z = arrays(joinpath(d,"cell","centres"),direct["mode_files"],a,147)
    w = arrays(d,t["mode_files"],a,147)
    @test x["used_U"]==y["used_U"]==z["used_U"]==w["used_U"]
    for key in ("used_n","used_p")
        @test x[key]==z[key][:,:,2:3:end,:] && y[key]==repeat(x[key];inner=(1,1,3,1))
        @test z[key]==w[key] && iszero(g["within"][key])
    end
    compare(g["integral"],x,y,c["centres"],c["transfer"],a,3)
    compare(g["sources"],y,z,c["transfer"],direct,a,1)
    compare(g["within"],z,w,direct,t,a,1)
    @test all(k->g["within"][k]>0.,("G","L","P","fresh_n","fresh_p"))
    return z
end

function tamper(check,input,d,t)
    summary,seal = joinpath(d,"summary.toml"),joinpath(d,"modular.toml")
    saved = read(summary),read(seal)
    g = t["offgrid"]
    @test any(k->g["sources"][k]!=g["within"][k],("number","power"))
    try
        for kind in (:missing,:sources,:replace,:n,:p,:number,:power,:signature)
            u = deepcopy(t)
            info = u["offgrid"]
            w = info["within"]
            kind===:missing && delete!(info,"within")
            kind===:sources && (info["sources"]=copy(w))
            kind===:replace && (info["within"]=copy(info["sources"]))
            kind===:n && (w["used_n"]=1.e-6)
            kind===:p && (w["used_p"]=1.e-6)
            kind===:number && (w["number"]+=1.)
            kind===:power && (w["power"]+=1.)
            if kind===:signature
                last(u["cell_files"])["mode_files"]["L"] = u["mode_files"]["L"]
            end
            R._equilibrium_publish(d,R._modular_seal(u),"modular.toml")
            u["seal_sha256"] = digest(seal)
            R._equilibrium_publish(d,u)
            @test_throws ArgumentError check(input;restart=d)
        end
    finally
        write(summary,saved[1])
        write(seal,saved[2])
    end
    for path in (joinpath(d,"offgrid","transfer","fresh_p.bin"),
            joinpath(d,"free_1","cell","centres","G.bin"))
        data = read(path)
        try
            altered = copy(data)
            altered[1] ⊻= 0x01
            write(path,altered)
            @test_throws ArgumentError check(input;restart=d,from=:used)
        finally
            write(path,data)
        end
    end
    @test check(input;restart=d)["process"]=="checked"
end

@testset "M8, общее интегрирование внутри трёх подъячеек" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        unused = joinpath(root,"unused")
        check(c;restart=nothing,from=:fresh) = R.run_modular(c,unused;restart,from,check=true)
        for bad in ((;offgrid=7),(;model="M2"),(;model="M9"),(;backend="direct"),
                (;check_pairs=false),(;dispersion="truncated"),(;free=2),(;free=2,save_free=false),
                (;history=2),(;la_sampling="resolved",model="M4"),(;phase_power=true),(;start_fraction=.25),
                (;offset=true),(;mass_order=2),(;radial_rule="gauss"),
                (;prepare="transfer_newton",steps=250,accelerator="diagonal"))
            @test_throws ArgumentError check(card(root,"bad";bad...))
        end
        zero = (;model="M3",shift=0,offgrid=5,accelerator="diagonal")
        check_plan(check(card(root,"zero";zero...)),check(card(root,"zero_old";adaptive=false,zero...)))
        one = card(root,"one")
        simple = card(root,"simple";adaptive=false)
        two = card(root,"two";free=2,save_free=true)
        check_plan(check(two),check(card(root,"two_old";adaptive=false,free=2,save_free=true)))

        # Один старт, разные меры. По центрам каждой подъячеки должна
        # воспроизводиться прямая задача без адаптации.
        old,d = joinpath(root,"plain"),joinpath(root,"first")
        plain = R.run_modular(simple,old)
        t = R.run_modular(one,d)
        check_plan(t,plain)
        direct = verify(d,t)
        reference = arrays(old,plain["mode_files"],plain["axes"],147)
        for key in keys(reference)
            @test direct[key]≈reference[key] rtol=2.e-12
        end
        @test t["offgrid_files"]==plain["offgrid_files"] && t["offgrid_controls"]==plain["offgrid_controls"]
        @test !haskey(plain["offgrid"],"within") && !haskey(plain,"cell_files")
        @test t["offgrid"]["integral"]==plain["offgrid"]["integral"]
        @test t["offgrid"]["dispersion"]==plain["offgrid"]["dispersion"]
        @test_throws ArgumentError check(simple;restart=d)
        @test_throws ArgumentError check(one;restart=old)
        @test_throws ArgumentError check(card(root,"coarse";offgrid=nothing);restart=d)
        @test_throws ArgumentError check(card(root,"other";offgrid=5);restart=d)

        # Из used повторяются первый шаг и его контрольные центры.
        # Продолжение из fresh совпадает со вторым свободным шагом.
        u,f = joinpath(root,"used"),joinpath(root,"fresh")
        a = R.run_modular(two,u;restart=d,from=:used)
        b = R.run_modular(one,f;restart=d,from=:fresh)
        verify(u,a)
        @test a["restart_mode"]=="used" && b["restart_mode"]=="fresh"
        @test a["previous_sha256"]==b["previous_sha256"]==digest(joinpath(d,"summary.toml"))
        @test only(a["free_files"])==t["mode_files"] && first(a["cell_files"])==only(t["cell_files"])
        @test !ispath(joinpath(u,"free_1","offgrid"))
        for key in ("n","p","U")
            @test b["mode_files"]["used_"*key]==t["mode_files"]["fresh_"*key]
        end
        for key in ("mode_files","offgrid_files","offgrid_controls","offgrid","metrics")
            @test a[key]==b[key]
        end
        @test last(a["checks"])["cell"]==only(b["checks"])["cell"]
        @test last(a["cell_files"])==merge(only(b["cell_files"]),Dict("step"=>2))
        tamper(check,one,u,a)
        @test !ispath(unused)
    end
end
end
