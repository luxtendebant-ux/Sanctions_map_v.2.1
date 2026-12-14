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
  $health=@{checked_at=[DateTimeOffset]::UtcNow.ToString('o');status=$Status;awake_request_verified=[bool]$awake}
  foreach($key in $Fields.Keys){$health[$key]=$Fields[$key]}
  $file=Join-Path $PSScriptRoot 'digest-dispatch-health.json'
  $health|ConvertTo-Json -Depth 4|Set-Content -LiteralPath ($file+'.tmp') -Encoding utf8
  Move-Item -LiteralPath ($file+'.tmp') -Destination $file -Force
}
function Invoke-PythonJson([string[]]$Arguments){
  $info=New-Object Diagnostics.ProcessStartInfo
  $info.FileName=$pythonExe
  # Only approved script paths/options/base64 are passed; Windows paths cannot contain quotes.
  $info.Arguments=($Arguments|ForEach-Object {'"'+$_+'"'}) -join ' '
  $info.WorkingDirectory=$projectRoot
  $info.UseShellExecute=$false
  $info.CreateNoWindow=$true
  $info.RedirectStandardOutput=$true
  $info.RedirectStandardError=$true
  $process=New-Object Diagnostics.Process
  $process.StartInfo=$info
  $null=$process.Start()
  $outTask=$process.StandardOutput.ReadToEndAsync()
  $errTask=$process.StandardError.ReadToEndAsync()
  $process.WaitForExit()
  $stdout=$outTask.GetAwaiter().GetResult()
  $null=$errTask.GetAwaiter().GetResult()
  $code=$process.ExitCode
  $process.Dispose()
  if($code -ne 0){throw 'Python helper failed; diagnostic stderr was not exported'}
  try{return ($stdout|ConvertFrom-Json)}catch{throw 'Python helper returned invalid JSON'}
}
$mutex = [Threading.Mutex]::new($false, 'Local\CM21DigestDispatcher')
$held=$false
try{$held=$mutex.WaitOne(0)}catch [Threading.AbandonedMutexException]{$held=$true}
if(-not $held){$mutex.Dispose();exit 0}
try {
  # Keep a real candidate worker awake without changing display or idle policy.
  Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class CM21AwakeNative { [DllImport("kernel32.dll", SetLastError=true)] public static extern uint SetThreadExecutionState(uint flags); }'
  $awake=[CM21AwakeNative]::SetThreadExecutionState([uint32]2147483649)
  if($awake -eq 0){throw 'Windows system-awake request failed'}
  # Never hold the shared writer lease while the model reads or analyses. A
  # concurrent writer wins; the queue remains available to a later tick.
  if ((-not $DryRun) -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'project-run.lock'))) { Write-Health 'waiting_for_map_writer' @{}; exit 0 }
  # Recover missed GitHub cron without a model; this helper acquires its own short writer lease.
  $ciArgs=@((Join-Path $PSScriptRoot 'ci_heartbeat.py'))
  if($DryRun){$ciArgs+='--check-only'}
  $ciResult = Invoke-PythonJson -Arguments $ciArgs
  $ciJson = $ciResult | ConvertTo-Json -Depth 10 -Compress
  $watchdogArgs=$ciArgs+@('--workflow','watchdog.yml')
  $watchdogResult = Invoke-PythonJson -Arguments $watchdogArgs
  $watchdogJson = $watchdogResult | ConvertTo-Json -Depth 10 -Compress
  $privateResult = Invoke-PythonJson -Arguments @((Join-Path $PSScriptRoot 'private_hourly.py'))
  $privateJson = $privateResult | ConvertTo-Json -Depth 10 -Compress
  $result = Invoke-PythonJson -Arguments @((Join-Path $PSScriptRoot 'digest_gate.py'))
  $gate = $result | ConvertTo-Json -Depth 10 -Compress
  if (-not $result.changed -and -not $privateResult.private_changed) { Write-Health 'idle' @{pending=0;private_coverage=$privateResult.coverage;unavailable=@($privateResult.unavailable);ci_status=$ciResult.status;watchdog_status=$watchdogResult.status}; if($DryRun){$gate;$privateJson;$ciJson;$watchdogJson}; exit 0 }
  if ($DryRun) { $gate; $privateJson; $ciJson; $watchdogJson; exit 0 }
  $retryFile = Join-Path $PSScriptRoot 'digest-dispatch-retry.json'
  if (Test-Path -LiteralPath $retryFile) {
    $retry = Get-Content -Raw -LiteralPath $retryFile | ConvertFrom-Json
    if ([DateTimeOffset]::Parse($retry.next_attempt) -gt [DateTimeOffset]::UtcNow) { exit 0 }
  }
  # Keep the launcher ASCII-compatible so the stable Windows PowerShell 5.1
  # task action can parse it without depending on a versioned pwsh runtime.
  $prompt = 'Work in Europe/Amsterdam. Execute only .codex/digest-automation-runbook.md for new candidates reported by .codex/digest_gate.py and .codex/private_hourly.py. Read both gates; a private signal is work even when the public queue is empty. Do not edit the external-events configuration or workplace; these require a separate operator request. The operator authorizes automatic delivery of confirmed in-scope sanctions digests to the recipient in the runbook. Read AGENTS.md first. Do not change the interface, risk scale, or operator decisions. Do not print keys or protected data. Do not acquire or hold the writer lease while reading or analyzing. For a final external MCP call that cannot run inside a shell command, follow the runbook exception: Acquire, await the MCP call, and Release in one functions.exec try/finally. Never leave a lease between model turns. Perform each final write of receipts, pending state, or delivery metadata as a separate short command through .codex/project-lock.ps1 -Action Run with a unique Owner; if the lock is busy, leave the queue for the next run. Record receipts only after confirmed delivery or a documented exclusion; preserve delivery_pending on error. Never create or send test or empty messages.'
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
  $prompt64=[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($prompt))
  $worker = Invoke-PythonJson -Arguments @((Join-Path $PSScriptRoot 'cli_worker.py'),'--root',$projectRoot,'--executable',$cli,'--prompt-base64',$prompt64)
  $succeeded = ($worker.exit_code -eq 0 -and -not $worker.timed_out)
  $after = Invoke-PythonJson -Arguments @((Join-Path $PSScriptRoot 'digest_gate.py'))
  $afterPrivate = Invoke-PythonJson -Arguments @((Join-Path $PSScriptRoot 'private_hourly.py'))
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
} catch { Write-Health 'failed' @{error_type=$_.Exception.GetType().Name}; throw } finally {
  if($awake){$null=[CM21AwakeNative]::SetThreadExecutionState([uint32]2147483648)}
  $mutex.ReleaseMutex();$mutex.Dispose()
  # Drain only after the existing urgent digest/private work and after releasing
  # its worker mutex. The critical launcher re-acquires that same mutex.
  $critical=Join-Path $PSScriptRoot 'critical-dispatcher.ps1'
  if(-not $DryRun -and (Test-Path -LiteralPath $critical) -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'critical-update-queue.json'))){& $critical -DrainOnly}
}
