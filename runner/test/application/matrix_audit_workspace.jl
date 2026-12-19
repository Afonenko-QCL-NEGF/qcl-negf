module MatrixAuditWorkspace
include("../support/common.jl")

@testset "Матричная диагностика сохраняет блок и измеряет его до разложения" begin
    work=Matrix{ComplexF64}(undef, 2, 2)
    a=ComplexF64[1+2im 0.3-0.1im; -0.5+0.4im -0.2]
    integral=zeros(ComplexF64, 3, 2, 2)
    integral[2, :, :] .= a
    for block in (a, a+a', a-a', 1e-165*a, zero(a), view(integral, 2, :, :))
        saved=copy(block)
        fill!(work, complex(NaN, NaN))
        values, defect=QCLNEGFRunner._matrix_spectrum!(work, block)
        @test values == eigvals(Hermitian((block+block')/2))
        @test defect == norm(block-block')/2
        @test isequal(block, saved)
    end
    for invalid in (Inf, NaN)
        a[2, 1]=invalid
        values, defect=QCLNEGFRunner._matrix_spectrum!(work, a)
        @test length(values) == 2 && all(isnan, values)
        @test defect == Inf
    end
end
end
