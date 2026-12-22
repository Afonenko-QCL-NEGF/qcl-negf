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
end
