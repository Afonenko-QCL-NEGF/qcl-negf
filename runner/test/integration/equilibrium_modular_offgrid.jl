module EquilibriumModularOffgridTests
using Test, TOML, YAML
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

function card(root,name,model,shift;offgrid=3,options...)
    cfg = Dict{String,Any}("schema"=>"qcl-modular-input/v1","base"=>"base.toml",
        "model"=>model,"shift"=>shift,"check_pairs"=>true)
    isnothing(offgrid) || (cfg["offgrid"]=offgrid)
    for (k,v) in pairs(options)
        cfg[String(k)] = v
    end
    path = joinpath(root,name*".toml")
    open(io->TOML.print(io,cfg;sorted=true),path,"w")
    return path
end

digest(path) = bytes2hex(open(sha256,path))

function verify_plan(t,s,shift)
    plan,p = t["plan"],t["passport"]
    old = plan["offgrid"]
    @test t["request"]["shift"]==shift && t["request"]["offgrid"]==s
    @test t["operator"]["offgrid"]==s && t["operator"]["quadrature"]=="centres"
    @test t["operator"]["dispersion"]=="causal" && t["iteration"]["check_pairs"]
    @test old["factor"]==s && old["ne"]==length(p["energy_meV"])==49
    @test old["shift"]==shift && old["pad"]==abs(shift)*(plan["periods"]÷2)
    @test old["classes"]==(iszero(shift) ? old["ne"] : abs(shift))
    @test old["step"]≈p["width_meV"]/(1.e3*p["E0_eV"]) rtol=32eps()
    @test old["matrix"]==16*plan["nz"]^2*old["ne"]*plan["nk"]
    @test old["extra_bytes"]>0
    for name in ("ne","pad","shift","classes","matrix")
        @test plan[name]==s*old[name]
    end
    @test plan["step"]==old["step"]/s && plan["shift"]==t["shift"]
    @test t["voltage"]==plan["voltage"]==plan["shift"]*plan["step"]
    @test t["environment"]["required_memory_bytes"]==plan["required_bytes"]
    @test p["error_nm"]<=p["tolerance_nm"]
    for f in p["required_faces_nm"]
        @test minimum(abs,p["faces_nm"].-f)<=p["tolerance_nm"]
    end
end

# Прямое чтение трёх опор без загрузчика Runner. У каждой своя ось E,
# общая геометрия и полная мера каждой ячейки, включая оба края.
function read_step(root,files,report,a,ne,step)
    nz,nk = a["nz"],a["nk"]
    fieldnames = ("G","L","P","used_n","used_p","fresh_n","fresh_p")
    @test length(files)==12
    data = Dict{String,Any}()
    for key in (fieldnames...,"used_U","fresh_U","current","profile","face_current")
        T = key in fieldnames ? ComplexF64 : Float64
        dims = key in fieldnames ? (nz,nz,ne,nk) : key=="face_current" ?
            (nz+1,ne,nk) : key=="current" ? (nz+1,) : (nz,)
        file = joinpath(root,key*".bin")
        @test filesize(file)==sizeof(T)*prod(dims)
        @test files[key]["shape"]==collect(dims) && files[key]["element"]==string(T)
        @test files[key]["sha256"]==digest(file)
        data[key] = read!(file,Array{T}(undef,dims))
        @test all(isfinite,data[key])
    end
    profile,current = zeros(nz),zeros(nz+1)
    for k in 1:nk, e in 1:ne
        w = a["spin"]*a["wk"][k]*step/(2π)
        for i in 1:nz
            profile[i] += w*real(data["L"][i,i,e,k])/a["target_dimless"]
        end
        current .+= (w*a["current_scale"]) .* view(data["face_current"],:,e,k)
    end
    @test profile≈data["profile"] rtol=2.e-12
    @test current≈data["current"] rtol=2.e-12 atol=1.e-6
    @test report["metrics"]["I"]≈sum(profile) rtol=2.e-12
    @test report["metrics"]["window"]==maximum(report["window"]["by_ring"])
    @test all(y->haskey(y,"pairs"),values(report["channels"]))
    return data
end

function verify(root,t,s,shift)
    verify_plan(t,s,shift)
    @test t["process"]=="completed" && t["physical_validation"]=="pending"
    @test t["diagnostic_only"] && t["seal_sha256"]==digest(joinpath(root,"modular.toml"))
    saved = TOML.parsefile(joinpath(root,"summary.toml"))
    for key in ("offgrid","offgrid_files","offgrid_controls","mode_files")
        @test saved[key]==t[key]
    end
    p,a,plan = t["passport"],t["axes"],t["plan"]
    old = plan["offgrid"]
    @test a["ne"]==plan["ne"] && a["step"]==plan["step"]
    @test a["wk"]==p["radial_weights"] && a["faces_nm"]==p["faces_nm"]
    @test t["storage"]["matrix"]==plan["matrix"]
    @test t["groups"]["groups"]>=s && iszero(t["groups"]["groups"]%s)
    energies = p["energy_meV"]./(1.e3*p["E0_eV"])
    en = [E+j*a["step"] for E in energies for j in -(s÷2):s÷2]
    @test maximum(abs,a["en"]-en)<=64eps()*maximum(abs,en)
    kernels = t["kernel_witness"]
    @test keys(kernels)==keys(t["channels"])
    @test kernels["LO"]["shifts"]==[s*p["lo_steps"]]
    @test kernels["acoustic"]["shifts"]==s.*collect(0:p["acoustic"]["shifts"])
    @test kernels["LO"]["shifts"][1]*a["step"]≈p["lo_meV"]/(1.e3*p["E0_eV"])
    @test kernels["acoustic"]["shifts"][2]*a["step"]≈p["acoustic"]["step"]
    for (name,kernel) in kernels
        name in ("acoustic","LO") || @test kernel["shifts"]==[0]
    end

    refs,files = t["offgrid_controls"],t["offgrid_files"]
    @test keys(refs)==keys(files)==Set(("centres","transfer"))
    @test all(r->keys(r["channels"])==keys(kernels),values(refs))
    @test !ispath(joinpath(root,"free_1","offgrid"))
    full = read_step(root,t["mode_files"],t,a,a["ne"],a["step"])
    base = read_step(joinpath(root,"offgrid","centres"),files["centres"],refs["centres"],
        a,old["ne"],old["step"])
    moved = read_step(joinpath(root,"offgrid","transfer"),files["transfer"],refs["transfer"],
        a,a["ne"],a["step"])
    @test base["used_U"]==moved["used_U"]==full["used_U"]
    for name in ("used_n","used_p")
        @test base[name]==full[name][:,:,s÷2+1:s:end,:]
        if iszero(shift)
            width = repeat(base["used_n"]+base["used_p"];inner=(1,1,s,1))
            sign = name=="used_n" ? 1 : -1
            x = sign.*(a["en"].-t["mu"])./a["kT"]
            f = reshape(inv.(1 .+ exp.(x)),1,1,:,1)
            @test moved[name]≈f.*width rtol=2.e-14
        else
            @test moved[name]==repeat(base[name];inner=(1,1,s,1))
        end
    end
    info = t["offgrid"]
    @test isfinite(info["dispersion"]) && info["dispersion"]>=0.
    for (key,left,right,x,y) in (("integral",base,moved,refs["centres"],refs["transfer"]),
            ("sources",moved,full,refs["transfer"],t))
        d = info[key]
        @test all(isfinite,values(d))
        @test d["number"]==y["metrics"]["I"]-x["metrics"]["I"]
        @test d["current"]==maximum(abs,right["current"]-left["current"])
        @test d["potential"]==maximum(abs,right["fresh_U"]-left["fresh_U"])
        @test d["power"]==abs(y["metrics"]["fresh"]-x["metrics"]["fresh"])
    end
end

# Пересоздаём обе описи. Отказ должен возникнуть при проверке физических
# передач и параметров дробления даже при согласованных контрольных суммах.
function tamper(check,c,d,t)
    summary,seal = joinpath(d,"summary.toml"),joinpath(d,"modular.toml")
    original = read(summary),read(seal)
    try
        for change in (:family,:LO,:LA,:request,:factor,:operator)
            u = deepcopy(t)
            change===:family && (u["model"]["la"]="elastic_cutoff")
            change===:LO && (u["kernel_witness"]["LO"]["shifts"][1]-=1)
            change===:LA && (u["kernel_witness"]["acoustic"]["shifts"][2]-=1)
            change===:request && (u["request"]["offgrid"]+=2)
            change===:factor && (u["plan"]["offgrid"]["factor"]+=2)
            change===:operator && (u["operator"]["offgrid"]+=2)
            R._equilibrium_publish(d,R._modular_seal(u),"modular.toml")
            u["seal_sha256"] = digest(seal)
            R._equilibrium_publish(d,u)
            @test_throws ArgumentError check(c;restart=d)
        end
    finally
        write(summary,original[1])
        write(seal,original[2])
    end
    for (name,file) in (("centres","G.bin"),("transfer","fresh_p.bin"))
        path = joinpath(d,"offgrid",name,file)
        bytes = read(path)
        try
            bad = copy(bytes)
            bad[end] ⊻= 0x01
            write(path,bad)
            @test_throws ArgumentError check(c;restart=d,from=:used)
        finally
            write(path,bytes)
        end
    end
    @test check(c;restart=d)["process"]=="checked"
end

@testset "Прямые подцентры, две опоры последнего шага и рестарт" begin
    mktempdir() do root
        cfg = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings=cfg),joinpath(root,"base.toml"))
        unused = joinpath(root,"unused")
        check(c;restart=nothing,from=:fresh) = R.run_modular(c,unused;restart,from,check=true)
        for s in 3:2:15
            t = check(card(root,"check","M5",1;offgrid=s))
            @test t["process"]=="checked"
            verify_plan(t,s,1)
        end
        for o in ((;offgrid=true),(;offgrid=3.),(;offgrid=1),(;offgrid=4),(;offgrid=17),
                (;check_pairs=false),(;offset=true),(;mass_order=2),(;dispersion="truncated"),
                (;quadrature="adaptive",offgrid=7),(;radial_rule="gauss"),
                (;accelerator="diagonal",prepare="transfer_newton",steps=250))
            @test_throws ArgumentError check(card(root,"bad","M5",1;o...))
        end
        @test !ispath(unused)
        for (model,shift,s) in (("M5",1,3),("M8",-1,5))
            z = joinpath(root,model*"zero")
            zero_card = card(root,"zero",model,0;offgrid=s)
            a = R.run_modular(zero_card,z)
            verify(z,a,s,0)
            # На первом тепловом старте в центре совпадают обе инжекции.
            plain = card(root,"original",model,0;offgrid=nothing)
            b = R.run_modular(plain,joinpath(root,model*"original"))
            @test b["mode_files"]==a["offgrid_files"]["centres"]
            @test_throws ArgumentError check(plain;restart=z)
            @test_throws ArgumentError check(card(root,"changed",model,shift;offgrid=s+2);restart=z)
            @test_throws ArgumentError check(card(root,"changed","M3",shift;offgrid=s);restart=z)
            d = joinpath(root,model*"field")
            save = model=="M5"
            field = card(root,"field",model,shift;offgrid=s,free=save ? 2 : 1,save_free=save)
            t = R.run_modular(field,d;restart=z,from=:fresh)
            verify(d,t,s,shift)
            @test t["restart_mode"]=="fresh" && t["previous_sha256"]==digest(joinpath(z,"summary.toml"))
            @test t["kernel_witness"]==a["kernel_witness"] && t["axes"]==a["axes"]
            first_step = save ? only(t["free_files"]) : t["mode_files"]
            for k in ("n","p","U")
                @test first_step["used_"*k]==a["mode_files"]["fresh_"*k]
                save && @test t["mode_files"]["used_"*k]==first_step["fresh_"*k]
            end
            replay = card(root,"used",model,shift;offgrid=s)
            r = R.run_modular(replay,joinpath(root,model*"repeat");restart=d,from=:used)
            @test r["restart_mode"]=="used" && r["previous_sha256"]==digest(joinpath(d,"summary.toml"))
            for name in ("mode_files","offgrid_files","offgrid_controls","offgrid","metrics")
                @test r[name]==t[name]
            end
            tamper(check,replay,d,t)
        end
        @test !ispath(unused)
    end
end
end
