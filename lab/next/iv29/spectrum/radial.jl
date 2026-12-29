"""Одна параболическая подзона. μ отсчитывается от её дна и фиксирован при смене меры."""
module ThermalRadial
using Unitful, TOML
include("edges.jl")
const Model = QCLNEGF.PhysicalModelExtensions

function measure(app, file)
    spec, base, _ = provenance(app)
    @assert base["gauss_orders"] == ones(Int,4) && base["rings"] == 4 && base["kmax_nm_inv"] == .6
    # В профиле возводятся в квадрат уже нормированные радиусы.
    @assert base["gauss_edges"] == ([0,1,3,5,6]./6).^2
    mass = .067
    band = Model.KaneDispersion(mass*QCLNEGF.CODATA.m₀, 0u"eV^-1", 2)
    rows = Dict{String,Any}[]
    for order in (1,2,4,8,16)
        cfg = deepcopy(base)
        cfg["gauss_orders"] = fill(order,4)
        cfg["rings"] = 4order
        x = point(cfg, spec["v1_cells"])
        w = x.witness
        @assert w["error_nm"] <= w["tolerance_nm"]
        @assert w["spin"] == band.degeneracy && w["lattice_K"] == 140
        kT = ustrip(u"meV", QCLNEGF.CODATA.kᴮ * w["lattice_K"] * u"K")
        k = w["k_nm_inv"]
        weights = w["radial_weights"] ./ (w["L0_m"]*1e9)^2
        @assert length(k)==length(weights)==4order
        E = [ustrip(u"meV",Model.kane_energy(band,q*u"nm^-1")) for q in k]
        samples = map([-20.,-2.,0.,2.]) do offset
            mu = offset*kT
            values = QCLNEGF.QCLNumerics._fermi.(E,mu,kT)
            # Мера Solver включает k dk/(2π). Добавить только спин и переход нм⁻² → см⁻².
            sheet = band.degeneracy * 1e14 * sum(weights .* values)
            Dict("mu_meV"=>mu,"occupations"=>values,"sheet_cm2"=>sheet)
        end
        push!(rows,Dict("order"=>order,"k_nm_inv"=>k,"weights_nm_inv2"=>weights,
            "kT_meV"=>kT,"energy_meV"=>E,"samples"=>samples,"faces_nm"=>w["faces_nm"],
            "interfaces_nm"=>w["interfaces_nm"],"tolerance_nm"=>w["tolerance_nm"]))
    end
    report=Dict("schema"=>"iv29-radial/v1","application"=>app,"solver"=>spec["solver"],
        "tree"=>spec["tree"],"base"=>digest(joinpath(V843,"modular-140K.toml")),
        "profile"=>digest(joinpath(V843,"phases-140K.toml")),"mass_ratio"=>mass,
        "spin"=>2,"temperature_K"=>140.,"cutoff_nm_inv"=>.6,"edges"=>base["gauss_edges"],
        "active_channels"=>String[],"rows"=>rows)
    publish(file,report)
end
end
