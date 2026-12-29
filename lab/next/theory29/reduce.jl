# На входе только таблицы b×b и фазовые интегралы для двух линий.
using TOML, LinearAlgebra
include(ARGS[1])
using .PhaseExchangeProbe
BLAS.set_num_threads(1)
doc = TOML.parsefile(ARGS[2])
b = length(doc["L"])
r = zeros(b,b,2,2)
for (i,a) in enumerate("LP"), (j,c) in enumerate("LP")
    r[:,:,i,j] .= stack(doc[string(a,c)];dims=1)
end
v = PhaseExchangeProbe.reduce_exchange(doc["L"],doc["P"],r)
TOML.print(Dict(String(k)=>x for (k,x) in pairs(v));sorted=true)
