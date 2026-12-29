module ModularPhaseCardTests
using Test, TOML
import QCLNEGFRunner as R
include("../support/modular_s.jl")
const S = EquilibriumModularSTests

module PreviousSolver
linked_modular_phase_capabilities() = (;version=0)
end
module IncompleteSolver
linked_modular_phase_capabilities() = (;version=1)
end

@testset "Совместимость фазовой схемы проверяется при вызове" begin
    @test_throws "modular-phases requires QCLNEGF Solver phase API v1" R._require_phase_solver(@__MODULE__)
    @test_throws "Unsupported phase API version" R._require_phase_solver(PreviousSolver)
    @test_throws "_modular_phase_bounds is missing" R._require_phase_solver(IncompleteSolver)
    @test isnothing(R._require_phase_solver(R.LinkedCore))
end

# Один и тот же полевой вход с подготовкой. В первой цепочке пишем
# восемь шагов сразу, во второй после первого читаем fresh с диска.
function field_chains(card,dir,parent,rule,settings)
    field = card("positive",1)
    f = R.run_modular_phase_card(field,dir("Fp");restart=parent("Z"))
    swap = card("swap",1;v=merge(rule,Dict("exchange"=>.01)))
    c = R.run_modular_phase_card(swap,dir("C0");restart=parent("Fp"),from=:used)
    f0,c0 = (only(t["checks"])["files"] for t in (f,c))
    @test f0["used_U"]==c0["used_U"]
    @test all(k->f0[k]!=c0[k],("used_n","used_p"))
    prep = merge(settings,Dict("flux_steps"=>2))
    start = card("prepare_one",1;prep="transfer",steps=4,history=2,v=prep)
    block = card("prepare_eight",1;prep="transfer",steps=4,history=2,v=prep,free=8)
    tail = card("tail",1;free=7)
    replay = card("repeat_eight",1;free=8)
    for (k,origin) in (("H","Fp"),("C","C0"))
        full = R.run_modular_phase_card(block,dir(k*"8");restart=parent(origin),from=:used)
        first_step = R.run_modular_phase_card(start,dir(k*"1");restart=parent(origin),from=:used)
        p1 = parent(k*"1")
        rest = R.run_modular_phase_card(tail,dir(k*"7");restart=p1,from=:fresh)
        p7 = parent(k*"7")
        @test full["previous_sha256"]==first_step["previous_sha256"]==parent(origin)[2]
        @test full["preparation"]==first_step["preparation"]
        @test rest["previous_sha256"]==p1[2] && rest["restart_mode"]=="fresh"
        @test !haskey(rest,"preparation")
        refs = [(p1...,1)]
        append!(refs,[(p7...,i) for i in 1:7])
        proof = R.run_modular_phase_card(replay,dir(k*"proof");restart=p1,from=:used,replay=refs)
        @test proof["schema"]=="qcl-modular-phase-replay/v1"
        @test [(r["summary_sha256"],r["step"]) for r in proof["replay"]]==
            [(digest,j) for (_,digest,j) in refs]
        split = [first_step["checks"];rest["checks"]]
        @test length(full["checks"])==length(split)==length(proof["checks"])==8
        for (i,(root,_,j)) in enumerate(refs)
            row = full["checks"][i]
            files = row["files"]
            @test files==split[i]["files"]==proof["checks"][i]["files"]
            @test row["failures"]==split[i]["failures"]==proof["checks"][i]["failures"]
            @test row["phase_audit"]==split[i]["phase_audit"]==proof["checks"][i]["phase_audit"]
            @test row["rows"]==split[i]["rows"]==proof["checks"][i]["rows"]
            for (name,meta) in files
                @test S.digest(joinpath(dir(k*"8"),"step_$i",name*".bin"))==
                    S.digest(joinpath(root,"step_$j",name*".bin"))==meta["sha256"]
            end
        end
        last_step = R.run_modular_phase_card(field,dir(k*"last");restart=parent(k*"8"),
            from=:used,replay=:last)
        @test only(last_step["replay"])["step"]==8
        @test only(last_step["checks"])["files"]==last(split)["files"]
        # Неверный хеш и подлинный, но чужой исходный used — разные отказы.
        bad = dir("bad")
        @test_throws "changed phase parent" R.run_modular_phase_card(tail,bad;
            restart=(p1[1],p7[2]),check=true)
        @test_throws "discontinuous phase replay reference" R.run_modular_phase_card(replay,bad;
            restart=parent(origin),from=:used,replay=refs,check=true)
        @test !ispath(bad)
    end
end

function exercise(root;chains_only=false)
    S.fixture(root)
    dir(k) = joinpath(root,k)
    parent(k) = (dir(k),S.digest(joinpath(dir(k),"summary.toml")))
    nodes,weights = [-.25,.25],[.5,.5]
    rule = Dict{String,Any}("nodes"=>nodes,"weights"=>weights,"gamma_degree"=>7,
        "phase_la"=>"aligned","transfer"=>"resolved","regularize"=>false,
        "reduce_la"=>false,"real_history"=>false,"grouped_free_la"=>true,"flux_steps"=>0)
    function card(name,h;free=1,prep="none",steps=0,history=0,v=rule,explicit=true)
        extra = explicit ? (;schema="qcl-modular-phase-input/v1",phase_rule=v) : (;)
        S.card(root,name,"S1";shift=h,free,offgrid=3,la_sampling="resolved",backend="band",
            dispersion="causal",accelerator="diagonal",check_pairs=true,history,save_free=true,
            prepare=prep,steps,extra...)
    end
    zero = card("zero",0;free=2,prep="thermal",steps=2)
    settings = merge(rule,Dict("regularize"=>true,"reduce_la"=>true,"real_history"=>true))
    if chains_only
        R.run_modular_phase_card(zero,dir("Z"))
        return field_chains(card,dir,parent,rule,settings)
    end
    ref = card("direct",0;free=2,prep="thermal",steps=2,explicit=false)
    bad = dir("bad")
    @test_throws ArgumentError R.run_modular(zero,bad;check=true)
    @test_throws ArgumentError R.run_modular_phase_card(ref,bad;check=true)
    @test_throws ArgumentError R.run_modular_phases(zero,bad;nodes,weights,check=true)
    base = joinpath(root,"base.toml")
    original = read(base)
    grouped = merge(TOML.parsefile(base),Dict("bdd_kernel_groups"=>1,"bdd_kernel_reduced"=>true))
    open(io->TOML.print(io,grouped),base,"w")
    @test_throws "modular kernel groups" R.run_modular_phase_card(zero,bad;check=true)
    write(base,original)
    for (key,value) in ("gamma_degree"=>true,"grouped_free_la"=>1,"transfer"=>"joint",
            "flux_steps"=>-1,"blocked_la"=>1,"blocked_la"=>true,"reuse_pairs"=>1,"reuse_pairs"=>true,"spaced_history"=>1,"spaced_history"=>true,"extra"=>0,"nodes"=>[1,2],"weights"=>[.4,.6],"phase_la"=>"auto")
        wrong = card("wrong",0;v=merge(rule,Dict(key=>value)))
        @test_throws ArgumentError R.run_modular_phase_card(wrong,bad;check=true)
    end
    wrong = card("damped_zero",0;prep="damped",steps=1)
    @test_throws ArgumentError R.run_modular_phase_card(wrong,bad;check=true)
    for (key,value) in ("accelerator"=>"none","model"=>"S0")
        path = card("conflict",1;prep="transfer",steps=2,v=merge(rule,Dict("flux_steps"=>1)))
        conf = TOML.parsefile(path)
        conf[key] = value
        open(io->TOML.print(io,conf),path,"w")
        @test_throws ArgumentError R.run_modular_phase_card(path,bad;check=true)
    end
    planned = R.run_modular_phase_card(zero,bad;check=true)
    @test planned["request"]==TOML.parsefile(zero)
    @test !haskey(planned,"method_usage")
    @test planned["input_sha256"]==S.digest(zero)
    @test !ispath(bad)
    z = R.run_modular_phase_card(zero,dir("Z"))
    direct = R.run_modular_phases(ref,dir("D");nodes,weights,degree=7,grouped_free_la=true)
    @test z["operator"]==direct["operator"]
    @test z["checks"]==direct["checks"]
    @test z["preparation"]==direct["preparation"]
    @test z["method_usage"]==direct["method_usage"]
    @test z["method_usage"]["linear_steps"]==length(z["preparation"])
    prior = deepcopy(z)
    delete!(prior,"method_usage")
    foreach(r->delete!(r,"usage"),prior["preparation"])
    @test isnothing(R._modular_check_usage(prior))
    @test R._modular_method_usage(prior)["phase"]["operator_counts"]=="unavailable"
    @test z["request"]["phase_rule"]==rule
    replay = card("replay",0)
    repeat = R.run_modular_phase_card(replay,dir("R");restart=parent("Z"),from=:used,replay=:last)
    @test only(repeat["checks"])["files"]==last(z["checks"])["files"]
    @test repeat["previous_sha256"]==parent("Z")[2]
    @test only(repeat["replay"])["step"]==2
    saved = joinpath(dir("Z"),"summary.toml")
    intact = read(saved)
    # Новый хеш подтверждает только файл. Проверяем и маршрут родителя.
    for (key,value) in ("free"=>1,"phase_la"=>"overlap")
        altered = TOML.parsefile(saved)
        altered["execution_route"][key] = value
        open(io->TOML.print(io,altered),saved,"w")
        @test_throws "inconsistent modular discretization" R.run_modular_phase_card(replay,bad;
            restart=parent("Z"),from=:used,replay=:last,check=true)
        write(saved,intact)
    end
    altered = TOML.parsefile(saved)
    altered["method_usage"]["free_steps"] += 1
    open(io->TOML.print(io,altered),saved,"w")
    @test_throws "inconsistent modular method usage" R.run_modular_phase_card(replay,bad;
        restart=parent("Z"),from=:used,replay=:last,check=true)
    write(saved,intact)
    altered = TOML.parsefile(saved)
    last(altered["checks"])["metrics"]["I"] += 0.1
    open(io->TOML.print(io,altered),saved,"w")
    @test_throws "phase replay diagnostics mismatch" R.run_modular_phase_card(replay,dir("tampered");
        restart=parent("Z"),from=:used,replay=:last)
    write(saved,intact)
    @test_throws ArgumentError R.run_modular_phase_card(replay,bad;restart=parent("Z"),replay=:last)
    for mode in ("fixed_width","mean")
        ctrl = card(mode,0;free=2,prep="thermal",steps=2,v=merge(rule,Dict("transfer"=>mode)))
        control = R.run_modular_phase_card(ctrl,dir(mode*"_steps"))
        @test control["operator"]["rule"]["transfer"]==mode
        initial,second = control["checks"]
        @test initial["powers"]==z["checks"][1]["powers"]
        @test initial["energy"]==z["checks"][1]["energy"]
        @test all(initial["files"]["fresh_"*k]==second["files"]["used_"*k] for k in ("n","p","U"))
        @test_throws ArgumentError R.run_modular_phase_card(replay,bad;restart=parent(mode*"_steps"),check=true)
    end
    field = card("field",-1)
    f = R.run_modular_phase_card(field,dir("F");restart=parent("Z"))
    @test f["shift"] == -3 && f["voltage"]<0
    @test all(only(f["checks"])["files"]["used_"*k]==last(z["checks"])["files"]["fresh_"*k]
              for k in ("n","p","U"))
    @testset "Два старта, восемь шагов и рестарт 1+7" begin
        field_chains(card,dir,parent,rule,settings)
    end
    for h in (-1,9)
        wrong = card("wrong",h;prep="transfer",steps=3,history=2,v=merge(settings,Dict("flux_steps"=>1)))
        @test_throws ArgumentError R.run_modular_phase_card(wrong,bad;check=true)
    end
    negative = card("negative",-1;prep="transfer",steps=3,history=2,v=settings)
    negative_result = R.run_modular_phase_card(negative,dir("N");restart=parent("F"),from=:used)
    @test !haskey(negative_result,"flux_steps")
    @test all(!haskey(x["metrics"],"flux_peak") for x in negative_result["preparation"])
    @test negative_result["history_storage"]=="real_diagonal"
    @test negative_result["history_policy"]=="retry_peak"
    @test negative_result["preparation_scatter"]=="sum_common_la"
    @test !haskey(negative_result,"number_transfer")
    numbered = merge(settings,Dict("number_metric"=>true))
    @test_throws ArgumentError R.run_modular_phase_card(card("wrong",-1;v=numbered),bad;check=true)
    @test_throws ArgumentError R.run_modular_phase_card(card("wrong",-1;prep="transfer",steps=3,history=2,
        v=merge(numbered,Dict("real_history"=>false))),bad;check=true)
    with_number = card("numbered",-1;prep="transfer",steps=4,history=2,v=numbered)
    joint = R.run_modular_phase_card(with_number,dir("J");restart=parent("F"),from=:used)
    @test !haskey(negative_result,"number_metric")
    @test joint["number_metric"]=="before" && joint["operator"]==negative_result["operator"]
    @test joint["method_usage"]["phase"]["number_predictions"]==length(joint["preparation"])
    @test all(x->haskey(x["mixing"],"number_prediction"),joint["preparation"])
    @test first(joint["preparation"])["metrics"]==first(negative_result["preparation"])["metrics"]
    jr = R.run_modular_phase_card(field,dir("Jr");restart=parent("J"),from=:used,replay=:last)
    @test !haskey(jr,"number_metric") && jr["checks"][1]["files"]==joint["checks"][1]["files"]
    @testset "Явная подготовка с контролем заряда" begin
        methodcard(method;rule_settings=settings) = card("charge_"*method,-1;prep="transfer",
            steps=4,history=2,v=merge(rule_settings,Dict("charge_method"=>method)),free=2)
        for (method,other) in (("bad",settings),("metric",merge(settings,Dict("number_metric"=>false))),
                ("constrained",numbered),("anderson",merge(settings,Dict("transfer"=>"mean"))),
                ("krylov",merge(settings,Dict("phase_la"=>"overlap"))),
                ("drift_krylov",merge(settings,Dict("phase_la"=>"overlap"))),
                ("drift_krylov",numbered),
                ("filling",merge(settings,Dict("real_history"=>false))))
            @test_throws ArgumentError R.run_modular_phase_card(methodcard(method;rule_settings=other),bad;check=true)
        end
        # Опубликованная привязка без новых ключей остаётся пригодна для прежних входов.
        if !hasmethod(R.LinkedCore.linked_modular_phase_prepare,Tuple{Any,Any},(:charge_method,))
            @test_throws "requires a Solver" R.run_modular_phase_card(methodcard("metric"),bad;check=true)
        else
            api = R.LinkedCore.linked_modular_phase_capabilities()
            methods = ["anderson","metric","constrained","krylov","filling"]
            if get(api,:drift_krylov,false)
                push!(methods,"drift_krylov")
            else
                @test_throws "requires a Solver" R.run_modular_phase_card(methodcard("drift_krylov"),bad;check=true)
            end
            for method in methods
                input = methodcard(method)
                opts = (;restart=parent("F"),from=:used)
                plan = R.run_modular_phase_card(input,bad;opts...,check=true)
                @test plan["charge_method"]==method && !ispath(bad)
                @test plan["phase_budget"]["extra_bytes"]>joint["phase_budget"]["extra_bytes"]
                result = R.run_modular_phase_card(input,dir(method);opts...)
                @test result["phase_budget"]==plan["phase_budget"]
                @test result["operator"]==joint["operator"]
                @test haskey(result,"number_metric")==(method=="metric")
                @test result["request"]["phase_rule"]["charge_method"]==method
                c = last(result["preparation"])["charge"]
                u = result["method_usage"]["phase"]["charge"]
                @test c["checked"] && u["attempts"]==u["applied"]+u["rejected"]>0
                @test u["raw_calls"]>=u["checked"]>=1 && u["method"]==method
                @test u["exhausted"] || u["ready"] || u["legacy_stop"]
                firstrow,lastrow = result["checks"]
                @test c["Q"]≈firstrow["metrics"]["I"]-1. atol=1.e-12
                @test c["D"]≈lastrow["metrics"]["I"]-firstrow["metrics"]["I"] atol=2.e-12
                if method=="metric"
                    @test firstrow["files"]==only(joint["checks"])["files"]
                    @test c["prediction"]==last(result["preparation"])["mixing"]["number_prediction"]
                end
                replayed = R.run_modular_phase_card(field,dir(method*"_repeat");
                    restart=parent(method),from=:used,replay=:last)
                @test replayed["charge_origin"]==method && !haskey(replayed,"charge_method")
                @test only(replayed["checks"])["files"]==lastrow["files"]
                corrupt = deepcopy(result)
                corrupt["method_usage"]["phase"]["charge"]["attempts"] += 1
                @test_throws "inconsistent modular method usage" R._modular_check_usage(corrupt)
                if method=="drift_krylov"
                    p = plan["phase_budget"]
                    @test p["drift_plan"]==R._equilibrium_plain(api.drift_plan)
                    @test p["drift_plan"]["max_columns"]==3
                    baseline = R.run_modular_phase_card(methodcard("krylov"),bad;opts...,check=true)
                    @test p["extra_bytes"]==baseline["phase_budget"]["extra_bytes"]+2p["state_bytes"]
                    @test 1<=u["attempts"]<=2 && c["tangent_calls"]<=10
                    @test c["detail"]["accepted"]==c["accepted"]
                    @test_throws "changed phase restart charge method" R.run_modular_phase_card(
                        input,bad;restart=parent("krylov"),check=true)
                    broken = deepcopy(result)
                    broken["phase_budget"]["drift_plan"]["max_columns"] = 4
                    @test_throws "drift Krylov plan" R._modular_check_usage(broken)
                    broken = deepcopy(result)
                    last(broken["preparation"])["charge"]["detail"]["raw_calls"] = 0
                    @test_throws "drift Krylov usage" R._modular_check_usage(broken)
                end
            end
            @test_throws "changed phase restart charge method" R.run_modular_phase_card(
                methodcard("metric"),bad;restart=parent("anderson"),check=true)
            @test_throws "changed phase restart charge method" R.run_modular_phase_card(
                negative,bad;restart=parent("metric"),check=true)
        end
    end
    spaced = merge(numbered,Dict("spaced_history"=>true))
    @test_throws ArgumentError R.run_modular_phase_card(card("wrong",-1;prep="transfer",steps=4,
        history=2,v=spaced),bad;check=true)
    chron = card("chron",-1;prep="transfer",steps=4,history=3,v=spaced)
    alt = R.run_modular_phase_card(chron,dir("A");restart=parent("F"),from=:used)
    @test !haskey(joint,"history_spacing")
    @test alt["history_spacing"]=="alternate_old" && alt["operator"]==joint["operator"]
    @test alt["method_usage"]["phase"]["spaced_steps"]==1
    @test [x["mixing"]["history_steps"] for x in alt["preparation"]]==[[1],[1,2],[1,2,3],[1,3,4]]
    ar = R.run_modular_phase_card(field,dir("Ar");restart=parent("A"),from=:used,replay=:last)
    @test !haskey(ar,"history_spacing") && ar["checks"][1]["files"]==alt["checks"][1]["files"]
    odds = merge(settings,Dict("number_transfer"=>"odds"))
    @test_throws ArgumentError R.run_modular_phase_card(card("wrong",-1;v=odds),bad;check=true)
    @test_throws ArgumentError R.run_modular_phase_card(card("wrong",-1;prep="transfer",steps=3,history=2,
        v=merge(settings,Dict("number_transfer"=>"unknown"))),bad;check=true)
    choice = card("odds",-1;prep="transfer",steps=3,history=2,v=odds)
    alt = R.run_modular_phase_card(choice,dir("O");restart=parent("F"),from=:used)
    @test alt["number_transfer"]=="odds" && alt["operator"]==negative_result["operator"]
    @test alt["method_usage"]["phase"]["odds_steps"]==length(alt["preparation"])
    @test all(haskey(x["metrics"],"odds_offset") && abs(x["metrics"]["after"]-1.)<1e-10
        for x in alt["preparation"])
    o = R.run_modular_phase_card(field,dir("Or");restart=parent("O"),from=:used,replay=:last)
    @test !haskey(o,"number_transfer") && o["checks"][1]["files"]==alt["checks"][1]["files"]
    shared = card("shared",-1;prep="transfer",steps=3,history=2,v=merge(settings,Dict("reuse_pairs"=>true)))
    fast = R.run_modular_phase_card(shared,dir("shared_out");restart=parent("F"),from=:used)
    @test fast["preparation_sigma"]=="identical_pairs"
    tracked = fast["method_usage"]["phase"]
    @test tracked["operator_counts"]=="recorded"
    @test tracked["reused_pairs"]==sum(r->r["usage"]["reused_pairs"],fast["preparation"])>0
    @test negative_result["method_usage"]["phase"]["reused_pairs"]==0
    @test !haskey(negative_result,"preparation_sigma")
    @test fast["operator"]==negative_result["operator"]
    @test fast["checks"][1]["files"]==negative_result["checks"][1]["files"]
    reread = R.run_modular_phase_card(field,dir("direct_out");restart=parent("shared_out"),from=:used,replay=:last)
    @test !haskey(reread,"preparation_sigma") && reread["checks"][1]["files"]==fast["checks"][1]["files"]
    accel = card("blocked",-1;prep="transfer",steps=3,history=2,v=merge(settings,Dict("blocked_la"=>true)))
    b = R.run_modular_phase_card(accel,dir("B");restart=parent("F"),from=:used)
    @test b["preparation_scatter"]=="blocked_common_la_128"
    @test b["method_usage"]["phase"]["common_la_calls"]==0
    @test b["method_usage"]["phase"]["blocked_la_calls"]==length(nodes)*length(b["preparation"])
    @test b["phase_budget"]["la_block_bytes"]>0
    @test b["phase_budget"]["preparation_bytes"]==negative_result["phase_budget"]["preparation_bytes"]+
        b["phase_budget"]["la_block_bytes"]
    @test b["operator"]==negative_result["operator"]
    @test b["checks"][1]["profile"]≈negative_result["checks"][1]["profile"] rtol=1e-10
    br = R.run_modular_phase_card(field,dir("Br");restart=parent("B"),from=:used,replay=:last)
    @test br["checks"][1]["files"]==b["checks"][1]["files"]
    @test_throws ArgumentError R._modular_phases_cli([zero,bad,"--restart",dir("Z")])
    @test_throws ArgumentError R._modular_phases_cli([zero,bad,"--sha256",parent("Z")[2]])
    @test_throws ArgumentError R._modular_phases_cli([zero,bad,"--check","false"])
    code = redirect_stdout(devnull) do
        R.main(["modular-phases",replay,bad,"--restart",dir("Z"),"--sha256",parent("Z")[2],
                "--from","used","--repeat","true","--check","true"])
    end
    @test code==0
    @test !ispath(bad)
end

@testset "Явная фазовая карточка и повтор из used" begin
    # При прямом запуске с именем нового каталога сохраняем обе цепочки
    # для независимого чтения. Обычный набор тестов не оставляет файлов.
    if !isempty(ARGS) && abspath(PROGRAM_FILE)==@__FILE__
        exercise(mkdir(abspath(only(ARGS)));chains_only=true)
    elseif haskey(ENV,"QCL_PHASE_TEST_OUTPUT")
        exercise(mkdir(abspath(ENV["QCL_PHASE_TEST_OUTPUT"])))
    else
        mktempdir(exercise)
    end
end
end
