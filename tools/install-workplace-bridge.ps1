param([string]$KeyDirectory='C:\Users\admin\Documents\Codex\work\cm-key',[switch]$SkipSeed)
$ErrorActionPreference='Stop'
$repoRoot=Split-Path -Parent $PSScriptRoot
$node=(Get-Command node -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
$pwsh=(Get-Process -Id $PID).Path
$ProgressPreference='SilentlyContinue'
$taskName='CM21-Workplace-Telegram-Bridge'
$existing=Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if($existing){Stop-ScheduledTask -TaskName $taskName}
$bridgeFile=[IO.Path]::GetFullPath((Join-Path $repoRoot 'tools/workplace-bridge.cjs'))
# Stop only this installation's exact Node companion, not other Node apps.
Get-CimInstance Win32_Process -Filter "Name='node.exe'" | Where-Object {
 $_.CommandLine -and $_.CommandLine.Contains($bridgeFile)
} | ForEach-Object {Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue}

if(-not $SkipSeed){
 & $node (Join-Path $repoRoot 'tools/workplace-bridge.cjs') --seed $KeyDirectory
 if($LASTEXITCODE){throw 'Encrypted Qwen import failed'}
}
$taskName='CM21-Workplace-Telegram-Bridge'
$launcher=Join-Path $repoRoot 'operations/local/start-workplace-bridge.ps1'
$action=New-ScheduledTaskAction -Execute $pwsh -Argument ('-NoProfile -WindowStyle Hidden -File "'+$launcher+'"')
$trigger=New-ScheduledTaskTrigger -AtLogOn -User ([Security.Principal.WindowsIdentity]::GetCurrent().Name)
$principal=New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$settings=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Local Qwen settings vault and Telegram companion for Compliance Map 2.1; no legal map writes' -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
Write-Output 'PASS encrypted Qwen import and user logon autostart installed'
