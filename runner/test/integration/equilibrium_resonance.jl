module EquilibriumResonanceTests

using Test, TOML, LinearAlgebra
import QCLNEGFRunner as Runner
const LT = Runner.LinkedCore

@testset "Автоматический обход области и ограничение списка до выделения" begin
    shape = (7,7,752,4)
    all_cells = (;ring="all",j="all")
    block = (;ring=[2,3],j=[11,12])
    cells = Runner._bdd_probes([block],shape)
    @test [(c.k,c.j) for c in cells]==[(2,11),(2,12),(3,11),(3,12)]
    @test length(Runner._bdd_probes([all_cells],shape))==3008
    @test_throws ArgumentError Runner._bdd_probes([all_cells],shape;max_cells=3007)
    @test_throws ArgumentError Runner._bdd_probes([block,(;ring=3,j=12)],shape)
    @test_throws ArgumentError Runner._bdd_probes([(;ring=2,j=[2,1])],shape)
    @test_throws ArgumentError Runner._bdd_probes([(;ring=2,j=[1,753])],shape)
end

# Знак меняется у аддитивных величин. Спектр обеих проб положителен
# и нормирован на своё кольцо. Проверяется только арифметика отчёта.
function sample(y,sign)
    u = sign*y
    return (;number=u,profile=[u/2,u/2],current=[-u,0.,u],
        spectrum=reshape(ComplexF64[y],1,1),power=-u)
end

function row(k,j,sign;axis=:energy,channel=:total,amplitude=1.,max_evaluations=100)
    q = LT.linked_resonance_integral(t->sample(amplitude*(1+t^8),sign),0.,1.;
        axis,method=:direct,order=2,scan=1,atol=.08,rtol=0.,max_evaluations)
    return (;ring=k,channel,integral=(;q...,k,j,index=j-4))
end

@testset "Противоположные вклады, абсолютные ошибки и отказ по сумме" begin
    a,b = row(1,2,1),row(2,2,-1)
    q = Runner._bdd_probe_budgets([a,b])
    @test all(r->r.accepted,q.by_axis_and_ring)
    @test all(r->real(r.value.spectrum[1,1])>0 && isreal(r.value.spectrum[1,1]),q.by_axis_and_ring)
    @test q.spectrum_scope===:per_ring && q.channel_scope===:combined_sources_only
    s = only(q.by_axis)
    @test !q.accepted && !s.accepted && s.reason===:total
    @test s.count==2 && s.channels==[:total]
    @test keys(s.value)==keys(s.error)==keys(s.numerical_error)==(:number,:profile,:current,:power)
    @test all(iszero,s.value) && all(iszero,s.numerical_error)
    for k in keys(s.value)
        @test s.error[k] ≈ 2a.integral.error[k] > 0
        @test s.influential[1].signed[k] ≈ -s.influential[2].signed[k]
        @test s.influential[1].shift[k] ≈ -s.influential[2].shift[k]
    end
    @test all(t->t.j==2 && t.index==-2 && t.axis===:energy,s.influential)
    # Отдельные измерения двух осей не образуют новый интеграл.
    axis = Runner._bdd_probe_budgets([a,row(1,2,1;axis=:k2)])
    @test axis.accepted && length(axis.by_axis)==2
    energy,radial = axis.by_axis
    @test energy.axis===:energy && radial.axis===:k2
    @test energy.value.number ≈ 2radial.value.number
    @test energy.error.number ≈ 2radial.error.number

    # Если не прошла только спектральная сумма одного кольца,
    # успешная проверка четырёх аддитивных величин не отменяет отказ.
    f(t) = (;sample(.25*(1+t^8),1)...,spectrum=complex.([1+t^8;;]))
    spectral = LT.linked_resonance_integral(f,0.,1.;method=:direct,order=2,scan=1,
        atol=.08,rtol=0.)
    separate = Runner._bdd_probe_budgets([(;ring=1,channel=:total,
        integral=(;spectral...,k=1,j,index=j-1)) for j in 1:2])
    @test spectral.accepted && only(separate.by_axis).accepted
    @test !separate.accepted && only(separate.by_axis_and_ring).reason===:total
end

@testset "Только независимые слагаемые с согласованной мерой" begin
    lo = row(1,2,1;channel=:LO)
    la = row(1,2,-1;channel=:acoustic)
    channels = Runner._bdd_probe_budgets([lo,la])
    @test channels.channel_scope===:separate_contributions
    @test length(channels.by_axis_and_ring)==2
    @test all(r->r.accepted,channels.by_axis_and_ring)
    s = only(channels.by_axis)
    @test all(iszero,s.value) && s.reason===:total && !channels.accepted
    @test s.error.power ≈ lo.integral.error.power+la.integral.error.power
    @test Set(p.channel for p in s.influential)==Set((:LO,:acoustic))
    @test_throws ArgumentError Runner._bdd_probe_budgets([lo,row(1,2,1)])
    @test_throws ArgumentError Runner._bdd_probe_budgets([row(1,2,1;channel=:other)])
    @test_throws ArgumentError Runner._bdd_probe_budgets([lo,lo])
    @test_throws ArgumentError Runner._bdd_probe_budgets(NamedTuple[])
    @test_throws ArgumentError Runner._bdd_probes([(;ring=1,j=1,channel=:LO)],(2,2,5,2))
    @test_throws ArgumentError Runner._bdd_probes(fill((;ring=1,j=2),2),(2,2,5,2))
end

@testset "Влияющие интервалы, остаток, полюсы и неполное измерение" begin
    rows = [row(1,j,1;amplitude=.1j) for j in 1:10]
    totals = Runner._bdd_probe_budgets(rows)
    for q in (only(totals.by_axis),only(totals.by_axis_and_ring))
        @test length(q.influential)==8 && q.remainder.current>0
        @test first(q.influential).j==10 && first(q.influential).index==6
        @test issorted([t.error.number for t in q.influential];rev=true)
        for k in keys(q.error)
            @test sum(t->t.error[k],q.influential)+q.remainder[k] ≈ q.error[k]
        end
    end
    center,width = .3673,.0001
    pole = LT.linked_resonance_integral(t->sample(width/((t-center)^2+width^2),1),
        -.1,.8;poles=[center-width*im],max_evaluations=8192)
    @test pole.method===:poles && pole.accepted
    entry = (;ring=1,channel=:total,integral=(;pole...,k=1,j=3,index=-1))
    s = only(Runner._bdd_probe_budgets([entry]).by_axis)
    @test s.accepted
    @test s.error.power==pole.error.power
    @test sum(t->t.error.power,s.influential)+s.remainder.power ≈ s.error.power

    missing = row(2,5,1;max_evaluations=2)
    partial = only(Runner._bdd_probe_budgets([first(rows),missing]).by_axis)
    @test !partial.accepted && partial.reason===:incomplete && isnothing(partial.value)
    @test partial.first_failure==2 && partial.failure==
        (;ring=2,channel=:total,j=5,index=1,reason=:budget)
    @test partial.partial.count==1 && !hasproperty(partial.partial,:accepted)
    @test partial.partial.error.number==first(rows).integral.error.number
    unknown = only(Runner._bdd_probe_budgets([missing]).by_axis)
    @test !unknown.accepted && isnothing(unknown.partial)
    pilot = only(Runner._bdd_probe_budgets([row(2,5,1;max_evaluations=3)]).by_axis)
    @test !pilot.accepted && !isnothing(pilot.value) && pilot.failure.reason===:budget
    @test isnothing(only(pilot.influential).shift)
end

# Двухузельная цепь без входных файлов и без итераций по состоянию.
function tiny_probe_state()
    κ = [0.,1.]
    chain = (;frame=Matrix{Float64}(I,2,2),diagonal=[.1 .85;.2 1.1],
        links=[-.03],x=[.25,.75],periods=3,hop=-.04,left=-.1,right=-.1)
    w = (;lower=complex.(.1 .* collect(-1:3)),step=.1,centre=1:5,stride=1,voltage=.1)
    p = (;wk=[.25,.75]./(4π),spin_degeneracy=2.,target_dimless=.02,
        current_scale=1.e3,energy_scale_eV=.1)
    matrix(M) = repeat(complex.(M),1,1,5,2)
    used = (;r=matrix([0. .003im;-.003im .001]),n=matrix([.02 .002im;-.002im .015]),
        p=matrix([.01 -.003;-.003 .04]),U=[.001,-.002])
    return (;p,chain,w,rule=(first=-1,)),(;used),(;g=(;κ))
end

@testset "Передача проб из Runner в Solver и запись TOML" begin
    ctx,state,point = tiny_probe_state()
    probes = [(;axis,ring,j=4,method=:direct,atol=1.e-8,rtol=0.)
        for axis in (:energy,:k2) for ring in (1,2)]
    function measure(requests)
        controls = Runner._bdd_probes(requests,size(state.used.n))
        report = Dict{String,Any}()
        sink = Runner._bdd_resonance_sink(report,point,nothing,controls)
        sink(ctx,state,nothing)
        return TOML.parse(sprint(TOML.print,report))["resonances"]
    end
    result = measure(probes)
    @test result["scope"]=="selected_cells_at_fixed_sources"
    @test result["channel_scope"]=="combined_sources_only"
    @test result["spectrum_scope"]=="per_ring"
    @test length(result["by_axis_and_ring"])==4 && length(result["by_axis"])==2
    @test all(t->t["j"]==4 && t["index"]==2 && t["channel"]=="total",result["cells"])
    for q in result["by_axis"]
        cells = filter(t->t["options"]["axis"]==q["axis"],result["cells"])
        @test q["count"]==length(cells)==2
        @test !haskey(q["value"],"spectrum") && !haskey(q["error"],"spectrum")
        for t in cells
            wk = ctx.p.wk[t["k"]]
            expected = q["axis"]=="energy" ? ctx.w.step : 2π*wk
            @test t["measure"]["wk"]==wk && t["measure"]["expected"]≈expected
            @test sum(p->sum(p["weights"]),t["panels"])≈expected
            @test t["measure"]["weights"]≈expected && t["measure"]["applied"]≈expected
            @test t["lo"]==first(t["panels"])["lo"] && t["hi"]==last(t["panels"])["hi"]
            @test length(t["signed"]["current"])==length(t["shift"]["current"])==3
        end
        for key in ("number","profile","current","power")
            @test q["value"][key] ≈ sum(t->t["value"][key],cells)
            @test q["error"][key] ≈ sum(t->t["error"][key],cells)
            @test q["numerical_error"][key] ≈ sum(t->t["numerical_error"][key],cells)
        end
        @test q["numerical_error"]["current"]>0
        @test all(p->p["j"]==4 && p["index"]==2 && haskey(p,"signed"),q["influential"])
    end
    @test result["accepted"]==all(t->t["accepted"],[result["by_axis"];result["by_axis_and_ring"]])
    absent = measure([(;ring=1,j=4,max_evaluations=0)])
    @test !absent["accepted"] && only(absent["by_axis"])["failure"]["reason"]=="budget"
    @test !haskey(only(absent["by_axis"]),"value")
    @test only(absent["cells"])["lo"]<only(absent["cells"])["hi"]
    @test !haskey(only(absent["cells"]),"signed")
    mixed = measure([probes[1],(;probes[2]...,max_evaluations=0)])
    summary = only(mixed["by_axis"])
    @test !mixed["accepted"] && !summary["accepted"] && summary["reason"]=="incomplete"
    @test !haskey(summary,"value") && !haskey(summary["partial"],"accepted")
    @test summary["partial"]["value"]["number"]==mixed["cells"][1]["value"]["number"]
    @test summary["failure"]["ring"]==2 && summary["failure"]["index"]==2
    @test_throws ArgumentError Runner._bdd_probe_measure(ctx,row(1,2,1).integral)
    wrong = (;k=1,axis=:k2,lo=0.,hi=.25,panels=[(;weights=[.25])])
    @test_throws ArgumentError Runner._bdd_probe_measure(ctx,wrong)
end
end
