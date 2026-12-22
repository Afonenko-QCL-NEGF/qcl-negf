module EquilibriumCausalTests
using Test, TOML
import QCLNEGFRunner as Runner

@testset "Нулевая подстановка БДД. Оси и пределы памяти" begin
    input = (;nz=7,cfg=Dict("rank"=>7,"rings"=>4,"field_steps"=>1050))
    grid = (;length=776,pad=8)
    la = (;kernel=23520)
    for (m,memory,disk) in ((1,85554944,14602224),(2,208631296,29203440),(4,570401792,58405872))
        q = Runner._bdd_causal_storage(input,grid,2,la,m)
        @test q.memory==memory
        @test q.disk==disk
        @test q.tile_rows==256+2m*grid.pad
        h = Runner._bdd_causal_storage(input,grid,2,la,m,:hermite5)
        @test h.seed_kernels==32m*grid.length^2
        @test h.smooth_buffers==5152m*grid.length+3136
        @test h.disk==q.disk && h.single_matrix==q.single_matrix
        @test h.memory==q.memory-q.kernels+max(h.seed_kernels,h.smooth_buffers)
    end
    @test_throws ArgumentError Runner._bdd_causal_storage(input,grid,2,la,2,:other)
    for m in (true,false,2.,0,3,5)
        @test_throws ArgumentError Runner.causal_equilibrium_step("","","";subdivisions=m)
    end
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";mode=:free)
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";interpolation=:other)
end

@testset "Обе инжекции и потенциал необходимы при повторе" begin
    mktempdir() do root
        report = Dict{String,Any}(k=>Dict() for k in ("identities","source_identity","versions",
            "bdd_layout","bdd_applied","passport"))
        report["schema"] = Runner._BDD_CAUSAL_SCHEMA
        report["configuration"] = Dict("cells"=>[2,1],"rank"=>2,"rings"=>2)
        report["rule"] = Dict("length"=>3)
        report["causal"] = Dict("mode"=>"neutral","subdivisions"=>2,"interpolation"=>"linear")
        report["input_sha256"] = repeat("a",64)
        report["restart_sha256"] = repeat("b",64)
        report["mode_endian"] = "little"
        report["physical_validation"] = "pending"
        report["process"] = "completed"
        expected = deepcopy(report)
        expected["causal"]["mode"] = "free"
        n = ones(ComplexF64,2,2,3,2)
        used = (;r=zero(n),n,p=2n,h=im*n,U=zeros(3))
        fresh = (;n=3n,p=4n,U=[-1.,0.,1.],mu=-.4)
        a = zeros(3,2)
        data = (;T=a,D=a,I=a,FA=a)
        q = (;used,fresh,data,used_mu=fresh.mu,rule=(;length=3),metrics=(;I=1.))
        Runner._bdd_causal_save!(report,root,q)
        Runner._equilibrium_publish(root,report)
        @test Runner._bdd_causal_restart(root,expected)==fresh
        @test haskey(expected,"previous_sha256")
        expected["causal"]["interpolation"] = "hermite5"
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        report["causal"]["interpolation"] = "hermite5"
        Runner._equilibrium_publish(root,report)
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        Runner._bdd_causal_save!(report,root,q)
        Runner._equilibrium_publish(root,report)
        @test Runner._bdd_causal_restart(root,expected)==fresh
        expected["causal"]["interpolation"] = "linear"
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        expected["causal"]["interpolation"] = "hermite5"
        for key in ("n","p","U")
            path = joinpath(root,"bdd_fresh_"*key*".bin")
            saved = read(path)
            write(path,saved .⊻ 0x01)
            @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
            write(path,saved)
        end
        report["fresh_mu"] = report["used_mu"] = 0.
        Runner._equilibrium_publish(root,report)
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
    end
end

@testset "Площадь. Память и накопление отдельных колец" begin
    input = (;nz=7,cfg=Dict("rank"=>7,"rings"=>4,"field_steps"=>1050))
    grid = (;length=776,pad=8)
    la = (;kernel=23520)
    base = Runner._bdd_causal_storage(input,grid,2,la,2,:hermite5)
    @test Runner._bdd_causal_storage(input,grid,2,la,2,:hermite5,0)==base
    for order in (2,4,6,8)
        a = Runner._bdd_causal_storage(input,grid,2,la,2,:hermite5,order)
        @test a.area_positions==2order
        @test a.single_matrix==base.single_matrix
        @test a.disk==12order*base.single_matrix+1008
        @test a.memory==a.work+a.thread_contacts+a.kernels+2a.single_matrix
        @test a.kernels==max(a.lattice_buffers,a.smooth_buffers,a.root_buffers)
        @test !haskey(a,:seed_kernels)
        @test_throws ArgumentError Runner.causal_equilibrium_step("","","";area_order=order,interpolation=:hermite5)
        @test_throws ArgumentError Runner.causal_equilibrium_step("","","";area_order=order,restart="prev")
    end
    for order in (true,false,-1,1,2.,3,10)
        @test_throws ArgumentError Runner._bdd_causal_storage(input,grid,2,la,2,:hermite5,order)
    end
    mktempdir() do root
        shape = (2,2,3,2,4)
        storage = Runner._bdd_area_store(root,shape)
        a = reshape(ComplexF64.(1:prod(shape)),shape)
        @test_throws ArgumentError storage.records()
        @test_throws ArgumentError storage.get(:r,1,1)
        @test_throws ArgumentError storage.put(:r,1,0,a[:,:,:,1,1])
        @test_throws ArgumentError storage.put(:n,0,1,a[:,:,:,1,1])
        @test_throws ArgumentError storage.put(:n,4,3,a[:,:,:,1,1])
        @test_throws ArgumentError storage.put(:p,4,2,fill(complex(NaN),2,2,3))
        @test_throws ArgumentError storage.get(:other,1,1)
        for name in Runner._BDD_AREA_NAMES
            for j in 4:-1:1
                storage.put(name,j,2,a[:,:,:,2,j])
                @test_throws ArgumentError storage.get(name,j,0)
                storage.put(name,j,1,a[:,:,:,1,j])
                @test storage.get(name,j,0)==a[:,:,:,:,j]
                storage.put(name,j,0,a[:,:,:,:,j])
            end
        end
        files = storage.records()
        @test length(files)==6
        @test files["bdd_used_r"]["shape"]==collect(shape)
        @test read!(joinpath(root,"bdd_used_r.bin"),similar(a))==a
        reader = Runner._bdd_area_store(root,shape;previous=true)
        fill!(reader(:fresh_n,2,1),0)
        @test reader(:fresh_n,2,1)==a[:,:,:,1,2]
        @test_throws ArgumentError reader(:n,1,1)
        write(joinpath(root,"bdd_fresh_n.bin"),UInt8(0))
        @test_throws ArgumentError reader(:fresh_n,2,1)
        @test_throws ArgumentError storage.records()
    end
end

@testset "Площадь. Подпись узлов и переход с центров" begin
    mktempdir() do root
        t = Dict{String,Any}(k=>Dict() for k in ("identities","source_identity","versions",
            "bdd_layout","bdd_applied","passport"))
        t["schema"] = Runner._BDD_CAUSAL_SCHEMA
        t["input_sha256"] = repeat("a",64)
        t["restart_sha256"] = repeat("b",64)
        t["previous_sha256"] = repeat("c",64)
        t["mode_endian"] = "little"
        t["process"] = "completed"
        t["physical_validation"] = "pending"
        t["configuration"] = Dict("cells"=>[2,1],"rank"=>2,"rings"=>2)
        t["rule"] = Dict("length"=>3)
        t["causal"] = Dict("mode"=>"neutral","subdivisions"=>2,"interpolation"=>"hermite5","area_order"=>2)
        nodes = Runner.LinkedCore.linked_bdd_causal_nodes(2)
        t["nodes"] = Runner._equilibrium_plain(nodes)
        expected = deepcopy(t)
        expected["causal"]["mode"] = "free"
        previous = deepcopy(t)
        delete!(previous["causal"],"area_order")
        delete!(previous,"nodes")
        @test Runner._bdd_area_previous(previous,t)==0
        @test_throws ArgumentError Runner._bdd_area_previous(previous,expected)
        @test_throws ArgumentError Runner._bdd_area_previous(t,previous)
        storage = Runner._bdd_area_store(root,(2,2,3,2,4))
        for name in Runner._BDD_AREA_NAMES, j in 1:4
            storage.put(name,j,0,fill(ComplexF64(j),2,2,3,2))
        end
        a = zeros(3,2)
        state = (;used=(;U=zeros(3)),fresh=(;U=[-1.,0.,1.],mu=-.4),used_mu=-.4,
            data=(;T=a,D=a,I=a,FA=a),rule=(;length=3),metrics=(;I=1.),nodes)
        Runner._bdd_causal_save!(t,root,state,storage)
        Runner._equilibrium_publish(root,t)
        s = Runner._bdd_causal_restart(root,expected)
        @test s.order==2 && s.mu==-.4 && s.U==[-1.,0.,1.]
        @test s.get(:fresh_n,2,1)==fill(ComplexF64(2),2,2,3)
        expected["causal"]["area_order"] = 4
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        expected["causal"]["area_order"] = 2
        expected["nodes"][1]["weight"] += .001
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        expected["nodes"] = deepcopy(t["nodes"])
        t["nodes"][1]["phase"] += .001
        Runner._equilibrium_publish(root,t)
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        t["nodes"] = deepcopy(expected["nodes"])
        Runner._equilibrium_publish(root,t)
        open(joinpath(root,"bdd_fresh_p.bin"),"r+") do io
            seekend(io)
            skip(io,-1)
            write(io,0xff)
        end
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
    end
end
end
