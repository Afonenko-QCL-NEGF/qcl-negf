module EquilibriumReplayCellTests
using Test, TOML
import QCLNEGFRunner as R

function plan(;method=:full,boundary=:window_paired,shift=-2,disk=2^23)
    t = Dict{String,Any}(k=>Dict() for k in R._BDD_CELL_PARENT)
    t["schema"] = "qcl-bdd-measurement/v1"
    t["mode_endian"] = "little"
    t["input_sha256"],t["restart_sha256"] = repeat("a",64),repeat("b",64)
    t["configuration"] = Dict("rank"=>2,"rings"=>2,"cells"=>[2,1],"bdd_radial_order"=>2)
    t["environment"] = Dict("available_disk_bytes"=>disk)
    t["replay"] = Dict{String,Any}("mode"=>"step","state"=>"used","required_disk_bytes"=>2^20)
    t["mu"],t["shift"] = 0.1,shift
    t["rule"] = Dict{String,Any}("length"=>5,"pad"=>1,"step"=>0.03125)
    t["bdd_layout"] = Dict("axes"=>Dict("contour"=>copy(t["rule"]),"periods"=>3,"shift"=>shift))
    t["physical_validation"],t["process"] = "pending","completed"
    memory = R._bdd_cell_plan!(t,method,boundary)
    return t,memory
end

function result(t)
    a = fill(.01+.0im,2,2,5,2)
    b = zeros(3)
    x = (;r=copy(a),n=copy(a),p=copy(a),h=2a,U=copy(b))
    fresh = (;r=copy(a),n=3a,p=4a,h=5a,U=ones(3))
    data = (;S=copy(a),G=copy(a),Y=copy(a),L=copy(a),P=copy(a))
    depth = t["cell"]["depth"]
    cell = (;depth,upper=fill(.02+.0im,2,2,5+2depth,2),green=fill(.01+.0im,2,2,7,2),
        h=6a,h_relative=.125,h_maximum=.01)
    cell_continuation = Symbol(t["cell"]["cell_continuation"])
    drive_boundary = Symbol(t["cell"]["drive_boundary"])
    restart = (;fresh.n,fresh.p,fresh.U,cell_continuation,
        input_sha256=repeat("c",64),state_sha256=repeat("d",64))
    return (;used=x,data,fresh,cell,restart,cell_continuation,drive_boundary,radial_order=2,
        physical_validation=:pending,changed=:cell_continuation,profile=b,gauss=(;mean=0.),
        complement=(;U=b),charge=(;direct_number=1.),transfer=(;amount=0.),
        errors=(;r_n=.25),check=(;r_identity=.0),jump_error=0.,boundary=(;n=.0),currents=(;flux=b))
end

@testset "План и развилки команды equilibrium-replay" begin
    validate(method;mode=:step,previous=nothing,boundary=:window_paired,op=nothing,
        probes=(),cache=nothing) = R._bdd_replay_cells(mode,method,boundary,previous,op,probes,cache)
    @test !validate(:native)
    @test validate(:cut) && validate(:pad) && validate(:full;boundary=:shared_paired,previous="old")
    @test_throws ArgumentError validate(:native;previous="old")
    for mode in (:step,:dyson,:integrate)
        @test !validate(:native;mode,boundary=:shared_paired)
    end
    for mode in (:poisson,:feedback,:basis,:tails,:joint)
        @test_throws ArgumentError validate(:native;mode,boundary=:shared_paired)
    end
    for invalid in ((;previous="old"),(;op=(;alloy=ones(1))),(;cache=true),(;probes=(1,)))
        @test_throws ArgumentError validate(:native;boundary=:shared_paired,invalid...)
    end
    @test_throws ArgumentError validate(:native;boundary=:shared)
    @test_throws ArgumentError validate(:full;mode=:dyson)
    @test_throws ArgumentError validate(:full;probes=(1,))
    @test_throws ArgumentError validate(:full;cache=true)
    @test_throws ArgumentError validate(:full;op=(;alloy=ones(1)))
    @test_throws ArgumentError validate(:full;previous="")
    @test_throws ArgumentError validate(:unknown)
    @test_throws ArgumentError validate(:full;boundary=:other)
    @test_throws ArgumentError R._equilibrium_replay_cli(["in","old","new","--mode","basis",
        "--cell-continuation","full"])
    @test_throws ArgumentError R._equilibrium_replay_cli(["in","old","new","--cell-restart","old"])
    @test_throws ArgumentError R._equilibrium_replay_cli(["in","old","new","--cell-continuation","pad",
        "--cell-continuation","full"])
    cut,a = plan(;method=:cut)
    pad,b = plan(;method=:pad)
    full,c = plan()
    @test cut["cell"]["depth"]==0 && pad["cell"]["depth"]==1 && full["cell"]["depth"]==3
    @test a<b<c && c-a==16*2^2*2*6
    @test first(plan(;shift=2))["cell"]==full["cell"]
    @test full["replay"]["required_disk_bytes"]-cut["replay"]["required_disk_bytes"]==c-a
    @test_throws ArgumentError plan(;disk=full["replay"]["required_disk_bytes"]-1)
end

@testset "Общие торцы при native, договор с Solver" begin
    function native(shift)
        t = first(plan(;shift))
        delete!(t,"cell")
        t["replay"] = Dict{String,Any}("mode"=>"dyson","state"=>"used")
        return t
    end
    @test_throws ArgumentError R._bdd_shared_plan!(native(0))
    @test_throws ArgumentError R._bdd_shared_plan!(native(-8))
    q = result(first(plan()))
    mktempdir() do directory
        t = native(-2)
        t["versions"]["tree_verified"] = false
        @test_throws ArgumentError R._bdd_replay_boundary!(t,:native,:shared_paired)
        @test R._bdd_replay_boundary!(t,:native,:window_paired)==((;),0)
        t["versions"]["tree_verified"] = true
        options,bytes = R._bdd_replay_boundary!(t,:native,:shared_paired)
        @test options==(;cell_continuation=:native,drive_boundary=:shared_paired)
        @test bytes==64*7*2+Threads.nthreads(:default)*48
        @test t["replay"]["drive_boundary"]=="shared_paired" && !haskey(t,"drive_boundary")
        @test_throws ErrorException R._bdd_replay_output!(t,directory,q.used,(;q.data))
        @test_throws ErrorException R._bdd_replay_output!(t,directory,q.used,
            (;q.data,drive_boundary=:window_paired))
        @test isempty(readdir(directory))
        R._bdd_replay_output!(t,directory,q.used,(;q.data,drive_boundary=:shared_paired))
        @test t["drive_boundary"]=="shared_paired" && length(t["mode_files"])==10
        @test !haskey(t,"cell") && !haskey(t,"cell_seal_sha256")
    end
end

@testset "Свежее состояние, сырая H и проверка родителя" begin
    mktempdir() do directory
        initial = first(plan())
        t = deepcopy(initial)
        q = result(t)
        @test R._bdd_cell_input!(t,nothing,q.used)==(;q.used.n,q.used.p,q.used.U)
        bad = deepcopy(q)
        bad.cell.upper[1,1,bad.cell.depth+1,1] += .01
        @test_throws ErrorException R._bdd_cell_output!(t,directory,bad)
        @test isempty(readdir(directory))
        R._bdd_cell_output!(t,directory,q)
        R._equilibrium_publish(directory,t)
        metadata = TOML.parsefile(joinpath(directory,"summary.toml"))
        @test length(metadata["mode_files"])==18
        @test TOML.parsefile(joinpath(directory,"cell_seal.toml"))==R._bdd_cell_seal(metadata)
        for (k,v) in (("bdd_used_h",q.used.h),("bdd_fresh_h",q.fresh.h),
                ("bdd_cell_h",q.cell.h),("bdd_cell_green",q.cell.green),("bdd_cell_upper",q.cell.upper))
            @test R._bdd_replay_array(directory,t["mode_files"],k,eltype(v),size(v))==v
        end
        load(target=deepcopy(initial)) = R._bdd_cell_input!(target,directory,q.used)
        second = deepcopy(initial)
        @test load(second)==q.restart
        @test second["cell"]["index"]==2
        @test second["cell"]["previous_sha256"]==R._linked_file_digest(joinpath(directory,"summary.toml"))
        @test_throws ArgumentError load(first(plan(;method=:pad)))
        @test_throws ArgumentError load(first(plan(;boundary=:shared_paired)))
        @test_throws ArgumentError load(first(plan(;shift=2)))
        for k in ("versions","passport","input_sha256","restart_sha256","bdd_applied")
            @test_throws ArgumentError load(merge(initial,Dict(k=>"changed")))
        end
        wrong = deepcopy(initial)
        wrong["replay"]["state"] = "free"
        @test_throws ArgumentError load(wrong)
        wrong = deepcopy(t)
        wrong["cell"]["state_sha256"] = repeat("a",64)
        R._equilibrium_publish(directory,wrong)
        @test_throws ArgumentError load()
        R._equilibrium_publish(directory,t)
        for name in ("bdd_cell_green.bin","bdd_fresh_n.bin","bdd_fresh_U.bin","cell_seal.toml")
            file = joinpath(directory,name)
            saved = read(file)
            damaged = copy(saved)
            damaged[end] ⊻= 0x01
            write(file,damaged)
            @test_throws ArgumentError load()
            write(file,saved)
        end
        @test load()==q.restart
        write(joinpath(directory,"unexpected.bin"),"")
        @test_throws ArgumentError load()
    end
end
end
