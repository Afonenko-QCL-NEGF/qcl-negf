using QCLNEGF, Test
import QCLNEGF.LinkedTransport as LT
# Синтетическая скалярная пара с nP=pL. Вес родительской ячейки равен 1.
function sample(t,slope)
    f = .5 - .8t
    g = 1 - slope*t
    m(x) = fill(x,1,1,1,1)
    source = (;n=m(g*f),p=m(g*(1-f)))
    data = (;L=m(f),P=m(1-f),face_current=zeros(2,1,1),collision=nothing)
    return (;source,data)
end
function measured(t,src,width)
    op=(;nz=1,ne=1,nk=1,en=[.01+.002t],step=.002width,wk=[1.])
    units=(;spin=1.,current_scale=2π/.002,energy_scale_eV=1.)
    q=(;op,line=(;shift=0,voltage=0.),units)
    return LT._modular_moments(q,src.data,src.source,src.source).balance
end
function benchmark(order,slope,parts)
    xs,ws = order==2 ? ([-1.,1.]/(2sqrt(3)),[.5,.5]) : ([-sqrt(.6),0.,sqrt(.6)]/2,[5,8,5]/18)
    B0 = Bp = L0 = Lp = 0.
    for i in 1:parts
        width = 1/parts
        centre = (i-.5)*width-.5
        data = (;L=zeros(1,1,1,1),P=zeros(1,1,1,1),face_current=zeros(2,1,1),collision=nothing)
        source = (;n=zeros(1,1,1,1),p=zeros(1,1,1,1))
        rows = map(xs,ws) do x,weight
            t = centre+x*width
            z = sample(t,slope)
            LT._modular_cell_add!(source,z.source,weight)
            LT._modular_cell_add!(data,z.data,weight)
            (;weight,balance=measured(t,z,width),pair_error=0.,powers=(;test=0.))
        end
        a = measured(centre,(;source,data),width)
        b = LT._modular_cell_energy(rows,(:test,)).balance
        B0+=a.field_plus_used; Bp+=b.field_plus_used
        L0+=a.continuity_L1; Lp+=b.continuity_L1
    end
    println((;order,slope,parts,L0,Lp,B0,Bp))
    @test max(abs(Lp),abs(Bp)) < 1e-14
    @test isapprox(L0,slope*.8/12/parts^2;atol=1e-14)
    @test isapprox(B0,.01*L0;atol=1e-14)
end
for n in (2,3), slope in (1.5,0.), m in (1,2,8)
    benchmark(n,slope,m)
end
# Только полные шаблоны, внешние три интервала с каждой стороны исключены.
W=LT._modular_bernstein_matrix(7)
for y in (1 .+ ((1:21) .- 11).^2 ./ 100, [i==11 ? 1.0 : .001 for i in 1:21])
    C=LT._modular_bernstein_coeff!(zeros(20,8),y,W)
    linear = [i for i in 4:17 if isapprox(C[i,:],collect(range(y[i],y[i+1],length=8));atol=1.e-13)]
    negative = [i for i in 4:17 if minimum(W*y[i-3:i+4])<0.]
    println((;negative,linear))
    @test issubset(negative,linear)
    @test y[1]>1 ? isempty(linear) : !isempty(negative)
end
