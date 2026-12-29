param([Parameter(Mandatory=$true)][string]$ControlDirectory,[Parameter(Mandatory=$true)][ValidateRange(1,3)][int]$Generation,[Parameter(Mandatory=$true)][ValidateSet('Phone','R5 iPhone','R5 Phone')][string]$ExpectedName)
$ErrorActionPreference='Stop'
$dir=Get-Item -LiteralPath $ControlDirectory -ErrorAction Stop
if(!$dir.PSIsContainer -or ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint)){throw 'Invalid control directory'}
$pending=Join-Path $dir.FullName ("pending-"+$Generation+".json")
$dest=Join-Path $dir.FullName ("approve-"+$Generation+".json")
$temp=$dest+".part"
$item=Get-Item -LiteralPath $pending
if(($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $item.Length -gt 1024){throw 'Invalid pending file'}
$req=Get-Content -LiteralPath $pending -Raw|ConvertFrom-Json
if($req.generation -ne $Generation -or $req.device_name -cne $ExpectedName -or $req.request_id -isnot [string] -or $req.request_id -cnotmatch '^[A-Za-z0-9_-]{43}$'){throw 'Pending request mismatch'}
if((Test-Path -LiteralPath $dest) -or (Test-Path -LiteralPath $temp)){throw 'Approval already exists'}
$data=[Text.Encoding]::UTF8.GetBytes((@{request_id=[string]$req.request_id}|ConvertTo-Json -Compress))
$stream=[IO.File]::Open($temp,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
try{$stream.Write($data,0,$data.Length);$stream.Flush($true)}finally{$stream.Dispose()}
$read=[IO.File]::ReadAllText($temp)|ConvertFrom-Json
if($read.request_id -ne $req.request_id){throw 'Approval verification failed'}
[IO.File]::Move($temp,$dest)
Write-Output 'ATOMIC_APPROVAL_PUBLISHED'
