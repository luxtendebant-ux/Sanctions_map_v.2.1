param([Parameter(Mandatory)][string]$ProjectRoot,[switch]$ProbeOnly)
$ErrorActionPreference='Stop'
$ProjectRoot=[IO.Path]::GetFullPath($ProjectRoot)
if((Get-TimeZone).Id -notin @('W. Europe Standard Time','Europe/Amsterdam')){throw 'Windows timezone must follow Europe/Amsterdam with DST'}
$script=Join-Path $ProjectRoot '.codex\full-update-recovery.ps1'
$plan=@{task='CM21-Full-Update-Recovery';timezone='Europe/Amsterdam';weekdays=@('01:00','01:10','04:10','07:10');at_logon=$true;wake_to_run=$true;start_when_available=$true;duplicates_allowed=$false}
if($ProbeOnly){$plan|ConvertTo-Json -Compress;exit 0}
if(-not $env:CM21_LEASE_OWNER){throw 'Use project-lock.ps1 -Action Run'}
& (Join-Path $ProjectRoot '.codex\project-lock.ps1') -Action Assert -Owner $env:CM21_LEASE_OWNER -LeaseId $env:CM21_LEASE_ID
if($LASTEXITCODE){throw 'Writer lease is not held'}
if(-not (Test-Path -LiteralPath $script)){throw 'Deploy the approved recovery launcher first'}
$triggers=@()
foreach($slot in @(@{hour=1;minute=0},@{hour=1;minute=10},@{hour=4;minute=10},@{hour=7;minute=10})){
  $at=[DateTime]::Today.AddHours($slot.hour).AddMinutes($slot.minute)
  $t=New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At $at
  $t.StartBoundary=$at.ToString('yyyy-MM-ddTHH:mm:ss',[Globalization.CultureInfo]::InvariantCulture)
  $triggers+=$t
}
$triggers+=New-ScheduledTaskTrigger -AtLogOn -User ([Security.Principal.WindowsIdentity]::GetCurrent().Name)
$exe=Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$action=New-ScheduledTaskAction -Execute $exe -Argument ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "'+$script+'"') -WorkingDirectory $ProjectRoot
$settings=New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 5)
$principal=New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$null=Register-ScheduledTask -TaskName $plan.task -Action $action -Trigger $triggers -Settings $settings -Principal $principal -Description 'Resume incomplete existing full releases after missing/empty desktop runs; shared worker guards; no repeated completed audit.' -Force
$registered=Get-ScheduledTask -TaskName $plan.task
if(@($registered.Triggers).Count -ne 5 -or -not $registered.Settings.WakeToRun -or -not $registered.Settings.StartWhenAvailable -or [string]$registered.Settings.MultipleInstances -ne 'IgnoreNew'){throw 'Registered recovery task differs from the reviewed plan'}
$plan.registered=$true;$plan|ConvertTo-Json -Compress
