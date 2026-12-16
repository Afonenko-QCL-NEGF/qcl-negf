module LinkedHistoricalCheckpointTests

using LinearAlgebra, SHA, TOML, Test
import HDF5
import QCLNEGFRunner as Runner

function historical_fixture(directory; broken_shape=false)
    ne,nk,nz,r,np,nb = 3,2,2,1,3,1
    energy, we = [-1.,0.,1.],[0.5,1.,0.5]
    wk = [1.,3.] ./ (4π)
    q = reshape(ComplexF64[1,0],nz,r)
    modes = zeros(ComplexF64,nz*np,np*nb)
    for period in 1:np
        modes[2period-1,period] = 1
    end
    h = zeros(ComplexF64,np*nb,np*nb,nk)
    for k in 1:nk
        h[:,:,k] = Diagonal([0.11,0.24,0.41] .+ k/100)
    end
    next = fill(0.02,r^2,2,ne,nk,5)
    next[:,2,:,:,:] .= 0.04
    next_digest = bytes2hex(sha256(reinterpret(UInt8,vec(next))))
    path = joinpath(directory,"historical.h5")
    HDF5.h5open(path,"w") do file
        file["schema"] = "v843-reconstruction-linked-sigma-v1"
        file["next_sha256"] = next_digest
        file["new_map_number"] = 2
        file["rule"] = "S32_N256"
        file["alpha"] = 0.35
        file["W"] = modes
        file["Q"] = q
        file["H"] = h
        file["Hops"] = zeros(nz+1,nk)
        file["Measure_energy_axis"] = energy
        file["Measure_energy_weights"] = we
        file["Measure_radial_weights"] = wk
        file["Const_by_channel"] = zeros(ComplexF64,r,r,nk,5)
        file["Acoustic"] = fill(0.05,nz)
        file["Alloy"] = zeros(nz)
        file["IFR_probes"] = fill(0.37+0.12im,1,r)
        file["IFR_pair"] = zeros(nk,nk)
        file["Impurity_covariance"] = zeros(nz,nz,nk,nk)
        file["LO_covariance"] = zeros(ComplexF64,nz,nz,nk,nk)
        file["LO_plus"] = Matrix{Float64}(I,ne,ne)
        file["LO_minus"] = Matrix{Float64}(I,ne,ne)
        file["LO_Bose"] = 0.01
        file["next"] = broken_shape ? next[1:1,1:1,:,:,:] : next
    end
    recipe = Dict{String,Any}(
        "schema"=>"qcl-negf-linked-historical-recipe/v1",
        "checkpoint_sha256"=>open(io->bytes2hex(sha256(io)),path),
        "next_sha256"=>next_digest,"device"=>"historical fixture","physical_T_K"=>50.0,
        "physical_model_id"=>"synthetic fixed model","source_model_sha"=>repeat("f",64),
        "source_core_revision"=>"c2f45cae21c3e2e4257805ea9c30f9c1d80a7515","run_id"=>"historical synthetic",
        "periods"=>[-1,0,1],"nb"=>nb,"voltage"=>0.21,"reach"=>1,"g_s"=>2,
        "J0"=>(1.602176634e-19)^2*0.1/((6.62607015e-34/(2π))*(1e-8)^2*1e4),
        "density_scale"=>1e12,"target_dimless"=>0.04,"energy_scale_eV"=>0.1,"length_scale_nm"=>10.0,
        "coordinates_of_current_midpoints_nm"=>[0.,1.,2.],
        "radial_nodes_per_nm"=>[0.,0.2],"heterointerfaces_nm"=>[0.,0.75],
        "channels"=>["LO","acoustic","impurity","IFR","alloy"])
    return (;path,recipe,next)
end

function read_historical_fixture(fixture; overrides=Dict{String,Any}(), omit=nothing)
    recipe = merge(fixture.recipe,overrides)
    isnothing(omit) || delete!(recipe,omit)
    sidecar = joinpath(dirname(fixture.path),"recipe.toml")
    open(io->TOML.print(io,recipe),sidecar,"w")
    return Runner._read_linked_historical_checkpoint(fixture.path,sidecar)
end

@testset "Sealed historical linked checkpoint loads only archived next and operators" begin
    mktempdir() do directory
        fixture = historical_fixture(directory)
        result = read_historical_fixture(fixture)
        @test result.seed == fixture.next
        @test result.problem.v.interface_probes == fill(0.37+0.12im,1,1)
        @test result.radial_nodes == [0.,0.2]
        @test result.current_midpoints == [0.,1.,2.]
        @test isnothing(result.spatial)
        @test result.identity["historical_heterointerfaces_nm"] == [0.,0.75]
        @test result.identity["historical_rule"] == "S32_N256"
        @test result.identity["historical_map_number"] == 2
        fitted = read_historical_fixture(fixture;overrides=Dict("heterointerfaces_nm"=>[0.,1.]))
        @test fitted.spatial.faces == [0.,1.,2.]
        @test fitted.identity["id"] != result.identity["id"]
        @test_throws ArgumentError read_historical_fixture(fixture;overrides=Dict("checkpoint_sha256"=>repeat("0",64)))
        @test_throws ArgumentError read_historical_fixture(fixture;overrides=Dict("next_sha256"=>repeat("0",64)))
        @test_throws ArgumentError read_historical_fixture(fixture;overrides=Dict("radial_nodes_per_nm"=>[0.,0.3]))
        @test_throws ArgumentError read_historical_fixture(fixture;overrides=Dict("energy_scale_eV"=>0.2))
        @test_throws ArgumentError read_historical_fixture(fixture;omit="heterointerfaces_nm")
    end
    mktempdir() do directory
        @test_throws ArgumentError read_historical_fixture(historical_fixture(directory;broken_shape=true))
    end
end

@testset "Named case checks and executes independently on an external saved input" begin
    mktempdir() do directory
        fixture = historical_fixture(directory)
        input = read_historical_fixture(fixture;overrides=Dict("heterointerfaces_nm"=>[0.,1.]))
        output = joinpath(directory,"selected")
        card = joinpath(directory,"card.toml")
        recipe = joinpath(directory,"recipe.toml")
        device = "layer-device.toml"
        geometry = "layer_thickness_nm = [1.0, 1.0]\nperiod_nm = 2.0\n"
        write(joinpath(directory,device),geometry)
        layer_passport = "layer-passport.toml"
        entry = Dict("input_id"=>input.identity["id"],"origin_nm"=>0.0,"heterointerfaces_nm"=>[0.,1.],
            "device_file"=>device,"device_sha256"=>bytes2hex(sha256(geometry)))
        open(io->TOML.print(io,Dict("schema"=>"qcl-negf-linked-layer-passport/v1","inputs"=>[entry])),
            joinpath(directory,layer_passport),"w")
        assertion = Dict("measurement"=>"signal","unit"=>"A/cm²","maximum"=>1.0)
        authored = Dict("schema"=>"qcl-negf-linked-study/v1","input"=>"unused.h5",
            "historical_recipe"=>"unused.toml","layer_passport"=>layer_passport,"cases"=>[
                Dict("id"=>"fixed","checkpoint"=>true,"options"=>Dict("projector"=>"fixed",
                    "order"=>6,"mixing"=>0.35,"workers"=>1)),
                Dict("id"=>"continuation","resume"=>"fixed"),
                Dict("id"=>"asserted","assertion"=>assertion),
                Dict("id"=>"conditional","requires"=>Dict("case"=>"asserted","status"=>"pass")),
                Dict("id"=>"gated","current_gate"=>Dict("reference"=>"fixed",
                    "reference_check"=>"continuation","tolerance_A_cm2"=>1.0)),
            ])
        save_card() = open(io -> TOML.print(io,authored),card,"w")
        save_card()
        arguments = ["linked-study",card,output,"--input",fixture.path,"--historical-recipe",recipe,"--case"]
        report = joinpath(directory,"preflight.json")
        open(report,"w") do stream
            redirect_stdout(stream) do
                @test Runner.main([arguments;"fixed";"--check";"true"]) == 0
            end
        end
        @test !ispath(output)
        check = Runner.YAML.load_file(report)
        @test check["input"]["historical_map_number"] == 2
        planned = only(check["cases"])
        @test planned["id"] == "fixed"
        @test planned["recipe"]["mixing"] == 0.35
        @test planned["recipe"]["projector"] == "fixed"
        for id in ("absent","continuation","asserted","conditional","gated")
            @test Runner.main([arguments;id;"--check";"true"]) == 2
        end
        push!(authored["cases"], Dict("id"=>"bad-mixing","checkpoint"=>true,"options"=>Dict("mixing"=>0.0)))
        save_card()
        @test Runner.main([arguments;"fixed";"--check";"true"]) == 2
        @test Runner.main([arguments;"bad-mixing";"--check";"true"]) == 2
        @test Runner.main([arguments;"bad-mixing"]) == 2
        @test !ispath(output)
        pop!(authored["cases"])
        save_card()
        @test Runner.main([arguments;"fixed"]) == 0
        @test sort(readdir(output)) == ["fixed.h5","fixed.json","fixed.lo.h5"]
        result = Runner.YAML.load_file(planned["result"])
        @test result["input"]["id"] == check["input"]["id"]
        @test result["mode"]["mixing"] == planned["recipe"]["mixing"]
        @test result["status"] == "completed"
        @test result["linked_step"]["receipt"]["step"] == 3
    end
end

@testset "New maps require all archived layers; inspection remains available" begin
    mktempdir() do directory
        fixture = historical_fixture(directory)
        device_path = joinpath(directory,"device.toml")
        function write_device(widths)
            open(io->TOML.print(io,Dict("layer_thickness_nm"=>widths,"period_nm"=>2.0)),device_path,"w")
            return bytes2hex(sha256(read(device_path)))
        end
        device_sha = write_device([1.,1.])
        input = read_historical_fixture(fixture;overrides=Dict("heterointerfaces_nm"=>[0.,nextfloat(1.)],
            "device_sha256"=>device_sha))
        @test !isnothing(input.spatial)
        recipe_path = joinpath(directory,"recipe.toml")
        layer_path = joinpath(directory,"layers.toml")
        function passport(id, digest=device_sha; extra=false)
            entry = Dict("input_id"=>id,"origin_nm"=>0.0,"device_file"=>"device.toml","device_sha256"=>digest,
                "heterointerfaces_nm"=>[0.,1.])
            entries = [entry]
            extra && push!(entries,merge(entry,Dict("input_id"=>repeat("a",64))))
            value = Dict("schema"=>"qcl-negf-linked-layer-passport/v1","inputs"=>entries)
            open(io->TOML.print(io,value),layer_path,"w")
        end
        opts = Runner._linked_options(["--historical-recipe",recipe_path,"--projector","fixed","--order","4"])
        preflight(options) = Runner.preflight_linked_study([(;id="probe",parent=nothing,
            input=fixture.path,options,cold=nothing,result=joinpath(directory,"result.json"),checkpoint=false)])
        @test_throws ArgumentError preflight(opts)
        denied = Runner._execute_linked_run(fixture.path,opts)
        @test denied["status"] == "failed" && denied["dyson_node_solves"] == 0

        supplied = merge(opts,(;layer_passport=layer_path))
        passport(repeat("0",64))
        @test_throws ArgumentError preflight(supplied)
        passport(input.identity["id"],write_device([2.]))
        @test_throws ArgumentError preflight(supplied)
        write_device([1.,1.])
        passport(input.identity["id"])
        @test occursin(input.identity["id"],preflight(supplied))
        proof = Runner._read_linked_layer_passport(layer_path)
        entry_sha = Runner._validate_linked_layers(input,proof)
        @test length(entry_sha) == 64
        @test_throws ArgumentError Runner._check_linked_layer_faces(input,0.,[0.75,0.25,1.],[0.,1.])
        @test Runner.main(["run-linked",fixture.path,joinpath(directory,"admitted.json"),
            "--historical-recipe",recipe_path,"--layer-passport",layer_path,
            "--projector","fixed","--order","4"]) == 0
        passport(input.identity["id"];extra=true)
        extended = Runner._read_linked_layer_passport(layer_path)
        @test extended.digest != proof.digest
        @test Runner._validate_linked_layers(input,extended) == entry_sha
        state = joinpath(directory,"resume.h5")
        Runner._write_linked_restart(state,input,input.problem,input.seed,3,
            opts.recipe;layer_passport_sha=entry_sha)
        @test Runner._restore_linked_restart(state,input).seed == input.seed
        @test Runner._restore_linked_restart(state,input;layer_passport_sha=entry_sha).step == 3
        @test_throws ArgumentError Runner._restore_linked_restart(state,input;layer_passport_sha=nothing)
        @test_throws ArgumentError Runner._restore_linked_restart(state,input;layer_passport_sha=repeat("0",64))
        # A caller requesting an admitted restart must not silently fall back
        # to an old inspection-only file without bound layer coordinates.
        @test_throws ArgumentError Runner._restore_linked_restart(state,input;
            layer_passport_sha=entry_sha,required_spatial_faces=[0.,1.,2.])
        missing = joinpath(directory,"unbound.h5")
        Runner._write_linked_restart(missing,input,input.problem,input.seed,3,
            opts.recipe;required_spatial_faces=[0.,1.,2.])
        @test_throws ArgumentError Runner._restore_linked_restart(missing,input;layer_passport_sha=entry_sha)
        incompatible = joinpath(directory,"bad-lo.h5")
        wrong = merge(opts.recipe,Dict("mixing"=>0.35,"direct_lo_displacement"=>0.35))
        Runner._write_linked_restart(incompatible,input,input.problem,input.seed,3,wrong;
            layer_passport_sha=entry_sha,required_spatial_faces=[0.,1.,2.])
        next = joinpath(directory,"must-not-exist.h5")
        failed = Runner.run_linked_map(fixture.path,["--historical-recipe",recipe_path,
            "--layer-passport",layer_path,"--resume",incompatible,"--checkpoint",next])
        @test failed["status"] == "failed"
        @test occursin("LO operators",failed["error"])
        @test failed["dyson_node_solves"] == 0
        @test !ispath(next)
    end
end

end
