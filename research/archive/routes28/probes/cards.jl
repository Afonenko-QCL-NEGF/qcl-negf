import QCLNEGFRunner as R
using TOML, Test
include(abspath("runner/examples/13_v843_phase_inputs.jl"))
mktempdir() do root
    V843PhaseInputs.inputs("examples/v843-spectrum/phases-140K.toml",joinpath(root,"cards");
        models=("M6",),preview=true,points=[0])
    path = joinpath(root,"cards/M6/examples/v843-spectrum/Z.toml")
    d = TOML.parsefile(path)
    function check_card(flag;extra=Dict())
        c = joinpath(dirname(path), "variant.toml")
        open(io->TOML.print(io,merge(d,Dict("accelerator"=>flag),extra)),c,"w")
        r = R._modular_request(c;phase_card=true)
        rule = R._modular_phase_settings(r.r)
        println((;r.model.id,r.iteration.accelerator,rule.nodes,rule.degree,rule.transfer))
        return r,rule
    end
    r1,s1 = check_card("none")
    r2,s2 = check_card("diagonal")
    @test s1==s2 && r1.model==r2.model && r1.options==r2.options
    @test r1.iteration.accelerator===:none && r2.iteration.accelerator===:diagonal
    @test merge(r1.iteration,(;accelerator=:diagonal))==r2.iteration
    println("Одинаковые параметры оператора и настройки фаз для двух accelerator")
    @test_throws ArgumentError R.run_modular_phase_card(begin
        c = joinpath(dirname(path),"adaptive.toml")
        open(io->TOML.print(io,merge(d,Dict("quadrature"=>"adaptive"))),c,"w")
        c
    end,joinpath(root,"check");check=true)
    println("Объединение с adaptive отклонено")
end
