using Test
include("../support/modular_exchange_start.jl")

@testset "Однократный обмен заполнениями на совместной мере БДД" begin
    mktempdir(ModularExchangeStartTests.exercise)
end
