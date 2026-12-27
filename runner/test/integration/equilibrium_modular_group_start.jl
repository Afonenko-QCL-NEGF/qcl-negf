module EquilibriumModularGroupStartTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

digest(f) = bytes2hex(open(sha256,f))
options(b,sign) = Dict{String,Any}("a"=>1,"b"=>b,"sign"=>sign,"fraction"=>.01)

function fixture(root)
    cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
        "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
        "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
        "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true,
        "lo_steps"=>8)
    mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
    # Только в синтетике берём малый лист. На обычном полевом шаге
    # явно проверяем избыток, чтобы не предполагать доступность f p.
    study = joinpath(root,"point.yaml")
    y = YAML.load_file(study)
    y["configuration"]["overrides"]["physical"]["donor_sheet_density"] = "1.0e11 m^-2"
    YAML.write_file(study,y)
end

function card(root,name,model,shift;s=1,group=nothing,kw...)
    r = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml",
        "model"=>model,"shift"=>shift,"check_pairs"=>true)
    isone(s) || (r["offgrid"]=s)
    isnothing(group) || (r["group_start"]=group)
    for (k,v) in pairs(kw)
        r[String(k)] = v
    end
    file = joinpath(root,name*".toml")
    open(io->TOML.print(io,r;sorted=true),file,"w")
    return file
end

function read_array(d,name,axes)
    z = axes["nz"]
    path = joinpath(d,name*".bin")
    shape = endswith(name,"U") ? (z,) : (z,z,axes["ne"],axes["nk"])
    T = endswith(name,"U") ? Float64 : ComplexF64
    @test filesize(path)==sizeof(T)*prod(shape)
    v = read!(path,Array{T}(undef,shape))
    @test all(isfinite,v)
    return v
end

# Прямое чтение L и суммирование по известным остаткам. Метки,
# записанные решателем, при подсчёте числа не используются.
function populations(d,axes,count)
    L = read_array(d,"L",axes)
    bins = zeros(count)
    for k in axes["nk"]:-1:1, e in 1:axes["ne"]
        z = sum(real(L[i,i,e,k]) for i in 1:axes["nz"])
        bins[mod1(e,count)] += axes["wk"][k]*z
    end
    return bins .* (axes["spin"]*axes["step"]/(2π*axes["target_dimless"]))
end

function check_plan(t,plain,s,shift)
    p = t["plan"]
    @test t["operator"]==plain["operator"] && t["iteration"]==plain["iteration"]
    @test !haskey(t["operator"],"group_start") && !haskey(t["iteration"],"group_start")
    @test !haskey(plain["plan"],"group_start")
    @test p["shift"]==t["shift"]==s*shift && p["ne"]==49s
    nz,ne,nk = p["nz"],p["ne"],p["nk"]
    matrix = 16nz^2*ne*nk
    mem = 2matrix+8nz+8ne*(4nz*nk+nk+96)+1024
    disk = 2matrix+8nz+2^17+1024ne
    @test p["matrix"]==matrix && p["required_bytes"]==plain["plan"]["required_bytes"]
    @test p["group_start"]==Dict("extra_bytes"=>mem,"disk_bytes"=>disk)
    for (key,extra) in (("required_memory_bytes",mem),("required_disk_bytes",disk))
        @test t["environment"][key]==plain["environment"][key]+extra
    end
end

function check_start(d,t,zero,raw,sign,count)
    a = t["axes"]
    @test t["diagnostic_only"] && t["physical_validation"]=="pending"
    @test t["process"]=="completed" && t["restart_mode"]=="fresh"
    @test t["mu"]==zero["mu"] && a==zero["axes"]
    @test t["kernel_witness"]==zero["kernel_witness"]
    @test t["request"]["group_start"]==options(count,sign)
    @test !haskey(t,"fill_start") && isempty(t["preparation"])
    @test t["seal_sha256"]==digest(joinpath(d,"modular.toml"))
    @test TOML.parsefile(joinpath(d,"summary.toml"))["group_start"]==t["group_start"]
    rec = t["group_start"]
    info,files = rec["info"],rec["files"]
    @test keys(rec)==Set(("info","files")) && keys(files)==Set(("n","p","U"))
    @test info["groups"]==t["groups"]["groups"]==count
    @test t["groups"]["plan_matches"] && !t["groups"]["rings"]["split"]
    @test t["groups"]["rings"]["groups"]==count
    @test info["labels"]==mod1.(1:a["ne"],count)
    @test info["extra_bytes"]==t["plan"]["group_start"]["extra_bytes"]
    @test (info["a"],info["b"],info["sign"],info["fraction"])==(1,count,sign,.01)
    @test info["I_before"]≈raw["metrics"]["I"] rtol=2.e-12
    @test info["before"]≈raw["groups"]["charge"] rtol=2.e-12
    @test info["amount"]≈1-1/info["I_before"] atol=2.e-14
    @test iszero(info["capacity"]) && info["gamma_error"]<=8eps(Float64)
    @test info["base"]≈info["before"]/info["I_before"] atol=1.e-10
    @test info["I_base"]≈1 atol=1.e-10
    @test info["I_start"]≈1 atol=1.e-10
    @test info["t"]==.01min(info["H"][1],info["H"][count])>1.e-8
    signal = zeros(count)
    signal[1],signal[count] = info["t"],-info["t"]
    charge = populations(d,a,count)
    @test charge≈info["base"]+sign*signal atol=1.e-10
    @test charge≈info["start"] atol=1.e-10
    @test charge≈t["groups"]["charge"] atol=1.e-10
    @test sum(charge)≈only(t["checks"])["metrics"]["I"] atol=1.e-10
    @test info["group_error"]<=1.e-10
    area = joinpath(d,"group_start")
    @test Set(readdir(area))==Set(["n.bin","p.bin","U.bin"])
    for key in ("n","p","U")
        @test files[key]==t["mode_files"]["used_"*key]
        @test files[key]["sha256"]==digest(joinpath(area,key*".bin"))
    end
    @test files["U"]==zero["mode_files"]["fresh_U"]
    n,p = (read_array(area,key,a) for key in ("n","p"))
    @test all(A->all(z->isreal(z) && real(z)>=0,A),(n,p))
    return (;d,t,n,p,info,charge)
end

function compare_signs(z,minus,base,plus)
    a = base.t["axes"]
    n,p = (read_array(z,"fresh_"*key,a) for key in ("n","p"))
    @test base.n≈n./base.info["I_before"] rtol=2.e-14
    @test base.p≈p.+base.info["amount"].*n rtol=2.e-14
    @test (plus.n+minus.n)/2≈base.n rtol=8eps(Float64)
    @test (plus.p+minus.p)/2≈base.p rtol=8eps(Float64)
    @test (plus.charge+minus.charge)/2≈base.charge atol=1.e-10
    @test plus.charge[1]>base.charge[1]>minus.charge[1]
    @test plus.charge[end]<base.charge[end]<minus.charge[end]
    for y in (minus,base,plus)
        @test y.n+y.p≈n+p rtol=8eps(Float64)
        for key in ("H","t","amount","base","before")
            @test y.info[key]==base.info[key]
        end
    end
    # Положительное направление n p/(n+p) и обратный перенос для p.
    # Остальные компоненты не должны меняться даже при той же сумме.
    m = base.info["groups"]
    delta = zero(n)
    for k in 1:a["nk"],e in 1:a["ne"],j in 1:a["nz"]
        g = mod1(e,m)
        u,v = real(base.n[j,j,e,k]),real(base.p[j,j,e,k])
        iszero(u+v) && continue
        g==1 || g==m || continue
        delta[j,j,e,k] = (g==1 ? 1 : -1)*base.info["t"]/base.info["H"][g]*u*v/(u+v)
    end
    @test plus.n≈base.n+delta rtol=2.e-14
    @test plus.p≈base.p-delta rtol=2.e-14
    @test minus.n≈base.n-delta rtol=2.e-14
    @test minus.p≈base.p+delta rtol=2.e-14
    # При общей Γ и U произвольный перенос между n и p
    # не меняет ни запаздывающий пропагатор, ни полный спектр.
    G = read_array(base.d,"G",a)
    W = read_array(base.d,"L",a)+read_array(base.d,"P",a)
    for y in (minus,plus)
        @test read_array(y.d,"G",a)≈G rtol=1.e-10
        @test read_array(y.d,"L",a)+read_array(y.d,"P",a)≈W rtol=1.e-10
    end
end

function check_preparation(d,t,plus)
    @test t["group_start"]==plus.t["group_start"]
    prep = only(t["preparation"])
    @test prep["mode"]=="damped" && t["iteration"]["accelerator"]=="diagonal"
    @test prep["metrics"]["I"]≈plus.info["I_start"] atol=1.e-10
    @test t["iteration"]["blend"]==.5
    # Проверяем вход свободного шага по прямому полному шагу без
    # подготовки. Повторный перенос здесь испортил бы обе инжекции.
    a = t["axes"]
    for key in ("n","p","U")
        x = read_array(plus.d,"used_"*key,a)
        y = read_array(plus.d,"fresh_"*key,a)
        @test read_array(d,"used_"*key,a)≈(x+y)/2 rtol=2.e-8 atol=2.e-11
    end
end

function reject(change,d,check,ordinary)
    summary,seal = joinpath(d,"summary.toml"),joinpath(d,"modular.toml")
    saved = (read(summary),read(seal))
    try
        broken = TOML.parsefile(summary)
        change(broken)
        R._equilibrium_publish(d,R._modular_seal(broken),"modular.toml")
        broken["seal_sha256"] = digest(seal)
        R._equilibrium_publish(d,broken)
        @test_throws ArgumentError check(ordinary;restart=d)
    finally
        write(summary,saved[1])
        write(seal,saved[2])
    end
end

function tamper(d,check,ordinary)
    for key in ("labels","sign","amount","H","t","group_error","plan","ring_pairs","split")
        reject(d,check,ordinary) do broken
            info = broken["group_start"]["info"]
            if key=="labels"
                v = info["labels"]
                v[1],v[2] = v[2],v[1]
            elseif key=="H"
                info[key][1] = min(first(info[key]),last(info[key]))/2
            elseif key=="plan"
                broken["plan"]["group_start"]["extra_bytes"] -= 8
            elseif key=="ring_pairs"
                first(broken["groups"]["transfers"])["ring_pairs"] += 1
            elseif key=="split"
                broken["groups"]["rings"]["split"] = true
            elseif key=="sign"
                info[key] = -info[key]
            elseif key=="group_error"
                info[key] = 1.e-4
            else
                info[key] /= 2
            end
        end
    end
    @test check(ordinary;restart=d)["process"]=="checked"
end

function bad_file(d,check,ordinary)
    # После подготовки первый used уже другой. Обновляем обе описи
    # и контрольную сумму, оставляя нечисловое значение в самом старте.
    path = joinpath(d,"group_start","n.bin")
    original = read(path)
    try
        bad = copy(original)
        reinterpret(ComplexF64,bad)[1] = ComplexF64(NaN,0.)
        write(path,bad)
        reject(d,check,ordinary) do broken
            broken["group_start"]["files"]["n"]["sha256"] = digest(path)
        end
    finally
        write(path,original)
    end
    @test check(ordinary;restart=d)["process"]=="checked"
end

function invalid_inputs(root)
    valid = options(2,1)
    bad(g) = R._modular_request(card(root,"bad","M5",2;group=g))
    @test_throws ArgumentError bad(true)
    @test_throws ArgumentError bad(delete!(copy(valid),"a"))
    @test_throws ArgumentError bad(merge(valid,Dict("extra"=>1)))
    for (key,values) in (("a",(true,0,-1,1.)),("b",(1,false,2.)),
            ("sign",(2,-2,1.,true)),("fraction",(0.,-1.,1.001,NaN,Inf,true,".1")))
        for v in values
            @test_throws ArgumentError bad(merge(valid,Dict(key=>v)))
        end
    end
    for opts in ((;backend="direct"),(;dispersion="truncated"),(;check_pairs=false),
            (;quadrature="adaptive"),(;offset=true),(;mass_order=2),(;start_fraction=.5),
            (;radial_rule="gauss"),(;history=2,steps=1,prepare="damped",save_history=true),
            (;accelerator="diagonal",steps=250,prepare="transfer_newton"))
        @test_throws ArgumentError R._modular_request(card(root,"bad","M5",2;group=valid,opts...))
    end
    for (model,shift) in (("M1",2),("M9",2),("M5",0))
        @test_throws ArgumentError R._modular_request(card(root,"bad",model,shift;group=valid))
    end
end

@testset "Перенос между компонентами только при полевом старте" begin
    mktempdir() do root
        fixture(root)
        invalid_inputs(root)
        unused = joinpath(root,"unused")
        check(c;restart=nothing,from=:fresh) = R.run_modular(c,unused;restart,from,check=true)
        # У M3 на исходных центрах gcd(8,2)=2. У M5 на трёх
        # подузлах все шаги LO, LA и поля кратны трём.
        for (model,shift,s,count) in (("M3",2,1,2),("M5",-1,3,3))
            z = joinpath(root,model*"zero")
            zero = R.run_modular(card(root,"origin",model,0;s),z)
            @test zero["passport"]["lo_steps"]==8
            @test !haskey(zero,"group_start") && !ispath(joinpath(z,"group_start"))
            ordinary = card(root,"plain",model,shift;s)
            raw = R.run_modular(ordinary,joinpath(root,model*"plain");restart=z)
            @test raw["metrics"]["I"]>1 && raw["groups"]["groups"]==count
            @test raw["kernel_witness"]["LO"]["shifts"]==[8s]
            @test gcd(abs(raw["shift"]),8s)==count
            @test all(m->iszero(mod(m,count)),raw["kernel_witness"]["acoustic"]["shifts"])
            marked = card(root,"marked",model,shift;s,group=options(count,1))
            @test_throws ArgumentError check(marked)
            @test_throws ArgumentError check(marked;restart=z,from=:used)
            checked = check(marked;restart=z)
            check_plan(checked,raw,s,shift)
            ne = raw["plan"]["ne"]
            @test_throws ArgumentError check(card(root,"bad",model,shift;s,group=options(ne+1,1));restart=z)
            if s>1
                probe = card(root,"probe",model,shift;s,group=options(ne,1))
                @test check(probe;restart=z)["process"]=="checked"
            else
                # Для M3 при сдвиге 1 швы соединяют всю сетку.
                # Бюджет допускает b=2, граф после сборки — уже нет.
                one_group = card(root,"one",model,1;group=options(2,1))
                @test check(one_group;restart=z)["process"]=="checked"
                err = try
                    R.run_modular(one_group,joinpath(root,"joined");restart=z)
                    nothing
                catch exception
                    exception
                end
                @test err isa ArgumentError && occursin("две разные связанные компоненты",err.msg)
                @test !ispath(joinpath(root,"joined","summary.toml"))
            end
            cases = map((-1,0,1)) do sign
                c = card(root,"sign"*string(sign),model,shift;s,group=options(count,sign))
                d = joinpath(root,model*string(sign))
                t = R.run_modular(c,d;restart=z)
                @test t["previous_sha256"]==digest(joinpath(z,"summary.toml"))
                check_plan(t,raw,s,shift)
                check_start(d,t,zero,raw,sign,count)
            end
            minus,base,plus = cases
            compare_signs(z,minus,base,plus)
            @test_throws ArgumentError check(marked;restart=plus.d)
            again = R.run_modular(ordinary,joinpath(root,model*"repeat");restart=plus.d,from=:used)
            @test again["mode_files"]==plus.t["mode_files"] && again["metrics"]==plus.t["metrics"]
            changed = card(root,"change",model,-sign(shift);s)
            moved = R.run_modular(changed,joinpath(root,model*"moved");restart=plus.d,from=:fresh)
            for key in ("n","p","U")
                @test moved["mode_files"]["used_"*key]==plus.t["mode_files"]["fresh_"*key]
            end
            for t in (again,moved)
                @test all(x->!haskey(x,"group_start"),(t,t["plan"],t["request"],t["operator"]))
            end
            if s==1
                multi = card(root,"multi",model,shift;group=options(count,1),free=2,save_free=true)
                t = R.run_modular(multi,joinpath(root,"sequence");restart=z)
                @test only(t["free_files"])==plus.t["mode_files"]
                @test t["group_start"]==plus.t["group_start"]
                for key in ("n","p","U")
                    @test t["mode_files"]["used_"*key]==plus.t["mode_files"]["fresh_"*key]
                end
            else
                tamper(plus.d,check,ordinary)
                reject(z,check,ordinary) do broken
                    broken["group_start"] = Dict("unexpected"=>true)
                end
                prepared = card(root,"prepared",model,shift;s,group=options(count,1),
                    prepare="damped",steps=1,accelerator="diagonal")
                d = joinpath(root,"warmed")
                t = R.run_modular(prepared,d;restart=z)
                check_preparation(d,t,plus)
                bad_file(d,check,ordinary)
            end
        end
        @test !ispath(unused)
    end
end
end
