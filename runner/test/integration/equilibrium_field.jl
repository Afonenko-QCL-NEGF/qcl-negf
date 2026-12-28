module EquilibriumFieldTests
using LinearAlgebra, Test, TOML, SHA, YAML
import QCLNEGFRunner as Runner

@testset "Печать продолжения и контрольные матрицы верхней линии" begin
    expected = Dict(Runner._BDD_CONTINUATION_RULES)
    @test Runner._bdd_rules_match(expected)
    for rule in keys(expected)
        @test !Runner._bdd_rules_match(delete!(copy(expected),rule))
        @test !Runner._bdd_rules_match(merge(expected,Dict(rule=>"other")))
    end
    mktempdir() do directory
        files = Dict{String,Any}()
        report = (;kind="extended-line-v1",source="used",status=:unresolved,reason=:inner)
        q = (;report,h=nothing,Y0=nothing)
        @test Runner._bdd_mass!(files,directory,q)["reason"]=="inner"
        @test isempty(readdir(directory)) && isempty(files)
        h = zeros(ComplexF64,2,2,9,3)
        Y0 = ones(ComplexF64,2,2,3)
        @test_throws ErrorException Runner._bdd_mass!(files,directory,(;q...,h))
        @test_throws ErrorException Runner._bdd_mass!(files,directory,
            (;q...,report=(;report...,source="fresh")))
        m = (;report=(;report.kind,report.source,status=:conditional),h,Y0)
        @test Runner._bdd_mass!(files,directory,m)["status"]=="conditional"
        for (name,data) in (("bdd_mass_h",h),("bdd_mass_Y0",Y0))
            @test files[name]["shape"]==collect(size(data))
            @test files[name]["sha256"]==bytes2hex(open(sha256,joinpath(directory,name*".bin")))
        end
    end
end

@testset "Физическое решение проверяет весь свободный участок" begin
    r = Dict{String,Any}("mode"=>"free","number"=>1.,"direct_number"=>1.,
        "direct_difference"=>0.,"r_P"=>1.e-11,"jump_error"=>1.e-13,
        "check"=>Dict("minimum_psd"=>[0.],"spectral_error_by_ring"=>[.9]))
    rows = [merge(deepcopy(r),Dict("step"=>i)) for i in 1:9]
    rows[1]["mode"] = "replay"
    rows[1]["direct_difference"] = 1.
    b = Dict{String,Any}("status"=>"stationary","history"=>rows,
        "bridge"=>Dict("passed"=>true),"vertex_window"=>Dict("status"=>"bounded","passed"=>true))
    rows[2]["direct_difference"] = 1.e-10
    @test Runner._bdd_screen(b)["verdict"]=="unknown"
    @test "spectral_mass_and_occupation" in Runner._bdd_screen(b)["missing"]
    rows[4]["direct_difference"] = 1.47531e-3
    s = Runner._bdd_screen(b)
    @test s["verdict"]=="rejected"
    @test s["failed"]==["profile_L1"]
    @test s["metrics"]["profile_L1"]["step"]==4
    @test s["measured_free_steps"]==8
    rows[4]["direct_difference"] = 0.
    rows[2]["check"]["minimum_psd"] = [-1.01e-10]
    @test Runner._bdd_screen(b)["failed"]==["minimum_psd_defect"]
    @test_throws ErrorException begin
        rows[5]["number"] = Inf
        Runner._bdd_screen(b)
    end
end

function fixture(directory)
    source = normpath(joinpath(@__DIR__,"..","..","examples","config","reference-2019-70k.yaml"))
    study = joinpath(directory,"point.yaml")
    definition = Dict(
        "schema"=>"qcl-negf-study-v2","kind"=>"study","id"=>"thermal-field-test",
        "purpose"=>"diagnostic","operation"=>"stationary",
        "configuration"=>Dict("sources"=>[source],"overrides"=>Dict(
            "physical"=>Dict("alloy_potential"=>"0.6 eV","primitive_cell_volume"=>"0.045 nm^3",
                "reference_energy"=>"12 meV","lo_phonon_energy"=>"35 meV"),
            "scales"=>Dict("energy"=>"0.2 eV"),
            "physical_models"=>Dict("screening"=>"density_temperature",
                "screening_temperature_K"=>140.,"screening_mass_ratio"=>0.067),
            "scattering"=>Dict("alloy_disorder"=>true))),
        "axes"=>Dict("temperatures"=>Dict("values"=>[140],"unit"=>"K"),
            "lo_thermostat"=>"lattice","voltages"=>Dict("values"=>[0],"unit"=>"mV")))
    YAML.write_file(study,definition)
    return Dict{String,Any}(
        "schema"=>"qcl-negf-equilibrium/v1","study"=>"point.yaml",
        "donor_center_nm"=>23.0,"roughness"=>"exponential",
        "cells"=>[2,4,1,4,2,3],"periods"=>3,"modes"=>2,"rank"=>16,
        "rings"=>2,"angles"=>8,"qz_nodes"=>33,"kmax_nm_inv"=>0.6,"qmax_nm_inv"=>10.0,
        "energy_lo_min"=>-2,"energy_lo_max"=>4,"lo_steps"=>4,"phase"=>0.25,
        "seed_meV"=>0.5,"eta_meV"=>0.0,"mix"=>0.55,"projection_limit"=>0.001,
        "max_dress"=>1,"tolerance"=>1e-8,"free_steps"=>3,"poisson_steps"=>0,
        "acoustic_model"=>"inelastic","la_cutoff_meV"=>19.0,"dump_modes"=>true,
        "field_stride"=>1,"field_steps"=>1)
end

function check_run(root,sign)
    t = TOML.parsefile(joinpath(root,"summary.toml"))
    f = t["field"]
    cfg = t["configuration"]
    @test t["process"]=="completed" && !t["discrete_stationary"]
    @test t["physical_validation"]==f["physical_validation"]=="pending"
    @test !f["trajectory_verified"]
    @test f["geometry"]=="fixed_equilibrium_modes" && f["hartree"]=="held"
    @test f["hartree_meV"]==t["hartree_meV"] && f["measure"]==t["measure"]
    @test f["stride"]==sign && f["voltage_V"]≈sign*.035/4
    @test length(f["history"])==cfg["field_steps"]==f["steps"]
    @test f["channel_screen"]==Runner._field_channel_screen(f["history"])
    @test 0<=f["plan_seconds"]<=f["seconds"] && 0<=f["initial_hash_seconds"]<=f["seconds"]
    digest = t["mode_files"]["source_fresh"]["sha256"]
    @test digest==f["initial_sha256"]
    for (i,r) in enumerate(f["history"])
        @test r["step"]==i && r["free"] && r["voltage_cells"]==sign
        @test r["input_sha256"]==digest
        @test length(r["current_A_cm2"])==length(r["energy_flux_W_cm2"])==17
        @test length(r["used"]["power_to_electrons_W_cm2"])==length(r["fresh"]["collision_A_cm2"])==5
        @test r["balance"]["field_W_cm2"]≈f["voltage_V"]*first(r["current_A_cm2"])
        @test length(r["change_L_U"])==2 && all(isfinite,r["change_L_U"])
        @test all(k->0<=r[k]<=f["seconds"],("direct_seconds","trial_seconds","comparison_seconds","hash_seconds"))
        r["method"]=="direct" || @test iszero(r["direct_seconds"])
        if i==1 || i%f["audit_period"]==0 || i>=f["steps"]-8
            @test r["method"]=="direct" && r["audited"]
        end
        digest = r["output_sha256"]
    end
    files = f["files"]
    @test files["field_source_used"]["sha256"]==last(f["history"])["input_sha256"]
    @test files["field_source_fresh"]["sha256"]==digest
    @test files["field_occupation"]["shape"]==files["field_previous"]["shape"]==[256,2,25,2]
    @test files["field_source_used"]["shape"]==files["field_source_fresh"]["shape"]==[256,2,25,2,5]
    @test sum(filesize(joinpath(root,k*".bin")) for k in keys(files)) ==
        t["environment"]["field_storage"]["dump"]
    for (k,v) in merge(t["mode_files"],files)
        @test bytes2hex(open(sha256,joinpath(root,k*".bin")))==v["sha256"]
    end
    storage = t["environment"]["field_storage"]
    if get(cfg,"field_phase_check",false)
        p = f["phase_check"]
        @test p["input_sha256"]==last(f["history"])["input_sha256"]
        @test p["physical_validation"]=="pending" && p["measure"]==f["measure"]
        @test p["rule"]=="quarter_steps" && p["transport"]=="cubic_fermi"
        @test [s["phase"] for s in p["samples"]]==[-.25,.25]
        @test all(s->s["status"]=="ok" && length(s["r_source_n_p_gamma"])==3 &&
            length(s["current_A_cm2"])==17 && s["max_gamma_error"]<=1e-10,p["samples"])
        @test storage["phase_memory"]>=12*16*256*25*2
        @test Set(keys(p["files"]))==Set(("field_phase_minus_fresh","field_phase_plus_fresh"))
        for (k,v) in p["files"]
            @test v["shape"]==[256,2,25,2]
            @test bytes2hex(open(sha256,joinpath(root,k*".bin")))==v["sha256"]
        end
        if haskey(cfg,"field_quadrature")
            q = f["quadrature_check"]
            @test q["physical_validation"]=="pending" && q["input_sha256"]==p["input_sha256"]
            @test q["kT"]==p["kT"] && q["measure"]==p["measure"]
            @test [(v["order"],v["power"]) for v in q["rules"]]==[(12,4),(18,3)]
            for rule in q["rules"]
                rows = rule["samples"]
                @test rule["status"]=="ok" && length(rows)==2*rule["order"]
                @test sum(s["weight"] for s in rows)≈1.
                r = rule["report"]
                @test r["current_A_cm2"]≈sum(s["weight"]*s["current_A_cm2"] for s in rows)
                @test r["profile"]≈sum(s["weight"]*s["profile"] for s in rows)
                @test length(r["spectral_error_by_ring"])==2 && length(r["r_source_n_p_gamma"])==3
            end
            @test length(q["files"])==62
            for (k,v) in q["files"]
                @test v["shape"]==(endswith(k,"_spectrum") ? [16,16,2] : [256,2,25,2])
                @test bytes2hex(open(sha256,joinpath(root,k*".bin")))==v["sha256"]
            end
            @test storage["phase_dump"]==16*256*2*(62*25+2)
        else
            @test storage["phase_dump"]==32*256*25*2
            @test !haskey(f,"quadrature_check")
        end
    else
        @test !haskey(f,"phase_check") && iszero(storage["phase_dump"]) && iszero(storage["phase_memory"])
    end
    # Оба гамильтониана до периодической добавки Хартри. Наклон из
    # физических граней паспорта, включая начало отсчёта положения.
    W = read!(joinpath(root,"modes.bin"),zeros(ComplexF64,48,6))
    H0 = read!(joinpath(root,"field_H0.bin"),zeros(ComplexF64,6,6,2))
    H = read!(joinpath(root,"field_hamiltonian.bin"),similar(H0))
    z = t["passport"]["faces_nm"]
    x = [(z[i]+z[i+1])/2 for i in 1:16]
    positions = [j+(v-f["z0_nm"])/last(z) for j in -1:1 for v in x]
    slope = -sign*(.035/4/.2)*(W'*Diagonal(positions)*W)
    for k in 1:2
        @test H[:,:,k]-H0[:,:,k] ≈ slope atol=1e-13
    end
    return f
end

function check_trajectory(reference,field,base,root)
    @test reference["initial_sha256"]==field["initial_sha256"]
    @test reference["history"][1]["output_sha256"]==field["history"][1]["output_sha256"]
    for (a,b) in zip(reference["history"],field["history"])
        @test maximum(abs,a["current_A_cm2"].-b["current_A_cm2"])<=1e-6
        @test abs(a["r_number"]-b["r_number"])<=1e-10
        @test abs(a["balance"]["field_plus_fresh_W_cm2"]-b["balance"]["field_plus_fresh_W_cm2"])<=5e-8
    end
    for name in ("field_source_used","field_source_fresh","field_previous","field_occupation",
            "field_R","field_A","field_L","field_U")
        # Действительные и мнимые части учитываются с одинаковым весом.
        pair = map(path->reinterpret(Float64,read(joinpath(path,name*".bin"))),(base,root))
        @test norm(pair[1].-pair[2])<=2e-12*norm(pair[1])
    end
end

@testset "Мацубара. Отказ от смешения осей и полный первый шаг" begin
    mktempdir() do directory
        cfg = fixture(directory)
        for key in ("field_stride","field_steps")
            delete!(cfg,key)
        end
        merge!(cfg,Dict{String,Any}(
            "matsubara_grid"=>"standard","bdd_periods"=>3,"interface_count"=>0,
            "phase"=>0.0,"poisson_steps"=>3,"free_steps"=>8,"dump_sources"=>true,
            "mix"=>0.5,"poisson_mix"=>1.0,"matsubara_compress"=>true))
        dest = joinpath(directory,"thermal")
        card = joinpath(directory,"case.toml")
        write_card(data) = open(io->TOML.print(io,data),card,"w")
        for bad in ("matsubara_grid"=>"coarse","bdd_periods"=>2,"bdd_periods"=>typemax(Int),
                "bdd_periods"=>true,"interface_count"=>-1,"interface_count"=>15,
                "matsubara_compress"=>1,"matsubara_contour"=>1,
                "impurity_radial"=>true,"impurity_radial"=>"cell",
                "angular_tolerance"=>1e-5,"longitudinal_tolerance"=>1e-5,
                "phase"=>0.25,"eta_meV"=>0.01,"free_steps"=>7,"poisson_steps"=>0,
                "dump_modes"=>false,"dump_sources"=>false,"fft"=>true,"mix"=>0.25,
                "poisson_mix"=>0.5,"spectral_scatter"=>true,"la_algorithm"=>"guarded_local_fft")
            write_card(merge(cfg,Dict(bad)))
            @test_throws ArgumentError Runner.run_equilibrium(card,dest;check=true)
        end
        for key in ("matsubara_grid","bdd_periods","interface_count")
            write_card(delete!(copy(cfg),key))
            @test_throws ArgumentError Runner.run_equilibrium(card,dest;check=true)
        end
        write_card(merge(cfg,Dict("field_steps"=>1,"field_stride"=>1)))
        @test_throws ArgumentError Runner.run_equilibrium(card,dest;check=true)
        field = merge(cfg,Dict{String,Any}("matsubara_contour"=>true,
            "field_steps"=>8,"field_stride"=>-1))
        for rule in ("node","cell_pair")
            write_card(merge(field,Dict("impurity_radial"=>rule)))
            planned = Runner.run_equilibrium(card,dest;check=true)
            @test planned["configuration"]["impurity_radial"]==planned["passport"]["impurity_radial"]==rule
        end
        write_card(merge(fixture(directory),Dict("impurity_radial"=>"cell_pair")))
        @test_throws ArgumentError Runner.run_equilibrium(card,dest;check=true)
        for bad in ("field_kinetics"=>"packed","field_audit_period"=>2,
                "field_stride"=>0,"field_steps"=>false,"field_phase_check"=>false,
                "field_steps"=>typemax(Int))
            write_card(merge(field,Dict(bad)))
            @test_throws ArgumentError Runner.run_equilibrium(card,dest;check=true)
        end
        write_card(field)
        blocked = joinpath(directory,"blocked")
        verify = Runner.run_equilibrium(card,blocked;check=true)
        old = verify["environment"]["field_storage"]
        @test !haskey(old,"start_work") && !haskey(old,"start_disk")
        for order in (-1,0,129,true,1.5)
            write_card(merge(field,Dict("bdd_radial_order"=>order)))
            @test_throws ArgumentError Runner.run_equilibrium(card,blocked;check=true)
        end
        write_card(merge(cfg,Dict("bdd_radial_order"=>2)))
        @test_throws ArgumentError Runner.run_equilibrium(card,blocked;check=true)
        write_card(merge(field,Dict("bdd_radial_order"=>2)))
        radial = Runner.run_equilibrium(card,blocked;check=true)
        @test radial["bdd_layout"]["settings"]["bdd_radial_order"]["applied"]==2
        applied = radial["method_usage"]["field"]
        @test applied["field_radial_order"]==2 && applied["zero_radial_order"]==0
        @test !applied["vertex_window_available"] && !applied["extended_mass_available"]
        fw = radial["environment"]["field_storage"]
        @test fw["factor"]==fw["original_band"]+fw["lu_band"]+fw["row_work"]
        @test fw["original_band"]<fw["lu_band"]
        @test fw["extension"]==fw["vertex"]==fw["window"]==0
        @test fw["disk"]==old["disk"]
        @test radial["environment"]["bdd_field_carry_bytes"]>0
        @test radial["identities"]["algorithm"]!=verify["identities"]["algorithm"]
        for bad in (merge(cfg,Dict("bdd_start"=>"first-map-v2")),
                merge(field,Dict("bdd_start"=>true)),merge(field,Dict("bdd_start"=>"first-map-v1")))
            write_card(bad)
            @test_throws ArgumentError Runner.run_equilibrium(card,blocked;check=true)
        end
        write_card(merge(field,Dict("bdd_start"=>"first-map-v2")))
        recorded = Runner.run_equilibrium(card,blocked;check=true)
        marked = recorded["environment"]["field_storage"]
        @test marked["memory"]-old["memory"]==marked["start_work"]>0
        @test marked["disk"]-old["disk"]==marked["start_disk"]==
            4*old["single_matrix"]+8*sum(field["cells"])+marked["start_work"]
        write_card(field)
        @test verify["configuration"]["field_audit_period"]==1
        @test verify["configuration"]["field_kinetics"]=="direct"
        @test verify["environment"]["field_storage"]["memory"]>0
        @test !ispath(blocked)
        Runner.run_equilibrium(card,blocked)
        first_pass = TOML.parsefile(joinpath(blocked,"summary.toml"))
        start = first_pass["matsubara"]["continuation"]
        @test start["status"]=="blocked_zero" && !start["checkpoint"]
        @test !haskey(start,"start_rule") && !isfile(joinpath(blocked,"bdd_start.toml"))
        @test start["window_rule"]=="vertex-window-v1"
        @test start["screen_rule"]=="bdd-physical-v1"
        @test start["zero_rule"]=="free-zero-v1"
        @test start["optical_rule"]=="optical-zero-v1"
        @test start["mass_rule"]=="extended-line-v1"
        @test !haskey(start,"mass")
        @test start["screen"]["verdict"]=="unknown"
        @test isempty(start["screen"]["failed"])
        @test "free_field" in start["screen"]["missing"]
        @test !haskey(start,"vertex_window") && !haskey(start,"vertex_power")
        @test !first_pass["discrete_stationary"] && !isfile(joinpath(blocked,"bdd_checkpoint.toml"))
        @test_throws ArgumentError Runner.run_equilibrium(card,dest;restart=blocked)
        write_card(cfg)
        checked = Runner.run_equilibrium(card,dest;check=true)
        @test !ispath(dest)
        @test checked["passport"]["error_nm"]<=checked["passport"]["tolerance_nm"]
        env = checked["environment"]
        @test env["matsubara_storage"]["sources"]==10*16*16^2*2*106
        @test env["source_dump_bytes"]==env["matsubara_storage"]["sources"]
        @test env["resolution_bytes"]==env["thermal_hamiltonian_bytes"]==0
        Runner.run_equilibrium(card,dest)
        result = TOML.parsefile(joinpath(dest,"summary.toml"))
        @test result["process"]=="completed" && result["physical_validation"]=="pending"
        @test !result["construction_converged"] && !result["discrete_stationary"]
        @test result["matsubara"]["status"]=="budget"
        @test result["matsubara"]["free_count"]==0
        @test !haskey(result,"field") && !haskey(result,"resolution")
        @test !haskey(result["mode_files"],"matsubara_previous_G")
        @test only(result["matsubara"]["history"])["mode"]=="direct"
        policy = result["method_usage"]["thermal"]
        @test policy["compression_requested"] && policy["compressed_steps"]==0
        @test policy["direct_steps"]==1 && policy["fallback_steps"]==0
        @test sum(result["matsubara"]["profile"]) ≈ 1 atol=1e-11
        @test result["mode_files"]["matsubara_used"]["shape"] == [16,16,106,2,5]
        for (name,file) in result["mode_files"]
            path = joinpath(dest,name*".bin")
            @test bytes2hex(open(sha256,path))==file["sha256"]
        end
    end
end

@testset "Thermal sources to a signed modal field, fixed Hartree and uncorrected steps" begin
    mktempdir() do directory
        cfg = fixture(directory)
        card = joinpath(directory,"case.toml")
        dest = joinpath(directory,"direct")
        write_card(data) = open(io->TOML.print(io,data),card,"w")
        for override in ("field_steps"=>0,"field_steps"=>false,"field_steps"=>typemax(Int),
                "field_stride"=>0,"field_stride"=>25,"field_stride"=>typemin(Int),"field_stride"=>0.5,
                "field_audit_period"=>0,"field_audit_period"=>25,"field_audit_period"=>true,
                "field_kinetics"=>"fft","eta_meV"=>0.1,"field_phase_check"=>1)
            write_card(merge(cfg,Dict(override)))
            @test_throws ArgumentError Runner.run_equilibrium(card,dest;check=true)
        end
        for key in ("field_stride","field_steps")
            write_card(delete!(copy(cfg),key))
            @test_throws ArgumentError Runner.run_equilibrium(card,dest;check=true)
        end
        for key in ("dump_modes","dump_sources")
            write_card(merge(cfg,Dict("field_phase_check"=>true,key=>false)))
            @test_throws ArgumentError Runner.run_equilibrium(card,dest;check=true)
        end
        for (phase,rule) in ((false,"paired"),(true,"coarse"),(true,true))
            write_card(merge(cfg,Dict("field_phase_check"=>phase,"field_quadrature"=>rule)))
            @test_throws ArgumentError Runner.run_equilibrium(card,dest;check=true)
        end
        elastic = delete!(merge(cfg,Dict("acoustic_model"=>"elastic",
            "field_kinetics"=>"guarded_local_fft")),"la_cutoff_meV")
        write_card(elastic)
        @test_throws ArgumentError Runner.run_equilibrium(card,dest;check=true)
        for (n,period) in ((9,2),(10,2),(11,1))
            write_card(merge(cfg,Dict("field_kinetics"=>"packed","field_steps"=>n,
                "field_audit_period"=>period,"dump_modes"=>false)))
            checked = Runner.run_equilibrium(card,dest;check=true)
            storage = checked["environment"]["field_storage"]
            @test checked["method_usage"]["field"]["acceleration"] ==
                (period==1 ? "audit_every_step" : "short_trajectory")
            @test iszero(storage["guard"]) && iszero(storage["vertices"]) && iszero(storage["dump"])
        end
        write_card(cfg)
        pre = Runner.run_equilibrium(card,dest;check=true)
        @test !ispath(dest) && pre["environment"]["field_storage"]["memory"]>0
        @test pre["configuration"]["field_kinetics"]=="direct"
        @test pre["configuration"]["field_audit_period"]==24
        @test Runner.main(["equilibrium",card,dest])==0
        direct = check_run(dest,1)
        @test direct["initial_sha256"]==direct["files"]["field_source_used"]["sha256"]
        @test !direct["direct_fallback"]
        minimal = joinpath(directory,"no_dump")
        write_card(merge(elastic,Dict("field_kinetics"=>"direct","dump_modes"=>false)))
        short = Runner.run_equilibrium(card,minimal)
        @test !haskey(short["field"],"files") && !haskey(short,"mode_files")
        @test readdir(minimal)==["summary.toml"]
        @test !haskey(only(short["field"]["history"]),"la")
        base = joinpath(directory,"direct_negative")
        signed = merge(cfg,Dict("field_stride"=>-1,"field_steps"=>12,"field_audit_period"=>24,
            "fft"=>true,"spectral_scatter"=>true,"packed_vertices"=>true,"packed_kinetics"=>true,
            "la_algorithm"=>"guarded_local_fft","poisson_steps"=>2,"max_dress"=>2,"poisson_interval"=>1))
        write_card(signed)
        zero = Runner.run_equilibrium(card,base)
        reference = zero["field"]
        @test maximum(abs,zero["hartree_meV"])>0 && zero["hartree_meV"]==reference["hartree_meV"]
        @test [r["collision_method"] for r in zero["free"]]==["packed_pair","packed_pair","coordinate"]
        @test zero["la_guard"]["calls"]==length(zero["history"])
        @test all(x->x["method"]=="direct",reference["history"])
        for method in ("packed","guarded_local_fft")
            dest2 = joinpath(directory,method)
            fast = merge(signed,Dict("field_kinetics"=>method,"field_phase_check"=>true))
            method=="guarded_local_fft" && (fast["field_quadrature"]="paired")
            write_card(fast)
            budget = Runner.run_equilibrium(card,dest2;check=true)["environment"]["field_storage"]
            @test budget["vertices"]>0 && (budget["guard"]>0)==(method=="guarded_local_fft")
            @test budget["rejection"]==8*256*2*25*2*5
            @test budget["checkpoint"]==8*256*2*25*2*6
            Runner.run_equilibrium(card,dest2)
            field = check_run(dest2,-1)
            check_trajectory(reference,field,base,dest2)
            @test !field["direct_fallback"]
            comparison = field["history"][1]["comparison"]
            @test comparison["agreement"] && comparison["same_decisions"] && comparison["same_occupation"]
            @test maximum(maximum,comparison["relative"])==comparison["source_relative"]<=2e-12
            # На втором шаге пересекает предел только сплав. Прямой повтор
            # обязателен, хотя у остальных каналов ошибка больше.
            rows = field["history"]
            @test abs(rows[1]["used"]["collision_A_cm2"][5])>.05>=abs(rows[2]["used"]["collision_A_cm2"][5])
            @test rows[2]["audited"] && rows[2]["comparison"]["agreement"]
            @test rows[3]["method"]==method && !rows[3]["audited"]
            @test rows[4]["comparison"]["agreement"] && rows[4]["comparison"]["final_check"]
            usage = TOML.parsefile(joinpath(dest2,"summary.toml"))["method_usage"]["field"]
            @test usage["accelerated_steps"]==1 && usage["direct_steps"]==11
            @test usage["requested"]==method && usage["comparison_steps"]==3
            if method=="guarded_local_fft"
                @test rows[4]["la_guard"]["calls"]==4
                @test rows[4]["la_guard"]["audits"]==2
                @test rows[4]["la_guard"]["final_check"]
                @test rows[4]["la_guard"]["audit"]<=2e-12
            end
        end
    end
end

@testset "Independent field blocks, including tiny components and exact zeros" begin
    src = ones(4,2,3,2,5)
    src[:,1,2,1,1] .= 0.
    src[:,2,1,1,2] .= 1e-300
    @test iszero(Runner._field_source_errors(src,src).source_relative)
    trial = copy(src)
    trial[:,2,1,1,2] .*= 2
    cmp = Runner._field_source_errors(src,trial)
    @test cmp.relative[2,2]==cmp.source_relative==1.
    @test cmp.count_zero[1,1]==1 && cmp.count_small[2,2]==1
    trial[3,1,2,1,1] = 1e-300
    @test Runner._field_source_errors(src,trial).relative[1,1]>2e-12
    trial = copy(src)
    trial[4,1,2,2,3] = 0.
    @test Runner._field_source_errors(src,trial).relative[1,3]≈sqrt(2/6)
    @test_throws DimensionMismatch Runner._field_source_errors(src,trial[:,:,1:1,:,:])
    p = (;r=2,nk=2,ne=3,weights=ones(3,2),en=[-1.,0.,1.],current_scale=1.,energy_scale_eV=1.)
    fresh = (;collision_A_cm2=zeros(5),power_to_electrons_W_cm2=zeros(5))
    report = (;r_K=1e-8,r_sigma_R_L_U=zeros(3,5),current_A_cm2=zeros(3),profile=ones(2),
        energy_flux_W_cm2=zeros(3),fresh,used=fresh,balance=(;field_plus_fresh_W_cm2=0.))
    direct = (;report,source=src,occupation=ones(4,2,3,2))
    @test Runner._field_comparison(p,direct,direct).agreement
    @test !Runner._field_comparison(p,direct,(;direct...,source=trial)).agreement
    # Даже один ULP, меняющий решение, запрещает передавать ускоренный результат.
    changed = (;direct...,report=(;report...,r_K=nextfloat(report.r_K)))
    decision = Runner._field_comparison(p,direct,changed)
    @test decision.report_error < 2e-12 && !decision.same_decisions && !decision.agreement
    under = (;fresh...,collision_A_cm2=[.2,0.,-.05,.05,-.2])
    over = (;fresh...,collision_A_cm2=[.2,0.,-nextfloat(.05),nextfloat(.05),-.2])
    @test Runner._field_decisions((;report...,fresh=under)) !=
        Runner._field_decisions((;report...,fresh=over))
    @test Runner._field_decisions((;report...,used=under)) !=
        Runner._field_decisions((;report...,used=over))
end

@testset "Replay a rejected field interval from the preceding direct step" begin
    src = ones(4,2,3,2,5)
    occ = ones(4,2,3,2)
    p = (;r=2,nk=2,ne=3,weights=ones(3,2),en=[-1.,0.,1.],current_scale=1.,energy_scale_eV=1.)
    fresh = (;collision_A_cm2=zeros(5),power_to_electrons_W_cm2=zeros(5))
    report = (;r_number=0.,r_K=0.,r_sigma_R_L_U=zeros(3,5),current_A_cm2=zeros(3),profile=ones(2),
        energy_flux_W_cm2=zeros(3),fresh,used=fresh,balance=(;field_plus_fresh_W_cm2=0.))
    for bad in (1,3)
        mktempdir() do directory
            data = Dict{String,Any}("stride"=>1,"steps"=>11,"kinetics"=>"packed","audit_period"=>24,
                "initial_sha256"=>Runner._field_digest(src),"history"=>Dict{String,Any}[])
            events = NamedTuple[]
            function advance(input,final;kinetic_plan=nothing)
                step = round(Int,first(input))
                source = input .+ 1.
                if !isnothing(kinetic_plan)
                    step==2 && (source[1] = nextfloat(source[1]))
                    step==bad && (source[1] += 1.)
                end
                return (;source,occupation=occ,report)
            end
            done = Runner._field_continue!(advance,data,p,src,occ,:packed,nothing,
                row->push!(events,row),directory)
            replay = data["replay"]
            checkpoint = bad==1 ? 0 : 1
            @test data["direct_fallback"] && replay["checkpoint_step"]==checkpoint
            @test replay["detected_step"]==bad && length(replay["discarded"])==bad-checkpoint
            @test !last(replay["discarded"])["comparison"]["agreement"]
            @test only(filter(e->e.stage==:field_replay,events)).from_step==checkpoint+1
            @test length(data["history"])==11 && all(==(12.),done.result.source)
            for (i,row) in enumerate(data["history"])
                @test row["step"]==i && row["method"]=="direct" && row["fallback"]==(i>checkpoint)
                @test row["input_sha256"]==Runner._field_digest(src.*i)
            end
            rejected = read!(joinpath(directory,"field_rejected_source.bin"),similar(src))
            @test replay["input_sha256"]==replay["source_file"]["sha256"]==Runner._field_digest(rejected)
            @test (rejected==src.*bad)==(bad==1)
            @test last(replay["discarded"])["input_sha256"]==replay["input_sha256"]
        end
    end
    mktempdir() do directory
        data = Dict{String,Any}("stride"=>1,"steps"=>34,"kinetics"=>"guarded_local_fft",
            "audit_period"=>24,"initial_sha256"=>Runner._field_digest(src),"history"=>Dict{String,Any}[])
        audits = Int[]
        function guarded(input,final;kinetic_plan=nothing,la_workspace=nothing,la_audit=false)
            source = input .+ 1.
            isnothing(la_workspace) && return (;source,occupation=occ,report)
            step = round(Int,first(input))
            la_audit && push!(audits,step)
            disabled = step==26
            # Ядро уже вернуло прямой ответ для LA. Само отключение защиты
            # требует повтора с предыдущего контроля даже при равных массивах.
            last = (;mode=la_audit ? :freeze : :fft,suspect=Int(disabled),repaired=Int(disabled),
                raw=disabled ? Inf : 0.,audit=disabled ? Inf : 0.)
            la_guard = (;calls=step,audits=length(audits),disabled,last)
            return (;source,occupation=occ,report=(;report...,la_guard))
        end
        Runner._field_continue!(guarded,data,p,src,occ,:packed,:guard,identity,directory)
        @test audits==[1,24,26]
        replay = data["replay"]
        @test replay["checkpoint_step"]==24 && replay["detected_step"]==26
        @test last(replay["discarded"])["comparison"]["agreement"]
        @test last(replay["discarded"])["la_guard"]["disabled"]
        log = TOML.parse(sprint(io->TOML.print(io,data)))
        guard = last(log["replay"]["discarded"])["la_guard"]
        @test guard["audit"]==guard["last"]["raw"]==guard["last"]["audit"]==Inf
        @test all(r->r["method"]=="direct" && r["fallback"],data["history"][25:end])
    end
end


@testset "Допустимость полного переноса и деления шага" begin
    occ = Dict("thermal_response"=>.3,"response"=>2.)
    row = Dict{String,Any}("step"=>1,"mode"=>"prepare","before"=>1.,"amount"=>-.5,
        "occupied_transfer"=>occ)
    test = Runner._bdd_check_transfer_row
    @test isnothing(test(row))
    for (key,value) in (("mode","free"),("mode","replay"),("before",-1.),("amount",.5))
        @test_throws ArgumentError test(merge(row,Dict(key=>value)))
    end
    occ["thermal_response"]=1.
    @test_throws ArgumentError test(row)
    occ["thermal_response"]=.3
    bad = Dict("before"=>2.,"thermal_response"=>.2,"occupied"=>1.5)
    cuts = row["halving"] = Dict{String,Any}("fraction"=>.25,"rejected"=>[bad,copy(bad)])
    @test_throws ArgumentError test(row)
    row["step"]=2
    @test isnothing(test(row))
    bad["occupied"]=2.
    @test_throws ArgumentError test(row)
    bad["before"]=-1.
    @test isnothing(test(row))
    cuts["fraction"]=.5
    @test_throws ArgumentError test(row)
end

@testset "Переданное состояние нуля и первое измерение поля" begin
    function example(source)
        resume = source===:prepared
        zero = Dict("field_start"=>source===:anchor ? "anchor" : "fresh",
            "passed"=>source!==:anchor,"history"=>fill(0,source===:anchor ? 0 : 5))
        b = Dict{String,Any}("resume"=>resume,"mu"=>.1,"start_rule"=>Runner._BDD_START_RULE,
            "bridge"=>Dict("passed"=>true,"free_zero"=>zero))
        t = Dict{String,Any}("matsubara"=>Dict("continuation"=>b),
            "source_identity"=>Dict("core"=>repeat("a",64)),"input_sha256"=>repeat("b",64),
            "identities"=>Dict("model"=>repeat("c",64)),"mode_endian"=>"little",
            "passport"=>Dict("E0_eV"=>.1),"mode_files"=>Dict{String,Any}(
                "bdd_frame"=>Dict("sha256"=>repeat("d",64))),
            "configuration"=>Dict("cells"=>[2,1],"rank"=>2,"rings"=>2))
        if resume
            t["restart_sha256"]=repeat("e",64)
            b["start_origin_sha256"]=repeat("f",64)
        end
        a = ones(ComplexF64,2,2,4,2)
        x = (;r=a,n=2a,p=3a,h=4a,U=[-.01,0.,.01])
        other = (;x...,U=x.U .+ .05)
        z = (;step=length(zero["history"]),anchor=source===:anchor ? x : other,
            used=x,fresh=source===:fresh ? x : other)
        b["zero_transfer"]=Runner._bdd_zero_transfer(z)
        occupied = ones(3,4,2)
        state = (;used=x,fresh=(;x...,U=2x.U),transfer=(;before=0.,amount=0.,response=0.),
            errors=(;r_n=1.e-6))
        if resume
            for (k,v) in Runner._bdd_start_hashes(x)
                t["mode_files"]["bdd_prepared_$k"]=Dict("sha256"=>v)
            end
        end
        q = (;source,step=1,mode=resume ? :replay : :prepare,rule=(;length=4),shift=1,
            input=x,occupied,empty=2occupied,upper=complex.(occupied),state,
            raw=(;profile=fill(1/3,3),by_ring=fill(1/6,3,2)))
        return t,b,q
    end
    for source in (:anchor,:fresh,:prepared)
        mktempdir() do root
            t,b,q=example(source)
            wrong=(;q...,source=source===:fresh ? :anchor : :fresh)
            @test_throws ArgumentError Runner._bdd_start!(root,t,wrong)
            if source!==:prepared
                wrongx=(;q...,input=(;q.input...,U=2q.input.U))
                @test_throws ArgumentError Runner._bdd_start!(root,t,wrongx)
            end
            @test isempty(readdir(root))
            Runner._bdd_start!(root,t,q)
            z=b["zero_transfer"]
            z["step"]+=1
            @test_throws ArgumentError Runner._bdd_verify_start(root,t)
            z["step"]-=1
            @test_throws ErrorException Runner._bdd_start!(root,t,q)
            rec=Runner._bdd_verify_start(root,t)
            @test rec["source"]==string(source)
            @test length(rec["files"])==8
            @test rec["used_sha256"]["U"]!=rec["fresh_sha256"]["U"]
            @test rec["resume"]==(source===:prepared)
            @test (b["start_origin_sha256"]==b["start_sha256"])==!rec["resume"]
            b["history"]=[Dict("step"=>1,"mode"=>string(q.mode),"before"=>0.,"amount"=>0.,"r_n"=>1.e-6)]
            @test Runner._bdd_verify_start(root,t)==rec
            first(b["history"])["r_n"]=1.e-5
            @test_throws ArgumentError Runner._bdd_verify_start(root,t)
            first(b["history"])["r_n"]=1.e-6
            t["input_sha256"]=repeat("0",64)
            @test_throws ArgumentError Runner._bdd_verify_start(root,t)
            t["input_sha256"]=repeat("b",64)
            for name in keys(rec["files"])
                path=joinpath(root,name*".bin")
                bytes=read(path)
                write(path,bytes[1:end-1])
                @test_throws ArgumentError Runner._bdd_verify_start(root,t)
                write(path,bytes)
            end
            @test Runner._bdd_verify_start(root,t)==rec
            open(joinpath(root,"bdd_start.toml"),"a") do io
                write(io,"\n")
            end
            @test_throws ArgumentError Runner._bdd_verify_start(root,t)
        end
    end
end
end
