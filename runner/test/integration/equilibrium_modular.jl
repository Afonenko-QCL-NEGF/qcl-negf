module EquilibriumModularTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

digest(path) = bytes2hex(open(sha256,path))

function modular_card(root,name;changes...)
    cfg = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml",
        "model"=>"M5","shift"=>0,"prepare"=>"none","steps"=>0,"free"=>1,
        "history"=>0,"backend"=>"band","dispersion"=>"causal","blend"=>0.5,
        "check_pairs"=>true,"seed_factor"=>1.)
    for (key,value) in changes
        cfg[string(key)] = value
    end
    path = joinpath(root,name*".toml")
    open(io->TOML.print(io,cfg;sorted=true),path,"w")
    return path
end

# Прочитать матрицы прямо из результата, без загрузчика рестарта Runner.
function block(root,files,key,T,shape)
    record = files[key]
    @test record["element"]==string(T) && record["shape"]==collect(shape)
    bytes = read(joinpath(root,key*".bin"))
    @test bytes2hex(sha256(bytes))==record["sha256"]
    @test length(bytes)==sizeof(T)*prod(shape)
    A = reshape(reinterpret(T,bytes),shape)
    @test all(isfinite,A)
    return A
end

function verify(root,card,report)
    t = TOML.parsefile(joinpath(root,"summary.toml"))
    seal = joinpath(root,"modular.toml")
    @test t["seal_sha256"]==digest(seal)
    protected = filter(x->first(x) ∉ ("seal_sha256","elapsed_seconds","maxrss_bytes"),t)
    @test isequal(TOML.parsefile(seal),protected)
    @test report isa AbstractDict
    for key in ("schema","process","diagnostic_only","physical_validation","input_sha256",
            "model","shift","voltage","mu","metrics","mode_files","preparation","checks","tail")
        @test isequal(t[key],report[key])
    end
    @test t["schema"]=="qcl-modular/v1" && t["process"]=="completed"
    @test t["diagnostic_only"]===true && t["physical_validation"]=="pending"
    @test t["input_sha256"]==digest(card)
    @test t["base_sha256"]==digest(joinpath(dirname(card),"base.toml"))
    @test t["versions"]["tree_verified"]===true
    @test keys(t["kernel_witness"])==keys(t["channels"])
    @test t["groups"]["groups"]>=1 && t["groups"]["rings"]["groups"]>=t["groups"]["groups"]
    @test sum(t["groups"]["charge"])≈t["metrics"]["I"]
    for (name,kernel) in t["kernel_witness"]
        @test kernel["covariance"]["sha256"]==digest(joinpath(root,"kernels",name*"_covariance.bin"))
    end
    @test t["model"]["id"]=="M5" && t["model"]["representation"]=="bdd_coordinates"
    @test t["model"]["la"]=="inelastic_paired" && t["model"]["groups"]=="two_lo_one_elsewhere"
    @test isempty(t["preparation"]) && length(t["checks"])==1
    @test t["tail"] in 0:1 && isfinite(t["mu"])
    a = t["axes"]
    nz,ne,nk = a["nz"],a["ne"],a["nk"]
    @test (nz,ne,nk)==(7,49,2)
    @test length(a["links"])==nz-1 && length(a["faces_nm"])==nz+1
    @test a["faces_nm"]==t["passport"]["faces_nm"]
    @test a["wk"]==t["passport"]["radial_weights"] && all(>(0),a["wk"])
    @test diff(a["en"])≈fill(a["step"],ne-1) rtol=1e-13
    @test t["shift"]==TOML.parsefile(card)["shift"]
    @test t["voltage"]==t["shift"]*a["step"]
    @test a["spin"]==2 && a["kT"]>0 && a["energy_scale_eV"]>0
    files = t["mode_files"]
    @test length(files)==12
    matrices = Dict(key=>block(root,files,key,ComplexF64,(nz,nz,ne,nk))
        for key in ("used_n","used_p","fresh_n","fresh_p","G","L","P"))
    for key in ("used_U","fresh_U")
        block(root,files,key,Float64,(nz,))
    end
    face = block(root,files,"face_current",Float64,(nz+1,ne,nk))
    profile = block(root,files,"profile",Float64,(nz,))
    current = block(root,files,"current",Float64,(nz+1,))
    density,flow = zeros(nz),zeros(nz+1)
    for k in 1:nk, e in 1:ne
        factor = a["spin"]*a["wk"][k]*a["step"]
        for z in 1:nz
            density[z] += factor*real(matrices["L"][z,z,e,k])/(2π*a["target_dimless"])
        end
        flow .+= (factor*a["current_scale"]/(2π)) .* view(face,:,e,k)
    end
    @test profile≈density rtol=1e-12
    @test current≈flow rtol=1e-12 atol=1e-8
    @test t["metrics"]["I"]≈sum(density) rtol=1e-12
    @test t["metrics"]["field"]≈t["voltage"]*a["energy_scale_eV"]*flow[1] atol=1e-9
    return t
end

@testset "Модульная точка, повтор источников и переход в поле" begin
    mktempdir() do root
        settings = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings),joinpath(root,"base.toml"))
        zero_card = modular_card(root,"zero")
        field_card = modular_card(root,"positive";shift=1)
        other = modular_card(root,"other";model="M10")
        unused = joinpath(root,"unused")
        for card in (zero_card,other,
                modular_card(root,"thermal";prepare="thermal",steps=1,backend="direct"),
                modular_card(root,"charge";shift=1,prepare="charge",steps=1,history=2),
                modular_card(root,"compact";shift=-1,prepare="transfer",steps=2,accelerator="diagonal"),
                modular_card(root,"mixed";shift=1,prepare="transfer_newton",steps=1042,free=8,accelerator="diagonal"),
                modular_card(root,"wannier";model="M1",prepare="thermal",steps=2,accelerator="wannier"),
                modular_card(root,"block";shift=1,model="M9",prepare="transfer",steps=2,accelerator="block"),
                modular_card(root,"negative";shift=-1,prepare="damped",steps=1))
            plan = R.run_modular(card,unused;check=true)
            @test plan["process"]=="checked"
            @test haskey(plan,"environment") && haskey(plan,"plan")
            @test !ispath(unused)
        end
        for bad in ((;schema="wrong"),(;model="M11"),(;shift=true),(;shift=49),
                (;accelerator=true),(;accelerator="other"),(;accelerator="diagonal",model="M10"),
                (;accelerator="wannier"),(;accelerator="wannier",model="M1",backend="direct"),
                (;accelerator="block",model="M9",backend="direct"),(;accelerator="block",model="M8"),
                (;mass_order=true),(;mass_order=1),(;mass_order=65),(;mass_order=4,shift=-1,dispersion="truncated"),
                (;prepare="transfer_newton",steps=250,shift=1),
                (;prepare="transfer_newton",steps=250,accelerator="diagonal"),
                (;prepare="transfer_newton",steps=250,shift=1,model="M4",accelerator="diagonal"),
                (;accelerator="diagonal",model="M2"),(;accelerator="diagonal",backend="direct"),
                (;steps=1),(;save_free="yes"),(;offset=1),(;prepare="transfer",steps=1),(;free=0),(;free=1051),(;prepare="thermal",steps=1050),
                (;prepare="charge",steps=1),(;prepare="thermal",steps=1,shift=1),
                (;prepare="other",steps=1),(;history=-1),(;history=25),(;backend="other"),
                (;dispersion="other"),(;blend=0.),(;check_pairs=1),(;seed_factor=0.),
                (;phases=2),(;tails=1),(;representation="wannier_5"),(;unexpected=true))
            card = modular_card(root,"invalid";bad...)
            @test_throws ArgumentError R.run_modular(card,unused;check=true)
        end
        @test !ispath(unused)

        cold = joinpath(root,"cold")
        observed = Any[]
        initial = R.run_modular(zero_card,cold;observe=x->push!(observed,x))
        a = verify(cold,zero_card,initial)
        @test !isempty(observed) && !haskey(a,"previous_sha256")
        previous = digest(joinpath(cold,"summary.toml"))

        replay = joinpath(root,"repeat")
        b = verify(replay,zero_card,R.run_modular(zero_card,replay;restart=cold,from=:used))
        @test b["previous_sha256"]==previous
        @test b["mode_files"]==a["mode_files"] && b["metrics"]==a["metrics"]
        @test b["mu"]==a["mu"]

        measured = joinpath(root,"mass")
        measure = modular_card(root,"masscheck";mass_order=4)
        m = R.run_modular(measure,measured;restart=cold,from=:used)
        @test m["mode_files"]==a["mode_files"]
        @test m["mass"]["low"]["metrics"]["inside"]==4
        @test m["mass"]["high"]["metrics"]["outside"]==8
        @test R.run_modular(field_card,unused;restart=measured,check=true)["process"]=="checked"
        mass_path = joinpath(measured,"mass","high","left.bin")
        raw = read(mass_path)
        try
            write(mass_path,raw[1:end-1])
            @test_throws ArgumentError R.run_modular(field_card,unused;restart=measured,check=true)
        finally
            write(mass_path,raw)
        end

        driven = joinpath(root,"field")
        d = verify(driven,field_card,R.run_modular(field_card,driven;restart=cold,from=:fresh))
        @test d["previous_sha256"]==previous
        @test d["shift"]==1 && d["mu"]==a["mu"] && d["axes"]==a["axes"]
        for key in ("n","p","U")
            @test d["mode_files"]["used_"*key]==a["mode_files"]["fresh_"*key]
        end
        mixed = modular_card(root,"warm";shift=1,prepare="transfer_newton",steps=1,
            accelerator="diagonal",free=2,save_free=true)
        path_warm = joinpath(root,"warm")
        warm = R.run_modular(mixed,path_warm;restart=cold,from=:used)
        @test warm["steps"]==3 && warm["newton"]["warmup"]==1 && warm["newton"]["calls"]==0
        @test warm["method_usage"]["newton"]["calls"]==0
        @test warm["method_usage"]["preparation_steps"]==warm["method_usage"]["linear_steps"]==1
        @test warm["method_usage"]["free_steps"]==2
        @test warm["checks"][1]["step"]==2 && warm["preparation"][1]["mode"]=="transfer"
        @test R.run_modular(field_card,unused;restart=path_warm,check=true)["process"]=="checked"
        for key in ("calls","accepted","warmup","budget","f_calls","jv_calls")
            broken = deepcopy(warm)
            broken["newton"][key] += 1
            @test_throws ArgumentError R._modular_check_newton(broken)
        end
        @test_throws ArgumentError R._modular_check_newton(merge(warm,Dict("newton"=>nothing)))
        @test_throws ArgumentError R._modular_check_newton(merge(d,Dict("newton"=>warm["newton"])))
        @test_throws ArgumentError R.run_modular(other,joinpath(root,"changed");restart=cold)
        path = joinpath(cold,"fresh_n.bin")
        saved = read(path)
        damaged = copy(saved)
        damaged[1] ⊻= 0x01
        try
            write(path,damaged)
            @test_throws ArgumentError R.run_modular(field_card,joinpath(root,"damaged");
                restart=cold,from=:fresh)
        finally
            write(path,saved)
        end
        @test digest(path)==a["mode_files"]["fresh_n"]["sha256"]
        full_card = modular_card(root,"series";shift=-1,free=3,save_free=true,offset=true)
        result = joinpath(root,"trajectory")
        t = R.run_modular(full_card,result;restart=cold)
        @test length(t["free_files"])==2 && t["steps"]==3
        @test t["offset"]["fraction"]==.25
        for key in ("n","p","U")
            @test t["free_files"][1]["fresh_"*key]==t["free_files"][2]["used_"*key]
            @test t["free_files"][2]["fresh_"*key]==t["mode_files"]["used_"*key]
        end
        @test R.run_modular(field_card,unused;restart=result,check=true)["process"]=="checked"
        for rel in (joinpath("free_1","L.bin"),joinpath("kernels","LO_covariance.bin"))
            binary = joinpath(result,rel)
            bytes = read(binary)
            try
                write(binary,bytes[1:end-1])
                @test_throws ArgumentError R.run_modular(field_card,unused;restart=result,check=true)
            finally
                write(binary,bytes)
            end
        end
        @test digest(joinpath(cold,"summary.toml"))==previous
    end
end
end
