param([switch]$ProbeOnly,[ValidateRange(0,180)][int]$KeepAwakeMinutes=170,[switch]$WeeklyQueue)
$ErrorActionPreference='Stop'
$package=Get-AppxPackage -Name OpenAI.Codex -ErrorAction Stop | Sort-Object Version -Descending | Select-Object -First 1
if(-not $package){throw 'Codex desktop package is not installed for this user'}
$manifest=Get-AppxPackageManifest -Package $package
$entry=$manifest.Package.Applications.Application | Where-Object Id -EQ 'App' | Select-Object -First 1
$desktopExe=Join-Path $package.InstallLocation ([string]$entry.Executable)
if(-not (Test-Path -LiteralPath $desktopExe)){throw 'Codex desktop executable missing'}
$processName=[IO.Path]::GetFileNameWithoutExtension($desktopExe)
$running=@(Get-Process -Name $processName -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $desktopExe }).Count -gt 0
if(-not $running -and -not $ProbeOnly){
  Start-Process -FilePath $desktopExe -WindowStyle Hidden
  $running=$true
}
function Test-FullHoldComplete([string]$Phase,[DateTimeOffset]$LocalTime){
  $weekend=$LocalTime.DayOfWeek -in @([DayOfWeek]::Saturday,[DayOfWeek]::Sunday)
  return ($Phase -eq 'complete' -or ($Phase -eq 'outside_schedule' -and ($weekend -or $LocalTime.Hour -ge 1)))
}
# Hold only the system awake; do not turn on the display or alter idle settings.
if(-not ('CM21AwakeNative' -as [type])){
  Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class CM21AwakeNative { [DllImport("kernel32.dll", SetLastError=true)] public static extern uint SetThreadExecutionState(uint flags); }'
}
$awake=[CM21AwakeNative]::SetThreadExecutionState([uint32]2147483649)
if($awake -eq 0){throw 'Windows system-awake request failed'}
try {
  $status=if($running){'ready'}else{'desktop_not_running'}
  $health=@{schema='cm21-startup/2';checked_at=[DateTimeOffset]::UtcNow.ToString('o');status=$status;probe_only=[bool]$ProbeOnly;legal_review_performed=$false;awake_request_verified=$true;power_hold_active=(-not $ProbeOnly -and $KeepAwakeMinutes -gt 0);weekly_queue=[bool]$WeeklyQueue}
  $file=Join-Path $PSScriptRoot $(if($WeeklyQueue){'weekly-queue-startup-health.json'}else{'full-update-startup-health.json'})
  $health|ConvertTo-Json|Set-Content -LiteralPath ($file+'.tmp') -Encoding utf8
  Move-Item -LiteralPath ($file+'.tmp') -Destination $file -Force
  $health|ConvertTo-Json -Compress
  if(-not $running){exit 2}
  if(-not $ProbeOnly -and $KeepAwakeMinutes -gt 0){
    $until=[DateTimeOffset]::UtcNow.AddMinutes($KeepAwakeMinutes)
    $runtime=Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'runtime-paths.json')|ConvertFrom-Json
    while([DateTimeOffset]::UtcNow -lt $until){
      if(-not $WeeklyQueue){
        $phase='unknown'
        try {
          $gate=& $runtime.python (Join-Path $PSScriptRoot 'full_update_gate.py') 2>$null
          if($LASTEXITCODE -eq 0){$phase=($gate|ConvertFrom-Json).phase}
        }catch{}
        # Before 01:00 the gate says outside_schedule; keep the warm-up awake.
        $local=[TimeZoneInfo]::ConvertTimeBySystemTimeZoneId([DateTimeOffset]::UtcNow,'W. Europe Standard Time')
        if(Test-FullHoldComplete $phase $local){break}
      }
      Start-Sleep -Seconds 30
    }
  }
}finally{
  $null=[CM21AwakeNative]::SetThreadExecutionState([uint32]2147483648)
  if($health){
    $health.power_hold_active=$false;$health.released_at=[DateTimeOffset]::UtcNow.ToString('o')
    $health|ConvertTo-Json|Set-Content -LiteralPath ($file+'.tmp') -Encoding utf8
    Move-Item -LiteralPath ($file+'.tmp') -Destination $file -Force
  }
}
