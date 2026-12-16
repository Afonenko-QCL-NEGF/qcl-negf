#!/bin/sh
set -eu
mkdir result
export JULIA_DEPOT_PATH="$PWD/depot:$PWD/portable:$HOME/.julia:" JULIA_LOAD_PATH="@:@stdlib"
exec "${QCL_JULIA:-julia}" --threads="${QCL_CPUS:?},0" --check-bounds="${QCL_BOUNDS:?}" \
    -C native -O"${QCL_OPT_LEVEL:?}" --project=. --startup-file=no --compiled-modules=existing bootstrap.jl
