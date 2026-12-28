using QCLNEGF, Test
import QCLNEGF.LinkedTransport as LT
mid = [-.25,.25]
gauss = [-.5/sqrt(3.),.5/sqrt(3.)]
w = [.5,.5]
@test LT._modular_continuous_axes(21,mid,w,7) === true
@test LT._modular_continuous_axes(21,gauss,w,0) === nothing
@test_throws ArgumentError LT._modular_continuous_axes(21,gauss,w,7)
println("Равномерные середины и степень 7 совместимы. Гаусс-2 проходит при степени 0 и отклоняется при 7.")
for id in (:S3,:M6,:M8,:S3IIArea,:S3IIPairs,:M10)
    model = LT.linked_modular_model(id)
    choice = LT._modular_choice(model,4)
    (;lo_groups,other_groups)=choice.options
    ii=get(choice.options,:impurity_groups,other_groups)
    println((;id,phase_diagonal=LT._modular_diagonal_profile(model),lo_groups,other_groups,ii))
    @test lo_groups == (id===:M10 ? 4 : id in (:M6,:M8) ? 2 : 1)
    @test ii == (id in (:S3IIPairs,:M10) ? 4 : 1)
end
