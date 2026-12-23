# Один рабочий поток на кольцо. Резерв на две таблицы контуров,
# интерполяцию, БПФ, ширину, её производные и пересборку дисперсии.
function _zero_mass_storage(cfg,stage)
    r,k = big(cfg["rank"]),big(cfg["rings"])
    n = div(stage["storage"]["single_matrix"],16r^2*k)*48
    ram = 640big(2)^20+16n*(8r^2+120)
    disk = big(2)^20+7*16r^2*k
    return Dict("memory_bytes"=>Int(ram),"disk_bytes"=>Int(disk))
end

function _zero_mass!(root,report,problem,chain,result,storage,prior)
    directory = joinpath(root,"mass")
    mkdir(directory)
    mass = LinkedCore.linked_bdd_causal_mass(problem,chain,result,storage;
        restart=prior,area_stencil=7,workers=1)
    cfg = report["configuration"]
    files = Dict{String,Any}()
    for (name,A) in pairs(mass.matrices)
        size(A)==(cfg["rank"],cfg["rank"],cfg["rings"]) && eltype(A)===ComplexF64 &&
            all(isfinite,A) || error("invalid BDD mass matrix")
        files[String(name)] = _equilibrium_binary(directory,String(name),A)
    end
    receipt = Dict("causal_sha256"=>report["causal_sha256"],"mode_endian"=>report["mode_endian"],
        "physical_validation"=>"pending","matrices"=>files,"report"=>_equilibrium_plain(mass.report))
    _equilibrium_publish(directory,receipt)
end
