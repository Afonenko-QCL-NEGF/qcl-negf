$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
New-Item -ItemType Directory -Path 'result' | Out-Null
$env:USERPROFILE = (New-Item -ItemType Directory -Path 'profile').FullName
$env:JULIA_DEPOT_PATH = "$PSScriptRoot\depot;$PSScriptRoot\portable;"
$env:JULIA_LOAD_PATH = '@;@stdlib'
$julia = if ($env:QCL_JULIA) { (Get-Item -LiteralPath $env:QCL_JULIA).FullName } else { (Get-Command julia.exe).Source }
$flags = @("--threads=$env:QCL_CPUS,0", "--check-bounds=$env:QCL_BOUNDS", '-C', 'native', "-O$env:QCL_OPT_LEVEL", '--project=.', '--startup-file=no', '--compiled-modules=existing', 'bootstrap.jl')
$p = Start-Process -FilePath $julia -ArgumentList $flags -WorkingDirectory $PSScriptRoot -NoNewWindow -Wait -PassThru -RedirectStandardOutput 'julia.out' -RedirectStandardError 'julia.err'
[Console]::Out.Write([IO.File]::ReadAllText((Join-Path $PSScriptRoot 'julia.out')))
[Console]::Error.Write([IO.File]::ReadAllText((Join-Path $PSScriptRoot 'julia.err')))
if ($null -eq $p.ExitCode) { throw 'Julia returned no exit code' }
if ($p.ExitCode -ne 0) { exit $p.ExitCode }
if (!(Test-Path -LiteralPath 'result/receipt.toml')) { throw 'Missing receipt' }
exit 0
