using Test, QCLNEGF
import QCLNEGF.LinkedTransport as LT
import QCLNEGF.QCLNumerics as N
function fill_at(A,energies,kT)
    mu,number=LT._thermal_number(energies,vec(sum(A;dims=1)),kT,1.)
    L,P = copy(A),zero(A)
    LT._modular_reoccupy!((;ne=length(energies),nk=1,en=energies,kT),L,P,mu)
    @test isapprox(sum(L),number;atol=1.e-14)
    return (;mu,number,profile=vec(sum(L;dims=2)))
end
for A in ([.9 .1;.1 .9], [.5 .5;.5 .5])
    for a in (1.,.004)
        nodes=fill_at(A,[-a,a],1.)
        central=fill_at(sum(A;dims=2),[0.],1.)
        diff=maximum(abs,nodes.profile-central.profile)
        println((;a,nodes,central,diff))
        @test abs(nodes.mu-central.mu) < 1e-14
        @test abs(nodes.number-central.number) < 1.e-14
        @test A[1,1]>.8 ? diff>0 : diff<1e-14
    end
end
v=[-1. 0.;0. 2.]
w=[N._negative_part(v;floor=f) for f in (1e-14,1.,1.e5)]
println((;floor_result=w))
@test allequal(w) && minimum(w)>0.
