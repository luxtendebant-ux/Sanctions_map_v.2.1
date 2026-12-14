param([Parameter(Mandatory)][string]$ProjectRoot,[switch]$ProbeOnly)
$ErrorActionPreference='Stop'
$ProjectRoot=[IO.Path]::GetFullPath($ProjectRoot)
$zone=(Get-TimeZone).Id
if($zone -notin @('W. Europe Standard Time','Europe/Amsterdam')){throw 'Windows timezone must follow Europe/Amsterdam with DST; no global timezone change was made'}
$script=Join-Path $ProjectRoot '.codex\critical-dispatcher.ps1'
$powershell=Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$plan=@{task='CM21-Critical-Updates';timezone='Europe/Amsterdam';daily_hours=@('04:00','19:00');wake_to_run=$true;start_when_available=$true;multiple_instances='IgnoreNew';model_without_signal=$false;shared_worker_mutex='Local\CM21DigestDispatcher';script=$script}
if($ProbeOnly){$plan|ConvertTo-Json -Compress;exit 0}
if(-not $env:CM21_LEASE_OWNER){throw 'Use project-lock.ps1 -Action Run for task registration'}
& (Join-Path $ProjectRoot '.codex\project-lock.ps1') -Action Assert -Owner $env:CM21_LEASE_OWNER -LeaseId $env:CM21_LEASE_ID
if($LASTEXITCODE){throw 'Writer lease does not belong to this deployment'}
if(-not (Test-Path -LiteralPath $script)){throw 'Deploy the approved dispatcher before registering it'}
$triggers=@()
foreach($hour in @(4,19)){
  $at=[DateTime]::Today.AddHours($hour)
  $trigger=New-ScheduledTaskTrigger -Daily -At $at
  # Floating local time follows Windows CET/CEST; do not pin a winter UTC offset.
  $trigger.StartBoundary=$at.ToString('yyyy-MM-ddTHH:mm:ss',[Globalization.CultureInfo]::InvariantCulture)
  $triggers+=$trigger
}
$action=New-ScheduledTaskAction -Execute $powershell -Argument ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "'+$script+'"') -WorkingDirectory $ProjectRoot
$settings=New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5)
$principal=New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$null=Register-ScheduledTask -TaskName $plan.task -Action $action -Trigger $triggers -Settings $settings -Principal $principal -Description 'Public critical-signal scan 04/19 Amsterdam; no model without a relevant signal; shared writer/worker guards.' -Force
$registered=Get-ScheduledTask -TaskName $plan.task
if(@($registered.Triggers).Count -ne 2 -or -not $registered.Settings.WakeToRun -or -not $registered.Settings.StartWhenAvailable -or [string]$registered.Settings.MultipleInstances -ne 'IgnoreNew'){throw 'Registered critical task does not match the reviewed plan'}
$plan.registered=$true;$plan|ConvertTo-Json -Compress
