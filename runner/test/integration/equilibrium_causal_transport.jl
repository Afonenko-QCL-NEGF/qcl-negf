module EquilibriumCausalTransportTests
using Test, TOML
import QCLNEGFRunner as R

@testset "Компактный вход GL2 для прямого шага и повторного корня" begin
    mktempdir() do directory
        root, parent = mkdir(joinpath(directory,"compact")),mkdir(joinpath(directory,"full"))
        t = Dict{String,Any}(k=>Dict() for k in ("identities","source_identity","versions",
            "bdd_layout","bdd_applied","passport"))
        t["schema"] = R._BDD_CAUSAL_SCHEMA_V1
        t["input_sha256"],t["restart_sha256"],t["previous_sha256"] = repeat.(("a","b","c"),64)
        t["mode_endian"] = "little"
        t["process"],t["physical_validation"] = "completed","pending"
        t["configuration"] = Dict("cells"=>[2,1],"rank"=>2,"rings"=>2,"bdd_radial_order"=>2)
        n = 65
        t["rule"] = Dict("length"=>n)
        t["causal"] = Dict{String,Any}("mode"=>"neutral","subdivisions"=>2,"interpolation"=>"hermite5",
            "area_order"=>2,"area_format"=>"hermitian-v1","area_rule"=>"midpoint","area_stencil"=>7)
        nodes = R.LinkedCore.linked_bdd_causal_nodes(2;area_rule=:midpoint)
        radial = (;order=2,nodes=[[.1,.4],[.2,.9]],weights=[.5,.5],faces=[0.,.5,1.])
        t["nodes"],t["radial"] = R._equilibrium_plain(nodes),R._equilibrium_plain(radial)
        expected = deepcopy(t)
        expected["causal"]["mode"] = "free"
        expected["causal"]["verify_transfer"] = true
        storage = R._bdd_area_store(parent,(2,2,n,2,4);packed=true)
        for key in R._BDD_AREA_NAMES, j in 1:4
            scale = key===:fresh_p ? 2 : 1
            data = [scale*ComplexF64(1000j+100k+e+i+l,i-l) for i in 1:2,l in 1:2,e in 1:n,k in 1:2]
            storage.put(key,j,0,data)
        end
        a = zeros(3,2)
        state = (;used=(;U=zeros(3)),fresh=(;U=[-1.,0.,1.],mu=-.4),used_mu=-.4,
            data=(;T=a,D=a,I=a,FA=a),rule=(;length=n),metrics=(;I=1.),nodes,radial,currents=(;current=zeros(4)))
        R._bdd_causal_save!(t,parent,state,storage)
        R._equilibrium_publish(parent,t)
        full = R._bdd_causal_restart(parent,expected)
        for name in ("summary.toml","causal.toml","bdd_fresh_n.bin","bdd_fresh_p.bin","bdd_fresh_U.bin")
            cp(joinpath(parent,name),joinpath(root,name))
        end
        receipt = Dict{String,Any}("schema"=>"qcl-negf-bdd-transport/v1",
            "summary_sha256"=>expected["previous_sha256"],"source_sha256"=>t["restart_sha256"],
            "input_sha256"=>t["input_sha256"],"causal_sha256"=>t["causal_sha256"],"verified_arrays"=>12)
        function seal(data)
            R._equilibrium_publish(root,data,"transport.toml")
            return R._linked_file_digest(joinpath(root,"transport.toml"))
        end
        sha = seal(receipt)
        readback(hash=sha,row=expected) = R._bdd_causal_restart(root,deepcopy(row);transport_sha256=hash)
        compact = readback()
        driven = deepcopy(expected)
        merge!(driven["causal"],Dict("mode"=>"driven","drive_boundary"=>"shared_paired",
            "drive_shift"=>2,"voltage"=>.02,"verify_transfer"=>true))
        @test_throws ArgumentError readback(sha,driven)
        prior = deepcopy(t)
        merge!(prior["causal"],driven["causal"])
        prior["causal"]["prepare_constrained"] = true
        @test isnothing(R._bdd_transport_check(receipt,prior,driven))
        for key in ("prepare_constrained","prepare_charge","prepare_kinetic","source_steps")
            changed = deepcopy(driven)
            changed["causal"][key] = key=="source_steps" ? 1 : true
            @test_throws ArgumentError R._bdd_transport_check(receipt,prior,changed)
        end
        @test compact.radial==full.radial && compact.mu==full.mu && compact.U==full.U
        for name in (:fresh_n,:fresh_p), j in 1:4, k in (0,2)
            @test compact.get(name,j,k)==full.get(name,j,k)
        end
        @test_throws ArgumentError compact.get(:n,1,1)
        repeat_root=deepcopy(expected)
        delete!(repeat_root["causal"],"verify_transfer")
        merge!(repeat_root["causal"],Dict("mode"=>"neutral","prepare_metric"=>"root",
            "prepare_history"=>3,"prepare_steps"=>6))
        cold=readback(sha,repeat_root)
        @test cold.mu==full.mu && cold.U==full.U && cold.radial==full.radial
        @test cold.order==full.order && cold.area_rule===:midpoint && cold.area_stencil==7
        for key in (:fresh_n,:fresh_p), j in 1:4, k in (0,1,2)
            @test cold.get(key,j,k)==full.get(key,j,k)
        end
        @test_throws ArgumentError cold.get(:p,1,1)
        for (key,value) in (("prepare_metric","width"),("prepare_metric","guarded"),("prepare_history",2),
                ("prepare_steps",2),("prepare_steps",6.),("area_rule","gauss"),("width_mix",.5),
                ("area_refine",true),("compare_refinement",true),("thermal_scattering","real"),
                ("verify_transfer",true),("mode","free"),("area_order",4))
            changed=deepcopy(repeat_root)
            changed["causal"][key]=value
            @test_throws ArgumentError readback(sha,changed)
        end
        @test_throws ArgumentError R._bdd_causal_restart(root,expected)
        @test_throws ArgumentError R._bdd_causal_restart(nothing,expected;transport_sha256=sha)
        for bad in (repeat("0",64),uppercase(sha),sha*"\n",sha[2:end],true)
            @test_throws ArgumentError readback(bad)
        end
        for (key,value) in (("mode","neutral"),("width_mix",.5),("area_format","dense"),("area_order",4))
            changed = deepcopy(expected)
            changed["causal"][key] = value
            @test_throws ArgumentError readback(sha,changed)
        end
        for key in ("input_sha256","source_sha256","causal_sha256","summary_sha256","unexpected")
            @test_throws ArgumentError readback(seal(merge(receipt,Dict(key=>repeat("0",64)))))
        end
        for n in (13,14,15,12.,11)
            @test_throws ArgumentError readback(seal(merge(receipt,Dict("verified_arrays"=>n))))
        end
        @test seal(receipt)==sha
        for name in readdir(root)
            path = joinpath(root,name)
            bytes = read(path)
            write(path,bytes .⊻ 0x01)
            @test_throws ArgumentError readback()
            write(path,bytes)
        end
        touch(joinpath(root,"extra"))
        @test_throws ArgumentError readback()
        if !Sys.iswindows()
            rm(joinpath(root,"extra"))
            alias = joinpath(directory,"alias")
            symlink(root,alias)
            @test_throws ArgumentError R._bdd_causal_restart(alias*"/",expected;transport_sha256=sha)
            path = joinpath(root,"bdd_fresh_n.bin")
            rm(path)
            symlink(joinpath(parent,"bdd_fresh_n.bin"),path)
            @test_throws ArgumentError readback()
        end
    end
end
end
