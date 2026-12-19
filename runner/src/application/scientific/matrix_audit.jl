"""Матричная спектральная сумма и отрицательные фазовые веса на фактической итоговой сетке."""
function _measure_final_matrix_audit(solution::NEGFSolution)
    problem=solution.problem
    green=solution.scba.green
    NE, Nk, Nb=problem.numerical.N_E, problem.numerical.N_k, problem.numerical.N_b
    integral=zeros(ComplexF64, Nk, Nb, Nb)
    cumulative=zeros(Float64, NE, Nk)
    eigenvalues=zeros(Float64, Nk, Nb)
    negative=zeros(Float64, 6, Nk)
    negative_blocks=zeros(Int64, 6)
    beyond_budget=zeros(Int64, 6)
    invalid_blocks=zeros(Int64, 6)
    witnesses=fill(_empty_positivity_witness(), 6)
    kinds=(
        "spectral",
        "occupied",
        "unoccupied",
        "broadening",
        "raw_occupied",
        "raw_unoccupied",
    )
    work=Matrix{ComplexF64}(undef, Nb, Nb)
    for k = 1:Nk
        for e = 1:NE
            weight=problem.grids.wᴱ[e]/(2π)
            integral[k, :, :] .+= weight .* view(green.A, e, k, :, :)
            cumulative[e, k]=real(tr(view(integral, k, :, :)))
            blocks=_scba_positivity_blocks(solution.scba, problem.kernels.enabled, e, k)
            for (index, (_, block)) in enumerate(blocks)
                values, defect=_matrix_spectrum!(work, block)
                witness=_positivity_witness(
                    Symbol(kinds[index]),
                    e,
                    k,
                    values;
                    hermiticity_defect = defect,
                )
                witness.ratio>witnesses[index].ratio && (witnesses[index]=witness)
                if !all(isfinite, values)
                    negative[index, k]=NaN
                    invalid_blocks[index]+=1
                    continue
                end
                negative[index, k]+=weight*sum(value->max(0.0, -value), values)
                negative_blocks[index]+=minimum(values)<0
                beyond_budget[index]+=minimum(values)<-psd_error_budget(
                    maximum(abs, values),
                    Nb,
                )
            end
        end
        eigenvalues[k, :]=first(_matrix_spectrum!(work, view(integral, k, :, :)))
    end
    # Broadening has different units and is kept in scaled form above.
    indices=[1, 2, 3, 5, 6]
    weights=Float64[
        problem.physical.g_s*sum(negative[i, :] .* problem.grids.wᵏ)/problem.scales.L₀_m^2
        for i in indices
    ]
    return (;
        integral,
        cumulative,
        eigenvalues,
        negative,
        negative_blocks,
        beyond_budget,
        invalid_blocks,
        total_blocks_per_kind = NE*Nk,
        kinds,
        green_kinds = collect(kinds)[indices],
        weights,
        witnesses,
    )
end

# Буфер принадлежит одному последовательному аудиту. LAPACK перезаписывает
# эрмитову часть, поэтому дефект (B − B†)/2 измеряем до её вычисления.
function _matrix_spectrum!(work, block)
    all(isfinite, block) || return fill(NaN, size(block, 1)), Inf
    work .= block .- block'
    defect=norm(work)/2
    work .= (block .+ block') ./ 2
    values=try
        eigvals!(Hermitian(work))
    catch error
        error isa LinearAlgebra.LAPACKException || rethrow()
        fill(NaN, size(block, 1))
    end
    return values, defect
end
