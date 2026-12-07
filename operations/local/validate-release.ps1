param([string]$ScreenshotDir=(Join-Path ([IO.Path]::GetTempPath()) 'cm21-release-visual'),[switch]$VisualChecked,[switch]$CheckProofOnly,[string]$ProjectRoot=(Split-Path -Parent $PSScriptRoot),[string]$SmokeScript)
$ErrorActionPreference='Stop'
$repoRoot=Join-Path $projectRoot 'repo-remote'
if(-not $SmokeScript){
  $localSmoke=Join-Path $PSScriptRoot 'smoke.cjs'
  $SmokeScript=if(Test-Path -LiteralPath $localSmoke){$localSmoke}else{Join-Path $repoRoot 'tools/smoke.cjs'}
}
$proofPath=Join-Path $ScreenshotDir 'technical-checks.json'
$previousKeyDir=$env:CM_KEY_DIR;$previousScreenshotDir=$env:CM_SCREENSHOT_DIR;$previousChannel=$env:CM_BROWSER_CHANNEL
function Binding {
  $files=@((Join-Path $repoRoot 'index.html'),$SmokeScript,(Join-Path $repoRoot 'tools/restricted-risk-guard.cjs'),(Join-Path $repoRoot '.github/policy/restricted-risk.hmac'),(Join-Path $repoRoot '.github/policy/interface-approved.sha256'),$PSCommandPath,'C:\Users\admin\.codex\skills\update-compliance-map-2-1\scripts\secure-map-blob.cjs')
  $files+=Get-ChildItem -LiteralPath (Join-Path $repoRoot '.github/screen') -File -Filter '*.py' | Sort-Object Name | ForEach-Object {$_.FullName}
  $basis=($files|ForEach-Object{(Get-FileHash -LiteralPath $_ -Algorithm SHA256).Hash}) -join '|'
  return [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($basis))).ToLowerInvariant()
}
Push-Location $repoRoot
try {
  # A visual confirmation reuses only a fresh, complete proof of these exact bytes.
  # It does not rerun PBKDF2/browser/regression checks for the same file.
  if($VisualChecked -or $CheckProofOnly){
    if(-not (Test-Path -LiteralPath $proofPath)){throw 'Run technical checks before visual confirmation'}
    $technical=Get-Content -Raw -LiteralPath $proofPath | ConvertFrom-Json
    if($technical.schema -ne 'cm21-technical-checks/1' -or -not $technical.passed -or $technical.binding -ne (Binding)){throw 'Technical proof does not match HTML, tests and policy; rerun validation'}
    # ConvertFrom-Json may already return DateTime. Parsing its locale-formatted
    # string swaps 07 December and 12 July on mixed-language Windows systems.
    $checkedAt=if($technical.checked_at -is [DateTime]){[DateTimeOffset]$technical.checked_at}else{[DateTimeOffset]::Parse([string]$technical.checked_at,[Globalization.CultureInfo]::InvariantCulture)}
    $age=[DateTimeOffset]::UtcNow-$checkedAt
    if($age.TotalSeconds -lt 0 -or $age.TotalHours -gt 2){throw 'Technical proof expired; rerun validation'}
    if(@($technical.screenshots).Count -lt 16){throw 'Technical proof lacks all desktop/mobile screenshots'}
    foreach($shot in $technical.screenshots){
      if([IO.Path]::GetFileName($shot.name) -ne $shot.name){throw 'Invalid screenshot path'}
      if((Get-FileHash -LiteralPath (Join-Path $ScreenshotDir $shot.name) -Algorithm SHA256).Hash.ToLowerInvariant() -ne $shot.sha256){throw 'Screenshot changed after validation'}
    }
  }else{
  $env:CM_KEY_DIR='C:\Users\admin\Documents\Codex\work\cm-key'
  if(-not $env:NODE_PATH){
    $moduleDir=Join-Path (Split-Path -Parent (Split-Path -Parent (Get-Command node).Source)) 'node_modules'
    if(Test-Path -LiteralPath (Join-Path $moduleDir 'playwright')){$env:NODE_PATH=$moduleDir}else{throw 'Set NODE_PATH to an isolated Playwright installation before validation'}
  }
  $env:CM_SCREENSHOT_DIR=$ScreenshotDir
  if($IsWindows){$env:CM_BROWSER_CHANNEL='chrome'}
  & python -I .github/screen/map_quality.py normalize index.html
  if($LASTEXITCODE){throw 'Normalization failed'}
  & python -I .github/screen/map_quality.py validate index.html --without-attestation
  if($LASTEXITCODE){throw 'Public contract failed'}
  & python -I .github/screen/export_open_map.py index.html map-data-open.json
  if($LASTEXITCODE){throw 'Export failed'}
  & python -I .github/screen/build_deadlines_ics.py map-data-open.json deadlines.ics
  if($LASTEXITCODE){throw 'Calendar failed'}
  & python -I .github/screen/validate_index.py
  if($LASTEXITCODE){throw 'Index failed'}
  & python -I -m unittest discover -s .github/screen -p 'test_*.py'
  if($LASTEXITCODE){throw 'Pipeline regression failed'}
  & node 'C:\Users\admin\.codex\skills\update-compliance-map-2-1\scripts\secure-map-blob.cjs' check-all --html index.html --key-dir $env:CM_KEY_DIR
  if($LASTEXITCODE){throw 'Key checks failed'}
  & node tools/restricted-risk-guard.cjs index.html
  if($LASTEXITCODE){throw 'Risk guard failed'}
  & node $SmokeScript (Join-Path $repoRoot 'index.html')
  if($LASTEXITCODE){throw 'Browser smoke failed'}
  & git diff --check
  if($LASTEXITCODE){throw 'Diff failed'}
  $shots=@(Get-ChildItem -LiteralPath $ScreenshotDir -File -Filter '*.png'|Sort-Object Name|ForEach-Object{@{name=$_.Name;sha256=(Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()}})
  if($shots.Count -lt 16){throw 'Expected all desktop/mobile screenshots'}
  $technical=@{schema='cm21-technical-checks/1';passed=$true;checked_at=[DateTimeOffset]::UtcNow.ToString('o');binding=(Binding);screenshots=$shots}
  $technical|ConvertTo-Json -Depth 4|Set-Content -LiteralPath ($proofPath+'.tmp') -Encoding utf8NoBOM
  Move-Item -LiteralPath ($proofPath+'.tmp') -Destination $proofPath -Force
  }
  if($CheckProofOnly){Write-Output 'PASS fresh technical proof matches HTML, tests, policy and screenshots';return}
  if($VisualChecked){
    $htmlPath=Join-Path $repoRoot 'index.html'
    $text=[IO.File]::ReadAllText($htmlPath)
    $cut=[regex]::Match($text,'(?s)(?:let|const) MAP_META\s*=\s*\{.*?"cut"\s*:\s*"([^"]+)"').Groups[1].Value
    if(-not $cut){throw 'No cut date'}
    $proof=@{schema='cm21-validation/1';html_sha256=(Get-FileHash -LiteralPath $htmlPath -Algorithm SHA256).Hash.ToLowerInvariant();cut=$cut;checked_at=[DateTimeOffset]::UtcNow.ToString('o');secure_map=$true;private_smoke=$true;visual=$true;risk_hmac=([IO.File]::ReadAllText((Join-Path $repoRoot '.github/policy/restricted-risk.hmac'))).Trim()}
    $temporary=Join-Path $repoRoot 'validation-attestation.tmp'
    $proof | ConvertTo-Json | Set-Content -LiteralPath $temporary -Encoding utf8NoBOM
    Move-Item -LiteralPath $temporary -Destination (Join-Path $repoRoot 'validation-attestation.json') -Force
    & python -I .github/screen/map_quality.py validate index.html
    if($LASTEXITCODE){throw 'Final attestation contract failed'}
  }else{Write-Output 'Inspect screenshots, then rerun with -VisualChecked. No validation attestation was written.'}
}finally{
  $env:CM_KEY_DIR=$previousKeyDir;$env:CM_SCREENSHOT_DIR=$previousScreenshotDir;$env:CM_BROWSER_CHANNEL=$previousChannel
  Pop-Location
}
