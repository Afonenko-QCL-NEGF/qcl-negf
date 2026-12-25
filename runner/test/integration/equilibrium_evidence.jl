module EquilibriumEvidenceTests
using Test, TOML, SHA
import QCLNEGFRunner as R

@testset "Публикация промежуточных входов только для полного участка" begin
    mktempdir() do root
        state=(;r=ones(ComplexF64,2,2,3,1),n=zeros(ComplexF64,2,2,3,1),
            p=zeros(ComplexF64,2,2,3,1),h=zeros(ComplexF64,2,2,3,1),U=[1.,2.])
        state=(;used=state,fresh=state,data=(;G=state.r,Y=state.h,L=state.n,P=state.r))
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
        @test index["schema"]=="qcl-bdd-free/v3"
        @test index["files"]["bdd_free_3_green_G"]["sha256"]==index["files"]["bdd_free_2_fresh_r"]["sha256"]
        @test index["files"]["bdd_free_2_green_P"]["sha256"]!=index["files"]["bdd_free_2_p"]["sha256"]
        @test length(Set(lowercase.(readdir(out))))==19
        for (name,file) in index["files"]
            @test bytes2hex(open(sha256,joinpath(out,name*".bin")))==file["sha256"]
        end
        for (schema,n) in (("qcl-bdd-free/v1",5),("qcl-bdd-free/v2",18),("qcl-bdd-free/v3",18))
            names=R._bdd_free_names(schema,[2,3])
            @test length(names)==n
            @test length(Set(lowercase.(collect(names))))==n-(schema=="qcl-bdd-free/v2")
        end
        @test_throws ArgumentError R._bdd_free_names("qcl-bdd-free/v4",[2,3])
        @test index["summary_sha256"]==bytes2hex(open(sha256,joinpath(root,"summary.toml")))
        @test index["files"]["bdd_free_2_n"]["shape"]==[2,2,3,1]
        @test !isfile(joinpath(out,"bdd_free_3_n.bin"))
    end
end

@testset "Чтение входов free на старых и новых именах" begin
    for version in 1:3
        mktempdir() do directory
            root = mkdir(joinpath(directory,"primary"))
            folder = mkdir(root*"_free")
            schema = "qcl-bdd-free/v$version"
            history = [Dict("step"=>i,"mode"=>"free") for i in 2:3]
            t = Dict{String,Any}("matsubara"=>Dict("continuation"=>Dict("history"=>history)),
                                "input_sha256"=>repeat("a",64),"mode_files"=>Dict{String,Any}())
            spec = Dict{String,Any}()
            for k in R._BDD_STATE_KEYS
                x = k===:U ? [3.] : fill(ComplexF64(3),1,1,2,1)
                spec["bdd_prepared_$k"] = (eltype(x),size(x))
                t["mode_files"]["bdd_used_$k"] = R._equilibrium_binary(root,"bdd_used_$k",x)
            end
            R._equilibrium_publish(root,t)
            files = Dict{String,Any}()
            for name in R._bdd_free_names(schema,[2,3])
                # На томе без учёта регистра полная v2 недоступна.
                isfile(joinpath(folder,name*".bin")) && continue
                x = endswith(name,"_U") ? [2.] : fill(ComplexF64(2),1,1,2,1)
                files[name] = R._equilibrium_binary(folder,name,x)
            end
            index = Dict("schema"=>schema,"steps"=>[2,3],"files"=>files,
                         "input_sha256"=>t["input_sha256"],
                         "summary_sha256"=>R._linked_file_digest(joinpath(root,"summary.toml")))
            R._equilibrium_publish(folder,index,"index.toml")
            source = (;t,root,spec,diagnostic=false)
            if length(files)==17
                @test version==2
                @test_throws ArgumentError R._bdd_replay_input(nothing,source,:free,2)
            else
                for step in (2,3)
                    state = R._bdd_replay_input(nothing,source,:free,step)
                    @test all(==(step),state.p) && state.U==[step]
                end
                rm(joinpath(folder,"bdd_free_2_p.bin"))
                @test_throws ArgumentError R._bdd_replay_input(nothing,source,:free,2)
            end
        end
    end
end
end
