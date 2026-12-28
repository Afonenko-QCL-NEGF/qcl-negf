"""Проверка допуска ночных карточек V843 без вычисления и чтения старых нулей."""
module CheckV843Routes
using TOML, Test
include("run.jl")
const V = V843Shift

# Сначала проверяем память и подпись основного шага без родителя.
# Сверка цепочки рестартов выполняется заново перед каждой подстановкой.
function plans(model, count, h)
    mktempdir() do root
        folder = V.V843PhaseInputs.inputs(abspath("examples/v843-spectrum/phases-140K.toml"),
            joinpath(root,"input"); models=[model],points=[0,h],preview=true,preview_midpoints=count)
        cards = joinpath(folder,model,"examples","v843-spectrum")
        index = TOML.parsefile(joinpath(cards,"index.toml"))["cards"]
        versions = V.R._bdd_versions()
        cap = parse(Int,ENV["QCL_SLOT_MEMORY_BYTES"])
        for label in ("Z", (h < 0 ? "m" : "p")*lpad(string(abs(h)),2,'0')*"-H")
            out = joinpath(root,label)
            t = V.R.run_modular_phase_card(joinpath(cards,label*".toml"),out;check=true)
            V.check(t,model,"aligned",index[label],versions,cap)
            @test !ispath(out)
            @test length(t["operator"]["rule"]["nodes"])==count
            @test t["request"]["phase_rule"]["transfer"]=="resolved"
            @test t["request"]["accelerator"]=="diagonal"
            @test get(t,"flux_steps",0)==(label!="Z" && h>0 ? 16 : 0)
            println("CHECK ",model," ",count," ",label," ",t["environment"]["required_memory_bytes"])
        end
    end
end
@testset "Подготовка V843 и применение Γ7 в планах" begin
    for model in ("S3","M6"), count in (2,3,4)
        plans(model,count,38)
    end
    for model in ("S3IIArea","S3IIPairs")
        plans(model,2,38)
    end
    plans("M8",2,-1)
end
end
