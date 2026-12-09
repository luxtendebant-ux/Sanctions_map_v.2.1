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
  $prompt = 'Работай в Europe/Amsterdam. Выполни только .codex/digest-automation-runbook.md для новых кандидатов .codex/digest_gate.py. Пользователь разрешил автоматическую отправку подтверждённых целевых санкционных дайджестов получателю из runbook. Сначала прочитай AGENTS.md. Не меняй интерфейс, шкалу риска или решения оператора. Не выводи ключи и закрытые данные. Во время чтения и анализа writer lease не получай. Не используй ручной Acquire. Каждую конечную запись квитанций, pending или отправки выполняй отдельной короткой командой через .codex/project-lock.ps1 -Action Run с уникальным Owner; при занятом lock оставь очередь для следующего запуска. Заполни квитанции только после подтверждённой отправки либо обоснованного исключения; при ошибке сохрани delivery_pending. Не создавай и не отправляй тестовые или пустые письма.'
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
