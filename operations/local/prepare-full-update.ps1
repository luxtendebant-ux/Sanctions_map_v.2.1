param([switch]$ProbeOnly)
$ErrorActionPreference='Stop'
$package=Get-AppxPackage -Name OpenAI.Codex -ErrorAction Stop | Sort-Object Version -Descending | Select-Object -First 1
if(-not $package){throw 'Codex desktop package is not installed for this user'}
$manifest=Get-AppxPackageManifest -Package $package
$entry=$manifest.Package.Applications.Application | Where-Object Id -EQ 'App' | Select-Object -First 1
$desktopExe=Join-Path $package.InstallLocation ([string]$entry.Executable)
if(-not (Test-Path -LiteralPath $desktopExe)){throw 'Codex desktop executable missing'}
$running=@(Get-Process -Name ChatGPT -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $desktopExe }).Count -gt 0
if(-not $running -and -not $ProbeOnly){
  Start-Process -FilePath $desktopExe -WindowStyle Hidden
  $running=$true
}
$status=if($running){'ready'}else{'desktop_not_running'}
$health=@{schema='cm21-startup/1';checked_at=[DateTimeOffset]::UtcNow.ToString('o');status=$status;probe_only=[bool]$ProbeOnly;legal_review_performed=$false}
$file=Join-Path $PSScriptRoot 'full-update-startup-health.json'
$health|ConvertTo-Json|Set-Content -LiteralPath ($file+'.tmp') -Encoding utf8
Move-Item -LiteralPath ($file+'.tmp') -Destination $file -Force
$health|ConvertTo-Json -Compress
if(-not $running){exit 2}
