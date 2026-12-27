module EquilibriumCausalTests
using Test, TOML
import QCLNEGFRunner as Runner

@testset "Контурная мера заряда и свободный повтор" begin
    valid=(true,:contour,:neutral,:midpoint,2,:direct,false,1.,"base")
    @test Runner._bdd_contour_control(valid...) === true
    @test Runner._bdd_contour_control(true,:width,:free,valid[4:end]...) === true
    for (i,v) in ((1,false),(2,:joint),(3,:driven),(4,:gauss),(5,0),(6,:real),(7,true),(8,.5),(9,nothing))
        @test_throws ArgumentError Runner._bdd_contour_control(Base.setindex(valid,v,i)...)
    end
    old=Dict{String,Any}("mode"=>"neutral","area_order"=>2)
    new=merge(old,Dict("contour_charge"=>true,"prepare_metric"=>"contour","area_rule"=>"midpoint"))
    free=merge(old,Dict("mode"=>"free","contour_charge"=>true))
    @test Runner._bdd_contour_previous(old,new) === true
    @test Runner._bdd_contour_previous(new,free) === true
    @test Runner._bdd_contour_previous(free,free) === true
    @test_throws ArgumentError Runner._bdd_contour_previous(old,free)
    @test_throws ArgumentError Runner._bdd_contour_previous(free,old)
    @test_throws ArgumentError Runner._bdd_contour_previous(new,merge(free,Dict("area_order"=>4)))
    row=Dict("I"=>1.,"contour"=>Dict{String,Any}("T"=>1.,"B"=>0.,"left"=>0.,"right"=>0.,
        "side_bound"=>1e-14,"side_order"=>8,"direct_I"=>.9,"direct_L1"=>.1))
    @test Runner._bdd_contour_row(row,true) === true
    row["contour"]["direct_L1"]=.09
    @test_throws ArgumentError Runner._bdd_contour_row(row,true)
end

@testset "Ширина рабочего контура в карточке БДД" begin
    c=Dict{String,Any}("matsubara_contour"=>true,"bdd_contour_span"=>27)
    @test isempty(Runner._bdd_contour_options(Dict()))
    @test Runner._bdd_contour_options(c)==(;contour_span=27)
    for (key,value) in (("bdd_contour_span",6),("bdd_contour_span",27.0),
            ("bdd_contour_span",true),("matsubara_contour",false),
            ("bdd_quadrature",Dict()),("bdd_refinement",Dict()))
        @test_throws ArgumentError Runner._bdd_contour_options(merge(c,Dict(key=>value)))
    end
end

@testset "Полевое смещение при рестарте БДД" begin
    input = (;nz=7,cfg=Dict("rank"=>7,"rings"=>4,"field_steps"=>1050,"free_steps"=>8,
        "field_stride"=>-3,"bdd_periods"=>9))
    grid = (;length=776,pad=8,stride=2)
    args = (input,grid,2,(;kernel=23520),2,:hermite5,4,:midpoint,7,:direct,0,0,true,true)
    zero = Runner._bdd_causal_storage(args...)
    field = Runner._bdd_causal_storage(args...,true)
    @test field.disk==zero.disk
    prep = Runner._bdd_causal_storage(args...,true,true)
    @test prep.disk==field.disk && prep.memory-field.memory==prep.charge>0
    @test_throws ArgumentError Runner._bdd_causal_storage(args...,false,true)
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";prepare_charge=true)
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";prepare_charge=1)
    @test_throws ArgumentError Runner._equilibrium_causal_cli(["a","b","c","--prepare-charge","false"])
    @test_throws ArgumentError Runner._equilibrium_causal_cli(["a","b","c","--prepare-kinetic","false"])
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";prepare_kinetic=true)
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";prepare_kinetic=1)
    for (charge,boundary) in ((true,:shared_paired),(false,:window),(false,:shared))
        @test_throws ArgumentError Runner._bdd_causal_storage(args...,true,charge,boundary,true)
    end
    kinetic = Runner._bdd_causal_storage(args...,true,false,:shared_paired,true)
    plain = Runner._bdd_causal_storage(args...,true,false,:shared_paired)
    count = 2*grid.length*input.cfg["rings"]
    @test kinetic.kinetic_band==8count*(4count-1)
    @test kinetic.disk-plain.disk==kinetic.kinetic_log>32count*8
    @test kinetic.memory-plain.memory==kinetic.kinetic_buffers>kinetic.kinetic_band
    @test_throws ArgumentError Runner._equilibrium_causal_cli(["a","b","c","--prepare-constrained","false"])
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";prepare_constrained=true)
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";prepare_constrained=1)
    for (charge,boundary,kine) in ((true,:shared_paired,false),(false,:window,false),
                                   (false,:shared,false),(false,:shared_paired,true))
        @test_throws ArgumentError Runner._bdd_causal_storage(args...,true,charge,boundary,kine,true)
    end
    constrained = Runner._bdd_causal_storage(args...,true,false,:shared_paired,false,true)
    @test constrained.thread_contacts==Runner._bdd_causal_storage(args...,true,true,:shared_paired).thread_contacts
    @test constrained.memory-plain.memory==constrained.constrained_buffers+constrained.thread_contacts-plain.thread_contacts
    @test constrained.disk-plain.disk==constrained.constrained_log>0
    sources = Runner._bdd_causal_storage(args...,true,false,:shared_paired,false,true,12,3,24)
    @test sources.memory-constrained.memory==sources.source_buffers
    @test sources.disk-constrained.disk==sources.source_input+sources.source_log
    @test sources.source_input==2sources.single_matrix*sources.area_positions
    @test sources.source_buffers>20sources.source_input
    for (steps,depth,budget) in ((0,0,1),(3,1,6),(3,0,2),(2,3,4),(12,3,1043),(2,0,true))
        @test_throws ArgumentError Runner._bdd_causal_storage(args...,true,false,:shared_paired,
            false,true,steps,depth,budget)
    end
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";source_steps=1)
    @test_throws ArgumentError Runner._equilibrium_causal_cli(["a","b","c","--source-history","3"])
    @test field.memory-zero.memory==field.thread_contacts-zero.thread_contacts==64*12*4*9*4
    op = Dict{String,Any}("mode"=>"driven","area_format"=>"hermitian-v1","verify_transfer"=>true)
    report = Dict{String,Any}("causal"=>op,"configuration"=>input.cfg,
        "bdd_layout"=>Dict("axes"=>Dict("contour"=>Dict("stride"=>2))),
        "rule"=>Dict("step"=>0.0625))
    initial=(;shift=-6,rule=grid)
    Runner._bdd_drive!(report,initial,2)
    @test op["drive_shift"]===-12 && op["voltage"]===-.75
    charge=Dict{String,Any}("before"=>.25,"thermal"=>.4,"channel"=>"occupied",
        "response"=>1.25,"amount"=>-.2,"raw_n"=>.3,"raw_p"=>.6,"delta_n"=>.2,"delta_p"=>.01)
    tr=Dict{String,Any}("stride"=>-12,"correction"=>true,"charge"=>charge)
    ready=merge(report,Dict("causal"=>merge(op,Dict("prepare_charge"=>true)),
        "transfer"=>tr,"metrics"=>Dict("I"=>1.)))
    @test Runner._bdd_charge_report(ready)
    @test isnothing(Runner._bdd_drive_previous(ready["causal"],op))
    @test isnothing(Runner._bdd_drive_previous(op,ready["causal"]))
    @test_throws ArgumentError Runner._bdd_charge_report(merge(ready,Dict("causal"=>op)))
    for (field,val) in (("amount"=>-.25),("raw_n"=>NaN),("channel"=>"thermal"),
            ("extra"=>.1),("thermal"=>-.5),("response"=>1.),("delta_p"=>false))
        wrong=deepcopy(ready)
        wrong["transfer"]["charge"][field]=val
        @test_throws ArgumentError Runner._bdd_charge_report(wrong)
    end
    for (before,response,amount,channel) in ((-.2,.4,.5,"thermal"),(0.,0.,0.,"none"))
        other=deepcopy(ready)
        merge!(other["transfer"]["charge"],Dict("before"=>before,"response"=>response,
            "amount"=>amount,"channel"=>channel))
        if channel=="none"
            @test_throws ArgumentError Runner._bdd_charge_report(other)
            merge!(other["transfer"]["charge"],Dict("delta_n"=>0.,"delta_p"=>0.))
        end
        @test Runner._bdd_charge_report(other)
    end
    @test_throws ArgumentError Runner._bdd_drive!(report,(;shift=6,rule=grid),2)
    before=Dict("mode"=>"free","area_format"=>"hermitian-v1")
    @test isnothing(Runner._bdd_drive_previous(before,op))
    full=2*(grid.length+2grid.pad)
    for boundary in (:shared,:shared_paired,:window_paired)
        shared=merge(op,Dict("drive_boundary"=>String(boundary)))
        @test isnothing(Runner._bdd_drive_previous(before,shared))
        @test isnothing(Runner._bdd_drive_previous(shared,copy(shared)))
        @test_throws ArgumentError Runner._bdd_drive_previous(op,shared)
        @test_throws ArgumentError Runner._bdd_drive_previous(shared,op)
        @test_throws ArgumentError Runner._bdd_drive_previous(merge(before,Dict("drive_boundary"=>String(boundary))),op)
        for charge in (true,false)
            need=Runner._bdd_causal_storage(args...,true,charge,boundary)
            channels=charge ? 4 : 2
            extra=boundary===:window_paired ? 0 : full*4*(32+16channels)+2*(16*7+8channels)
            boundary===:shared || (extra+=32full*4*7^2)
            baseline=charge ? prep : field
            @test need.disk==baseline.disk
            @test need.memory-baseline.memory==need.thread_contacts-baseline.thread_contacts==extra
        end
    end
    @test_throws ArgumentError Runner._bdd_causal_storage(args...,false,false,:shared)
    @test_throws ArgumentError Runner._bdd_causal_storage(args...,true,false,:wrong)
    @test_throws ArgumentError Runner._bdd_drive_option(merge(op,Dict("drive_boundary"=>"window")))
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";drive_boundary=:shared)
    @test_throws ArgumentError Runner._equilibrium_causal_cli(["a","b","c","--drive-boundary","window"])
    @test isnothing(Runner._bdd_drive_previous(op,copy(op)))
    @test_throws ArgumentError Runner._bdd_drive_previous(op,before)
    @test_throws ArgumentError Runner._bdd_drive_previous(op,merge(op,Dict("drive_shift"=>12)))
    @test_throws ArgumentError Runner._bdd_drive_previous(op,merge(op,Dict("voltage"=>.75)))
    @test_throws ArgumentError Runner._bdd_drive_previous(Dict("mode"=>"neutral"),op)
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";mode=:driven)
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";mode=:driven,restart="old")
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";mode=:driven,restart="old",
        area_order=2,area_rule=:midpoint,limiter=:continuous,interpolation=:hermite5,packed_area=false)
end

@testset "Отчёт кинетической подготовки и защита рестарта" begin
    op = Dict{String,Any}("mode"=>"driven","prepare_kinetic"=>true,
        "drive_boundary"=>"shared_paired","drive_shift"=>-2,"verify_transfer"=>true)
    row(j) = Dict{String,Any}("j"=>j,"band"=>2,"groups"=>2,"bytes"=>8*(13*6-6),
        "x"=>fill(-.1,6),"active"=>0,"frozen"=>0,"distance"=>0.,"before"=>1.25,
        "direct"=>-.25,"raw_n"=>.3,"raw_p"=>.6,"raw_width"=>.9,"delta_n"=>.1,
        "delta_p"=>.2,"delta_width"=>0.,"lambda"=>0.,"lambda_x"=>0.,"lambda_z"=>0.,
        "original"=>1.e-13,"defect"=>1.e-12,"raw_x"=>1.e-14,"raw_z"=>1.e-13)
    kin = Dict{String,Any}("positions"=>[row(1),row(2)],"before"=>.25,"target"=>-.25,
        "direct"=>-.25,"H"=>1.25,"rP"=>.1,"rhs"=>.04,"signed"=>0.,"max_trace"=>0.,
        "wn"=>.3,"wp"=>.6,"width"=>.9,"free"=>1.,"alpha"=>0.,"distance"=>0.)
    tr = Dict{String,Any}("stride"=>-2,"correction"=>true,"kinetic"=>kin)
    t = Dict{String,Any}("causal"=>op,"transfer"=>tr,"configuration"=>Dict("rings"=>2),
        "rule"=>Dict("length"=>3),"metrics"=>Dict("I"=>1.),"nodes"=>[Dict("weight"=>v) for v in (.25,.75)])
    @test Runner._bdd_charge_report(t)
    @test Runner._bdd_charge_report(TOML.parse(sprint(TOML.print,t)))
    for (key,value) in (("x",zeros(7)),("x",fill(NaN,6)),("x",fill(1.1,6)),("band",1),
            ("groups",3),("before",.9),("direct",.01),("j",2),("original",.1),
            ("lambda",1.e-7),("raw_n",true),("delta_width",1.e-5),("active",-1))
        bad = deepcopy(t)
        bad["transfer"]["kinetic"]["positions"][1][key] = value
        @test_throws ArgumentError Runner._bdd_charge_report(bad)
    end
    for (key,value) in (("prepare_charge",true),("verify_transfer",false),
            ("drive_boundary","shared"),("prepare_kinetic",false),("mode","free"))
        bad = deepcopy(t)
        bad["causal"][key] = value
        @test_throws ArgumentError Runner._bdd_charge_report(bad)
    end
    delete!(op,"prepare_kinetic")
    @test_throws ArgumentError Runner._bdd_charge_report(t)
end

@testset "Нулевая подстановка БДД. Оси и пределы памяти" begin
    input = (;nz=7,cfg=Dict("rank"=>7,"rings"=>4,"field_steps"=>1050))
    grid = (;length=776,pad=8)
    la = (;kernel=23520)
    for (m,memory,disk) in ((1,85554944,14602224),(2,208631296,29203440),(4,570401792,58405872))
        q = Runner._bdd_causal_storage(input,grid,2,la,m)
        @test q.flow_buffers==8*(7*4*2+12m*776+64*7+128)
        @test q.memory==memory+q.flow_buffers
        @test q.disk==disk
        @test q.tile_rows==256+2m*grid.pad
        h = Runner._bdd_causal_storage(input,grid,2,la,m,:hermite5)
        real = Runner._bdd_causal_storage(input,grid,2,la,m,:hermite5,0,:gauss,5,:real)
        @test real.disk==h.disk && real.kernels==h.kernels
        @test real.real_buffers==32*(28h.tile_rows+98m*784)+48m*776*7+512*2*5
        @test real.memory==h.memory-128*28*h.tile_rows+real.real_buffers
        @test h.seed_kernels==32m*grid.length^2
        @test h.smooth_buffers==5152m*grid.length+3136
        @test h.disk==q.disk && h.single_matrix==q.single_matrix
        @test h.memory==q.memory-q.kernels+max(h.seed_kernels,h.smooth_buffers)
    end
    @test_throws ArgumentError Runner._bdd_causal_storage(input,grid,2,la,2,:other)
    @test_throws ArgumentError Runner._bdd_causal_storage(input,grid,2,la,2,:linear,0,:gauss,5,:unknown)
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";thermal_scattering=:unknown)
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";thermal_scattering=:real,
        mode=:free,restart="prev")
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";limiter=:unknown,interpolation=:hermite5)
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";limiter=:continuous)
    for m in (true,false,2.,0,3,5)
        @test_throws ArgumentError Runner.causal_equilibrium_step("","","";subdivisions=m)
    end
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";mode=:free)
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";interpolation=:other)
end

@testset "Подготовка Γ. История, память и наблюдение Solver" begin
    input = (;nz=7,cfg=Dict("rank"=>7,"rings"=>4,"field_steps"=>1050))
    grid = (;length=776,pad=8)
    la = (;kernel=23520)
    estimate(d) = Runner._bdd_causal_storage(input,grid,2,la,2,:hermite5,2,:midpoint,7,:direct,6,d)
    s = estimate(3)
    @test s.prepare_triangle==8*1552*4*28*4
    @test s.prepare_buffers==41135640 && s.memory==273959144 && s.disk==122435312
    @test estimate(0).memory<s.memory
    @test_throws ArgumentError estimate(typemax(Int))
    @test_throws ArgumentError Runner._bdd_causal_storage(input,grid,2,la,2,:hermite5,2,:midpoint,
        7,:direct,typemax(Int),typemax(Int))
    for (steps,depth) in ((0,1),(1,2),(-1,0),(1,-1),(true,0),(1,false),(1.,0),(1,1.))
        @test_throws ArgumentError Runner._bdd_width_control(steps,depth,2,:midpoint)
    end
    for options in ((;mode=:free),(;area_rule=:gauss),(;width_mix=.5),(;area_refine=true),
            (;prepare_metric=:joint),(;prepare_metric=:guarded),(;prepare_metric=:other,prepare_history=1),
            (;prepare_metric="joint",prepare_history=1))
        base = (;area_order=4,area_rule=:midpoint,prepare_steps=1,interpolation=:hermite5,restart="prev")
        @test_throws ArgumentError Runner.causal_equilibrium_step("","","";base...,options...)
    end
    @test_throws ArgumentError Runner._equilibrium_causal_cli(["","","","--prepare-metric","joint"])
    @test_throws ArgumentError Runner._equilibrium_causal_cli(["","","","--prepare-metric","guarded"])
    @test Runner._bdd_width_control(2,1,2,:midpoint;prepare_metric=:joint)
    @test Runner._bdd_width_control(2,1,2,:midpoint;prepare_metric=:guarded)
    op = Dict{String,Any}("mode"=>"neutral","area_order"=>2,"area_rule"=>"midpoint",
        "area_stencil"=>7,"interpolation"=>"hermite5","prepare_steps"=>1,"prepare_history"=>0)
    prev = Dict("causal"=>Dict("mode"=>"neutral"))
    @test_throws ArgumentError Runner._bdd_area_previous(prev,Dict("causal"=>op))
    mktempdir() do root
        t = Dict{String,Any}("causal"=>op,"configuration"=>Dict("rank"=>2,"rings"=>1,"cells"=>[2]),
            "rule"=>Dict("length"=>3),"nodes"=>zeros(4),"mode_files"=>Dict{String,Any}())
        initial = (;mu=-.2,U=zeros(2))
        state = (;width=ones(12,3,1),mu=-.1,U=[.5,-.5])
        row = (;j=1,mu_in=-.2,mu=-.1,Iold=.98,I=1.,rP=.2,residual=.03,check=0.,psd=.01,
            limited=2,c=[1.],extra=false,accepted=false)
        watch = Runner._bdd_width_observer(initial)
        event = (;previous=initial,row,state,out=(;U=2state.U,profile=[.4,.6]))
        watch.observe(event)
        @test_throws ErrorException watch.observe(event)
        value = (;preparation=(;state,log=[row]))
        @test_throws ErrorException Runner._bdd_width_save!(t,root,value,nothing)
        Runner._bdd_width_save!(t,root,value,watch)
        @test !haskey(only(t["preparation"]["log"]),"backtracks")
        @test t["mode_files"]["bdd_width"]["shape"]==[12,3,1]
        @test read!(joinpath(root,"bdd_width.bin"),similar(state.width))==state.width
        @test Runner._bdd_width_report(TOML.parse(sprint(io->TOML.print(io,t))))
        for (key,bad) in (("mu_in",0.),("accepted",true),("extra",true),("c",[.5]),
                ("psd",-1.),("limited",13),("Iold",NaN),("j",true),("profile",[.2,.3]))
            corrupted = deepcopy(t)
            corrupted["preparation"]["log"][1][key] = bad
            @test_throws ArgumentError Runner._bdd_width_report(corrupted)
        end
        counted = Runner._bdd_width_observer(initial)
        @test_throws ArgumentError counted.observe((;event...,backtracks=1))
        counted.observe((;event...,backtracks=0))
        second = (;row...,j=2,mu_in=state.mu,extra=true,accepted=true,c=[-.5,1.5])
        counted.observe((;event...,previous=state,row=second,backtracks=2))
        third = (;second...,j=3,accepted=false,c=[0.,1.])
        counted.observe((;event...,previous=state,row=third,backtracks=4))
        op["prepare_steps"]=3
        op["prepare_history"]=2
        updated = (;preparation=(;state,log=[row,second,third]))
        mktempdir() do folder
            Runner._bdd_width_save!(t,folder,updated,counted)
        end
        saved = TOML.parse(sprint(io->TOML.print(io,t)))
        @test [x["backtracks"] for x in saved["preparation"]["log"]]==[0,2,4]
        @test Runner._bdd_width_report(saved)
        joint=deepcopy(saved)
        joint["causal"]["prepare_metric"]="joint"
        @test_throws ArgumentError Runner._bdd_width_report(joint)
        # При c=(-.5,1.5) получаем u₂=-.5*.5+1.5*.75=.875.
        for (x,du,v) in zip(joint["preparation"]["log"],(1.,.5,.125),(.5,.875,.9375))
            merge!(x,Dict("wn_thermal"=>.2,"wp_thermal"=>.1,"dU"=>du,"profile_L1"=>.3))
            x["U"]=[v,-v]
        end
        @test Runner._bdd_width_report(joint)
        for (key,bad) in (("wn_thermal",NaN),("wp_thermal",-.5),("dU",.25),("profile_L1",-1.),
                ("U",[.5,-.5]),("raw_U",[1.5,-1.5]))
            corrupted=deepcopy(joint)
            corrupted["preparation"]["log"][2][key]=bad
            @test_throws ArgumentError Runner._bdd_width_report(corrupted)
        end
        for key in ("prepare_metric","prepare_history")
            corrupted=deepcopy(joint)
            corrupted["causal"][key]=key=="prepare_metric" ? "width" : 0
            @test_throws ArgumentError Runner._bdd_width_report(corrupted)
        end
        for key in ("backtracks","wn_thermal","wp_thermal","dU","profile_L1")
            corrupted=deepcopy(joint)
            foreach(x->delete!(x,key),corrupted["preparation"]["log"])
            @test_throws ArgumentError Runner._bdd_width_report(corrupted)
        end
        guarded=deepcopy(joint)
        guarded["causal"]["prepare_metric"]="guarded"
        @test_throws ArgumentError Runner._bdd_width_report(guarded)
        firstrow,accepted,rejected=guarded["preparation"]["log"]
        firstrow["guard_reference"]=Float64[]
        firstrow["guard_proposal"]=Float64[]
        accepted["guard_reference"]=ones(7)
        accepted["guard_proposal"]=ones(7)
        rejected["guard_reference"]=Float64[]
        rejected["guard_proposal"]=Float64[]
        @test Runner._bdd_width_report(guarded)
        rejected["backtracks"]=2
        @test_throws ArgumentError Runner._bdd_width_report(guarded)
        rejected["guard_reference"]=ones(7)
        for i in 1:7
            trial=fill(.5,7)
            trial[i]=nextfloat(1.)
            rejected["guard_proposal"]=trial
            @test Runner._bdd_width_report(guarded)
            accepted["guard_proposal"]=trial
            @test_throws ArgumentError Runner._bdd_width_report(guarded)
            accepted["guard_proposal"]=ones(7)
        end
        observed=Runner._bdd_width_observer(initial)
        observed.observe((;event...,row=(;row...,guard_reference=Float64[],guard_proposal=Float64[]),backtracks=0))
        refused=(;second...,accepted=false,c=[0.,1.],guard_reference=ones(7),guard_proposal=fill(2.,7))
        observed.observe((;event...,previous=state,row=refused,backtracks=2))
        @test last(observed.rows)["backtracks"]==2
        for n in 0:4
            rejected["backtracks"]=n
            @test Runner._bdd_width_report(TOML.parse(sprint(io->TOML.print(io,guarded))))
        end
        for (j,key,bad) in ((1,"guard_reference",ones(7)),(2,"guard_proposal",Float64[]),
                (2,"guard_proposal",fill(-1.,7)),(2,"guard_reference",fill(Inf,7)),
                (3,"guard_proposal",ones(7)),(3,"guard_reference",ones(6)),(3,"guard_proposal",ones(8)),
                (3,"guard_reference",zeros(Int,7)),(3,"guard_proposal",fill(NaN,7)),(3,"c",[.25,.75]))
            corrupted=deepcopy(guarded)
            corrupted["preparation"]["log"][j][key]=bad
            @test_throws ArgumentError Runner._bdd_width_report(corrupted)
        end
        for key in ("guard_reference","guard_proposal","backtracks")
            corrupted=deepcopy(guarded)
            delete!(first(corrupted["preparation"]["log"]),key)
            @test_throws ArgumentError Runner._bdd_width_report(corrupted)
        end
        guarded["causal"]["prepare_metric"]="joint"
        @test_throws ArgumentError Runner._bdd_width_report(guarded)
        delete!(joint["causal"],"prepare_metric")
        @test_throws ArgumentError Runner._bdd_width_report(joint)
        for (j,bad) in ((1,1),(2,true),(2,1.),(2,-1),(2,5),(2,4),(3,2))
            corrupted = deepcopy(saved)
            corrupted["preparation"]["log"][j]["backtracks"]=bad
            @test_throws ArgumentError Runner._bdd_width_report(corrupted)
        end
        delete!(saved["preparation"]["log"][2],"backtracks")
        @test_throws ArgumentError Runner._bdd_width_report(saved)
    end
end

@testset "Обе инжекции и потенциал необходимы при повторе" begin
    mktempdir() do root
        report = Dict{String,Any}(k=>Dict() for k in ("identities","source_identity","versions",
            "bdd_layout","bdd_applied","passport"))
        report["schema"] = Runner._BDD_CAUSAL_SCHEMA
        report["bdd_layout"] = Dict("axes"=>Dict("contour"=>Dict("stride"=>1),
            "la"=>Dict("shifts"=>[0,1])))
        report["configuration"] = Dict("cells"=>[2,1],"rank"=>2,"rings"=>2)
        report["rule"] = Dict("length"=>3,"pad"=>2)
        report["causal"] = Dict("mode"=>"neutral","subdivisions"=>2,"interpolation"=>"linear")
        report["input_sha256"] = repeat("a",64)
        report["restart_sha256"] = repeat("b",64)
        report["mode_endian"] = "little"
        report["physical_validation"] = "pending"
        report["process"] = "completed"
        expected = deepcopy(report)
        expected["causal"]["mode"] = "free"
        n = ones(ComplexF64,2,2,3,2)
        used = (;r=zero(n),n,p=2n,h=im*n,U=zeros(3))
        fresh = (;n=3n,p=4n,U=[-1.,0.,1.],mu=-.4)
        a = zeros(3,2)
        data = (;T=a,D=a,I=a,FA=a)
        q = (;used,fresh,data,used_mu=fresh.mu,rule=(;length=3,pad=2),metrics=(;I=1.),currents=(;current=zeros(4)))
        @test_throws ArgumentError Runner._bdd_causal_save!(report,root,q)
        energy_groups = (;n=3,stride=0,shifts=[0,2,2],active=Bool[1,1,1],offsets=[2],
            period=2,labels=[1,2],groups=2)
        q = (;q...,energy_groups)
        Runner._bdd_causal_save!(report,root,q)
        Runner._equilibrium_publish(root,report)
        @test Runner._bdd_causal_restart(root,expected)==fresh
        @test haskey(expected,"previous_sha256")
        @test TOML.parsefile(joinpath(root,"causal.toml"))["energy_groups"]==
            Runner._equilibrium_plain(energy_groups)
        for key in ("active","labels","shifts","stride","missing")
            broken = deepcopy(report)
            g = broken["energy_groups"]
            if key=="missing"
                delete!(broken,"energy_groups")
            elseif key=="stride"
                g[key] = 1
            else
                g[key][2] = key=="active" ? false : 1
            end
            Runner._equilibrium_publish(root,broken)
            @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        end
        Runner._equilibrium_publish(root,report)
        @test report["currents"]["current"]==zeros(4)
        damaged=deepcopy(report)
        damaged["currents"]["current"][2]=1.
        Runner._equilibrium_publish(root,damaged)
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        delete!(damaged,"currents")
        Runner._equilibrium_publish(root,damaged)
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        Runner._equilibrium_publish(root,report)
        expected["causal"]["interpolation"] = "hermite5"
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        report["causal"]["interpolation"] = "hermite5"
        Runner._equilibrium_publish(root,report)
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        Runner._bdd_causal_save!(report,root,q)
        Runner._equilibrium_publish(root,report)
        @test Runner._bdd_causal_restart(root,expected)==fresh
        expected["causal"]["interpolation"] = "linear"
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        expected["causal"]["interpolation"] = "hermite5"
        for key in ("n","p","U")
            path = joinpath(root,"bdd_fresh_"*key*".bin")
            saved = read(path)
            write(path,saved .⊻ 0x01)
            @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
            write(path,saved)
        end
        report["fresh_mu"] = report["used_mu"] = 0.
        Runner._equilibrium_publish(root,report)
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
    end
end

@testset "Площадь. Память и накопление отдельных колец" begin
    input = (;nz=7,cfg=Dict("rank"=>7,"rings"=>4,"field_steps"=>1050))
    grid = (;length=776,pad=8)
    la = (;kernel=23520)
    base = Runner._bdd_causal_storage(input,grid,2,la,2,:hermite5)
    @test Runner._bdd_causal_storage(input,grid,2,la,2,:hermite5,0)==base
    gl2 = (;input...,cfg=merge(input.cfg,Dict("bdd_radial_order"=>2)))
    @test Runner._bdd_causal_storage(gl2,grid,2,la,2,:hermite5,0)==base
    if isdefined(Runner.LinkedCore,:linked_bdd_radial_rule)
        direct = Runner._bdd_causal_storage(input,grid,2,la,2,:hermite5,2)
        integrated = Runner._bdd_causal_storage(gl2,grid,2,la,2,:hermite5,2)
        @test integrated.radial_buffers==8*4*(7+2+7*2)*2+16*1584*4*(4*49+6*7+1)
        @test integrated.memory==direct.memory+integrated.radial_buffers
        @test integrated.disk==direct.disk
    else
        @test_throws ArgumentError Runner._bdd_causal_storage(gl2,grid,2,la,2,:hermite5,2)
    end
    for order in (2,4,6,8)
        a = Runner._bdd_causal_storage(input,grid,2,la,2,:hermite5,order)
        @test a.area_positions==2order
        @test a.single_matrix==base.single_matrix
        @test a.disk==12order*base.single_matrix+1008
        @test a.memory==a.work+a.thread_contacts+a.kernels+2a.single_matrix+a.flow_buffers
        @test a.kernels==max(a.lattice_buffers,a.smooth_buffers,a.root_buffers)
        @test !haskey(a,:seed_kernels)
        @test_throws ArgumentError Runner.causal_equilibrium_step("","","";area_order=order,interpolation=:hermite5)
        @test_throws ArgumentError Runner.causal_equilibrium_step("","","";area_order=order,restart="prev")
    end
    for order in (2,4,6,8,12,16,24)
        a = Runner._bdd_causal_storage(input,grid,2,la,2,:hermite5,order,:midpoint,7)
        @test a.area_positions==2order
        @test a.disk==12order*base.single_matrix+1008
        @test a==Runner._bdd_causal_storage(input,grid,2,la,2,:hermite5,order,:midpoint,5)
        if order<=8
            @test a==Runner._bdd_causal_storage(input,grid,2,la,2,:hermite5,order,:gauss,7)
        else
            @test_throws ArgumentError Runner._bdd_causal_storage(input,grid,2,la,2,:hermite5,order,:gauss,7)
        end
    end
    for (order,rule,s) in ((0,:gauss,7),(0,:midpoint,5),(2,:bad,7),(2,:midpoint,3),
            (2,:gauss,5.),(2,:midpoint,true),(10,:midpoint,7),(12,:gauss,5))
        @test_throws ArgumentError Runner.causal_equilibrium_step("","","";area_order=order,
            interpolation=:hermite5,restart="prev",area_rule=rule,area_stencil=s)
    end
    for α in (true,-.5,0.,1.001,NaN,Inf)
        @test_throws ArgumentError Runner.causal_equilibrium_step("","","";area_order=2,
            interpolation=:hermite5,restart="prev",width_mix=α)
    end
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";width_mix=.5)
    @test_throws ArgumentError Runner.causal_equilibrium_step("","","";area_order=2,mode=:free,
        interpolation=:hermite5,restart="prev",width_mix=.5)
    for order in (true,false,-1,1,2.,3,10)
        @test_throws ArgumentError Runner._bdd_causal_storage(input,grid,2,la,2,:hermite5,order)
    end
    mktempdir() do root
        shape = (2,2,3,2,4)
        storage = Runner._bdd_area_store(root,shape)
        a = reshape(ComplexF64.(1:prod(shape)),shape)
        @test_throws ArgumentError storage.records()
        @test_throws ArgumentError storage.get(:r,1,1)
        @test_throws ArgumentError storage.put(:r,1,0,a[:,:,:,1,1])
        @test_throws ArgumentError storage.put(:n,0,1,a[:,:,:,1,1])
        @test_throws ArgumentError storage.put(:n,4,3,a[:,:,:,1,1])
        @test_throws ArgumentError storage.put(:p,4,2,fill(complex(NaN),2,2,3))
        @test_throws ArgumentError storage.get(:other,1,1)
        for name in Runner._BDD_AREA_NAMES
            for j in 4:-1:1
                storage.put(name,j,2,a[:,:,:,2,j])
                @test_throws ArgumentError storage.get(name,j,0)
                storage.put(name,j,1,a[:,:,:,1,j])
                @test storage.get(name,j,0)==a[:,:,:,:,j]
                storage.put(name,j,0,a[:,:,:,:,j])
            end
        end
        files = storage.records()
        @test length(files)==6
        @test files["bdd_used_r"]["shape"]==collect(shape)
        @test read!(joinpath(root,"bdd_used_r.bin"),similar(a))==a
        reader = Runner._bdd_area_store(root,shape;previous=true)
        fill!(reader(:fresh_n,2,1),0)
        @test reader(:fresh_n,2,1)==a[:,:,:,1,2]
        @test_throws ArgumentError reader(:n,1,1)
        write(joinpath(root,"bdd_fresh_n.bin"),UInt8(0))
        @test_throws ArgumentError reader(:fresh_n,2,1)
        @test_throws ArgumentError storage.records()
    end
end

@testset "Площадь. Подпись узлов и переход с центров" begin
    mktempdir() do root
        t = Dict{String,Any}(k=>Dict() for k in ("identities","source_identity","versions",
            "bdd_layout","bdd_applied","passport"))
        t["schema"] = Runner._BDD_CAUSAL_SCHEMA_V1
        t["input_sha256"] = repeat("a",64)
        t["restart_sha256"] = repeat("b",64)
        t["previous_sha256"] = repeat("c",64)
        t["mode_endian"] = "little"
        t["process"] = "completed"
        t["physical_validation"] = "pending"
        t["configuration"] = Dict("cells"=>[2,1],"rank"=>2,"rings"=>2)
        t["rule"] = Dict("length"=>3)
        t["causal"] = Dict("mode"=>"neutral","subdivisions"=>2,"interpolation"=>"hermite5","area_order"=>2)
        nodes = Runner.LinkedCore.linked_bdd_causal_nodes(2)
        t["nodes"] = Runner._equilibrium_plain(nodes)
        expected = deepcopy(t)
        expected["causal"]["mode"] = "free"
        previous = deepcopy(t)
        delete!(previous["causal"],"area_order")
        delete!(previous,"nodes")
        @test Runner._bdd_area_previous(previous,t)==0
        @test_throws ArgumentError Runner._bdd_area_previous(previous,expected)
        @test_throws ArgumentError Runner._bdd_area_previous(t,previous)
        storage = Runner._bdd_area_store(root,(2,2,3,2,4))
        for name in Runner._BDD_AREA_NAMES, j in 1:4
            storage.put(name,j,0,fill(ComplexF64(j),2,2,3,2))
        end
        a = zeros(3,2)
        state = (;used=(;U=zeros(3)),fresh=(;U=[-1.,0.,1.],mu=-.4),used_mu=-.4,
            data=(;T=a,D=a,I=a,FA=a),rule=(;length=3),metrics=(;I=1.),nodes,currents=(;current=zeros(4)))
        Runner._bdd_causal_save!(t,root,state,storage)
        Runner._equilibrium_publish(root,t)
        s = Runner._bdd_causal_restart(root,expected)
        @test s.order==2 && s.mu==-.4 && s.U==[-1.,0.,1.]
        @test s.get(:fresh_n,2,1)==fill(ComplexF64(2),2,2,3)
        radial = (;order=2,nodes=[[.1,.4],[.2,.9]],weights=[.5,.5],faces=[0.,.5,1.])
        gr = deepcopy(t)
        gr["configuration"]["bdd_radial_order"] = 2
        gr["radial"] = Runner._equilibrium_plain(radial)
        @test_throws ErrorException Runner._bdd_causal_save!(gr,root,state,storage)
        Runner._bdd_causal_save!(gr,root,(;state...,radial),storage)
        Runner._equilibrium_publish(root,gr)
        @test Runner._bdd_causal_restart(root,deepcopy(gr)).radial==radial
        for (key,bad) in (("nodes",reverse(radial.nodes)),("weights",[.45,.55]),
                ("faces",[0.,.6,1.]),("order",1))
            changed = deepcopy(gr)
            changed["radial"][key] = bad
            @test_throws ArgumentError Runner._bdd_causal_restart(root,changed)
        end
        gr["radial"]["weights"] = [.45,.55]
        Runner._equilibrium_publish(root,gr)
        @test_throws ArgumentError Runner._bdd_causal_restart(root,deepcopy(gr))
        Runner._bdd_causal_save!(t,root,state,storage)
        Runner._equilibrium_publish(root,t)
        mixed=deepcopy(t)
        mixed["causal"]["width_mix"]=.5
        @test_throws ArgumentError Runner._bdd_area_previous(previous,mixed)
        @test Runner._bdd_causal_restart(root,mixed).get(:n,2,1)==fill(ComplexF64(2),2,2,3)
        mixed["causal"]["mode"]="free"
        @test_throws ArgumentError Runner._bdd_causal_restart(root,mixed)
        custom = deepcopy(expected)
        custom["causal"]["area_rule"] = "midpoint"
        custom["causal"]["area_stencil"] = 7
        midpoint = Runner.LinkedCore.linked_bdd_causal_nodes(2;area_rule=:midpoint)
        custom["nodes"] = Runner._equilibrium_plain(midpoint)
        @test_throws ArgumentError Runner._bdd_causal_restart(root,custom)
        @test Runner._bdd_area_previous(custom,deepcopy(custom))==2
        doubled=deepcopy(custom)
        doubled["causal"]["area_order"]=4
        doubled["causal"]["mode"]="neutral"
        doubled["nodes"]=Runner._equilibrium_plain(Runner.LinkedCore.linked_bdd_causal_nodes(4;area_rule=:midpoint))
        @test_throws ArgumentError Runner._bdd_area_previous(custom,doubled)
        doubled["causal"]["area_refine"]=true
        @test Runner._bdd_area_previous(custom,doubled)==2
        @test_throws ArgumentError Runner._bdd_area_previous(previous,doubled)
        @test_throws ArgumentError Runner._bdd_area_previous(doubled,doubled)
        for (key,value) in (("width_mix",.5),("mode","free"),("area_refine",1),("area_rule","gauss"))
            bad=deepcopy(doubled)
            bad["causal"][key]=value
            @test_throws ArgumentError Runner._bdd_area_previous(custom,bad)
        end
        for (key,value) in (("area_rule","gauss"),("area_stencil",5),("area_stencil",7.))
            changed = deepcopy(custom)
            changed["causal"][key] = value
            @test_throws ArgumentError Runner._bdd_area_previous(custom,changed)
            @test_throws ArgumentError Runner._bdd_area_previous(changed,custom)
        end
        Runner._bdd_causal_save!(custom,root,(;state...,nodes=midpoint),storage)
        Runner._equilibrium_publish(root,custom)
        state2 = Runner._bdd_causal_restart(root,deepcopy(custom))
        @test state2.area_rule===:midpoint && state2.area_stencil===7
        @test state2.get(:fresh_p,3,2)==fill(ComplexF64(3),2,2,3)
        prepared=deepcopy(custom)
        merge!(prepared["causal"],Dict("mode"=>"neutral","prepare_steps"=>1,"prepare_history"=>1,
            "prepare_metric"=>"joint"))
        @test Runner._bdd_area_previous(custom,prepared)==2
        watch=Runner._bdd_width_observer(state2)
        warm=(;width=ones(12,3,2),mu=-.2,U=state2.U/2)
        row=(;j=1,mu_in=state2.mu,mu=warm.mu,Iold=.98,I=1.,rP=.2,residual=.03,check=0.,psd=.01,
            limited=2,c=[1.],extra=false,accepted=false,wn_thermal=.2,wp_thermal=.1,dU=1.,profile_L1=.3)
        watch.observe((;previous=state2,row,state=warm,backtracks=0,out=(;U=zeros(3),profile=[.4,.4,.2])))
        value=(;state...,nodes=midpoint,preparation=(;state=warm,log=[row]))
        Runner._bdd_causal_save!(prepared,root,value,storage;observations=watch)
        Runner._equilibrium_publish(root,prepared)
        returned=Runner._bdd_causal_restart(root,deepcopy(custom))
        @test returned.U==state.fresh.U && returned.mu==state.fresh.mu
        @test !hasproperty(returned,:preparation)
        @test returned.get(:fresh_n,2,2)==fill(ComplexF64(2),2,2,3)
        @test returned.get(:fresh_p,3,2)==fill(ComplexF64(3),2,2,3)
        for key in ("prepare_metric","prepare_history")
            bad=deepcopy(prepared)
            delete!(bad["causal"],key)
            Runner._equilibrium_publish(root,bad)
            @test_throws ArgumentError Runner._bdd_causal_restart(root,deepcopy(custom))
        end
        prepared["causal"]["prepare_metric"]="guarded"
        # Подмена метрики в сводке при старой подписи недопустима.
        step=only(prepared["preparation"]["log"])
        step["guard_reference"]=Float64[]
        step["guard_proposal"]=Float64[]
        @test Runner._bdd_width_report(prepared)
        Runner._equilibrium_publish(root,prepared)
        @test_throws ArgumentError Runner._bdd_causal_restart(root,deepcopy(custom))
        checked=(;row...,guard_reference=Float64[],guard_proposal=Float64[])
        observed=Runner._bdd_width_observer(state2)
        observed.observe((;previous=state2,row=checked,state=warm,backtracks=0,
            out=(;U=zeros(3),profile=[.4,.4,.2])))
        current=(;value...,preparation=(;state=warm,log=[checked]))
        Runner._bdd_causal_save!(prepared,root,current,storage;observations=observed)
        Runner._equilibrium_publish(root,prepared)
        @test Runner._bdd_causal_restart(root,deepcopy(custom)).U==state.fresh.U
        only(prepared["preparation"]["log"])["guard_proposal"]=ones(7)
        @test_throws ArgumentError Runner._bdd_width_report(prepared)
        Runner._equilibrium_publish(root,prepared)
        @test_throws ArgumentError Runner._bdd_causal_restart(root,deepcopy(custom))
        Runner._bdd_causal_save!(custom,root,(;state...,nodes=midpoint),storage)
        Runner._equilibrium_publish(root,custom)
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        marked = deepcopy(custom)
        marked["causal"]["limiter"]="continuous"
        @test_throws ArgumentError Runner._bdd_causal_restart(root,marked)
        Runner._bdd_causal_save!(marked,root,(;state...,nodes=midpoint),storage)
        Runner._equilibrium_publish(root,marked)
        @test Runner._bdd_causal_restart(root,deepcopy(marked)).limiter===:continuous
        @test_throws ArgumentError Runner._bdd_causal_restart(root,custom)
        Runner._bdd_causal_save!(custom,root,(;state...,nodes=midpoint),storage)
        Runner._equilibrium_publish(root,custom)
        custom["causal"]["area_stencil"] = 5
        Runner._equilibrium_publish(root,custom)
        @test_throws ArgumentError Runner._bdd_causal_restart(root,deepcopy(custom))
        Runner._bdd_causal_save!(t,root,state,storage)
        Runner._equilibrium_publish(root,t)
        expected["causal"]["area_order"] = 4
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        expected["causal"]["area_order"] = 2
        expected["nodes"][1]["weight"] += .001
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        expected["nodes"] = deepcopy(t["nodes"])
        t["nodes"][1]["phase"] += .001
        Runner._equilibrium_publish(root,t)
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
        t["nodes"] = deepcopy(expected["nodes"])
        Runner._equilibrium_publish(root,t)
        open(joinpath(root,"bdd_fresh_p.bin"),"r+") do io
            seekend(io)
            skip(io,-1)
            write(io,0xff)
        end
        @test_throws ArgumentError Runner._bdd_causal_restart(root,expected)
    end
end

@testset "Постепенное заполнение полей и контроль границ файла" begin
    for packed in (false,true)
        mktempdir() do root
            shape=(2,2,3,2,4)
            storage=Runner._bdd_area_store(root,shape;packed)
            @test length(readdir(root))==6 && all(iszero∘filesize,readdir(root;join=true))
            block=fill(ComplexF64(2),shape[1:4])
            file=joinpath(root,"bdd_fresh_n.bin")
            size1=length(block)*(packed ? 8 : 16)
            storage.put(:fresh_n,1,0,block)
            @test filesize(file)==size1 && storage.get(:fresh_n,1,0)==block
            previous=Runner._bdd_area_store(root,shape;previous=true,packed)
            @test_throws ArgumentError previous(:fresh_n,1,0)
            storage.put(:fresh_n,4,0,block)
            @test filesize(file)==4size1
            @test_throws ArgumentError storage.get(:fresh_n,2,1)
            storage.put(:fresh_n,2,0,block)
            @test filesize(file)==4size1 && storage.get(:fresh_n,4,0)==block
            @test_throws ArgumentError storage.records()
            open(io->write(io,UInt8(0)),file,"a")
            @test_throws ArgumentError storage.get(:fresh_n,1,0)
            @test_throws ArgumentError storage.put(:fresh_n,3,0,block)
        end
    end
end

@testset "Все кольца в одной упакованной позиции короче 64 энергий" begin
    mktempdir() do root
        storage = Runner._bdd_area_store(root,(2,2,3,2,4);packed=true)
        a = [ComplexF64(10k+e+i+j,i-j) for i in 1:2,j in 1:2,e in 1:3,k in 1:2]
        storage.put(:fresh_n,1,0,a)
        @test storage.get(:fresh_n,1,0)==a
        @test storage.get(:fresh_n,1,2)==a[:,:,:,2]
    end
end

@testset "Переходы между позициями, кольцами и блоками по 64 энергии" begin
    mktempdir() do root
        shape = (3,3,67,2,4)
        storage = Runner._bdd_area_store(root,shape;packed=true)
        data = [ComplexF64(10000j+1000k+e+i+l,i-l) for i in 1:3,l in 1:3,e in 1:67,k in 1:2,j in 1:4]
        for name in Runner._BDD_AREA_NAMES, j in 4:-1:1, k in 2:-1:1
            if (name,j,k)==(:fresh_p,1,1)
                @test_throws ArgumentError storage.records()
                @test_throws ArgumentError storage.get(name,j,0)
            end
            storage.put(name,j,k,data[:,:,:,k,j])
        end
        files = storage.records()
        @test files["bdd_used_h"]["element"]=="ComplexF64"
        @test files["bdd_fresh_n"]["element"]=="Float64"
        readblock = Runner._bdd_area_store(root,shape;previous=true,packed=true)
        for j in 1:4
            @test storage.get(:r,j,0)==data[:,:,:,:,j]
            @test readblock(:fresh_p,j,2)==data[:,:,:,2,j]
        end
        corrupt = data[:,:,:,1,1]
        corrupt[1,2,65] += 1
        @test_throws ArgumentError storage.put(:n,1,1,corrupt)
        @test_throws ArgumentError storage.records()
    end
end

@testset "Доли обновлений внутреннего потенциала" begin
    t=Dict{String,Any}("causal"=>Dict("mode"=>"neutral"),"nodes"=>[1,2],
        "metrics"=>Dict("roots"=>3))
    @test !haskey(Runner._bdd_causal_seal(t),"potential_factors")
    t["potential_factors"]=[1.,.5]
    @test Runner._bdd_causal_seal(t)["potential_factors"]==[1.,.5]
    for bad in ([.5,1.],[1.,1.],[1.,.04],[1.,1.1],[1.,NaN],[1.],[1.,.5,.5],Any[true,.5])
        @test_throws ArgumentError Runner._bdd_causal_seal(merge(t,Dict("potential_factors"=>bad)))
    end
    t["causal"]["mode"]="free"
    @test_throws ArgumentError Runner._bdd_causal_seal(t)
    t["causal"]["mode"]="neutral"
    delete!(t,"nodes")
    @test_throws ArgumentError Runner._bdd_causal_seal(t)
end

@testset "Повторный корень после удвоения меры" begin
    route=Runner._zero_route(3,5)
    @test length(route)==7 && route[3].options.prepare_metric===:root
    @test route[4].options.area_refine && !route[5].options.area_refine
    @test route[5].options.prepare_metric===:root && route[5].options.prepare_steps==5
    @test route[5].prior=="fine" && route[6].prior==route[7].prior=="reclosed"
    @test route[6].options==route[7].options && route[6].options.mode===:free
    @test length(Runner._zero_route(3))==6
    for (depth,steps,source) in ((0,0,"fine"),(3,6,"reclosed"))
        chain=Runner._zero_route(depth,steps,5)
        tail=chain[end-5:end]
        @test map(s->s.name,tail)==("free","free2","free3","free4","free5","replay")
        @test map(s->s.prior,tail)==(source,"free","free2","free3","free4",source)
        @test all(s->s.options==route[end].options,tail)
    end
    @test_throws ArgumentError Runner._zero_route(3,6,true)
    @test_throws ArgumentError Runner._zero_route(3,6,4)
    @test_throws ArgumentError Runner._zero_route(0,5)
    @test_throws ArgumentError Runner._zero_route(3,2)
    @test_throws ArgumentError Runner._bdd_width_control(3,2,2,:midpoint;prepare_metric=:root)
end

@testset "Подпись прямых оценок внутреннего потенциала" begin
    step(j,u,d,move,rank)=Runner._equilibrium_plain((;j,U=[u,-u],D=[d,-d],profile=[.4,.6],
        mu=.2,rP=abs(d),mean=0.,delta_U=abs(d),move,rank,factor=1.))
    trace=[step(1,0.,.25,"initial",0),step(2,.25,.125,"direct",0),step(3,.5,0.,"vector",1)]
    t=Dict{String,Any}("causal"=>Dict{String,Any}("mode"=>"neutral","area_order"=>1),
        "configuration"=>Dict("cells"=>[1,1]),"nodes"=>[1,2],"used_mu"=>.2,
        "metrics"=>Dict("roots"=>3),"potential_trace"=>trace)
    seal=Runner._bdd_causal_seal(t)
    @test seal["potential_trace"]==trace
    @test !haskey(seal,"potential_factors")
    roundtrip=TOML.parse(sprint(io->TOML.print(io,t;sorted=true)))
    @test isequal(Runner._bdd_causal_seal(roundtrip),seal)
    for (j,key,bad) in ((1,"move","direct"),(2,"move","vector"),(2,"factor",.5),
            (2,"rP",Inf),(2,"U",[1.]),(2,"D",[0.,0.]),(2,"profile",[.4,.5]),
            (2,"mean",false),(3,"rank",0),(3,"rank",2),(3,"rank",true),
            (3,"mu",.3),(3,"rP",1e-8),(3,"other",1.))
        invalid=deepcopy(t)
        invalid["potential_trace"][j][key]=bad
        @test_throws ArgumentError Runner._bdd_causal_seal(invalid)
    end
    for change in (Dict("metrics"=>Dict("roots"=>4)), Dict("potential_factors"=>[1.,.5]),
            Dict("causal"=>Dict("mode"=>"neutral")), Dict("configuration"=>Dict("cells"=>[3])),
            Dict("causal"=>Dict{String,Any}("mode"=>"free","area_order"=>1)),
            Dict("causal"=>Dict{String,Any}("mode"=>"driven","area_order"=>1)))
        @test_throws ArgumentError Runner._bdd_causal_seal(merge(t,change))
    end
    invalid=deepcopy(t)
    invalid["potential_trace"][3]["move"]="direct"
    invalid["potential_trace"][3]["rank"]=0
    @test_throws ArgumentError Runner._bdd_causal_seal(invalid)
end

@testset "Один совместный шаг и защита записи" begin
    op = Dict{String,Any}("mode"=>"driven","limiter"=>"continuous","drive_shift"=>2,
        "drive_boundary"=>"shared_paired","verify_transfer"=>true,"prepare_constrained"=>true)
    sample = Dict("direct"=>1.125,"thermal"=>.5,"vacancy"=>.25,
        "raw_n"=>.01,"raw_p"=>.02,"raw_width"=>.03)
    q = Dict{String,Any}("key"=>"vacancy","before"=>.125,"loss"=>.25,"gain"=>.5,
        "response"=>.25,"alpha"=>.5,"scale"=>.25,"reference"=>2.,"lambda"=>0.,"gap"=>0.,
        "absolute"=>1.,"raw_n"=>.01,"raw_p"=>.02,"raw_width"=>.03,"width_change"=>0.,
        "input_n"=>.1,"input_p"=>.2,"rhs"=>.5,"signed"=>0.,"max_trace"=>.125,
        "positions"=>[sample,copy(sample)])
    tr = Dict{String,Any}("constrained"=>q,"stride"=>2,"passed"=>true,"correction"=>true)
    t = Dict{String,Any}("causal"=>op,"transfer"=>tr,"metrics"=>Dict("I"=>1.,"psd"=>0.),
        "nodes"=>[Dict("weight"=>.25),Dict("weight"=>.75)])
    @test Runner._bdd_charge_report(t)
    for (field,val) in (("prepare_charge",true),("prepare_kinetic",true),("prepare_constrained",false),
            ("limiter","dyadic"),("drive_boundary","shared"),("verify_transfer",false))
        bad = deepcopy(t)
        bad["causal"][field] = val
        @test_throws ArgumentError Runner._bdd_charge_report(bad)
    end
    for (field,val) in (("key","thermal"),("alpha",-.5),("scale",0.),("lambda",1.),
            ("raw_n",.02),("gap",.1),("reference",Inf),("gain",.2),("signed",.1))
        bad = deepcopy(t)
        bad["transfer"]["constrained"][field] = val
        @test_throws ArgumentError Runner._bdd_charge_report(bad)
    end
    delete!(op,"prepare_constrained")
    @test_throws ArgumentError Runner._bdd_charge_report(t)
end

@testset "Тепловое измерение на сохранённом свободном шаге" begin
    @test_throws ArgumentError Runner._equilibrium_observable_cli(["a","b","c","d"])
    @test_throws ArgumentError Runner._equilibrium_observable_cli(
        ["a","b","c","d","--restart","r","--check","false"])
    est = Runner._bdd_observable_storage(1920,2176,72,23,4,4,6)
    @test est.observable_arrays==358848
    @test est.observable_buffers==1384247296
    @test est.memory==est.observable_buffers+est.disk
    @test_throws ArgumentError Runner._bdd_observable_storage(big(2)^80,2176,72,23,4,48,6)
    mktempdir() do directory
        step,prior = mkdir(joinpath(directory,"step")),mkdir(joinpath(directory,"prior"))
        op = Dict{String,Any}("mode"=>"free","area_order"=>2,"area_rule"=>"midpoint")
        prev = repeat("a",64)
        report = Dict{String,Any}("causal"=>op,"previous_sha256"=>prev)
        files,before = Dict{String,Any}(),Dict{String,Any}()
        for k in ("n","p","U")
            files["bdd_used_"*k] = Runner._equilibrium_binary(step,"bdd_used_"*k,[1.,2.])
            before["bdd_fresh_"*k] = Runner._equilibrium_binary(prior,"bdd_fresh_"*k,[1.,2.])
        end
        transfer = Dict{String,Any}("passed"=>true,"correction"=>false,"stride"=>0)
        t = merge(report,Dict{String,Any}("metrics"=>Dict("roots"=>0),"transfer"=>transfer,
            "used_mu"=>.2,"mode_files"=>files))
        previous = (;root=prior,t=Dict{String,Any}("mode_files"=>before,"fresh_mu"=>.2),digest=prev)
        check(data) = Runner._bdd_observable_transfer((;root=step,t=data),previous,report)
        @test isnothing(check(t))
        for (k,v) in (("passed",false),("stride",1),("correction",true),("kinetic",Dict()))
            @test_throws ArgumentError check(merge(t,Dict("transfer"=>merge(transfer,Dict(k=>v)))))
        end
        for (k,v) in (("previous_sha256",repeat("c",64)),("used_mu",nextfloat(.2)),
                ("preparation",Dict()),("metrics",Dict("roots"=>1)),("causal",merge(op,Dict("mode"=>"neutral"))))
            @test_throws ArgumentError check(merge(t,Dict(k=>v)))
        end
        for field in ("n","p","U")
            bad = deepcopy(t)
            bad["mode_files"]["bdd_used_"*field]["sha256"] = repeat("b",64)
            @test_throws ArgumentError check(bad)
        end
        touch(joinpath(prior,"extra.bin"))
        @test_throws ArgumentError check(t)
        packed = mkdir(joinpath(directory,"packed"))
        shape = (2,2,65,2,4)
        src = Runner._bdd_area_store(packed,shape;packed=true)
        a = [ComplexF64(100k+e+i+j,i-j) for i in 1:2,j in 1:2,e in 1:65,k in 1:2]
        for field in (:n,:p,:r,:h)
            src.put(field,2,0,a)
            src.put(field,4,0,2a)
        end
        rd = Runner._bdd_area_store(packed,shape;previous=true,packed=true,used_only=true)
        for field in (:n,:p,:r,:h)
            @test rd(field,2,1)==a[:,:,:,1]
            @test rd(field,4,2)==2a[:,:,:,2]
        end
        @test_throws ArgumentError rd(:fresh_n,1,1)
        @test_throws ArgumentError Runner._bdd_area_store(packed,shape;used_only=true)
        @test_throws ArgumentError Runner._bdd_area_store(packed,shape;used_only=true,previous=true,mixed=true)
    end
end
end
