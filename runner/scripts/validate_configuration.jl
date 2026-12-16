#!/usr/bin/env julia
pushfirst!(ARGS, "validate-config")
include(joinpath(@__DIR__, "..", "bin", "qcl-negf"))
