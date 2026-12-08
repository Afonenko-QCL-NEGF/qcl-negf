using LinearAlgebra, QCLNEGFRunner, TOML
import QCLNEGF.LinkedTransport as LT
include("linked_layer_passport_fixture.jl")

const RUNNER = QCLNEGFRunner
const COARSE_FACES = [0., 1., 2., 3.]
const ROTATION = ComplexF64[0.8 -0.6; 0.6 0.8]
const COARSE_K = [0., 1.]

function radial_edges(nodes)
    return [0.; (nodes[1:end-1] + nodes[2:end]) ./ 2; last(nodes)]
end

# A period-local physical mode frame with exact nesting when any original
# cell is split. Rotate the target Q separately so transfer requires a
# nontrivial congruence even though both Q spaces represent the same modes.
function archive(directory, faces, nodes; rotation=I, width_shift=0.,
        declare_radial=true,lo_displacement=0.35)
    energy = collect(-2.:2.)
    widths = diff(faces)
    nk, nz, ne = length(nodes), length(widths), length(energy)
    local_modes = zeros(ComplexF64,nz,2)
    interface = 1. + width_shift
    inner_width = 2. - interface
    outer_width = last(faces) - first(faces) - inner_width
    for i in 1:nz
        right = faces[i+1]
        if interface < right <= 2.
            local_modes[i,2] = sqrt(widths[i]/inner_width)
        else
            local_modes[i,1] = sqrt(widths[i]/outer_width)
        end
    end
    modes = zeros(ComplexF64,3nz,6)
    for period in 0:2
        modes[period*nz+1:(period+1)*nz,2period+1:2period+2] .= local_modes
    end
    q = local_modes*rotation
    h = zeros(ComplexF64,6,6,nk)
    for (j,k) in enumerate(nodes)
        h[:,:,j] = Matrix(Diagonal([0.13,0.54,0.22,0.59,0.29,0.81] .+ 0.35k^2))
        for i in 1:5
            h[i,i+1,j] = 0.01im
            h[i+1,i,j] = conj(h[i,i+1,j])
        end
    end
    # This positive covariance has a known dimension-independent pointwise
    # value. The acoustic local strength includes the cell metric.
    cov = fill(0.04,nz,nz,nk,nk)
    transfers = LT.linked_energy_transfers(energy,lo_displacement)
    seed = zeros(4,2,ne,nk,5)
    for e in 1:ne, k in 1:nk, component in 1:2
        matrix = ComplexF64[0.008+0.003component k*0.0006im;
            -k*0.0006im 0.009+0.004component]
        LT.pack_hermitian!(view(seed,:,component,e,k,1),matrix)
    end
    mkpath(directory)
    binary = (;energy,weights_E=transfers.weights,weights_k=diff(radial_edges(nodes).^2)/(4π),
        Q=q,W=modes,H=h,hop=ones(nz+1,nk),anchor_by_channel=zeros(ComplexF64,2,2,nk,5),
        acoustic=0.03 ./ widths,alloy=zeros(nz),ifr_sites=zeros(1,nz),ifr_pair=zeros(nk,nk),
        lo_covariance=complex.(cov),impurity_covariance=0.5 .* cov,
        LO_plus=transfers.plus,LO_minus=transfers.minus,seed_packed_LG=seed)
    for (name,array) in pairs(binary)
        open(io->write(io,array),joinpath(directory,string(name,".bin")),"w")
    end
    radial_metadata = declare_radial ? "radial_nodes_per_nm = $nodes" : ""
    write(joinpath(directory,"spec.toml"),"""
        device = "synthetic mesh transition"
        physical_T_K = 50
        physical_model_id = "synthetic-linked-mesh-model"
        source_model_sha = "synthetic-linked-mesh-model"
        source_fresh_sha = "analytic-seed"
        channels = ["LO","acoustic","impurity","IFR","alloy"]
        ne = $ne
        nk = $nk
        r = 2
        nb = 2
        nz = $nz
        n_modes = 6
        n_interfaces = 1
        periods = [-1,0,1]
        voltage = 0.21
        reach = 1
        bose = 0.1
        g_s = 2
        J0 = 1
        density_scale = 1
        target_dimless = 0.02
        coordinates_of_current_midpoints_nm = $faces
        $radial_metadata
        spatial_faces_nm = $faces
        heterointerfaces_nm = [$interface]
        """)
end

function CLI(root, input, name, flags...; success=true)
    result, state = (joinpath(root,name*ext) for ext in (".json",".h5"))
    code = RUNNER.main(["run-linked",input,result,"--checkpoint",state,"--workers","1",
        "--layer-passport",joinpath(root,"layer-passport.toml"),flags...])
    if success != (code == 0)
        report = RUNNER.YAML.load_file(result)
        error("unexpected CLI result for $name: ",report["error"])
    end
    isfile(state) == success || error("checkpoint publication does not match CLI outcome")
    return state
end

function manual_radial(seed, source, target)
    source_edges = radial_edges(source).^2
    target_edges = radial_edges(target).^2
    answer = zeros(4,2,size(seed,3),length(target),5)
    for j in eachindex(target), i in eachindex(source)
        overlap = max(0.,min(source_edges[i+1],target_edges[j+1]) -
            max(source_edges[i],target_edges[j]))
        @views answer[:,:,:,j,:] .+=
            (overlap/(target_edges[j+1]-target_edges[j])) .* seed[:,:,:,i,:]
    end
    return answer
end

function manual_spatial(seed)
    answer = similar(seed)
    matrix = zeros(ComplexF64,2,2)
    for channel in axes(seed,5), k in axes(seed,4), e in axes(seed,3), c in axes(seed,2)
        LT.unpack_hermitian!(matrix,view(seed,:,c,e,k,channel))
        LT.pack_hermitian!(view(answer,:,c,e,k,channel),ROTATION' * matrix * ROTATION)
    end
    return answer
end

function reference(root, archive_data, problem, seed, branch, radial_nodes; first_step=2)
    options = (;mixing=0.4,order=8,workers=1)
    first = LT.advance_linked(problem,seed;options...)
    second = LT.advance_linked(first.problem,first.next;options...)
    recipe = Dict("projector"=>"resonance","solve"=>"full","collision_measure"=>"projected",
        "order"=>8,"subdivisions"=>1,"mixing"=>0.4)
    RUNNER._write_linked_restart(joinpath(root,"$branch-reference-$first_step.h5"),archive_data,
        first.problem,first.next,first_step,recipe;radial_nodes)
    RUNNER._write_linked_restart(joinpath(root,"$branch-reference-$(first_step+1).h5"),archive_data,
        second.problem,second.next,first_step+1,recipe;radial_nodes)
    profiles = [x.result.summary["projected_fresh"]["raw_profile_A_cm2"] for x in (first,second)]
    open(io->RUNNER._light_json(io,profiles),joinpath(root,branch*"-reference.json"),"w")
end

BLAS.set_num_threads(1)
root = only(ARGS)
coarse, radial, spatial, bad, oversized, missing_radial, changed_lo, cross =
    (joinpath(root,name) for name in
        ("coarse","radial","spatial","bad","oversized","missing-radial","changed-lo","cross"))
candidate_nodes = [0.,0.25,0.60,1.]
target_faces = [0.,0.4,1.,1.4,2.,2.5,3.]
archive(coarse,COARSE_FACES,COARSE_K)
archive(radial,COARSE_FACES,candidate_nodes)
archive(spatial,target_faces,COARSE_K;rotation=ROTATION)
archive(bad,[0.,0.4,1.1,2.,3.],COARSE_K;rotation=ROTATION,width_shift=0.1)
archive(oversized,[0.,0.2,0.4,1.,1.4,2.,2.5,3.],COARSE_K;rotation=ROTATION)
archive(missing_radial,target_faces,COARSE_K;rotation=ROTATION,declare_radial=false)
archive(changed_lo,COARSE_FACES,candidate_nodes;lo_displacement=0.25)
archive(cross,target_faces,candidate_nodes;rotation=ROTATION)
fixture_layer_passport(root,(coarse,radial,spatial,bad,oversized,missing_radial,changed_lo,cross))

legacy = joinpath(root,"legacy")
cp(coarse,legacy)
legacy_spec = joinpath(legacy,"spec.toml")
spec = TOML.parsefile(legacy_spec)
for key in ("spatial_faces_nm","heterointerfaces_nm","physical_model_id")
    delete!(spec,key)
end
open(io->TOML.print(io,spec),legacy_spec,"w")
@assert RUNNER._read_linked_checkpoint(legacy).current_midpoints == COARSE_FACES
spec["coordinates_of_current_midpoints_nm"] = [0.,1.,1.,3.]
open(io->TOML.print(io,spec),legacy_spec,"w")
CLI(root,legacy,"legacy-duplicate-cut","--mixing","0.4";success=false)

starting = CLI(root,coarse,"coarse-1","--mixing","0.4","--order","8")
original = RUNNER._read_linked_checkpoint(coarse)
saved = RUNNER._restore_linked_restart(starting,original)
changed = RUNNER._read_linked_checkpoint(changed_lo).problem
refined_e = LT.regrid_linked_energy(saved.p,[-2.,-1.,-0.5,0.,1.,2.],0.35)
compatibility_error = try
    RUNNER._linked_target_on_energy(changed,refined_e,Dict("lo_displacement"=>0.35))
    nothing
catch e
    e
end
@assert changed.shift_error < 1e-12
@assert compatibility_error isa ArgumentError
@assert occursin("incompatible base energy measure or LO operators",sprint(showerror,compatibility_error))

radial_2 = CLI(root,coarse,"radial-2","--resume",starting,"--radial-target",radial,
    "--radial-shape-rtol","1e-6","--radial-shape-atol","1e-9","--max-radial-nodes","3")
CLI(root,radial,"radial-3","--resume",radial_2)
CLI(root,coarse,"radial-rejected","--resume",radial_2;success=false)
radial_archive = RUNNER._read_linked_checkpoint(radial)
radial_state = RUNNER._restore_linked_restart(radial_2,radial_archive)
@assert length(radial_state.radial_nodes) == 3
reference(root,radial_archive,radial_state.p,
    manual_radial(saved.seed,COARSE_K,radial_state.radial_nodes),"radial",radial_state.radial_nodes)

spatial_2 = CLI(root,coarse,"spatial-2","--resume",starting,"--spatial-target",oversized,
    "--spatial-target",spatial,"--spatial-loss-tol","1e-10","--spatial-density-rtol","1e-6","--spatial-density-atol","1e-8",
    "--spatial-current-rtol","1e-6","--spatial-current-atol","1e-12","--max-spatial-cells","6")
CLI(root,spatial,"spatial-3","--resume",spatial_2)
CLI(root,coarse,"spatial-rejected","--resume",starting,"--spatial-target",bad,
    "--spatial-loss-tol","1e-10";success=false)
CLI(root,coarse,"spatial-missing-radial","--resume",starting,"--spatial-target",missing_radial,
    "--spatial-loss-tol","1e-10";success=false)
spatial_archive = RUNNER._read_linked_checkpoint(spatial)
reference(root,spatial_archive,spatial_archive.problem,manual_spatial(saved.seed),"spatial",COARSE_K)

# Spatial transfer must retain the previously chosen radial subset even
# when the new spatial archive contains the entire candidate radial grid.
cross_3 = CLI(root,radial,"cross-3","--resume",radial_2,"--spatial-target",cross,
    "--spatial-loss-tol","1e-10")
CLI(root,cross,"cross-4","--resume",cross_3)
cross_archive = RUNNER._read_linked_checkpoint(cross)
cross_problem = LT.restrict_linked_radial(cross_archive.problem,candidate_nodes,radial_state.radial_nodes)
reference(root,cross_archive,cross_problem,manual_spatial(radial_state.seed),
    "cross",radial_state.radial_nodes;first_step=3)

# Exercise both restart routes with the same input checkpoint and inherited
# recipe. The selected candidate is the one used by the direct transfer.
for (projector,order,subdivisions) in (
        ("fixed","8","1"), ("uniform","8","2"), ("resonance","8","1"), ("distance","18","2"))
    source = projector == "resonance" ? starting : CLI(root,coarse,projector*"-start",
        "--mixing","0.4","--projector",projector,"--order",order,"--subdivisions",subdivisions)
    CLI(root,coarse,projector*"-direct","--resume",source,
        "--spatial-target",spatial,"--spatial-loss-tol","1e-10")
    projector == "resonance" && continue  # spatial-2 already exercised resonance selection.
    CLI(root,coarse,projector*"-selected","--resume",source,"--spatial-target",spatial,
        "--spatial-loss-tol","1e-10","--spatial-density-rtol","1e-6","--spatial-density-atol","1e-8",
        "--spatial-current-rtol","1e-6","--spatial-current-atol","1e-12","--max-spatial-cells","6")
end
