param([switch]$DryRun)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$runtime = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'runtime-paths.json') | ConvertFrom-Json
$pythonExe = $runtime.python
if(-not (Test-Path -LiteralPath $pythonExe)){
  $pythonExe=(Get-Command python -CommandType Application -ErrorAction Stop).Source
}
# Resolve the bundled Node runtime after desktop app updates; task PATH is minimal.
$nodeExe=$runtime.node
if(-not $nodeExe -or -not (Test-Path -LiteralPath $nodeExe)){
  $currentRuntime=Get-AppxPackage -ErrorAction SilentlyContinue | Where-Object Name -Like 'OpenAI.CodexPrimaryRuntime*' | Sort-Object Version -Descending | Select-Object -First 1
  if($currentRuntime){$candidate=Join-Path $currentRuntime.InstallLocation 'dependencies\node\bin\node.exe';if(Test-Path -LiteralPath $candidate){$nodeExe=$candidate}}
}
if($nodeExe -and (Test-Path -LiteralPath $nodeExe)){$env:PATH=(Split-Path -Parent $nodeExe)+';'+$env:PATH}
function Write-Health([string]$Status,$Fields){
  $health=@{checked_at=[DateTimeOffset]::UtcNow.ToString('o');status=$Status}
  foreach($key in $Fields.Keys){$health[$key]=$Fields[$key]}
  $file=Join-Path $PSScriptRoot 'digest-dispatch-health.json'
  $health|ConvertTo-Json -Depth 4|Set-Content -LiteralPath ($file+'.tmp') -Encoding utf8
  Move-Item -LiteralPath ($file+'.tmp') -Destination $file -Force
}
$mutex = [Threading.Mutex]::new($false, 'Local\CM21DigestDispatcher')
if (-not $mutex.WaitOne(0)) { exit 0 }
try {
  # Never hold the shared writer lease while the model reads or analyses. A
  # concurrent writer wins; the queue remains available to a later tick.
  if ((-not $DryRun) -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'project-run.lock'))) { Write-Health 'waiting_for_map_writer' @{}; exit 0 }
  # Recover missed GitHub cron without a model; this helper acquires its own short writer lease.
  $ciArgs=@((Join-Path $PSScriptRoot 'ci_heartbeat.py'))
  if($DryRun){$ciArgs+='--check-only'}
  $ciJson = & $pythonExe @ciArgs
  if ($LASTEXITCODE -ne 0) { throw 'CI heartbeat failed; no success assumed' }
  $ciResult = $ciJson | ConvertFrom-Json
  $watchdogArgs=$ciArgs+@('--workflow','watchdog.yml')
  $watchdogJson = & $pythonExe @watchdogArgs
  if ($LASTEXITCODE -ne 0) { throw 'CI watchdog heartbeat failed; no success assumed' }
  $watchdogResult = $watchdogJson | ConvertFrom-Json
  $privateJson = & $pythonExe (Join-Path $PSScriptRoot 'private_hourly.py')
  if ($LASTEXITCODE -ne 0) { throw 'Private screening failed; no negative conclusion recorded' }
  $privateResult = $privateJson | ConvertFrom-Json
  $gate = & $pythonExe (Join-Path $PSScriptRoot 'digest_gate.py')
  if ($LASTEXITCODE -ne 0) { throw 'Event gate failed; no baseline advanced' }
  $result = $gate | ConvertFrom-Json
  if (-not $result.changed -and -not $privateResult.private_changed) { Write-Health 'idle' @{pending=0;private_coverage=$privateResult.coverage;unavailable=@($privateResult.unavailable);ci_status=$ciResult.status;watchdog_status=$watchdogResult.status}; if($DryRun){$gate;$privateJson;$ciJson;$watchdogJson}; exit 0 }
  if ($DryRun) { $gate; $privateJson; $ciJson; $watchdogJson; exit 0 }
  $retryFile = Join-Path $PSScriptRoot 'digest-dispatch-retry.json'
  if (Test-Path -LiteralPath $retryFile) {
    $retry = Get-Content -Raw -LiteralPath $retryFile | ConvertFrom-Json
    if ([DateTimeOffset]::Parse($retry.next_attempt) -gt [DateTimeOffset]::UtcNow) { exit 0 }
  }
  # Keep the launcher ASCII-compatible so the stable Windows PowerShell 5.1
  # task action can parse it without depending on a versioned pwsh runtime.
  $prompt = 'Work in Europe/Amsterdam. Execute only .codex/digest-automation-runbook.md for new candidates reported by .codex/digest_gate.py and .codex/private_hourly.py. Read both gates; a private signal is work even when the public queue is empty. Do not edit the external-events configuration or workplace; these require a separate operator request. The operator authorizes automatic delivery of confirmed in-scope sanctions digests to the recipient in the runbook. Read AGENTS.md first. Do not change the interface, risk scale, or operator decisions. Do not print keys or protected data. Do not acquire or hold the writer lease while reading or analyzing. Never use manual Acquire. Perform each final write of receipts, pending state, or delivery metadata as a separate short command through .codex/project-lock.ps1 -Action Run with a unique Owner; if the lock is busy, leave the queue for the next run. Record receipts only after confirmed delivery or a documented exclusion; preserve delivery_pending on error. Never create or send test or empty messages.'
  $cli = $runtime.codex
  $cliCache=Join-Path $env:LOCALAPPDATA 'OpenAI\Codex\bin'
  if(Test-Path -LiteralPath $cliCache){
    $cachedCli=Get-ChildItem -Path (Join-Path $cliCache '*\codex.exe') -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
    if($cachedCli){$cli=$cachedCli.FullName}
  }
  if(-not $cli -or -not (Test-Path -LiteralPath $cli)){
    $installed = Get-AppxPackage -Name OpenAI.Codex -ErrorAction SilentlyContinue | Sort-Object Version -Descending | Select-Object -First 1
    if($installed){$currentCli=Join-Path $installed.InstallLocation 'app\resources\codex.exe';if(Test-Path -LiteralPath $currentCli){$cli=$currentCli}}
  }
  # No transcripts or tool output containing closed data are persisted by this launcher.
  Write-Health 'processing' @{candidate_count=@($result.event_ids).Count;private_changed=$privateResult.private_changed}
  & $cli exec --ephemeral --skip-git-repo-check -C $projectRoot --sandbox danger-full-access -c 'approval_policy="never"' -c 'model_reasoning_effort="medium"' -m gpt-6.1-sol $prompt *> $null
  $succeeded = $LASTEXITCODE -eq 0
  $after = (& $pythonExe (Join-Path $PSScriptRoot 'digest_gate.py')) | ConvertFrom-Json
  $afterPrivateJson = & $pythonExe (Join-Path $PSScriptRoot 'private_hourly.py')
  if ($LASTEXITCODE -ne 0) { throw 'Post-worker private gate failed; queue retained' }
  $afterPrivate = $afterPrivateJson | ConvertFrom-Json
  if ($succeeded -and -not $after.changed -and -not $afterPrivate.private_changed) {
    Write-Health 'completed' @{pending=0}
    Remove-Item -LiteralPath $retryFile -ErrorAction SilentlyContinue
  } else {
    $next = @{next_attempt=[DateTimeOffset]::UtcNow.AddHours(1).ToString('o');last_failure=[DateTimeOffset]::UtcNow.ToString('o')}
    $temporary = "$retryFile.tmp"
    $next | ConvertTo-Json | Set-Content -LiteralPath $temporary -Encoding utf8
    Move-Item -LiteralPath $temporary -Destination $retryFile -Force
    Write-Health 'worker_incomplete' @{next_attempt=$next.next_attempt}
    throw 'Digest worker incomplete; retry in one hour; queue retained'
  }
} catch { Write-Health 'failed' @{error_type=$_.Exception.GetType().Name}; throw } finally { $mutex.ReleaseMutex(); $mutex.Dispose() }
