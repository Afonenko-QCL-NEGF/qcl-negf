#!/bin/bash
set -euo pipefail
umask 077
export PATH=/usr/local/bin:/usr/bin:/bin
mkdir result
trap 'rc=$?; echo "$rc" >result/outcome' EXIT
sha256sum --strict --quiet -c launch.sha256
sha256sum --strict --quiet -c sources.sha256
python3 -IB lab/next/ms30/night/worker.py
sha256sum --strict --quiet -c sources.sha256
