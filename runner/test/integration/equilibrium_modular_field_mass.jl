module EquilibriumModularFieldMassTests
using Test, TOML, YAML, LinearAlgebra
using SHA: sha256
import Pkg
import QCLNEGFRunner as R
include("../support/equilibrium_pair.jl")

function card(root,name,shift;mass_order=2,dispersion="causal")
    cfg = Dict("schema"=>"qcl-modular-input/v1","base"=>"base.toml","model"=>"M5",
        "shift"=>shift,"mass_order"=>mass_order,"dispersion"=>dispersion)
    path = joinpath(root,name*".toml")
    open(io->TOML.print(io,cfg;sorted=true),path,"w")
    return path
end

function readblock(area,records,key,dims)
    rec = records[key]
    @test rec["shape"]==collect(dims) && rec["element"]=="ComplexF64"
    raw = read(joinpath(area,key*".bin"))
    @test bytes2hex(sha256(raw))==rec["sha256"]
    A = reshape(reinterpret(ComplexF64,raw),dims)
    @test all(isfinite,A)
    return A
end

function verify(directory,shift,previous)
    t = TOML.parsefile(joinpath(directory,"summary.toml"))
    @test t["shift"]==shift && t["physical_validation"]=="pending"
    if !isnothing(previous)
        @test t["previous_sha256"]==bytes2hex(open(sha256,joinpath(previous,"summary.toml")))
    end
    a = t["axes"]
    z,n,k = a["nz"],a["ne"],a["nk"]
    @test (z,n,k)==(7,49,2)
    G = readblock(directory,t["mode_files"],"G",(z,z,n,k))
    pi = Matrix{ComplexF64}(I,z,z)
    bound = t["mass"]["low"]["metrics"]["reference"]["bound"]
    for (name,order) in (("low",2),("high",4))
        level = t["mass"][name]
        m = level["metrics"]
        @test m["inside"]==m["outside"]==order
        @test m["domain"]=="shared_inner" && m["full_sum_rule"]===false
        @test m["required_bytes"]<=t["environment"]["additional_safe_bytes"]
        @test m["reference"]["enabled"]===true && m["reference"]["periods"]==3
        @test m["reference"]["bound"]==bound==2*m["reference"]["radius"]
        @test length(level["bands"])==(iszero(rem(n,abs(shift))) ? 1 : 2)
        covered = Int[]
        for b in level["bands"]
            @test b["periods"]==b["count"]+2
            for r in b["first"]:b["last"], j in b["first_centre"]:b["last_centre"]
                e = b["origin"]+(r-b["first"])+shift*j
                @test mod1(e,abs(shift))==r
                push!(covered,e)
            end
        end
        @test sort!(covered)==collect(1:n)
        area = joinpath(directory,"mass",name)
        files = level["fileset"]
        @test length(files)==7
        @test readblock(area,files,"projector",(z,z))≈pi
        @test readblock(area,files,"reference_projector",(z,z))≈pi
        node,inner,fixed,left,right = [readblock(area,files,key,(z,z,k)) for key in
            ("node","inner","reference_inner","reference_left","reference_right")]
        for j in 1:k
            row = level["by_ring"][j]
            @test row["k"]==j
            g = dropdims(sum(view(G,:,:,:,j);dims=3);dims=3)
            @test node[:,:,j]≈im*a["step"]/(2π)*(g-g') rtol=1e-11 atol=1e-12
            @test row["node_inner"]≈norm(node[:,:,j]-inner[:,:,j])/norm(pi)
            @test row["reference"]["inner_difference"]≈norm(inner[:,:,j]-fixed[:,:,j])/norm(pi)
            @test row["reference"]["closure"]≈norm(fixed[:,:,j]+left[:,:,j]+right[:,:,j]-pi)/norm(pi)
        end
    end
    return t
end

@testset "Полевые полосы, неподвижная опора и смена знака при рестарте" begin
    mktempdir() do root
        settings = Dict{String,Any}("bdd_coordinates"=>true,"bdd_interface"=>"local_product",
            "bdd_periods"=>3,"lo_longitudinal"=>"continuum","roughness"=>"exponential",
            "la_algorithm"=>"direct","la_vertex"=>"cell","impurity_radial"=>"node",
            "field_kinetics"=>"direct","field_audit_period"=>1,"dump_sources"=>true)
        mv(small_card(root;settings),joinpath(root,"base.toml"))
        unused = joinpath(root,"unused")
        bad = card(root,"truncated",-4;dispersion="truncated")
        @test_throws ArgumentError R.run_modular(bad,unused;check=true)
        previous = nothing
        for shift in (7,-4)
            input = card(root,"field$shift",shift)
            output = joinpath(root,"point$shift")
            R.run_modular(input,output;restart=previous)
            verify(output,shift,previous)
            previous = output
        end
        zero = card(root,"zero",0;mass_order=0)
        check() = R.run_modular(zero,unused;check=true,restart=previous)
        @test check()["process"]=="checked"
        for (name,key) in (("high","reference_left"),("low","reference_projector"),("high","inner"))
            file = joinpath(previous,"mass",name,key*".bin")
            raw = read(file)
            damaged = copy(raw)
            damaged[1] ⊻= 0x01
            try
                write(file,damaged)
                @test_throws ArgumentError check()
            finally
                write(file,raw)
            end
        end
        # Согласованная печать сама по себе не доказывает правильность индексов.
        old = TOML.parsefile(joinpath(previous,"summary.toml"))
        for change in (r->(r["metrics"]["full_sum_rule"]=true),
                r->(r["metrics"]["reference"]["bound"]*=1.1),
                r->(r["by_ring"][1]["k"]=2),r->(r["bands"][1]["origin"]+=1),
                r->(r["fileset"]["reference_right"]["shape"]=[7,2,7]))
            altered = deepcopy(old)
            change(altered["mass"]["high"])
            R._equilibrium_publish(previous,R._modular_seal(altered),"modular.toml")
            altered["seal_sha256"] = bytes2hex(open(sha256,joinpath(previous,"modular.toml")))
            R._equilibrium_publish(previous,altered)
            @test_throws ArgumentError check()
        end
        @test !ispath(unused)
    end
end
end
