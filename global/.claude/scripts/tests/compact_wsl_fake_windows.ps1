# A make-believe Windows for compact-wsl.ps1 (issue 701). Run by test_compact_wsl.py with pwsh on Linux.
# Every command that could touch a real machine is replaced by a function, and C: is a temporary folder.
# The every-minute tasks are faked too: each time the script waits, any task still switched on starts Linux again,
# and a running Linux holds its disk file.
param([Parameter(Mandatory)][string]$Script, [Parameter(Mandatory)][string]$Root)
$ErrorActionPreference = 'Stop'
# Never on Windows: a command this file forgot to fake would be real there.
if (-not $IsLinux) { Write-Host 'REFUSED: this fake runs on Linux only.'; exit 9 }

$null = New-PSDrive -Name C -PSProvider FileSystem -Root $Root -Scope Global
$env:LOCALAPPDATA = 'C:\Users\someone\AppData\Local'
$env:TEMP = 'C:\Temp'
$debian = "$env:LOCALAPPDATA\Packages\TheDebianProject.DebianGNULinux_76v4gfsz19hv4\LocalState\ext4.vhdx"
$docker = "$env:LOCALAPPDATA\Docker\wsl\disk\docker_data.vhdx"
foreach ($f in $debian, $docker) { $null = New-Item -ItemType File -Force -Path $f }
$null = New-Item -ItemType Directory -Force -Path $env:TEMP

function New-FakeTask($path, $name, $execute, $arguments, $state = 'Ready') {
  [pscustomobject]@{ TaskPath = $path; TaskName = $name; State = $state
    Actions = @([pscustomobject]@{ Execute = $execute; Arguments = $arguments }) }
}
$null = New-Item -ItemType Directory -Force -Path 'C:\wrappers'
'CreateObject("WScript.Shell").Run "wsl.exe -d Debian -- true", 0' | Set-Content 'C:\wrappers\board.vbs'
'Get-Date | Out-File C:\wrappers\stamp.txt' | Set-Content 'C:\wrappers\windows-only.ps1'
function Reset-World {
  $global:Tasks = @(
    (New-FakeTask '\AFA\' 'NotesPoll' 'conhost.exe' '--headless C:\Windows\System32\wsl.exe -d Debian -- bash -lc poll.sh')
    (New-FakeTask '\AFA\' 'BehindAWrapper' 'wscript.exe' '//B "C:\wrappers\board.vbs"')
    (New-FakeTask '\AFA\' 'WindowsOnly' 'powershell.exe' '-NoProfile -File C:\wrappers\windows-only.ps1')
    (New-FakeTask '\' 'OutsideTheFolder' 'wsl.exe' '-d Debian -- bash run.sh' 'Running')
    (New-FakeTask '\' 'QuotedPath' '"C:\Windows\System32\wsl.exe"' '-d Debian')
    (New-FakeTask '\AFA\' 'SwitchedOffByHand' 'wsl.exe' '-d Debian' 'Disabled')
    (New-FakeTask '\' 'NothingToDoWithLinux' 'notepad.exe' 'wslconfig-notes.txt')
  )
  $global:LinuxUp = $true        # Linux holds its disk file while it runs
  $global:OtherWakes = 0         # starts of Linux that come from something that is not a task
  $global:Disabled = @()         # every task the script switched off
  $global:Compacted = @()        # disks compacted, in order
  $global:Obs = $false
  $global:Started = @()          # every process the script started
  Remove-Item 'C:\AFA' -Recurse -Force -ErrorAction SilentlyContinue
}

function global:Get-ScheduledTask { param($TaskPath) $global:Tasks | Where-Object { -not $TaskPath -or $_.TaskPath -eq $TaskPath } }
function global:Disable-ScheduledTask { [CmdletBinding()] param($TaskPath, $TaskName)
  $global:Disabled += $TaskName
  ($global:Tasks | Where-Object TaskName -EQ $TaskName).State = 'Disabled' }
function global:Enable-ScheduledTask { [CmdletBinding()] param($TaskPath, $TaskName)
  ($global:Tasks | Where-Object TaskName -EQ $TaskName).State = 'Ready' }
function global:wsl.exe {
  if ($args[0] -eq '--shutdown') { $global:LinuxUp = $false } elseif ($args[0] -eq '-d') { $global:LinuxUp = $true }
  $global:LASTEXITCODE = 0
}
function global:Start-Sleep { param($Seconds)
  $live = $global:Tasks | Where-Object { $_.State -ne 'Disabled' -and $_.TaskName -notin 'NothingToDoWithLinux', 'WindowsOnly' }
  if ($live) { $global:LinuxUp = $true }
  elseif ($global:OtherWakes -gt 0) { $global:OtherWakes--; $global:LinuxUp = $true }
}
function global:diskpart.exe {
  $lines = Get-Content $args[1]
  $disk = ($lines[0] -split '"')[1]
  if ($lines -notcontains 'compact vdisk') { $global:LASTEXITCODE = 0; return }
  if ($disk -like '*ext4.vhdx' -and $global:LinuxUp) {
    'Virtual Disk Service error:'
    'The process cannot access the file because it is being used by another process.'
    $global:LASTEXITCODE = -2147024809
    return
  }
  $global:Compacted += Split-Path $disk -Leaf
  $global:LASTEXITCODE = 0
}
function global:docker {}
function global:Get-Process { param([string[]]$Name) if ($global:Obs -and $Name -contains 'obs64') { 'obs64' } }
function global:Stop-Process {}
function global:Start-Process { $global:Started += ($args -join ' ') }
function global:Wait-Process {}
function global:Get-PSDrive { param($Name) [pscustomobject]@{ Free = 30GB } }

# The one line that cannot run off Windows is the administrator test.
$lines = Get-Content -Path $Script
$admin = @($lines | Where-Object { $_ -like '$isAdmin = *' })
if ($admin.Count -ne 1) { Write-Host "expected one administrator line, found $($admin.Count)"; exit 9 }
$underTest = Join-Path $Root 'under-test.ps1'
$lines | ForEach-Object { if ($_ -like '$isAdmin = *') { '$isAdmin = $true' } else { $_ } } | Set-Content -Path $underTest
$noPause = Join-Path $Root 'no-pause.ps1'
Get-Content $underTest | Where-Object { $_.Trim() -ne 'Pause-Tasks' } | Set-Content -Path $noPause

$script:Bad = 0
function Check([string]$what, [bool]$ok) {
  if ($ok) { Write-Host "ok    $what" } else { Write-Host "FAIL  $what"; $script:Bad++ }
}
function Run-It($file, [switch]$Dry) {
  Remove-Item 'C:\AFA\logs' -Recurse -Force -ErrorAction SilentlyContinue
  if ($Dry) { & $file -DryRun 6>$null } else { & $file 6>$null }
  $global:RunLog = @(Get-Content 'C:\AFA\logs\compact-*.log')
}
function States { ($global:Tasks | ForEach-Object { "$($_.TaskName)=$($_.State -replace 'Running', 'Ready')" }) -join ' ' }
$after = 'NotesPoll=Ready BehindAWrapper=Ready WindowsOnly=Ready OutsideTheFolder=Ready QuotedPath=Ready SwitchedOffByHand=Disabled NothingToDoWithLinux=Ready'
$paused = 'C:\AFA\state\paused-tasks.json'

Write-Host '-- the every-minute tasks try to wake Linux during the stop'
Reset-World; Run-It $underTest
Check 'both disks compacted, Docker first' (($global:Compacted -join ' ') -eq 'docker_data.vhdx ext4.vhdx')
Check 'exactly the tasks that start Linux were paused' ((($global:Disabled | Sort-Object) -join ' ') -eq 'BehindAWrapper NotesPoll OutsideTheFolder QuotedPath')
Check 'every task is as it was before' ((States) -eq $after)
Check 'no paused list left behind' (-not (Test-Path $paused))
Check 'a hidden second process is started to put them back' ([bool]($global:Started -match '-ResumeTasks -After \d+'))

Write-Host '-- without the pause the same tasks cost the Linux disk (so the test can fail)'
Reset-World; Run-It $noPause
Check 'only the Docker disk compacted' (($global:Compacted -join ' ') -eq 'docker_data.vhdx')
Check 'the log calls it an error' ([bool]($global:RunLog -match 'ERROR: diskpart failed for .*ext4'))

Write-Host '-- something that is not a task wakes Linux once'
Reset-World; $global:OtherWakes = 1
# Docker is compacted first, so the one wake is still in effect when Linux's turn comes.
Run-It $underTest
Check 'the second try compacts the Linux disk' ($global:Compacted -contains 'ext4.vhdx')
Check 'a disk that worked on a later try leaves no ERROR: line' (-not ($global:RunLog -match 'ERROR:'))

Write-Host '-- something holds the Linux disk every time'
Reset-World; $global:OtherWakes = 99; Run-It $underTest
Check 'one retry, no more' (@($global:RunLog -match 'diskpart compact: .*ext4').Count -eq 2)
Check 'the Docker disk is still compacted' (($global:Compacted -join ' ') -eq 'docker_data.vhdx')
Check 'the tasks are turned back on after a failure' ((States) -eq $after)

Write-Host '-- a run died half way and left tasks paused; OBS is now running'
Reset-World
$null = New-Item -ItemType Directory -Force -Path 'C:\AFA\state'
($global:Tasks | Where-Object TaskName -EQ 'NotesPoll').State = 'Disabled'
'[{"TaskPath":"\\AFA\\","TaskName":"NotesPoll"}]' | Set-Content $paused
$global:Obs = $true; Run-It $underTest
Check 'the leftover task is turned back on even though the run is refused' ((States) -eq $after)
Check 'nothing was compacted' ($global:Compacted.Count -eq 0)

Write-Host '-- the squeeze was killed half way; the second process runs'
Reset-World
$null = New-Item -ItemType Directory -Force -Path 'C:\AFA\state'
($global:Tasks | Where-Object TaskName -EQ 'NotesPoll').State = 'Disabled'
'[{"TaskPath":"\\AFA\\","TaskName":"NotesPoll"}]' | Set-Content $paused
& $underTest -ResumeTasks -After 1 6>$null
Check 'the task is back on, the list is gone, nothing else happened' (((States) -eq $after) -and -not (Test-Path $paused) -and $global:Compacted.Count -eq 0)

Write-Host '-- dry run'
Reset-World; Run-It $underTest -Dry
Check 'it lists what it would pause' (@($global:RunLog -match 'DryRun: would pause').Count -eq 4)
Check 'and pauses and compacts nothing' ($global:Disabled.Count -eq 0 -and $global:Compacted.Count -eq 0)

Write-Host "$script:Bad failed"
if ($script:Bad) { exit 1 } else { exit 0 }
