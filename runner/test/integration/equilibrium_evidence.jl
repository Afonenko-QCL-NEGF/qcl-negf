module EquilibriumEvidenceTests
using Test, TOML, SHA
import QCLNEGFRunner as R

@testset "Публикация промежуточных входов только для полного участка" begin
    mktempdir() do root
        state=(;r=ones(ComplexF64,2,2,3,1),n=zeros(ComplexF64,2,2,3,1),
            p=zeros(ComplexF64,2,2,3,1),h=zeros(ComplexF64,2,2,3,1),U=[1.,2.])
        state=(;used=state,fresh=state,data=(;G=state.r,Y=state.h,L=state.n,P=state.p))
        history=[Dict("step"=>i,"mode"=>i==1 ? "replay" : "free") for i in 1:3]
        report=Dict("matsubara"=>Dict("continuation"=>Dict("history"=>history)),
            "input_sha256"=>repeat("1",64))
        R._equilibrium_publish(root,report)
        out=joinpath(root,"replay_free")
        obs=R._BDDEvidence(identity,out,Int[],Dict{String,Any}())
        R._bdd_capture!(obs,2,state,false)
        @test_throws ErrorException R._bdd_capture!(obs,4,state,true)
        @test_throws ErrorException R._bdd_publish_capture(obs,root,report)
        @test !isfile(joinpath(out,"index.toml"))
        R._bdd_capture!(obs,3,state,true)
        R._bdd_publish_capture(obs,root,report)
        index=TOML.parsefile(joinpath(out,"index.toml"))
        @test index["steps"]==[2,3] && length(index["files"])==18
        @test index["schema"]=="qcl-bdd-free/v2"
        @test index["files"]["bdd_free_3_G"]["sha256"]==index["files"]["bdd_free_2_fresh_r"]["sha256"]
        @test index["summary_sha256"]==bytes2hex(open(sha256,joinpath(root,"summary.toml")))
        @test index["files"]["bdd_free_2_n"]["shape"]==[2,2,3,1]
        @test !isfile(joinpath(out,"bdd_free_3_n.bin"))
    end
end
end
