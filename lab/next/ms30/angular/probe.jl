"""V843. Пары колец и первые передачи LA до и после свёртки в одну группу."""
module AngularProbe

using Unitful
include("../../iv29/spectrum/edges.jl") # point, digest, publish

const LAST = 15
const BUDGET = 2^20 # Один комплект оболочек и буферы Solver, сверх среды Julia.

function axis(base, profile, nk, model)
    cfg = deepcopy(base)
    cfg["rings"] = nk
    cfg["gauss_orders"] = fill(nk ÷ 4, 4)
    cfg["lo_steps"] = profile[model]["lo_steps"]
    for key in ("energy_lo_min", "energy_lo_max")
        cfg[key] = profile[key]
    end
    x = point(cfg, cfg["cells"])
    (;p, s, g, witness) = x
    Linked._check_linked_period(p, s, g, length(g.x))
    @assert witness["error_nm"] <= witness["tolerance_nm"]
    choice = Linked._modular_choice(Linked.linked_modular_model(model), nk)
    @assert choice.modes == 0 && choice.options.other_groups == 1
    @assert choice.options.la === :inelastic_paired && choice.options.covariance === :diagonal
    h, stride = Linked._thermal_spacing(g.ε, QCLNEGF.scaled_value(p.ħωᴸᴼ, s, :energy))
    a = profile[model]["midpoints"]
    f = profile["offgrid"]
    @assert stride == cfg["lo_steps"] && stride*f*a == 6912
    coarse = (;nz=length(g.x), nk, ne=f*length(g.ε), step=h/f)
    cap = Linked._la_parameters(p, s, coarse.step, cfg["la_cutoff_meV"]*u"meV").cap
    nodes = [(i-0.5)/a-0.5 for i in 1:a]
    plan = Linked.linked_modular_phase_overlap_plan(coarse, nodes, fill(1/a, a), cap)
    @assert plan.shifts == 3579 && plan.shifts > LAST+1
    fine = (;coarse.nz, nk, ne=coarse.ne*a, plan.step, wk=g.wᵏ)
    return x, fine
end

function shells(x, fine, groups, nangle, order)
    mode = Linked._modular_modes(fine, false, :inelastic_paired, false,
        false, false, :diagonal, 1, groups)
    rule = Linked._modular_la_rule(x.p, x.s, x.g, fine, mode; cutoff=19u"meV",
        vertex=:cell, order, nangle, phase_limit=8., workers=1)
    # Вложенная shell! замкнута на исходной отсечке 19 мэВ. Укорачиваем
    # только цикл по независимым сдвигам и таблицу Бозе, без смены узлов.
    prefix = (;rule..., a=(;rule.a..., shifts=LAST))
    Linked._modular_budget(fine, mode, LAST+1, 1, BUDGET)
    term, opened = Linked._modular_la(fine, mode, prefix)
    @assert term.shifts == 0:LAST && all(v -> 0 <= v < Inf, term.covariance)
    return term, opened
end

function probe(base, profile, nk)
    x, fine = axis(base, profile, nk, "S3")
    y, other = axis(base, profile, nk, "M6")
    @assert isapprox(fine.step, other.step; rtol=32eps())
    @assert x.g.κ == y.g.κ && x.g.wᵏ == y.g.wᵏ && x.g.x == y.g.x && x.g.wˣ == y.g.wˣ
    @assert Linked._la_physical(x.p,x.s) == Linked._la_physical(y.p,y.s)
    w = x.witness
    out = Dict{String,Any}(key => w[key] for key in ("k_nm_inv", "radial_weights",
        "faces_nm", "interfaces_nm", "E0_eV", "L0_m", "lattice_K", "lo_meV"))
    out["rings"] = nk
    out["S3_step"] = fine.step
    out["M6_step"] = other.step
    out["sound_velocity"] = ustrip(u"m/s", x.p.v_s)
    out["mass_density"] = ustrip(u"kg/m^3", x.p.ρ_m)
    out["acoustic_deformation_potential"] = ustrip(u"eV", x.p.Ξ)
    cases = Dict{String,Any}[]
    for nangle in (16,32,64,128), order in (16,32)
        raw, ungrouped = shells(x, fine, nk, nangle, order)
        mean, opened = shells(x, fine, 1, nangle, order)
        @assert all(iszero, ungrouped)
        @assert raw.emission == mean.emission && raw.absorption == mean.absorption
        push!(cases, Dict{String,Any}("nangle"=>nangle, "order"=>order,
            "opened"=>opened, "raw"=>vec(raw.covariance), "mean"=>vec(mean.covariance),
            "emission"=>mean.emission, "absorption"=>mean.absorption))
    end
    out["cases"] = cases
    return out
end

function run(app, path)
    @assert occursin(r"^[0-9a-f]{40}$", app)
    @assert Runner.LinkedCore === Linked && realpath(dirname(pathof(Runner))) == realpath("runner/src")
    versions = Runner._bdd_versions()
    @assert versions["tree_verified"]
    @assert get(versions["runner"], "commit", app) == app
    pkg = Pkg.dependencies()[Base.PkgId(QCLNEGF).uuid]
    @assert pkg.git_revision == versions["core_revision"]
    @assert pkg.tree_hash == versions["core_git_tree_sha1"]
    @assert digest(REFERENCE) == REFERENCE_SHA
    inputs = TOML.parsefile(REFERENCE)["input_sha256"]
    @assert all(digest(file) == hash for (file,hash) in inputs)
    profile = TOML.parsefile(joinpath(V843,"phases-140K.toml"))
    base = TOML.parsefile(joinpath(V843,profile["base"]))
    BLAS.set_num_threads(1)
    maxrss = min(parse(Int, get(ENV, "QCL_SLOT_MEMORY_BYTES", string(3072*2^20))), 3072*2^20)
    @assert Sys.maxrss() + 2BUDGET < maxrss
    grids = [probe(base, profile, nk) for nk in (4,16)]
    @assert Sys.maxrss() < maxrss
    publish(path, Dict("schema"=>"ms30-la-prefix/v1", "application"=>app,
        "versions"=>versions, "input_sha256"=>inputs, "script_sha256"=>digest(@__FILE__),
        "edges_sha256"=>digest(joinpath(@__DIR__, "../../iv29/spectrum/edges.jl")),
        "diagnostic_only"=>true, "lags"=>collect(0:LAST), "cutoff_meV"=>19.,
        "vertex"=>"cell", "phase_limit"=>8., "grids"=>grids))
    @assert Sys.maxrss() < maxrss
end
end

abspath(PROGRAM_FILE) == (@__FILE__) && AngularProbe.run(ARGS...)
