module EquilibriumCausalWidthFloorTests
using Test, TOML, Unitful
import QCLNEGFRunner as R

function plan(a)
    input=(;nz=7,cfg=Dict("rank"=>7,"rings"=>2,"field_steps"=>1050))
    grid=(;length=776,pad=8)
    return R._bdd_causal_storage(input,grid,2,(;kernel=23520),a.subdivisions,
        a.interpolation,a.area_order,a.area_rule,a.area_stencil,a.thermal_scattering,
        a.prepare_steps,a.prepare_history,true,false,false,a.prepare_charge,a.drive_boundary,
        a.prepare_kinetic,a.prepare_constrained,a.source_steps,a.source_history,a.source_budget,
        a.contour_charge,false,a.prepare_metric)
end

# Протокол наблюдателя с окном длины два. На втором шаге большая
# поправка, на третьем отказ от прогноза, на четвёртом поправка покидает окно.
function observations(contour)
    state=(;U=zeros(3),mu=-.25)
    watch=R._bdd_width_observer(state)
    log=NamedTuple[]
    for j in 1:4
        previous=state
        raw=j==2 ? [1.,-1.,0.] : copy(previous.U)
        c=j==1 ? [1.] : j==2 ? [-.5,1.5] : [0.,1.]
        state=(;U=j==1 ? zeros(3) : [.75,-.75,0.],mu=-.2,width=ones(12,3,2))
        small=j in (1,4)
        denominators=small ? [0.,0.,0.,(1.e-10)^2,(1.e-10/sqrt(3))^2,(1.e-11)^2] :
            [1.,.25,.25,2.,2*(.125)^2,(.125)^2]
        row=(;j,mu_in=previous.mu,state.mu,Iold=j==2 ? 1.125 : 1.,I=1.,
            rP=.1,residual=.03,check=0.,psd=.01,limited=2,c,
            extra=j in (2,3),accepted=j==2,wn_thermal=.2,wp_thermal=.1,
            dU=j==2 ? 1. : 0.,profile_L1=j==2 ? .25 : 0.,
            floor=(;denominators,limited=fill(small,3)))
        if contour
            row=(;row...,contour=(;T=1.,B=0.,left=0.,right=0.,side_bound=0.,
                side_order=8,direct_I=.875,direct_L1=.125))
        end
        watch.observe((;row,previous,state,backtracks=j==3 ? 4 : 0,
            out=(;U=raw,profile=[.25,.5,.25])))
        push!(log,row)
    end
    return watch,(;state,log)
end

function save_step(root,metric,contour)
    t=Dict{String,Any}(k=>Dict() for k in ("identities","source_identity","versions","bdd_applied"))
    t["schema"]=R._BDD_CAUSAL_SCHEMA
    t["input_sha256"],t["restart_sha256"],t["previous_sha256"]=repeat.(("a","b","c"),64)
    t["mode_endian"]="little"
    t["process"],t["physical_validation"]="completed","pending"
    t["bdd_layout"]=Dict("axes"=>Dict("contour"=>Dict("stride"=>1),"la"=>Dict("shifts"=>[0,1])))
    t["configuration"]=Dict("cells"=>[2,1],"rank"=>2,"rings"=>2)
    # kT=1 в единицах E₀, число физических ячеек отличается от ранга.
    t["passport"]=Dict("lattice_K"=>140.,"E0_eV"=>ustrip(u"eV",R.QCLDomain.CODATA.kᴮₑᵥ*140u"K"))
    t["rule"]=Dict("length"=>3,"pad"=>2)
    op=t["causal"]=Dict{String,Any}("mode"=>"neutral","subdivisions"=>2,"interpolation"=>"hermite5",
        "area_order"=>2,"area_format"=>"hermitian-v1","area_rule"=>"midpoint","area_stencil"=>7,
        "prepare_history"=>2,"prepare_steps"=>4,"prepare_metric"=>String(metric))
    contour && (op["contour_charge"]=true)
    nodes=R.LinkedCore.linked_bdd_causal_nodes(2;area_rule=:midpoint)
    t["nodes"]=R._equilibrium_plain(nodes)
    free=deepcopy(t)
    for key in ("prepare_metric","prepare_history","prepare_steps")
        delete!(free["causal"],key)
    end
    merge!(free["causal"],Dict("mode"=>"free","verify_transfer"=>true))
    store=R._bdd_area_store(root,(2,2,3,2,4);packed=true)
    for name in R._BDD_AREA_NAMES, j in 1:4
        v=name===:fresh_p ? 2j : name===:fresh_n ? j : 0
        store.put(name,j,0,fill(ComplexF64(v),2,2,3,2))
    end
    watch,preparation=observations(contour)
    a=zeros(3,2)
    energy_groups=(;n=3,stride=0,shifts=[0,2,2],active=fill(true,3),
        offsets=[2],period=2,labels=[1,2],groups=2)
    result=(;used=(;U=zeros(3)),fresh=(;U=[-1.,0.,1.],mu=-.125),used_mu=-.125,
        data=(;T=a,D=a,I=a,FA=a),rule=(;length=3,pad=2),nodes,energy_groups,preparation,
        metrics=(;I=1.,roots=0,rP=0.,mean=0.,dU=0.),currents=(;current=zeros(4)))
    if contour
        charge=(;Q=1.,side_bound=0.,rP=0.,mean=0.,dU=0.,direct_rP=0.,direct_mean=0.,
            direct_dU=0.,side_order=8,profile=[.25,.5,.25],direct_U=zeros(3),left=a,right=a)
        result=(;result...,contour=charge,contour_charge=true,fresh=(;result.fresh...,contour_charge=true))
    end
    R._bdd_causal_save!(t,root,result,store;observations=watch)
    R._equilibrium_publish(root,t)
    return t,free
end

@testset "Ограничение весов Андерсона на I и T" begin
    for (metric,base,contour) in ((:joint_floor,:joint,false),(:contour_floor,:contour,true))
        args=["card","source","output","--restart","base","--interpolation","hermite5",
            "--area-order","2","--area-rule","midpoint","--area-stencil","7","--prepare-steps","4",
            "--prepare-history","2","--prepare-metric",String(metric),"--check","true"]
        contour && append!(args,["--contour-charge","true"])
        opt=R._equilibrium_causal_options(args)
        @test opt.check && opt.prepare_metric===metric && opt.contour_charge===contour
        valid=(4,2,2,:midpoint,:neutral,1.,false)
        @test R._bdd_width_control(valid...;prepare_metric=metric)
        for (i,v) in ((1,0),(2,0),(3,0),(4,:gauss),(5,:free),(5,:driven),(6,.5),(7,true))
            @test_throws ArgumentError R._bdd_width_control(Base.setindex(valid,v,i)...;prepare_metric=metric)
        end
        controls=(contour,metric,:neutral,:midpoint,2,:direct,false,1.,"base")
        @test R._bdd_contour_control(controls...)===(contour ? true : nothing)
        @test_throws ArgumentError R._bdd_contour_control(Base.setindex(controls,!contour,1)...)
        estimate,old=plan(opt),plan((;opt...,prepare_metric=base))
        @test estimate.prepare_triangle==old.prepare_triangle
        @test all(k->estimate[k]-old[k]==2*4*1024,(:memory,:disk,:prepare_buffers,:prepare_log))
        @test_throws ArgumentError plan((;opt...,contour_charge=!contour))
        for bad in ((;mode=:free),(;area_rule=:gauss),(;width_mix=.5),(;area_refine=true),
                (;prepare_history=0),(;prepare_steps=0),(;restart=nothing),(;contour_charge=!contour),
                (;prepare_metric=String(metric)),(;transport_sha256=repeat("a",64)))
            @test_throws ArgumentError R.causal_equilibrium_step("","","";opt...,bad...)
        end
        if contour
            for (i,v) in ((3,:free),(3,:driven),(4,:gauss),(5,0),(6,:real),(7,true),(8,.5),(9,nothing))
                @test_throws ArgumentError R._bdd_contour_control(Base.setindex(controls,v,i)...)
            end
            @test_throws ArgumentError R.causal_equilibrium_step("","","";opt...,thermal_scattering=:real)
        end
        @test_throws ArgumentError R._equilibrium_causal_cli(["a","b","c","--prepare-metric",String(metric)])
        mktempdir() do root
            t,free=save_step(root,metric,contour)
            saved=TOML.parsefile(joinpath(root,"summary.toml"))
            @test saved["preparation"]==t["preparation"] && R._bdd_width_report(saved)
            rows=saved["preparation"]["log"]
            @test [r["floor"]["limited"][1] for r in rows]==[true,false,false,true]
            @test rows[3]["backtracks"]==4 && rows[3]["limited"]===2
            @test rows[2]["floor"]==rows[3]["floor"] && rows[1]["floor"]==rows[4]["floor"]
            repeated=R._bdd_causal_restart(root,deepcopy(t))
            direct=R._bdd_causal_restart(root,deepcopy(free))
            @test direct.mu==repeated.mu==-.125 && direct.U==repeated.U==[-1.,0.,1.]
            @test !hasproperty(repeated,:preparation) && !hasproperty(direct,:width)
            @test get(direct,:contour_charge,false)===contour
            for (name,scale) in ((:fresh_n,1),(:fresh_p,2)), j in 1:4
                @test direct.get(name,j,0)==repeated.get(name,j,0)==fill(ComplexF64(scale*j),2,2,3,2)
            end
            for (key,value) in (("denominators",zeros(5)),("denominators",zeros(Int,6)),
                    ("denominators",[NaN,0.,0.,1.,1.,1.]),("limited",fill(true,2)),
                    ("limited",ones(Int,3)),("unexpected",1))
                bad=deepcopy(saved)
                bad["preparation"]["log"][1]["floor"][key]=value
                @test_throws ArgumentError R._bdd_width_report(bad)
            end
            for i in 1:6
                bad=deepcopy(saved)
                bad["preparation"]["log"][1]["floor"]["denominators"][i]=i<=3 ? -1. : 0.
                @test_throws ArgumentError R._bdd_width_report(bad)
            end
            for (i,x) in ((1,2.),(2,1.1),(3,1.1),(4,1.),(5,.1),(5,.01),(6,.5))
                bad=deepcopy(saved)
                bad["preparation"]["log"][2]["floor"]["denominators"][i]=x
                @test_throws ArgumentError R._bdd_width_report(bad)
            end
            for i in 1:3
                bad=deepcopy(saved)
                bad["preparation"]["log"][4]["floor"]["limited"][i]=false
                @test_throws ArgumentError R._bdd_width_report(bad)
            end
            # Подмена первой тройки изменяет подпись даже при допустимом знаке.
            bad=deepcopy(saved)
            bad["preparation"]["log"][2]["floor"]["denominators"][2]=.3
            R._equilibrium_publish(root,bad)
            @test_throws ArgumentError R._bdd_causal_restart(root,deepcopy(free))
            # И после пересборки подписей проверяем сами масштабы и принадлежность метрике.
            function reseal!(report)
                R._equilibrium_publish(root,R._bdd_causal_seal(report),"causal.toml")
                report["causal_sha256"]=R._linked_file_digest(joinpath(root,"causal.toml"))
                R._equilibrium_publish(root,report)
            end
            bad=deepcopy(saved)
            bad["preparation"]["log"][3]["floor"]=deepcopy(rows[4]["floor"])
            reseal!(bad)
            @test_throws ArgumentError R._bdd_causal_restart(root,deepcopy(free))
            legacy=deepcopy(saved)
            legacy["causal"]["prepare_metric"]=String(base)
            reseal!(legacy)
            @test_throws ArgumentError R._bdd_causal_restart(root,deepcopy(free))
            for r in legacy["preparation"]["log"]
                delete!(r,"floor")
            end
            reseal!(legacy)
            @test R._bdd_causal_restart(root,deepcopy(free)).U==direct.U
            legacy["causal"]["prepare_metric"]=String(metric)
            reseal!(legacy)
            @test_throws ArgumentError R._bdd_causal_restart(root,deepcopy(free))
            reseal!(saved)
            open(joinpath(root,"bdd_width.bin"),"r+") do io
                write(io,0.)
            end
            @test_throws ArgumentError R._bdd_causal_restart(root,deepcopy(free))
        end
    end
end
end
