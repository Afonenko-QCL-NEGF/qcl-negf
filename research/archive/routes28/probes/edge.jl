using QCLNEGF, LinearAlgebra
import QCLNEGF.LinkedTransport as LT
BLAS.set_num_threads(1)
println(VERSION," ",pathof(QCLNEGF))
for i in (2,3)
 h=2.0^-50
 E=[0.,h,i*h]
 w=[h/2,i*h/2,(i-1)*h/2]
 g=reshape([0.,0.,1.],3,1,1,1)
 a=direct_hilbert_transform(g,E,w)
 b,r=fft_hilbert_transform(g,E,w;return_roundoff=true)
 println((;i,direct=a[2],fft=b[2],padding=r))
 @assert isapprox(b[2],(i-1)*a[2])
end
E=collect(0.:0.25:1.)
X=reshape([0.,0.,0.,0.,1.],5,1,1,1)
old=0.25
new=old+2.0^-48
a=build_shift_plan(E,old)
b=build_shift_plan(E,new)
c=build_shift_matrix(E,new)
cmp=isapprox(a.δ,new;rtol=256eps(Float64),atol=0.)
vals=map(t->apply_energy_shift(t,X)[4],(a,b,c))
println((;old,new,cmp,vals))
@assert cmp && vals == (1.,0.,0.)
for δ in (0.25,2.0^-52)
 d=[0.,0.,1.,1+δ,1/8,16.]
 B=Matrix(SymTridiagonal(d,ones(5)))
 H=SymTridiagonal(-d,-ones(5))
 Z=zeros(ComplexF64,2,2,3)
 ops=LT._ModularBandCoordinates(0.,(;diag=fill(I,3)),H,Z,Z,Z,2,true)
 chosen=LT._modular_band_selected(ops)
 residual=LT._modular_band_residual(ops,chosen)
 g44=chosen.diag[2].b[2,2]
 exact=inv(Rational{BigInt}.(B))
 seam=g44+chosen.lower[2].b[1,2]/8+chosen.lower[2].b[2,2]
 err=abs(g44-Float64(exact[4,4]))
 println((;δ,condition=cond(B),residual,seam,g44,direct=inv(B)[4,4],target=Float64(exact[4,4]),err))
 @assert residual<1e-8 && (δ==.25 ? err<1e-12 : err>.06)
end
