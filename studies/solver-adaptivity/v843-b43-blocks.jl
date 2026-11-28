using LinearAlgebra
using QCLNEGF
using QCLNEGFRunner
using TOML
using YAML

function b43_input(;small=false)
    definition = YAML.load_file(joinpath(@__DIR__,"v843-cold.yaml"))
    frozen = TOML.parsefile(joinpath(@__DIR__,"..","v843-discretization","evidence","run-494","frozen-plan.toml"))
    cells = small ? fill(4,length(frozen["cell_counts_z768"])) : frozen["cell_counts_z768"]
    old_rank, extra = small ? (2,1) : (14,3)
    numerical = definition["configuration"]["overrides"]["numerical"]
    merge!(numerical, Dict(
        "spatial_nodes"=>sum(cells), "spatial_layer_cells"=>cells,
        "basis_periods"=>small ? 1 : 21, "basis_states"=>old_rank+extra,
        "momentum_nodes"=>small ? 3 : frozen["k_nodes"],
    ))
    plan = resolve_scientific_plan(definition;base_directory=@__DIR__,maximum_solver_runs=1)
    return only(plan.executions).configuration,old_rank,extra,frozen
end

function localize_window(frame, x)
    positions = eigen(Hermitian(frame' * Diagonal(x) * frame))
    frame * positions.vectors
end

function shifted_overlap(source, neighbor, cells, direction)
    if direction == 1
        overlap = view(neighbor,cells+1:size(neighbor,1),:)' *
            view(source,1:size(source,1)-cells,:)
    else
        overlap = view(neighbor,1:size(neighbor,1)-cells,:)' *
            view(source,cells+1:size(source,1),:)
    end
    alignment = svd(overlap)
    return alignment.U * alignment.Vt,minimum(alignment.S)
end

function block_difference(aligned, centered, rows, cols, escale, floor_eV)
    base = centered[rows,cols]*escale
    absolute = norm(aligned[rows,cols]*escale-base)
    return Dict("absolute_eV"=>absolute,"reference_norm_eV"=>norm(base),
        "relative_with_floor"=>absolute/max(norm(base),floor_eV))
end

function b43_blocks(;small=false)
    c,r,s,frozen = b43_input(;small)
    p,n,scale = c.physical,c.numerical,c.scales
    grids = build_grids(p,n,scale)
    profiles = build_profiles(p,n,scale,grids)
    basis = QCLNEGF.build_multiperiod_reference_basis(p,n,scale,grids,profiles;
        localization=:pzp_tails)
    # The lower and added directions come from one unbiased spectral subspace.
    spectrum = eigen(Hermitian(basis.hamiltonian))
    prefix = basis.periods*r
    spectral_modes = basis.transform*spectrum.vectors
    old = localize_window(spectral_modes[:,1:prefix],basis.coordinates)
    new = localize_window(spectral_modes[:,prefix+1:end],basis.coordinates)
    w = hcat(old,new)
    field = QCLNEGF.scaled_value(p.F_bias,scale,:field)
    origin = QCLNEGF.scaled_value(p.z₀,scale,:length)
    period = sum(grids.wˣ)
    drop = field*period
    static = w' * (basis.real_space_hamiltonian*w -
        Diagonal(field.*(basis.coordinates.-origin))*w)
    transverse = w' * Diagonal(repeat(1 ./ profiles.m_parallelᵣ,basis.periods)) * w
    center = n.P_basis+1
    old_modes(j) = (j-1)*r .+ (1:r)
    new_modes(j) = prefix+(j-1)*s .+ (1:s)
    local_old,local_new = 1:r,r .+ (1:s)
    central = [old_modes(center);new_modes(center)]
    records = Dict{String,Any}[]
    for direction in (-1,1)
        neighbor = center+direction
        a, overlap_old = shifted_overlap(w[:,old_modes(center)],w[:,old_modes(neighbor)],n.N_z,direction)
        b, overlap_new = shifted_overlap(w[:,new_modes(center)],w[:,new_modes(neighbor)],n.N_z,direction)
        gauge = zeros(ComplexF64,r+s,r+s)
        gauge[local_old,local_old] .= a
        gauge[local_new,local_new] .= b
        adjacent = [old_modes(neighbor);new_modes(neighbor)]
        for (ring,k) in pairs(grids.κ)
            h = static + QCLNEGF._C̄(scale)*k^2 .* transverse
            centered = h[central,central]
            aligned = gauge' * h[adjacent,adjacent] * gauge + direction*drop*I
            args = (scale.E₀_eV, frozen["matrix_norm_absolute_floor_eV"])
            push!(records,Dict("direction"=>direction,"radial_ring"=>ring,
                "old_overlap_minimum"=>overlap_old,"added_overlap_minimum"=>overlap_new,
                "old"=>block_difference(aligned,centered,local_old,local_old,args...),
                "added"=>block_difference(aligned,centered,local_new,local_new,args...),
                "couplings"=>block_difference(aligned,centered,local_old,local_new,args...)))
        end
    end
    return Dict("mode"=>small ? "small_control" : "B43_Z768_selected_window",
        "old_rank"=>r,"added_rank"=>s,"periods"=>basis.periods,"cells"=>n.N_z,
        "spectral_residual"=>basis.subspace_residual,"orthogonality"=>norm(w'*w-I),
        "hop_tolerance"=>frozen["hop_relative_tolerance"],"comparisons"=>records)
end

if abspath(PROGRAM_FILE) == @__FILE__
    isempty(ARGS) || ARGS == ["small"] || throw(ArgumentError("use the optional argument small"))
    TOML.print(stdout,b43_blocks(;small=!isempty(ARGS));sorted=true)
end
