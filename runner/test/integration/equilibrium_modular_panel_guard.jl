module EquilibriumModularPanelGuardTests
using Test, TOML
using LinearAlgebra: norm
import QCLNEGFRunner as R
const LT = R.LinkedCore

function arc(ne=4,nk=2;height=1.e-4)
    mass = zeros(ComplexF64,2,2,ne,nk)
    return (;mass,m1=zero(mass),m2=zero(mass),edge=zeros(ne,nk),edge_height=height)
end

function line!(a,e,t;weight=1.,variance=0.)
    a.mass[1,1,e,1] = weight
    a.m1[1,1,e,1] = weight*t
    a.m2[1,1,e,1] = weight*(t^2+variance)
    return a
end

plan_for(nz,ne,nk,level) = LT.linked_modular_cell_plan(nz,ne,nk,0,1;
    level,guard_order=4,cell_rule=:resonance,cell_moments=true)

# Пишем и читаем TOML в том же формате, что и при рестарте.
# Узлы, веса и пофазный отчёт в краткой записи отсутствуют.
function witness(high;low=high,level=5,other=String[])
    nz,_,ne,nk = size(high.mass)
    plan = plan_for(nz,ne,nk,level)
    q = (;op=(;nz,ne,nk,step=1.))
    control = (;low,high,guard=(;scale=1.))
    selected = LT._modular_resonance_measure(q,control,plan)
    (;panels,count) = selected
    gap(A,B) = maximum(sum(norm(A[:,:,e,k]-B[:,:,e,k]) for e in 1:ne) for k in 1:nk)
    guard = (;guard_error=gap(high.mass,low.mass))
    e,k = Tuple(argmax(high.edge))
    edge = (;peak=(;e,k,value=2high.edge[e,k]),high_height=high.edge_height)
    moments = (;edge,m1=(;contour=gap(high.m1,low.m1)),m2=(;contour=gap(high.m2,low.m2)))
    failures = copy(other)
    if !iszero(panels.summary.status) || panels.reason!==:planned
        push!(failures,"panel_resolution")
    end
    reason = isempty(failures) ? :consistent : :level_limit
    history = [(;level,count,failures,moments)]
    data = (;panels,guard,level,count,history,reason,compact=true,coverage_verified=false)
    io = IOBuffer()
    TOML.print(io,R._equilibrium_plain(data);sorted=true)
    info = TOML.parse(String(take!(io)))
    return (;info,nz,ne,nk,plan,selected)
end

verify(w,info=w.info,plan=w.plan) = R._check_modular_cell_panels(info,plan,w.ne,w.nk,w.nz,1.)

function reject(f,w)
    info = deepcopy(w.info)
    p = info["panels"]
    f(info,p,p["summary"],only(info["history"]))
    @test_throws ArgumentError verify(w,info)
end

@testset "Пустая опора, одна линия и счётчик фактических вызовов" begin
    empty = witness(arc())
    @test empty.info["panels"]["reason"]=="no_candidates"
    @test verify(empty).high==empty.selected.high
    reject((i,p,s,h)->empty!(h["failures"]),empty)
    for level in 5:8
        w = witness(line!(arc(),1,0.);level)
        p = verify(w)
        @test p.high==w.selected.high && p.low==w.selected.low && p.shifted==w.selected.shifted
        @test w.info["panels"]["reason"]=="planned" && w.info["reason"]=="consistent"
        @test w.info["count"]==p.max_real>p.count
        @test !haskey(w.info,"nodes") && !haskey(w.info,"weights")
    end
    w = witness(line!(arc(),2,.25))
    for f in ((i,p,s,h)->delete!(i,"panels"),
              (i,p,s,h)->(i["coverage_verified"]=true),
              (i,p,s,h)->(i["level"]+=1),
              (i,p,s,h)->(i["count"]=h["count"]=p["distinct"]),
              (i,p,s,h)->(p["distinct"]=i["count"]),
              (i,p,s,h)->(h["level"]-=1),
              (i,p,s,h)->(h["count"]+=1),
              (i,p,s,h)->push!(i["history"],deepcopy(h)),
              (i,p,s,h)->(p["orders"][1]=4),
              (i,p,s,h)->(p["bounds"][2]=nextfloat(p["bounds"][2])),
              (i,p,s,h)->(p["bounds"][3]=p["bounds"][2]),
              (i,p,s,h)->(p["chosen"][1]["e"]=0),
              (i,p,s,h)->(p["chosen"][1]["k"]=w.nk+1),
              (i,p,s,h)->(p["chosen"][1]["e"]=true),
              (i,p,s,h)->(p["chosen"][1]["kind"]="unknown"),
              (i,p,s,h)->(s["top"][1]["phase"]=.5),
              (i,p,s,h)->(s["top"][1]["score"]=NaN),
              (i,p,s,h)->(s["top"][1]["spread"]=0.),
              (i,p,s,h)->(s["score_sum"]*=2),
              (i,p,s,h)->(s["score_max"]=0.),
              (i,p,s,h)->(s["excluded_mass"]=-1.),
              (i,p,s,h)->(s["cells"]+=1),
              (i,p,s,h)->(s["dropped"]=1),
              (i,p,s,h)->(s["count"]=true),
              (i,p,s,h)->(s["status"]=16),
              (i,p,s,h)->(p["reason"]="resolution"),
              (i,p,s,h)->(h["failures"]=["panel_resolution"]))
        reject(f,w)
    end
    @test_throws ArgumentError verify(w,w.info,(;w.plan...,rule=:fejer2))
    @test_throws ArgumentError verify(w,w.info,(;w.plan...,candidate_capacity=1))
end

@testset "Риск на гранях, нарушения моментов и приоритет причин" begin
    high = arc(;height=eps(.5))
    high.edge[1,2] = .125
    w = witness(high;other=["nested","shifted"])
    @test w.info["panels"]["reason"]=="resolution"
    @test verify(w).high==w.selected.high
    @test R._check_modular_cell_panels(w.info,w.plan,w.ne,w.nk,w.nz).high==w.selected.high
    @test_throws ArgumentError R._check_modular_cell_panels(w.info,w.plan,w.ne,w.nk,w.nz,.5)
    for f in ((i,p,s,h)->(s["edge"]=0),
              (i,p,s,h)->(h["moments"]["edge"]["peak"]["value"]=0.),
              (i,p,s,h)->(h["moments"]["edge"]["high_height"]*=2),
              (i,p,s,h)->(s["top"][1]["spread"]*=2),
              (i,p,s,h)->reverse!(s["top"]),
              (i,p,s,h)->reverse!(p["chosen"]),
              (i,p,s,h)->reverse!(h["failures"]),
              (i,p,s,h)->push!(h["failures"],"panel_resolution"),
              (i,p,s,h)->(i["reason"]="consistent"))
        reject(f,w)
    end
    high = line!(arc(),1,.25;variance=.04)
    high.mass[1,1,2,2] = -1.
    low = deepcopy(high)
    low.m2[1,1,1,1] += .001
    w = witness(high;low)
    @test w.info["panels"]["summary"]["status"]==1+2+16
    @test verify(w).shifted==w.selected.shifted
    reject((i,p,s,h)->(s["arc_difference"]=1.),w)
    reject((i,p,s,h)->(h["moments"]["m2"]["contour"]=0.),w)
    reject((i,p,s,h)->(s["ambiguous"]=0),w)
    reject((i,p,s,h)->(s["invalid"]=s["cells"]),w)
end

@testset "Известные и скрытые отметки, отсечка списка" begin
    a = line!(line!(arc(),1,0.),2,.6;weight=.2)
    w = witness(a)
    @test w.info["panels"]["reason"]=="budget"
    @test verify(w).low==w.selected.low
    reject((i,p,s,h)->(p["omitted"]=0),w)
    reject((i,p,s,h)->(p["unresolved"]=0),w)
    reject((i,p,s,h)->(p["chosen"][1]=s["top"][2]),w)
    # Более слабые отдельные линии следуют после десяти партнёров
    # с совпадающими фазами и отсутствуют среди первых восьми.
    high = arc(12,1)
    for e in 1:12
        line!(high,e,e<=10 ? 0. : e==11 ? -.2 : .4;weight=1/e)
    end
    w = witness(high;level=6)
    p = w.info["panels"]
    @test length(p["summary"]["top"])==8
    @test any(c->!(c in p["summary"]["top"]),p["chosen"])
    @test verify(w).high==w.selected.high
    reject((i,p,s,h)->(p["chosen"][1]["score"]=s["score_max"]+1.),w)
    reject((i,p,s,h)->(p["unresolved"]=s["retained"]),w)
    reject((i,p,s,h)->(p["omitted"]=s["retained"]),w)
    # Повтор одной линии 4097 раз. Данные обрезанного списка отличают
    # пропуск до построения панелей от нехватки бюджета узлов на панелях.
    high = arc(4097,1)
    high.mass[1,1,:,1] .= 1.
    w = witness(high)
    s = w.info["panels"]["summary"]
    @test s["status"]==8 && s["retained"]==4096 && s["dropped"]==1
    @test verify(w).high==w.selected.high
    reject((i,p,s,h)->(s["dropped"]=0),w)
    reject((i,p,s,h)->(s["status"]=0),w)
    reject((i,p,s,h)->(s["retained"]+=1),w)
end
end
