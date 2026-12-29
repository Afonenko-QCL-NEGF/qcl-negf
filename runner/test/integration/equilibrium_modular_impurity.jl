module ModularImpurityTests
using Test, TOML
import QCLNEGFRunner as R
include("../support/modular_s.jl")
const S = EquilibriumModularSTests

function exercise(root)
    S.fixture(root)
    check(id;kw...) = R.run_modular(S.card(root,"probe",id;kw...),joinpath(root,"unused");check=true)
    for id in ("S1","S3","M6","S3IIAngle","M6IIAngle")
        @test_throws ArgumentError check(id;impurity_pair_order=24)
    end
    for id in ("S3IIArea","S3IIPairs","M6IIArea","M6IIPairs")
        @test_throws ArgumentError check(id;impurity_angular_order=64)
        @test_throws ArgumentError check(id;impurity_pair_order=24.0)
        @test_throws ArgumentError check(id;impurity_pair_order=129)
        @test_throws ArgumentError check(id;representation="wannier_5")
    end
    for base in ("S3","M6")
        @test check(base*"IIAngle")["model"]["impurity_angular_order"]==64
        @test check(base*"IIArea")["model"]["impurity_pair_order"]==24
        @test_throws ArgumentError check(base*"IIAngle";impurity_angular_order=true)
        @test_throws ArgumentError check(base*"IIAngle";impurity_angular_order=1)
        @test_throws ArgumentError check(base*"IIArea";impurity_pair_order=24,impurity_angular_order=64)
    end
    @test_throws ArgumentError check("M6IIPairs";representation="bdd_coordinates")
    reports = Dict{String,Any}()
    for base in ("S3","M6"), method in ("","IIAngle","IIArea","IIPairs")
        id = base*method
        kw = isempty(method) ? (;) : method=="IIAngle" ? (;impurity_angular_order=48) : (;impurity_pair_order=32)
        input = S.card(root,id,id;shift=1,kw...)
        path = joinpath(root,"out_"*id)
        t = R.run_modular(input,path)
        reports[id] = t
        @test t["passport"]["error_nm"]<=t["passport"]["tolerance_nm"]
        @test t["model"]["id"]==id
        d = t["discretization"]
        @test all(k->d["groups"][k]==t["kernel_witness"][k]["group"],("acoustic","LO","impurity"))
        @test d["impurity"]["rule"]==(isempty(method) ? "node" : method=="IIAngle" ? "gauss_angle" : "cell_pair")
        @test d["impurity"]["order"]==(isempty(method) ? 8 : method=="IIAngle" ? 48 : 32)
        for key in ("LO","acoustic")
            @test t["kernel_witness"][key]==reports[base]["kernel_witness"][key]
        end
        for key in ("used_n","used_p","used_U","G","L","P","profile","current","fresh_U")
            @test t["mode_files"][key]==reports[base]["mode_files"][key]
        end
        S.covariance(path,t,"LO",base=="M6" ? 2 : 1)
        S.covariance(path,t,"impurity",method=="IIPairs" ? 2 : 1)
        if method=="IIPairs"
            @test t["model"]["groups"]==(base=="M6" ? "two_lo_impurity_rings" : "impurity_rings")
            @test t["model"]["impurity_pair_order"]==32
            @test all(k->t["mode_files"][k]!=reports[base*"IIArea"]["mode_files"][k],("fresh_n","fresh_p"))
            for bad in (S.card(root,"changed",id;shift=1,impurity_pair_order=24),
                        S.card(root,"grouped",base*"IIArea";shift=1,kw...))
                @test_throws ArgumentError R.run_modular(bad,joinpath(root,"unused");check=true,restart=path)
            end
            again = R.run_modular(input,joinpath(root,"again_"*id);restart=path,from=:used)
            @test t["kernel_witness"]==again["kernel_witness"] && t["mode_files"]==again["mode_files"]
            @test t["metrics"]==again["metrics"]
            continued = R.run_modular(input,joinpath(root,"continued_"*id);restart=path,from=:fresh)
            @test all(k->continued["mode_files"]["used_"*k]==t["mode_files"]["fresh_"*k],("n","p","U"))
            S.reject(x->R.run_modular(input,joinpath(root,"unused");check=true,restart=x),path,t) do u
                u["kernel_witness"]["impurity"]["group"] = [1,1]
            end
            S.reject(x->R.run_modular(input,joinpath(root,"unused");check=true,restart=x),path,t) do u
                u["kernel_witness"]["LO"]["group"] = base=="M6" ? [1,1] : [1,2]
            end
        end
    end
    # При двух радиусах и две группы LO, и все пары II дают [1,2].
    # Нечётное число радиусов различает эти варианты и проверяет границу групп.
    model = R._modular_model(Dict("model"=>"M6IIPairs"))
    @test R._modular_expected_groups(model,"LO",5)==[1,1,2,2,2]
    @test R._modular_expected_groups(model,"impurity",5)==[1,2,3,4,5]
    @test R._modular_expected_groups(model,"acoustic",5)==ones(Int,5)
    m10 = R._modular_model(Dict("model"=>"M10"))
    @test R._modular_expected_groups(m10,"alloy",5)==ones(Int,5)
    @test R._modular_expected_groups(m10,"IFR",5)==collect(1:5)

    # Проверка фазовой ветви на настоящих ядрах. Отдельно подменяем только
    # метки при согласованном SHA-256 изменённой сводки.
    card = S.card(root,"phase","M6IIPairs";save_free=true,offgrid=3,la_sampling="resolved")
    options = (;nodes=[-.25,.25],weights=[.5,.5],phase_la=:overlap)
    path = joinpath(root,"phase_saved")
    saved = R.run_modular_phases(card,path;options...)
    @test saved["kernel_witness"]["LO"]["shifts"]==[8*3*2]
    @test saved["kernel_witness"]["acoustic"]["shifts"][2]==1
    summary = joinpath(path,"summary.toml")
    resume() = R.run_modular_phases(card,joinpath(root,"unused");options...,
        restart=(path,S.digest(summary)),check=true)
    @test resume()["model"]==saved["model"]
    altered = TOML.parsefile(summary)
    altered["kernel_witness"]["impurity"]["group"] = [1,1]
    open(io->TOML.print(io,altered),summary,"w")
    @test_throws ArgumentError resume()
    @test !ispath(joinpath(root,"unused"))
end

@testset "Раздельная квадратура и группы II, подмена модели и рестарт" begin
    mktempdir(exercise)
end
end
