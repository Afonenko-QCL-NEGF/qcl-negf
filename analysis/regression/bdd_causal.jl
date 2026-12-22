# При каждой сетке подстановки строится собственное правило, исходная
# сетка БДД одна. В отчёте --check нет выгрузки матриц.
function check_causal(card,source,base)
    for m in (1,2,4)
        out = joinpath(base,"m$m")
        options = ["--subdivisions",string(m),"--interpolation","linear"]
        args = ["equilibrium-causal",card,source,out,options...]
        open(out*".toml","w") do io
            redirect_stdout(io) do
                iszero(Runner.main([args...,"--check","true"])) || error("causal plan")
            end
        end
        @assert !ispath(out)
        m==2 || continue
        iszero(Runner.main(args)) || error("causal neutral")
        next = joinpath(base,"m2-free")
        iszero(Runner.main(["equilibrium-causal",card,source,next,options...,
            "--restart",out,"--mode","free"])) || error("causal free")
        plan = TOML.parsefile(out*".toml")
        initial = TOML.parsefile(joinpath(out,"summary.toml"))
        free = TOML.parsefile(joinpath(next,"summary.toml"))
        for k in ("required_memory_bytes","required_disk_bytes","field_storage")
            @assert plan["environment"][k]==initial["environment"][k]==free["environment"][k]
        end
        @assert initial["metrics"]["roots"]>0 && free["metrics"]["roots"]==0
        @assert initial["fresh_mu"]==free["used_mu"]
        for key in ("n","p","U")
            @assert initial["mode_files"]["bdd_fresh_"*key]==free["mode_files"]["bdd_used_"*key]
        end
        flush(stdout)
    end
end
