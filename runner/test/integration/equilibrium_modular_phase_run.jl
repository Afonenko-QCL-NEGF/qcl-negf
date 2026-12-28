module ModularPhaseRunTests
using Test, TOML
import QCLNEGFRunner as R
include("../support/modular_s.jl")
const S = EquilibriumModularSTests

function exercise(root)
    S.fixture(root)
    dir(k) = joinpath(root,k)
    point(k,h,n;kw...) = S.card(root,k,"S1";shift=h,free=n,offgrid=3,
        la_sampling="resolved",backend="band",dispersion="causal",accelerator="diagonal",
        check_pairs=true,history=0,save_free=true,kw...)
    run(card,k;kw...) = R.run_modular_phases(card,dir(k);nodes=[-.25,.25],weights=[.5,.5],kw...)
    parent(k) = (dir(k),S.digest(joinpath(dir(k),"summary.toml")))
    zero = point("zero",0,2;prepare="thermal",steps=2)
    field = point("field",1,1)
    @test_throws ArgumentError run(zero,"bad";check=true,weights=[.5,-.5])
    @test_throws ArgumentError run(field,"bad";check=true,exchange=.01)
    @test !ispath(dir("bad"))
    @test_throws ArgumentError run(point("bad_depth",0,1;history=1),"bad";check=true)
    mixed = point("mixed",0,2;prepare="thermal",steps=4,history=3)
    am = run(mixed,"AM")
    @test am["plan"]["history"]==am["storage"]["history"]==0
    @test am["phase_budget"]["history"]==am["request"]["history"]==3
    @test am["phase_budget"]["extra_bytes"]>run(zero,"plan";check=true)["phase_budget"]["extra_bytes"]
    @test length(last(am["preparation"])["mixing"]["coeff"])==3
    @test_throws ArgumentError run(zero,"bad";regularize=true,check=true)
    guarded = run(mixed,"AMg";regularize=true)
    @test guarded["history_policy"]=="retry_peak"
    @test guarded["method_usage"]["phase"]["regularization_checks"]==length(guarded["preparation"])
    @test guarded["method_usage"]["phase"]["regularized_steps"]==
        count(r->r["mixing"]["regularized"],guarded["preparation"])
    @test all(x->haskey(x["mixing"],"raw_peak"),guarded["preparation"])
    @test last(guarded["checks"])["files"]==last(am["checks"])["files"]
    realmix = run(mixed,"AMreal";regularize=true,real_history=true)
    @test realmix["history_storage"]=="real_diagonal"
    @test realmix["phase_budget"]["extra_bytes"]<am["phase_budget"]["extra_bytes"]
    for r in (am,realmix)
        budget = r["phase_budget"]
        @test r["environment"]["required_memory_bytes"]==max(budget["preparation_bytes"],budget["free_bytes"])
        @test budget["preparation_bytes"]>=r["storage"]["required_bytes"]+budget["extra_bytes"]
        @test budget["free_bytes"]>=r["storage"]["required_bytes"]+r["plan"]["la_sampling"]["extra_bytes"]
    end
    @test realmix["phase_budget"]["preparation_bytes"]<am["phase_budget"]["preparation_bytes"]
    @test realmix["phase_budget"]["free_bytes"]==am["phase_budget"]["free_bytes"]
    @test last(realmix["checks"])["profile"]≈last(guarded["checks"])["profile"] rtol=1e-10
    @test_throws ArgumentError run(zero,"bad";real_history=true,check=true)
    reduced = run(zero,"reduced";reduce_la=true)
    @test reduced["preparation_scatter"]=="sum_common_la"
    @test_throws ArgumentError run(field,"bad";reduce_la=true,check=true)
    replay = run(point("mixed_r",0,1;history=3),"AMr";restart=parent("AM"),from=:used)
    @test iszero(replay["phase_budget"]["history"])
    @test replay["method_usage"]["history_depth"]==3
    @test replay["method_usage"]["history_steps"]==0
    @test replay["method_usage"]["phase"]["operator_counts"]=="no_preparation"
    @test only(replay["checks"])["files"]==last(am["checks"])["files"]
    smooth = run(mixed,"smooth";degree=7)
    @test smooth["operator"]["rule"]["gamma_degree"]==7
    @test_throws ArgumentError run(field,"bad";restart=parent("smooth"),degree=3,check=true)
    @test_throws ArgumentError run(field,"bad";restart=parent("smooth"),check=true)
    @test_throws ArgumentError run(field,"bad";nodes=[-.2,.2],degree=3,check=true)
    repeated = run(point("smooth_r",0,1;history=3),"smooth_r";restart=parent("smooth"),from=:used,degree=7)
    @test only(repeated["checks"])["files"]==last(smooth["checks"])["files"]
    z = run(zero,"Z")
    @test last(reduced["checks"])["profile"]≈last(z["checks"])["profile"] rtol=1e-12
    bytes = sum(filesize(joinpath(d,f)) for (d,_,files) in walkdir(dir("Z")) for f in files)
    @test 0 < bytes <= z["environment"]["required_disk_bytes"]
    plan = z["plan"]
    @test R._modular_base_disk(plan,2,2,true) >= R._modular_base_disk(plan,2,2,true;
        full_matrices=false)+2*R._modular_record_bytes(plan)
    @test length(z["checks"])==2 && !z["full_mass_verified"]
    @test z["diagnostic_only"] && z["physical_validation"]=="pending"
    @test z["passport"]["error_nm"]<=z["passport"]["tolerance_nm"]
    @test_throws ArgumentError run(field,"bad";restart=(dir("Z"),"0"^64))
    @test_throws ArgumentError run(field,"bad";restart=parent("Z"),from=:used)
    @test_throws ArgumentError run(field,"bad";restart=parent("Z"),check=true,nodes=[-.2,.2])
    f = run(field,"F";restart=parent("Z"))
    files(r) = last(r["checks"])["files"]
    @test all(k->files(f)["used_"*k]==files(z)["fresh_"*k],("n","p","U"))
    @test_throws ArgumentError run(zero,"bad";phase_la=:unknown,check=true)
    @test_throws ArgumentError run(zero,"bad";phase_la=:overlap,transfer=:mean,check=true)
    @test_throws ArgumentError run(zero,"bad";phase_la=:overlap,nodes=[-.23,.25],check=true)
    @test_throws ArgumentError run(field,"bad";restart=parent("Z"),phase_la=:overlap,check=true)
    ov = run(zero,"OV";phase_la=:overlap)
    rule = ov["operator"]["rule"]
    @test rule["phase_la"]=="overlap_v1" && rule["variant_id"]=="S1+LA-overlap-v1"
    @test rule["phase_la_plan"]["step"]==ov["axes"]["step"]/2
    @test ov["kernel_witness"]["LO"]["shifts"]==2z["kernel_witness"]["LO"]["shifts"]
    @test ov["kernel_witness"]["acoustic"]["shifts"][2]==1
    @test ov["kernel_witness"]["acoustic"]!=z["kernel_witness"]["acoustic"]
    @test_throws ArgumentError run(field,"bad";restart=parent("OV"),check=true)
    of = run(field,"OF";restart=parent("OV"),phase_la=:overlap)
    @test files(of)["used_n"]==files(ov)["fresh_n"]
    ore = run(field,"ORE";restart=parent("OF"),phase_la=:overlap,from=:used)
    @test files(ore)==files(of)
    @test_throws ArgumentError run(field,"bad";restart=parent("OF"),phase_la=:overlap,
        from=:used,grouped_free_la=true,check=true)
    og = run(zero,"OG";phase_la=:overlap,grouped_free_la=true)
    @test og["operator"]["grouped_free_la"]===true
    @test last(og["checks"])["profile"]≈last(ov["checks"])["profile"] rtol=2e-12
    ogf = run(field,"OGF";phase_la=:overlap,grouped_free_la=true,restart=parent("OG"))
    ogr = run(field,"OGR";phase_la=:overlap,grouped_free_la=true,restart=parent("OGF"),from=:used)
    @test files(ogf)==files(ogr)
    h = run(field,"H";restart=parent("F"),from=:used)
    c = run(field,"C";restart=parent("F"),from=:used,exchange=.01)
    balanced = point("balanced",1,1;prepare="transfer",steps=4,history=2)
    @test_throws ArgumentError run(zero,"bad";flux_steps=1,check=true)
    @test_throws ArgumentError run(balanced,"bad";flux_steps=4,check=true)
    b = run(balanced,"B";restart=parent("C"),from=:used,flux_steps=2,regularize=true)
    ob = run(balanced,"OB";restart=parent("OF"),from=:used,phase_la=:overlap,flux_steps=2,
        regularize=true,real_history=true,reduce_la=true)
    @test ob["flux_steps"]==2
    @test ob["method_usage"]["flux_steps"]==2
    @test ob["method_usage"]["blend_steps"]==length(ob["preparation"])-2
    @test ob["method_usage"]["phase"]["common_la_calls"]==length(ob["preparation"])
    @test haskey(ob["preparation"][2]["metrics"],"flux_peak")
    @test abs(last(ob["preparation"])["metrics"]["after"]-1.)<=1e-10
    @test b["flux_steps"]==2
    @test haskey(b["preparation"][2]["metrics"],"flux_peak")
    @test !haskey(b["preparation"][3]["metrics"],"flux_peak")
    br = run(field,"Br";restart=parent("B"),from=:used)
    @test files(b)==files(br) && !haskey(br,"flux_steps")
    b2 = run(field,"B2";restart=parent("B"),from=:fresh)
    repeat_card = point("repeat",1,2)
    refs = [(parent(k)...,1) for k in ("B","B2")]
    proof = run(repeat_card,"Br2";restart=parent("B"),from=:used,replay=refs)
    @test proof["schema"]=="qcl-modular-phase-replay/v1"
    @test parent("B")[2]!=parent("B2")[2]
    @test proof["previous_sha256"]==parent("B")[2]
    @test TOML.parsefile(joinpath(dir("Br2"),"summary.toml"))["previous_sha256"]==parent("B")[2]
    @test [r["summary_sha256"] for r in proof["replay"]]==[r[2] for r in refs]
    @test !ispath(joinpath(dir("Br2"),"step_1"))
    @test [step["files"] for step in proof["checks"]]==[files(b),files(b2)]
    @test proof["environment"]["required_disk_bytes"] <
        run(repeat_card,"other";restart=parent("B"),from=:used,check=true)["environment"]["required_disk_bytes"]
    @test_throws ArgumentError run(field,"bad";restart=parent("Br2"),from=:used,check=true)
    @test_throws ArgumentError run(repeat_card,"bad";restart=parent("B"),from=:used,replay=reverse(refs),check=true)
    @test_throws ArgumentError run(repeat_card,"bad";restart=parent("B"),replay=refs,check=true)
    @test_throws ArgumentError run(balanced,"bad";restart=parent("B"),from=:used,replay=refs,check=true)
    @test files(h)==files(f) && files(h)["used_U"]==files(c)["used_U"]
    @test all(k->files(h)[k]!=files(c)[k],("used_n","used_p"))
    @test_throws ArgumentError run(field,"bad";restart=parent("C"),from=:used,exchange=.01)
    for k in ("n","p","U")
        file = joinpath(dir("F"),"step_1","used_"*k*".bin")
        data = read(file)
        write(file,data[2:end])
        @test_throws ArgumentError run(field,"bad";restart=parent("F"),from=:used,check=true)
        @test_throws ArgumentError run(field,"bad";restart=parent("F"),from=:used)
        @test !ispath(dir("bad"))
        data[1] ⊻= 0x01
        write(file,data)
        @test_throws ArgumentError run(field,"bad";restart=parent("F"),from=:used)
        data[1] ⊻= 0x01
        write(file,data)
    end
    @test !ispath(dir("bad"))
end

@testset "Общая мера внутри ячейки, связь с родителем и восстановление обеих линий" begin
    mktempdir(exercise)
end
end
