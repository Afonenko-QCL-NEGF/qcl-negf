module ModularExchangeStartTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("equilibrium_pair.jl")
export exercise

const FRACTION = .01
const FILES = ("used_n","used_p","L","P")
digest(path) = bytes2hex(open(sha256,path))

function fixture(root)
    cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
        "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
        "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
        "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
    mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
    study = joinpath(root,"point.yaml")
    doc = YAML.load_file(study)
    source = only(doc["configuration"]["sources"])
    cp(source,joinpath(root,basename(source)))
    doc["configuration"]["sources"] = [basename(source)]
    YAML.write_file(study,doc)
end

function request(id,h,free;exchange=false)
    r = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml",
        "model"=>id,"shift"=>h,"backend"=>"band","dispersion"=>"causal",
        "check_pairs"=>true,"offgrid"=>3,"la_sampling"=>"resolved","quadrature"=>"adaptive",
        "cell_level"=>2,"guard_order"=>2,"accelerator"=>"diagonal","save_free"=>true,
        "history"=>0,"prepare"=>"none","steps"=>0,"free"=>free)
    exchange && (r["start_exchange"]=FRACTION)
    return r
end

check(root,card,dir=nothing,from=:fresh) =
    R.run_modular(card,joinpath(root,"unused");check=true,restart=dir,from)

function free_chain(t,n)
    @test t["steps"]==length(t["checks"])==length(t["cell_files"])==n
    @test isempty(t["preparation"]) && length(t["free_files"])==n-1
    previous = nothing
    for i in 1:n
        files = i==n ? t["mode_files"] : t["free_files"][i]
        centres = t["cell_files"][i]
        row = t["checks"][i]
        @test row["mode"]=="free" && row["step"]==centres["step"]==i
        @test !row["cell"]["coverage_verified"] && row["cell"]["count"]==7
        @test length(row["profile"])==7 && sum(row["profile"])≈row["metrics"]["I"]
        @test length(row["current"])==8 && all(isfinite,row["current"])
        @test all(k->isfinite(row["metrics"][k]),("I","used","fresh","field"))
        for key in ("n","p","U")
            @test centres["mode_files"]["used_"*key]==files["used_"*key]
            if !isnothing(previous)
                @test files["used_"*key]==previous["fresh_"*key]
            end
        end
        previous = files
    end
end

function run_stage(root,id,tag,h;parent=nothing,from=:fresh,free=1,exchange=false)
    name = id*"_"*tag
    file,dir = joinpath(root,name*".toml"),joinpath(root,name)
    r = request(id,h,free;exchange)
    open(file,"w") do io
        # F, RH и RC — один оператор. У каждого собственный подписанный вход.
        println(io,"# ",name)
        TOML.print(io,r;sorted=true)
    end
    restart = isnothing(parent) ? nothing : parent.dir
    admission = check(root,file,restart,from)
    @test admission["process"]=="checked" && !ispath(dir)
    t = R.run_modular(file,dir;restart,from)
    @test t["process"]=="completed" && t["diagnostic_only"] && t["physical_validation"]=="pending"
    @test t["request"]==r && t["input_sha256"]==admission["input_sha256"]==digest(file)
    @test t["base_sha256"]==digest(joinpath(root,"base.toml"))
    @test t["plan"]==admission["plan"] && t["shift"]==3h && t["model"]["id"]==id
    @test t["model"]["representation"]=="bdd_coordinates" && t["model"]["groups"]=="one_per_channel"
    @test t["plan"]["ne"]==147 && t["plan"]["nz"]==7 && t["plan"]["nk"]==2
    @test t["plan"]["cell"]["max_nodes"]==3 && t["plan"]["joint_la"]["version"]==1
    @test t["operator"]["la_sampling"]=="resolved" && t["operator"]["quadrature"]=="adaptive"
    @test all(x->!haskey(x,"start_exchange") && !haskey(x,"exchange_start"),
        (t["operator"],t["iteration"]))
    @test haskey(t,"exchange_start")==haskey(t["plan"],"exchange_start")==exchange
    @test isdir(joinpath(dir,"exchange_start"))==exchange
    @test t["seal_sha256"]==digest(joinpath(dir,"modular.toml"))
    @test isequal(TOML.parsefile(joinpath(dir,"modular.toml")),R._modular_seal(t))
    @test isequal(TOML.parsefile(joinpath(dir,"summary.toml")),t)
    free_chain(t,free)
    if isnothing(parent)
        @test iszero(h) && !haskey(t,"previous_sha256")
    else
        @test t["previous_sha256"]==parent.sha==digest(joinpath(parent.dir,"summary.toml"))
        @test t["restart_mode"]==String(from) && t["mu"]==parent.t["mu"]
        for key in ("operator","axes","passport","model","kernel_witness","inherited_kernels","la_pairs")
            @test t[key]==parent.t[key]
        end
        if !exchange
            first_files = free==1 ? t["mode_files"] : first(t["free_files"])
            for key in ("n","p","U")
                @test first_files["used_"*key]==parent.t["mode_files"][String(from)*"_"*key]
            end
        end
    end
    return (;file,dir,t,sha=digest(joinpath(dir,"summary.toml")))
end

function block(dir,records,key)
    rec = records[key]
    file = joinpath(dir,key*".bin")
    T,dims = key in ("used_U","profile") ? (Float64,(7,)) : (ComplexF64,(7,7,147,2))
    @test rec==Dict("sha256"=>digest(file),"shape"=>collect(dims),"element"=>string(T))
    @test filesize(file)==sizeof(T)*prod(dims)
    data = read!(file,Array{T}(undef,dims))
    @test all(isfinite,data)
    return data
end

function density(X,axes)
    c = axes["spin"]*axes["step"]/(2π*axes["target_dimless"])
    return [c*sum(axes["wk"][k]*real(X[i,i,e,k]) for k in 1:2,e in 1:147) for i in 1:7]
end

# Две положительные смеси. Меньшая вычисляется первой, чтобы не
# терять её вычитанием. Вторая поправка нужна только для точной суммы.
function mixed(x,y,a,b)
    g = x+y
    l,r = (1-a)*x+b*y,(1-b)*y+a*x
    if l<=r
        r = g-l
        l+r==g || (l=g-r)
    else
        l = g-r
        l+r==g || (r=g-l)
    end
    return l,r
end

relative(x,y) = sqrt(sum(abs2,x-y)/max(sum(abs2,x),sum(abs2,y)))

function verify_input(F,C,w)
    f = F.t["mode_files"]
    c = first(C.t["free_files"])
    old = joinpath(C.dir,"exchange_start")
    new = joinpath(C.dir,"free_1")
    @test keys(w["files"])==Set(FILES)
    @test Set(readdir(old))==Set(key*".bin" for key in FILES)
    for key in FILES
        @test w["files"][key]==f[key]
        @test digest(joinpath(F.dir,key*".bin"))==f[key]["sha256"]
    end
    @test w["U"]==f["used_U"]==c["used_U"]
    @test block(F.dir,f,"used_U")==block(new,c,"used_U")
    @test w["mu"]==F.t["mu"]==C.t["mu"]==first(C.t["checks"])["mu"]
    n,p,L,P = (block(old,w["files"],key) for key in FILES)
    x,y = (block(new,c,key) for key in ("used_n","used_p"))
    N,H = sum(density(L,F.t["axes"])),sum(density(P,F.t["axes"]))
    @test N>0 && H>0
    @test w["number"]≈N rtol=2.e-13
    @test w["holes"]≈H rtol=2.e-13
    @test F.t["metrics"]["I"]≈N rtol=2.e-13
    a,b = w["a"],w["b"]
    @test a≈FRACTION*(H/(N+H)) rtol=2.e-13
    @test b≈FRACTION*(N/(N+H)) rtol=2.e-13
    @test a+b≈FRACTION rtol=4eps(Float64)
    @test n+p==x+y && n!=x && p!=y
    @test all(A->all(v->isreal(v) && real(v)>=0,A),(n,p,x,y))
    @test all(A->all(iszero(A[i,j,e,k]) for i in 1:7,j in 1:7,e in 1:147,k in 1:2 if i != j),
        (n,p,x,y))
    @test all(mixed(real(n[i]),real(p[i]),a,b)==(real(x[i]),real(y[i])) for i in eachindex(n))
    @test w["delta_n"]≈relative(n,x) rtol=2.e-13
    @test w["delta_p"]≈relative(p,y) rtol=2.e-13
    @test min(w["delta_n"],w["delta_p"])>128eps(Float64)
end

# Прямые центры и средние имеют один вход. На центрах линейность
# сохраняется, но коэффициенты выбраны по интегралу, так что равенства
# числа на другой мере требовать нельзя.
function verify_response(F,C,w;direct)
    old_dir,new_dir = F.dir,joinpath(C.dir,"free_1")
    old,new = F.t["mode_files"],first(C.t["free_files"])
    if direct
        old_dir,new_dir = (joinpath(d,"cell","centres") for d in (old_dir,new_dir))
        old = only(F.t["cell_files"])["mode_files"]
        new = first(C.t["cell_files"])["mode_files"]
    end
    @test old["used_U"]==new["used_U"]==w["U"]
    @test old["G"]==new["G"]
    L,P = (block(old_dir,old,k) for k in ("L","P"))
    l,p = (block(new_dir,new,k) for k in ("L","P"))
    a,b = w["a"],w["b"]
    @test l≈(1-a)*L+b*P rtol=2.e-12
    @test p≈a*L+(1-b)*P rtol=2.e-12
    @test l+p≈L+P rtol=2.e-12
    axes = F.t["axes"]
    initial = block(old_dir,old,"profile")
    changed = block(new_dir,new,"profile")
    @test initial≈density(L,axes) rtol=2.e-13
    @test changed≈density(l,axes) rtol=2.e-13
    expected = b*density(P,axes)-a*initial
    measured = changed-initial
    tol = 2.e-12*max(1.,maximum(abs,initial))
    @test maximum(abs,measured-expected)<=tol
    @test all(i->abs(expected[i])<=tol || sign(measured[i])==sign(expected[i]),eachindex(initial))
    if !direct
        @test sum(changed)≈sum(initial) rtol=2.e-12
        @test minimum(measured) < -tol && maximum(measured)>tol
        @test initial==only(F.t["checks"])["profile"] && changed==first(C.t["checks"])["profile"]
    end
end

function verify_exchange(F,H,C)
    @test only(F.t["checks"])==first(H.t["checks"])
    @test F.t["mode_files"]==first(H.t["free_files"])
    @test only(F.t["cell_files"])==first(H.t["cell_files"])
    @test H.t["iteration"]==C.t["iteration"]
    @test filter(x->first(x)!="start_exchange",C.t["request"])==H.t["request"]
    plan = C.t["plan"]
    @test filter(x->first(x)!="exchange_start",plan)==H.t["plan"]
    m = plan["matrix"]
    @test m==16*7^2*147*2
    mem,disk = 4m+2^20+512*7+32*147,4m+2^16
    @test plan["exchange_start"]==Dict("version"=>1,"extra_bytes"=>mem,"disk_bytes"=>disk)
    ce,he = C.t["environment"],H.t["environment"]
    @test ce["required_memory_bytes"]==he["required_memory_bytes"]+mem
    @test ce["required_disk_bytes"]==he["required_disk_bytes"]+disk
    w = C.t["exchange_start"]
    floats = ("fraction","number","holes","a","b","delta_n","delta_p","mu","sheet_error")
    @test keys(w)==Set((floats...,"version","files","U","source_sha256","nodes","weights","same_rule"))
    @test all(k->w[k] isa Float64 && isfinite(w[k]),floats)
    @test w["fraction"]===C.t["request"]["start_exchange"]===FRACTION && w["version"]===1
    @test w["source_sha256"]==H.t["previous_sha256"]==C.t["previous_sha256"]==F.sha
    first_c = first(C.t["checks"])
    for key in ("nodes","weights")
        @test w[key]==only(F.t["checks"])["cell"][key]==first_c["cell"][key]
    end
    @test w["same_rule"]===true
    @test w["sheet_error"]===first_c["metrics"]["I"]-w["number"]
    @test abs(w["sheet_error"])<=2.e-12*max(1.,w["number"])
    verify_input(F,C,w)
    verify_response(F,C,w;direct=false)
    verify_response(F,C,w;direct=true)
end

function verify_repeat(original,replay)
    a,b = original.t,replay.t
    @test !haskey(b,"exchange_start") && !haskey(b["request"],"start_exchange")
    for key in ("mode_files","metrics","channels","offgrid","offgrid_files","offgrid_controls")
        @test b[key]==a[key]
    end
    @test only(b["checks"])["cell"]==last(a["checks"])["cell"]
    @test only(b["cell_files"])["mode_files"]==last(a["cell_files"])["mode_files"]
end

function invalid_inputs(root,id,h,Z,F,H,C)
    @test_throws ArgumentError check(root,C.file)
    @test_throws ArgumentError check(root,C.file,F.dir,:fresh)
    for wrong in (Z,H,C)
        @test_throws ArgumentError check(root,C.file,wrong.dir,:used)
    end
    # Только проверка плана. Временные карточки не являются входами
    # расчётов, каждая успешно выполненная точка имеет свой отдельный файл.
    function probe(;options...)
        r = request(id,h,1;exchange=true)
        for (k,v) in pairs(options)
            isnothing(v) ? delete!(r,String(k)) : (r[String(k)]=v)
        end
        return mktemp(root) do path,io
            TOML.print(io,r;sorted=true)
            close(io)
            check(root,path,F.dir,:used)
        end
    end
    @test probe()["plan"]["exchange_start"]==C.t["plan"]["exchange_start"]
    for fraction in (0,1,0.,1.,-.01,NaN,Inf,true,"0.01")
        @test_throws ArgumentError probe(start_exchange=fraction)
    end
    for bad in ((;shift=0),(;shift=-h),(;offgrid=5),(;la_sampling=nothing),
            (;check_pairs=false),(;save_free=false),(;accelerator="none"),
            (;history=2),(;prepare="transfer",steps=1),(;start_fraction=.2),
            (;backend="direct"),(;dispersion="truncated"),(;cell_level=3),
            (;quadrature="centres",cell_level=nothing,guard_order=nothing),
            (;representation="wannier_5"),(;representation="wannier_8"),
            (;model="M4"),(;model="M9"),(;model=id=="S1" ? "S3" : "S1"))
        @test_throws ArgumentError probe(;bad...)
    end
end

function signed_failures(root,C,RC)
    # Проверяем изолированную копию C, не зависящую от каталога F.
    # В каждом отрицательном случае обновляем обе подписи метаданных.
    mktempdir(root) do stage
        d = joinpath(stage,"copy")
        cp(C.dir,d)
        confirm() = check(root,RC.file,d,:used)
        @test confirm()["process"]=="checked"
        function reject(f)
            u = deepcopy(C.t)
            f(u)
            R._equilibrium_publish(d,R._modular_seal(u),"modular.toml")
            u["seal_sha256"] = digest(joinpath(d,"modular.toml"))
            R._equilibrium_publish(d,u)
            @test_throws ArgumentError confirm()
        end
        for k in ("fraction","number","holes","a","b","delta_n","delta_p","mu","sheet_error")
            reject() do u
                u["exchange_start"][k] += .001
            end
        end
        for k in ("version","extra_bytes","disk_bytes")
            reject() do u
                u["plan"]["exchange_start"][k] += 1
            end
        end
        for k in ("required_memory_bytes","required_disk_bytes")
            reject() do u
                u["environment"][k] -= 1
            end
        end
        reject() do u
            u["exchange_start"]["version"] = 2
        end
        reject() do u
            u["exchange_start"]["source_sha256"] = repeat("0",64)
        end
        reject() do u
            u["exchange_start"]["U"]["sha256"] = repeat("0",64)
        end
        reject() do u
            u["exchange_start"]["same_rule"] = false
        end
        reject() do u
            u["exchange_start"]["nodes"][1] += .001
        end
        reject() do u
            v = u["exchange_start"]["weights"]
            v[1] += .001
            v[2] -= .001
        end
        reject() do u
            delete!(u["request"],"start_exchange")
        end
        reject() do u
            u["iteration"]["start_exchange"] = FRACTION
        end
        for key in ("used_n","used_p")
            reject() do u
                u["exchange_start"]["files"][key]["sha256"] = repeat("0",64)
            end
        end

        # Заменяем обе кинетики опоры по очереди другой настоящей
        # матрицей. Её форма, положительность и подпись сохраняются.
        for (key,other) in (("L","P"),("P","L"))
            path = joinpath(d,"exchange_start",key*".bin")
            saved = read(path)
            try
                write(path,read(joinpath(d,"exchange_start",other*".bin")))
                reject() do u
                    u["exchange_start"]["files"][key]["sha256"] = digest(path)
                end
            finally
                write(path,saved)
            end
        end
        # Согласованно меняем местами n и p на обеих сохранённых
        # опорах первого шага. Сумма Γ остаётся точной на всех осях.
        reject() do u
            first_step = joinpath(d,"free_1")
            dirs = (first_step,joinpath(first_step,"cell","centres"))
            records = (first(u["free_files"]),first(u["cell_files"])["mode_files"])
            for (area,files) in zip(dirs,records)
                left,right = (joinpath(area,k*".bin") for k in ("used_n","used_p"))
                n,p = read(left),read(right)
                @test n!=p
                write(left,p)
                write(right,n)
                files["used_n"]["sha256"] = digest(left)
                files["used_p"]["sha256"] = digest(right)
            end
        end
    end
    @test digest(joinpath(C.dir,"summary.toml"))==C.sha
    @test check(root,RC.file,C.dir,:used)["process"]=="checked"
end

"""Сохранить в root по шесть наборов S1 и S3 для отдельного чтения Analysis."""
function exercise(root)
    fixture(root)
    for (id,h) in (("S1",1),("S3",-1))
        @testset "Два старта $id при сдвиге $h" begin
            Z = run_stage(root,id,"Z",0)
            F = run_stage(root,id,"F",h;parent=Z,from=:fresh)
            H = run_stage(root,id,"H",h;parent=F,from=:used,free=8)
            C = run_stage(root,id,"C",h;parent=F,from=:used,free=8,exchange=true)
            verify_exchange(F,H,C)
            RH = run_stage(root,id,"RH",h;parent=H,from=:used)
            RC = run_stage(root,id,"RC",h;parent=C,from=:used)
            verify_repeat(H,RH)
            verify_repeat(C,RC)
            invalid_inputs(root,id,h,Z,F,H,C)
            signed_failures(root,C,RC)
            runs = (Z,F,H,C,RH,RC)
            @test allunique([x.t["input_sha256"] for x in runs])
            @test all(x->digest(x.file)==x.t["input_sha256"] &&
                digest(joinpath(x.dir,"summary.toml"))==x.sha,runs)
            @test !ispath(joinpath(root,"unused"))
        end
    end
    return nothing
end
end
