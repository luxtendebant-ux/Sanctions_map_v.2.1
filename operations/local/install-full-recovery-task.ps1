param([Parameter(Mandatory)][string]$ProjectRoot,[switch]$ProbeOnly)
$ErrorActionPreference='Stop'
$ProjectRoot=[IO.Path]::GetFullPath($ProjectRoot)
if((Get-TimeZone).Id -notin @('W. Europe Standard Time','Europe/Amsterdam')){throw 'Windows timezone must follow Europe/Amsterdam with DST'}
$script=Join-Path $ProjectRoot '.codex\full-update-recovery.ps1'
$plan=@{task='CM21-Full-Update-Recovery';timezone='Europe/Amsterdam';weekdays=@('01:00');retry_interval_minutes=5;retry_until='verified_remote_gate_complete';at_logon=$true;wake_to_run=$true;start_when_available=$true;duplicates_allowed=$false}
if($ProbeOnly){$plan|ConvertTo-Json -Compress;exit 0}
if(-not $env:CM21_LEASE_OWNER){throw 'Use project-lock.ps1 -Action Run'}
& (Join-Path $ProjectRoot '.codex\project-lock.ps1') -Action Assert -Owner $env:CM21_LEASE_OWNER -LeaseId $env:CM21_LEASE_ID
if($LASTEXITCODE){throw 'Writer lease is not held'}
if(-not (Test-Path -LiteralPath $script)){throw 'Deploy the approved recovery launcher first'}
# One deterministic guardian, every five minutes indefinitely. The gate alone
# decides when a weekday release is due; complete/off-schedule ticks call no model.
$at=[DateTime]::Today
$t=New-ScheduledTaskTrigger -Daily -At $at
$repeat=New-ScheduledTaskTrigger -Once -At $at -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 1)
$t.Repetition=$repeat.Repetition
$t.StartBoundary=$at.ToString('yyyy-MM-ddTHH:mm:ss',[Globalization.CultureInfo]::InvariantCulture)
$triggers=@($t)
$triggers+=New-ScheduledTaskTrigger -AtLogOn -User ([Security.Principal.WindowsIdentity]::GetCurrent().Name)
$exe=Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$action=New-ScheduledTaskAction -Execute $exe -Argument ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "'+$script+'"') -WorkingDirectory $ProjectRoot
$settings=New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 5)
$principal=New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$null=Register-ScheduledTask -TaskName $plan.task -Action $action -Trigger $triggers -Settings $settings -Principal $principal -Description 'Five-minute guardian retries incomplete weekday full releases until verified publication; existing worker guards; no model for complete releases.' -Force
$registered=Get-ScheduledTask -TaskName $plan.task
if(@($registered.Triggers).Count -ne 2 -or -not $registered.Settings.WakeToRun -or -not $registered.Settings.StartWhenAvailable -or [string]$registered.Settings.MultipleInstances -ne 'IgnoreNew'){throw 'Registered recovery task differs from the reviewed plan'}
$daily=@($registered.Triggers|Where-Object {$_.Repetition.Interval -eq 'PT5M' -and $_.Repetition.Duration -eq 'P1D'})
if($daily.Count -ne 1){throw 'Five-minute recurring guardian was not registered'}
$plan.registered=$true;$plan|ConvertTo-Json -Compress
