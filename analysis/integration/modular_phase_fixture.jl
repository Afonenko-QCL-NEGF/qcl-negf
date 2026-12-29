module PhaseFixture
using Pkg, TOML, SHA, LinearAlgebra
import QCLNEGFRunner as R
include(joinpath(pkgdir(R),"test","support","modular_s.jl"))
const S = EquilibriumModularSTests

function produce(folder)
    BLAS.set_num_threads(1)
    root = abspath(folder)
    mkdir(root)
    S.fixture(root)
    path(k) = joinpath(root,k)
    signature(k) = S.digest(joinpath(path(k),"summary.toml"))
    function stage(name,h,parent,mode,n,steps;repeat=false,swap=false,method=nothing)
        v = Dict("nodes"=>[-.25,.25],"weights"=>[.5,.5],"gamma_degree"=>7,"transfer"=>"resolved",
            "phase_la"=>"aligned","regularize"=>mode=="transfer","reduce_la"=>steps>0,
            "flux_steps"=>0,"real_history"=>steps>0,"grouped_free_la"=>true)
        swap && (v["exchange"]=.01)
        steps>0 && (v["blocked_la"]=true)
        steps>0 && (v["reuse_pairs"]=true)
        if !isnothing(method)
            v["charge_method"] = method
        elseif mode=="transfer"
            v["number_transfer"] = "odds"
            v["number_metric"] = true
        end
        card = S.card(root,name,"S1";schema="qcl-modular-phase-input/v1",phase_rule=v,free=n,
            shift=h,offgrid=3,la_sampling="resolved",backend="band",dispersion="causal",
            accelerator="diagonal",check_pairs=true,history=2,save_free=true,prepare=mode,steps)
        args = ["modular-phases",card,path(name)]
        if !isnothing(parent)
            append!(args,["--restart",path(parent),"--sha256",signature(parent),
                "--from",mode=="transfer" || repeat || swap ? "used" : "fresh"])
        end
        repeat && append!(args,["--repeat","true"])
        redirect_stdout(devnull) do
            R.main([args;"--check";"true"])==0 || error("plan failed for $name")
        end
        !ispath(path(name)) || error("plan wrote results")
        R.main(args)==0 || error("producer failed for $name")
        return signature(name)
    end
    receipts = Dict("Z"=>stage("Z",0,nothing,"thermal",2,3),
        "R"=>stage("R",0,"Z","none",1,0;repeat=true),
        "F"=>stage("F",-1,"Z","none",1,0),
        "H"=>stage("H",-1,"F","transfer",2,4),
        "T"=>stage("T",-1,"H","none",1,0;repeat=true),
        "C0"=>stage("C0",-1,"F","none",1,0;swap=true),
        "C"=>stage("C",-1,"C0","transfer",2,4),
        "V"=>stage("V",-1,"C","none",1,0;repeat=true))
    if hasmethod(R.LinkedCore.linked_modular_phase_prepare,Tuple{Any,Any},(:charge_method,))
        methods = ["anderson","metric","constrained","krylov","filling"]
        get(R.LinkedCore.linked_modular_phase_capabilities(),:drift_krylov,false) &&
            push!(methods,"drift_krylov")
        for method in methods
            name = "X"*method
            receipts[name] = stage(name,-1,"F","transfer",2,4;method)
            receipts[name*"r"] = stage(name*"r",-1,name,"none",1,0;repeat=true)
        end
    end
    return receipts
end

if abspath(PROGRAM_FILE)==@__FILE__
    produce(only(ARGS))
end
end
