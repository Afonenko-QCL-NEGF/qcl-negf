module ModularImpurityTests
using Test, TOML
import QCLNEGFRunner as R
include("../support/modular_s.jl")
const S = EquilibriumModularSTests

function exercise(root)
    S.fixture(root)
    check(id;kw...) = R.run_modular(S.card(root,"probe",id;kw...),joinpath(root,"unused");check=true)
    for id in ("S1","S3","M6","S3IIAngle")
        @test_throws ArgumentError check(id;impurity_pair_order=24)
    end
    for id in ("S3IIArea","S3IIPairs")
        @test_throws ArgumentError check(id;impurity_angular_order=64)
        @test_throws ArgumentError check(id;impurity_pair_order=24.0)
        @test_throws ArgumentError check(id;impurity_pair_order=129)
        @test_throws ArgumentError check(id;representation="wannier_5")
    end
    @test check("S3IIAngle")["model"]["impurity_angular_order"]==64
    @test check("S3IIArea")["model"]["impurity_pair_order"]==24
    reports = Dict{String,Any}()
    for id in ("S3","S3IIAngle","S3IIArea","S3IIPairs")
        kw = id=="S3" ? (;) : id=="S3IIAngle" ? (;impurity_angular_order=48) : (;impurity_pair_order=32)
        input = S.card(root,id,id;shift=1,kw...)
        path = joinpath(root,"out_"*id)
        t = R.run_modular(input,path)
        reports[id] = t
        @test t["passport"]["error_nm"]<=t["passport"]["tolerance_nm"]
        @test t["model"]["id"]==id
        for key in ("LO","acoustic")
            @test t["kernel_witness"][key]==reports["S3"]["kernel_witness"][key]
        end
        for key in ("used_n","used_p","used_U","G","L","P","profile","current","fresh_U")
            @test t["mode_files"][key]==reports["S3"]["mode_files"][key]
        end
        S.covariance(path,t,"impurity",id=="S3IIPairs" ? 2 : 1)
        if id=="S3IIPairs"
            @test t["model"]["groups"]=="impurity_rings"
            @test t["model"]["impurity_pair_order"]==32
            @test all(k->t["mode_files"][k]!=reports["S3IIArea"]["mode_files"][k],("fresh_n","fresh_p"))
            for bad in (S.card(root,"changed","S3IIPairs";shift=1,impurity_pair_order=24),
                        S.card(root,"grouped","S3IIArea";shift=1,kw...))
                @test_throws ArgumentError R.run_modular(bad,joinpath(root,"unused");check=true,restart=path)
            end
            again = R.run_modular(input,joinpath(root,"again");restart=path,from=:used)
            @test t["kernel_witness"]==again["kernel_witness"] && t["mode_files"]==again["mode_files"]
            @test t["metrics"]==again["metrics"]
            continued = R.run_modular(input,joinpath(root,"continued");restart=path,from=:fresh)
            @test all(k->continued["mode_files"]["used_"*k]==t["mode_files"]["fresh_"*k],("n","p","U"))
            S.reject(x->R.run_modular(input,joinpath(root,"unused");check=true,restart=x),path,t) do u
                u["kernel_witness"]["impurity"]["group"] = [1,1]
            end
        end
    end
    @test !ispath(joinpath(root,"unused"))
end

@testset "Раздельная квадратура и группы II, подмена модели и рестарт" begin
    mktempdir(exercise)
end
end
