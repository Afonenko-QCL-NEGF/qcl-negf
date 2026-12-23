module EquilibriumCausalBatchesTests
using Test, LinearAlgebra
import QCLNEGFRunner as R
const L = R.LinkedCore

@testset "Пакеты 24→48 и 48→48 с независимым чтением Γ" begin
    mktempdir() do directory
        rule = (;first=-5,length=12,pad=2,step=.01,phase=.5,y=.7,cut=-.04,tau=.1)
        n = rule.length
        r,nk = 2,2
        kT,mu = .25,.1
        function readblock(name,j,k)
            A = zeros(ComplexF64,r,r,n)
            for e in 1:n
                a = 1+0.001*(k+j+e)
                A[:,:,e] .= (name==:fresh_n ? a : 2a).*[1.0 .1im; -.1im 1.0]
            end
            return A
        end
        prior = (;get=readblock,mu)
        anchors = String[]
        for k in 1:nk
            W = R._bdd_gamma_ring(readblock,r,n,24,k)
            rec = R._equilibrium_binary(directory,"gamma-24-$k",W)
            push!(anchors,rec["sha256"])
        end
        function onepass(batch,refine;scratch=nothing)
            axes = (;r,n,nk,batch,workers=1,block=2)
            params = (;rule,kT,mu,refine)
            hashes = R._bdd_batch_hashes((r,r,n,nk,48))
            storage = R._bdd_batch_store(directory,prior,axes,params,hashes,anchors;scratch)
            @test_throws ArgumentError storage.get(:h,2,0)
            for j in 1:48
                x = storage.get(:n,j,0)
                y = storage.get(:p,j,0)
                @test all(isfinite,x) && all(isfinite,y) && x==storage.get(:n,j,0)
                if !refine
                    @test x[:,:,:,1]==readblock(:fresh_n,j,1)
                    @test y[:,:,:,2]==readblock(:fresh_p,j,2)
                end
                @test all(isfinite,storage.get(:h,j,0)) && all(isfinite,storage.get(:r,j,0))
                storage.put(:fresh_n,j,0,x)
                storage.put(:fresh_p,j,0,y)
            end
            return hashes.finish()
        end
        @test onepass(48,true)==onepass(13,true)
        @test onepass(48,false)==onepass(13,false)
        mktemp(directory) do _,io
            for refine in (false,true)
                @test onepass(13,refine;scratch=io)==onepass(13,refine)
                @test filesize(io)==40r^2*n*nk*9
            end
            axes=(;r,n,nk,batch=1,workers=1,block=2)
            hashes=R._bdd_batch_hashes((r,r,n,nk,48);inputs_only=true)
            incomplete=R._bdd_disk_batch(io,axes,hashes,(f,x)->nothing)
            @test_throws ArgumentError incomplete.get(:n,1,0)
            params=(;rule,kT,mu,refine=false)
            store=R._bdd_batch_store(directory,prior,axes,params,hashes,anchors;scratch=io)
            @test_throws ArgumentError store.get(:n,0,0)
            store.get(:n,1,0)
            @test_throws ArgumentError store.get(:n,2,0)
            seekstart(io)
            b=read(io,UInt8)
            seekstart(io)
            write(io,xor(b,0x01))
            flush(io)
            @test_throws ArgumentError store.get(:n,1,0)
        end
        reverse!(anchors)
        @test_throws ArgumentError onepass(48,true)
        h = R._bdd_batch_hashes((r,r,n,nk,48))
        @test_throws ArgumentError h.finish()
    end
end
end
