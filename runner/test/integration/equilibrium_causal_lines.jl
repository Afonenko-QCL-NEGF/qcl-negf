module EquilibriumCausalLinesTests
using Test, LinearAlgebra
import QCLNEGFRunner as Runner
const L = Runner.LinkedCore

@testset "Чтение Γ по парам и отклонение повреждённого кольца" begin
    mktempdir() do dir
        path = joinpath(dir,"width.bin")
        r = 4
        rule = (;length=3,y=0.25)
        for (q,refine) in ((24,true),(48,false))
            N = rule.length*q
            W = zeros(ComplexF64,r,r,N)
            for e in 1:N
                x = [sin(i*e)+im*cos(i+e) for i in 1:r]
                W[:,:,e] = x*x'+I
            end
            packed = similar(W,Float64)
            L.linked_bdd_pack!(packed,W)
            write(path,packed)
            digest = Runner._linked_file_digest(path)
            source = Runner._bdd_width_source(path,r,N,digest)
            pairs = [(i,j) for j in 1:r for i in 1:j]
            direct = [W[i,j,t] for t in 1:N, (i,j) in pairs]
            readback = similar(direct)
            source.read!(readback,1:N,eachindex(pairs))
            @test isequal(readback,direct)
            take(row) = (row.shift,first(row.columns))=>copy.((row.width,row.R,row.H,row.Hji))
            a,b = Dict(),Dict()
            fit = Runner._bdd_width_lines(x->push!(a,take(x)),path,digest,r,rule,q;refine)
            ref = L.linked_bdd_width_lines(x->push!(b,take(x)),W,q*rule.y;refine)
            @test !isempty(a) && isequal(a,b) && isequal(fit.factors,ref.factors)
            @test_throws ArgumentError Runner._bdd_width_lines(identity,path,digest,r,rule,q;refine=!refine)
            @test_throws ArgumentError Runner._bdd_width_source(path,r,N+1,digest)
            packed[1] += 1
            write(path,packed)
            @test_throws ArgumentError Runner._bdd_width_source(path,r,N,digest)
        end
    end
end
end
