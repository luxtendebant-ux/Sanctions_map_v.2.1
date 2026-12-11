$ErrorActionPreference='Stop'
$repoRoot=Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$node=Join-Path $env:USERPROFILE '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe'
if(-not (Test-Path -LiteralPath $node)){$node=(Get-Command node -CommandType Application | Select-Object -First 1).Source}
$env:CM21_BRIDGE_PARENT_PID=[string]$PID
$env:CM21_PWSH=(Get-Process -Id $PID).Path
# Task Scheduler owns this foreground child and restarts it on a failure.
& $node --use-env-proxy --use-system-ca (Join-Path $repoRoot 'tools/workplace-bridge.cjs')
exit $LASTEXITCODE
