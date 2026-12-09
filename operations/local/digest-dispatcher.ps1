param([switch]$DryRun)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$runtime = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'runtime-paths.json') | ConvertFrom-Json
$pythonExe = $runtime.python
if(-not (Test-Path -LiteralPath $pythonExe)){
  $pythonExe=(Get-Command python -CommandType Application -ErrorAction Stop).Source
}
$mutex = [Threading.Mutex]::new($false, 'Local\CM21DigestDispatcher')
if (-not $mutex.WaitOne(0)) { exit 0 }
try {
  # Never hold the shared writer lease while the model reads or analyses. A
  # concurrent writer wins; the queue remains available to a later tick.
  if ((-not $DryRun) -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'project-run.lock'))) { exit 0 }
  $gate = & $pythonExe (Join-Path $PSScriptRoot 'digest_gate.py')
  if ($LASTEXITCODE -ne 0) { throw 'Event gate failed; no baseline advanced' }
  $result = $gate | ConvertFrom-Json
  if (-not $result.changed) { if($DryRun){$gate}; exit 0 }
  if ($DryRun) { $gate; exit 0 }
  $retryFile = Join-Path $PSScriptRoot 'digest-dispatch-retry.json'
  if (Test-Path -LiteralPath $retryFile) {
    $retry = Get-Content -Raw -LiteralPath $retryFile | ConvertFrom-Json
    if ([DateTimeOffset]::Parse($retry.next_attempt) -gt [DateTimeOffset]::UtcNow) { exit 0 }
  }
  # Keep the launcher ASCII-compatible so the stable Windows PowerShell 5.1
  # task action can parse it without depending on a versioned pwsh runtime.
  $prompt = 'Work in Europe/Amsterdam. Execute only .codex/digest-automation-runbook.md for new candidates reported by .codex/digest_gate.py. The operator authorizes automatic delivery of confirmed in-scope sanctions digests to the recipient in the runbook. Read AGENTS.md first. Do not change the interface, risk scale, or operator decisions. Do not print keys or protected data. Do not acquire or hold the writer lease while reading or analyzing. Never use manual Acquire. Perform each final write of receipts, pending state, or delivery metadata as a separate short command through .codex/project-lock.ps1 -Action Run with a unique Owner; if the lock is busy, leave the queue for the next run. Record receipts only after confirmed delivery or a documented exclusion; preserve delivery_pending on error. Never create or send test or empty messages.'
  $cli = $runtime.codex
  $installed = Get-AppxPackage -Name OpenAI.Codex -ErrorAction SilentlyContinue | Sort-Object Version -Descending | Select-Object -First 1
  if($installed){$currentCli=Join-Path $installed.InstallLocation 'app\resources\codex.exe';if(Test-Path -LiteralPath $currentCli){$cli=$currentCli}}
  # No transcripts or tool output containing closed data are persisted by this launcher.
  & $cli exec --ephemeral --skip-git-repo-check -C $projectRoot --sandbox danger-full-access -c 'approval_policy="never"' -c 'model_reasoning_effort="medium"' -m gpt-6.1-sol $prompt *> $null
  $succeeded = $LASTEXITCODE -eq 0
  $after = (& $pythonExe (Join-Path $PSScriptRoot 'digest_gate.py')) | ConvertFrom-Json
  if ($succeeded -and -not $after.changed) {
    Remove-Item -LiteralPath $retryFile -ErrorAction SilentlyContinue
  } else {
    $next = @{next_attempt=[DateTimeOffset]::UtcNow.AddHours(1).ToString('o');last_failure=[DateTimeOffset]::UtcNow.ToString('o')}
    $temporary = "$retryFile.tmp"
    $next | ConvertTo-Json | Set-Content -LiteralPath $temporary -Encoding utf8
    Move-Item -LiteralPath $temporary -Destination $retryFile -Force
    throw 'Digest worker incomplete; retry in one hour; queue retained'
  }
} finally { $mutex.ReleaseMutex(); $mutex.Dispose() }
