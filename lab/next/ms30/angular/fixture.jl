# Синтетическая пара. Для теста достаточно одного элемента по z.
using Unitful, TOML
include("probe.jl")

let p=(;Ξ=8u"eV",ρ_m=5300u"kg/m^3",v_s=5240u"m/s",Tᴸ=140u"K"),
    s=(;L₀_m=1e-8,E₀_J=1.602176634e-20),
    g=(;x=[.05],wˣ=[.1],κ=[.2,3.],wᵏ=[1.,2.])
    fine = (;nz=1,nk=2,wk=g.wᵏ,step=36.7/6912/100,ne=5000)
    a, _ = AngularProbe.shells((;p,s,g),fine,2,16,16)
    b, opened = AngularProbe.shells((;p,s,g),fine,1,16,16)
    @assert size(a.covariance) == (1,1,16,3) && any(>(0),a.covariance)
    @assert any(>(0),opened)
    AngularProbe.publish(only(ARGS), Dict("raw"=>vec(a.covariance),
        "mean"=>vec(b.covariance), "opened"=>opened))
end
