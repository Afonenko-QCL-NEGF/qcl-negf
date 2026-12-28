using Test
# Три исходных выражения. Числа задаются, проверяется только форма записи.
L=".build/next/QCLNEGF.jl/src/numerics/linked/"
R="runner/src/composition/"
lines(path,r)=join(readlines(path)[r],"\n")
include_string(@__MODULE__,lines(R*"equilibrium.jl",303:309))
phase,weight,profile,pair_error=.1,.2,[0.],0.
charge=profile
moments=(;current=[0.,0.],balance=(;field=0.))
data=(;residual=[0.])
powers=(;LO=0.,acoustic=0.)
collisions=powers
ref=include_string(@__MODULE__,"function refnode()\n"*lines(L*"modular_cell_collect.jl",16:17)*"\nend\nrefnode()")
diag=include_string(@__MODULE__,"function diagnode()\n"*lines(L*"modular_cell_diagonal_node.jl",139:140)*"\nend\ndiagnode()")
println("direct ",keys(ref))
println("diagonal ",keys(diag))
println("types equal ",typeof(ref)===typeof(diag))
record=_equilibrium_plain((;rows=[ref,diag]))
println("extra keys after Runner ",setdiff(keys(record["rows"][2]),keys(record["rows"][1])))
@test typeof(ref)!==typeof(diag)
@test haskey(record["rows"][2],"collisions") && !haskey(record["rows"][1],"collisions")
