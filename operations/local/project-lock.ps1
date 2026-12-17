param(
  [ValidateSet('Acquire','Release','Status','Assert','Run')][string]$Action='Acquire',
  [string]$Owner,
  [string]$LeaseId,
  [string]$LockPath=(Join-Path $PSScriptRoot 'project-run.lock'),
  [string]$Executable,
  [string]$CommandArgsJson='[]'
)
$ErrorActionPreference='Stop'
if($Action -ne 'Status' -and [string]::IsNullOrWhiteSpace($Owner)){throw 'A nonempty unique Owner is required'}
$LockPath=[IO.Path]::GetFullPath($LockPath)
if($Action -eq 'Run'){
  if(-not $Executable){throw 'Run requires an executable'}
  $resolved=Get-Command $Executable -CommandType Application -ErrorAction Stop
  $commandArgs=ConvertFrom-Json -InputObject $CommandArgsJson -NoEnumerate
  if($commandArgs -isnot [array]){throw 'CommandArgsJson must be an array'}
  foreach($arg in $commandArgs){if($arg -isnot [string]){throw 'Command arguments must be strings'}}
}
$pathHash=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($LockPath.ToLowerInvariant())))
$mutex=[Threading.Mutex]::new($false,('Local\CM21ProjectLease-'+$pathHash.Substring(0,24)))
function With-Mutex([scriptblock]$Operation){
  $held=$false
  try{
    try{$held=$mutex.WaitOne(10000)}catch [Threading.AbandonedMutexException]{$held=$true}
    if(-not $held){throw 'Project lease mutex is busy'}
    & $Operation
  }finally{if($held){$mutex.ReleaseMutex()}}
}
function Read-Lease {
  if(Test-Path -LiteralPath $LockPath){
    # Malformed state is a blocker, never permission to overwrite another writer.
    $current=Get-Content -Raw -LiteralPath $LockPath | ConvertFrom-Json
    if(-not $current.owner -or -not $current.started_at){throw 'Invalid project lease; inspect without deleting it'}
    return $current
  }
  return $null
}
function Assert-Lease($current){
  if(-not $current){throw 'No project lease is held'}
  if($current.owner -ne $Owner){throw 'Lease belongs to another run'}
  if($LeaseId -and $current.lease_id -ne $LeaseId){throw 'Lease token differs; release refused'}
}
function Acquire-Lease {
  With-Mutex {
    if(Test-Path -LiteralPath $LockPath){throw 'Project is locked. Use Status; do not reclaim by age or remove another run lease automatically.'}
    $newLease=@{schema='cm21-project-lease/2';owner=$Owner;lease_id=[Guid]::NewGuid().ToString('N');started_at=[DateTimeOffset]::UtcNow.ToString('o')}
    if($env:CODEX_THREAD_ID){$newLease.thread_id=$env:CODEX_THREAD_ID}
    # The CLI custodian is explicitly delegated ownership of its child leases.
    # No legacy or foreign lease is eligible for automatic custodian release.
    if($env:CM21_WORKER_CUSTODY_ID -match '^[a-f0-9]{32}$' -and $env:CM21_WORKER_CUSTODIAN_PID -match '^[1-9][0-9]*$'){
      $newLease.custody_id=$env:CM21_WORKER_CUSTODY_ID
      $newLease.custodian_pid=[int]$env:CM21_WORKER_CUSTODIAN_PID
    }
    # This PID identifies the acquisition command, not the lifetime of an agent turn.
    $newLease.acquired_by_process_id=$PID
    # Publish only a fully written lease. A crash while staging cannot leave
    # a zero-byte public lock that blocks every subsequent scheduled run.
    $staged=$LockPath+'.'+$newLease.lease_id+'.tmp'
    try{
      $file=[IO.File]::Open($staged,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
      try{
        $bytes=[Text.Encoding]::UTF8.GetBytes(($newLease|ConvertTo-Json -Compress))
        $file.Write($bytes,0,$bytes.Length);$file.Flush($true)
      }finally{$file.Dispose()}
      [IO.File]::Move($staged,$LockPath)
    }finally{if(Test-Path -LiteralPath $staged){Remove-Item -LiteralPath $staged}}
    return $newLease
  }
}
function Release-Lease {
  With-Mutex {
    $current=Read-Lease
    if($current){
      Assert-Lease $current
      for($attempt=0;$attempt -lt 10;$attempt++){
        try{Remove-Item -LiteralPath $LockPath -ErrorAction Stop;break}
        catch{
          if($attempt -eq 9){throw}
          # A brief read-only observer can hold the file open on Windows.
          Start-Sleep -Milliseconds 20
        }
      }
    }
  }
}
try{
  switch($Action){
    'Status' {
      With-Mutex {
        $current=Read-Lease
        @{locked=[bool]$current;lease=$current;automatic_reclaim=$false}|ConvertTo-Json -Depth 4 -Compress
      }
    }
    'Assert' {With-Mutex {Assert-Lease (Read-Lease)};Write-Output 'PASS project lease belongs to this run'}
    'Acquire' {$null=Acquire-Lease;Write-Output 'PASS project lease acquired'}
    'Release' {Release-Lease;Write-Output 'PASS project lease released'}
    'Run' {
      $lease=Acquire-Lease;$LeaseId=$lease.lease_id
      $previousOwner=$env:CM21_LEASE_OWNER;$previousId=$env:CM21_LEASE_ID
      $exitCode=1
      try{
        $env:CM21_LEASE_OWNER=$Owner;$env:CM21_LEASE_ID=$LeaseId
        & $resolved.Source @commandArgs
        $exitCode=$LASTEXITCODE
      }finally{
        $env:CM21_LEASE_OWNER=$previousOwner;$env:CM21_LEASE_ID=$previousId
        Release-Lease
      }
      exit $exitCode
    }
  }
}finally{$mutex.Dispose()}
