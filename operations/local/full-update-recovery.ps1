param([switch]$DryRun)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$runtime=Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'runtime-paths.json')|ConvertFrom-Json
$python=$runtime.python
if($runtime.node -and (Test-Path -LiteralPath $runtime.node)){$env:PATH=(Split-Path -Parent $runtime.node)+';'+$env:PATH}
function Json-Python([string[]]$Arguments,[int]$TimeoutSeconds=120){
  $info=New-Object Diagnostics.ProcessStartInfo
  $info.FileName=$python;$info.Arguments=($Arguments|ForEach-Object {'"'+$_+'"'}) -join ' '
  $info.WorkingDirectory=$root;$info.UseShellExecute=$false;$info.CreateNoWindow=$true
  $info.RedirectStandardOutput=$true;$info.RedirectStandardError=$true
  $p=New-Object Diagnostics.Process;$p.StartInfo=$info;$null=$p.Start()
  $output=$p.StandardOutput.ReadToEndAsync();$errors=$p.StandardError.ReadToEndAsync()
  # A running bounded worker is never abandoned or killed outside the shared lease.
  if($TimeoutSeconds -eq 0){$p.WaitForExit()}elseif(-not $p.WaitForExit($TimeoutSeconds*1000)){throw 'Recovery helper exceeded its bounded wait; inspect reserved worker before retry'}
  $text=$output.GetAwaiter().GetResult();$null=$errors.GetAwaiter().GetResult();$code=$p.ExitCode;$p.Dispose()
  if($code -ne 0){throw 'Recovery helper failed; raw diagnostics suppressed'}
  return ($text|ConvertFrom-Json)
}
function Save-State($Value){
  $path=Join-Path $PSScriptRoot 'full-update-native-state.json'
  $Value|ConvertTo-Json -Depth 5|Set-Content -LiteralPath ($path+'.tmp') -Encoding utf8
  Move-Item -LiteralPath ($path+'.tmp') -Destination $path -Force
}
function Save-Health($Value){
  $Value.checked_at=[DateTimeOffset]::UtcNow.ToString('o')
  $path=Join-Path $PSScriptRoot 'full-update-recovery-health.json'
  $Value|ConvertTo-Json -Depth 5|Set-Content -LiteralPath ($path+'.tmp') -Encoding utf8
  Move-Item -LiteralPath ($path+'.tmp') -Destination $path -Force
}
$mutex=[Threading.Mutex]::new($false,'Local\CM21DigestDispatcher')
$held=$false;$awake=0;$started=$false;$failureReason=$null;$previous=$env:CM21_NATIVE_FULL_WORKER
try{
  $helper=Join-Path $PSScriptRoot 'full_update_recovery.py'
  $status=Json-Python -Arguments @($helper)
  if($DryRun){$status|ConvertTo-Json -Depth 5 -Compress;exit 0}
  # A brief writer must not silently cancel the only recovery attempt.
  for($retry=0;$retry -lt 30 -and $status.reason -eq 'writer_busy';$retry++){
    Start-Sleep -Seconds 2
    $status=Json-Python -Arguments @($helper)
  }
  Save-Health @{status=if($status.ready){'ready'}else{'deferred'};reason=$status.reason;gate_phase=$status.gate_phase;model_called=$false}
  if($status.reason -eq 'invalid_project_lease'){throw 'Invalid project lease: operator repair required; no lease was removed'}
  if($status.reason -eq 'writer_busy'){throw 'Writer remains busy; retry via scheduled task without overlapping it'}
  if(-not $status.ready){exit 0}
  try{$held=$mutex.WaitOne(0)}catch [Threading.AbandonedMutexException]{$held=$true}
  if(-not $held){$failureReason='dispatcher_busy';Save-Health @{status='pending_retry';reason='dispatcher_busy';gate_phase=$status.gate_phase;model_called=$false};throw 'Dispatcher reservation busy; retry on the next five-minute tick'}
  $status=Json-Python -Arguments @($helper)
  if(-not $status.ready){Save-Health @{status='deferred';reason=$status.reason;gate_phase=$status.gate_phase;model_called=$false};exit 0}
  if(-not ('CM21FullAwake' -as [type])){Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class CM21FullAwake {[DllImport("kernel32.dll")]public static extern uint SetThreadExecutionState(uint flags);}'}
  $awake=[CM21FullAwake]::SetThreadExecutionState([uint32]2147483649)
  if($awake -eq 0){throw 'System awake request failed'}
  $state=@{phase='processing';wrapper_pid=$PID;wrapper_started_at=(Get-Process -Id $PID).StartTime.ToUniversalTime().ToString('o');started_at=[DateTimeOffset]::UtcNow.ToString('o');gate_phase=$status.gate_phase;model_called=$false;checkpoint_preserved=$true}
  Save-State $state;$started=$true
  # The desktop prompt reciprocally checks this reservation.
  $desktop=Json-Python -Arguments @($helper,'--desktop-activity')
  if(-not $desktop.known -or $desktop.active){$state.phase='waiting_desktop';Save-State $state;Save-Health @{status='deferred';reason='desktop_full_active_or_unknown';gate_phase=$status.gate_phase;model_called=$false};exit 0}
  # Reservation is now visible to the desktop and critical guards.
  # Release the dispatcher mutex so hourly read-only checks and urgent mail continue.
  $mutex.ReleaseMutex();$held=$false
  $env:CM21_NATIVE_FULL_WORKER='1';$state.model_called=$true;Save-State $state
  $worker=Json-Python -Arguments @($helper,'--run-worker') -TimeoutSeconds 0
  $after=Json-Python -Arguments @($helper)
  $state.phase=if($after.gate_phase -eq 'complete'){'completed'}else{'pending_recovery'}
  $state.finished_at=[DateTimeOffset]::UtcNow.ToString('o');$state.worker_exit_code=$worker.exit_code
  $state.timed_out=$worker.timed_out;$state.lease_cleanup=$worker.lease_cleanup;$state.failure_category=$worker.failure_category;$state.gate_phase=$after.gate_phase;$state.activity_counts=$worker.activity_counts
  Save-State $state
  Save-Health @{status=$state.phase;reason=if($state.phase -eq 'completed'){'complete'}else{'worker_incomplete'};gate_phase=$after.gate_phase;model_called=$true;worker_exit_code=$worker.exit_code}
  if($state.phase -ne 'completed'){throw 'Full release incomplete; preserve checkpoint and retry until remote gate is complete'}
}catch{
  if($started){$state.phase='pending_recovery';$state.error_type=$_.Exception.GetType().Name;Save-State $state}
  Save-Health @{status='pending_retry';reason=if($failureReason){$failureReason}elseif($started){'worker_incomplete'}elseif($status.reason){$status.reason}else{'launcher_failed'};gate_phase=$status.gate_phase;model_called=$started;error_type=$_.Exception.GetType().Name}
  throw
}finally{
  $env:CM21_NATIVE_FULL_WORKER=$previous
  if($awake){$null=[CM21FullAwake]::SetThreadExecutionState([uint32]2147483648)}
  if($held){$mutex.ReleaseMutex()};$mutex.Dispose()
}
