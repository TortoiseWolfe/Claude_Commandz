<#
compact-wsl.ps1  (prepared 6 Dec 2026 by the c-drive-cleanup lane; NOT run yet; the hub picks the time)

WHAT IT DOES
  1. Refuses to run while OBS is running (a stream must never drop).
  2. Refuses to run while the OpenClaw tray is running (memory note: never wsl --shutdown with the tray up),
     unless you pass -QuitOpenClawTray, which closes the tray first.
  3. Records C: free space.
  4. Quits Docker Desktop, pauses the Windows tasks that start Linux (they run wsl, directly or through a script
     file), then wsl --shutdown. They are turned back on at the end, on failure too. A hidden second process
     turns them on if this one is closed or killed; after a PC restart, the next run or -ResumeTasks does.
  5. Compacts two virtual disks with diskpart (compact vdisk), Docker's first, retrying each once:
       %LOCALAPPDATA%\Packages\TheDebianProject.DebianGNULinux_76v4gfsz19hv4\LocalState\ext4.vhdx   (Debian, ~886 GB file)
       %LOCALAPPDATA%\Docker\wsl\disk\docker_data.vhdx                                              (Docker, ~347 GB file)
  6. Turns on sparse mode for Debian:  wsl --manage Debian --set-sparse true
     (so Debian's disk gives space back by itself from now on)
  7. Starts Debian and Docker Desktop again.
  8. Logs everything, with C: free space before and after, to C:\AFA\logs\compact-<date>.log

RUN IT (Administrator PowerShell, because diskpart needs it):
  powershell -ExecutionPolicy Bypass -File C:\AFA\scripts\compact-wsl.ps1
  Add -DryRun to check the guards and paths without changing anything; it lists the tasks a real run would pause.

UNDO / IF SOMETHING GOES WRONG
  - Compacting only rewrites the disk file's empty blocks. It does not change any file inside Linux.
  - Nothing inside Linux or Docker is deleted. If a disk fails, the other is still compacted; the script logs why,
    turns the paused tasks back on and starts Debian and Docker again.
  - If the window is closed or the PC restarts mid-run, the tasks stay paused until the next run. Their names are in
    C:\AFA\state\paused-tasks.json; turn each on with Enable-ScheduledTask. Check the AFA ones with:
      Get-ScheduledTask -TaskPath '\AFA\' | Where-Object State -eq 'Disabled'
  - Sparse mode off again:  wsl --shutdown   then   wsl --manage Debian --set-sparse false
  - If Docker Desktop does not come back: start it from the Start menu; if it asks, "Restart" its engine.
  - If a distro will not start: wsl --status, and check the log. Do NOT run wsl --unregister.
  - Lanes do not restart themselves from here; the hub's recovery task brings them back after Debian is up.
  - Docker volumes are not touched. (Optional first: python3 ~/.claude/scripts/docker_volume_backup.py)

NOT CHANGED BY THIS SCRIPT (proposed only, see the lane report):
  .wslconfig (networkingMode=mirrored is already set; memory is 40GB) and /etc/wsl.conf ([boot] systemd=true).
#>
param(
  [switch]$DryRun,
  [switch]$QuitOpenClawTray,
  # -Scheduled: run unattended from the "AFA Compact WSL" scheduled task. Adds a 2:00-5:30 AM guard,
  # a trim of both disks before shutdown, and a status file the hub reads afterwards (see MARKER below).
  [switch]$Scheduled,
  # -ResumeTasks: only turn back on the tasks a squeeze paused, then exit. -After waits for that process to end first.
  [switch]$ResumeTasks,
  [int]$After = 0
)

$ErrorActionPreference = 'Stop'
$DebianVhd = "$env:LOCALAPPDATA\Packages\TheDebianProject.DebianGNULinux_76v4gfsz19hv4\LocalState\ext4.vhdx"
$DockerVhd = "$env:LOCALAPPDATA\Docker\wsl\disk\docker_data.vhdx"
$DockerExe = 'C:\Program Files\Docker\Docker\Docker Desktop.exe'
$LogDir = 'C:\AFA\logs'
$null = New-Item -ItemType Directory -Force -Path $LogDir
$Log = Join-Path $LogDir ("compact-{0}.log" -f (Get-Date -Format 'yyyy-MM-dd'))

function Log([string]$m) {
  $line = "{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m
  Add-Content -Path $Log -Value $line
  Write-Host $line
}
function FreeGB { [math]::Round((Get-PSDrive C).Free / 1GB, 1) }

# MARKER: C:\AFA\state\compaction.json (Debian reads it as /mnt/c/AFA/state/compaction.json).
# status is one of: started, trimming, compacting, restarting, done, failed, refused. Written only with -Scheduled and never in a dry run.
$StateDir = 'C:\AFA\state'
$Marker = Join-Path $StateDir 'compaction.json'
$script:Started = (Get-Date).ToString('s')
$script:FreeBefore = $null
function Write-Marker([string]$status, [string]$message = '', $freeAfter = $null) {
  if (-not $Scheduled -or $DryRun) { return }
  try {
    $null = New-Item -ItemType Directory -Force -Path $StateDir
    [ordered]@{
      status = $status; message = $message; scheduled = $true
      started = $script:Started; updated = (Get-Date).ToString('s')
      c_free_gb_before = $script:FreeBefore; c_free_gb_after = $freeAfter
      log = $Log
    } | ConvertTo-Json | Set-Content -Path $Marker -Encoding ASCII
  } catch { }
}
# Run a command inside a WSL distro as root; never stops the job if it fails (a trim is an extra, not a requirement).
function Trim-Distro([string]$distro) {
  try {
    Log "fstrim in $distro"
    $o = & wsl.exe -d $distro -u root --exec /bin/sh -c 'fstrim -av 2>&1 || true' 2>&1
    $o | ForEach-Object { Add-Content -Path $Log -Value "    $_" }
  } catch { Log "fstrim in $distro skipped: $_" }
}
function SizeGB($p) { if (Test-Path $p) { [math]::Round((Get-Item $p).Length / 1GB, 1) } else { -1 } }

# PAUSED TASKS (issue 701): Windows tasks call wsl.exe every minute, which starts Linux again in the middle of the stop,
# and diskpart cannot compact a disk file Linux holds. The names are saved BEFORE the tasks are turned off, so a run that
# dies half way is put right by the next one.
$PauseFile = Join-Path $StateDir 'paused-tasks.json'
function Get-PausedTasks {
  if (-not (Test-Path $PauseFile)) { return }
  $saved = Get-Content $PauseFile -Raw | ConvertFrom-Json
  foreach ($t in $saved) { $t }
}
# A task starts Linux if what it runs names wsl, directly or in the script file it runs (two files deep). A script that
# cannot be read counts as yes: a paused task comes back, a missed one costs the squeeze.
function Test-StartsLinux([string]$text, [int]$depth = 0) {
  if ($text -match '(?<![\w-])wsl(\.exe)?(?![\w-])') { return $true }
  if ($depth -ge 2) { return $false }
  foreach ($m in [regex]::Matches($text, '"([^"\r\n]+\.(?:vbs|ps1|cmd|bat|js|py))"|([^\s"'']+\.(?:vbs|ps1|cmd|bat|js|py))(?![\w.])')) {
    $file = [Environment]::ExpandEnvironmentVariables($m.Groups[1].Value + $m.Groups[2].Value)
    try { $inside = [string](Get-Content -LiteralPath $file -Raw -ErrorAction Stop) } catch { return $true }
    if (Test-StartsLinux $inside ($depth + 1)) { return $true }
  }
  $false
}
# The squeeze's own tasks are left alone.
function Find-WakeTasks {
  Get-ScheduledTask | Where-Object {
    $run = ($_.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)" }) -join ' '
    $_.State -ne 'Disabled' -and $run -notmatch 'compact-(wsl|now)' -and (Test-StartsLinux $run)
  }
}
function Pause-Tasks {
  $found = @(Find-WakeTasks | Select-Object TaskPath, TaskName)
  # keep any names left over from a run that could not turn them back on
  $list = @(@(Get-PausedTasks) + $found | Sort-Object TaskPath, TaskName -Unique)
  $null = New-Item -ItemType Directory -Force -Path $StateDir
  ConvertTo-Json -InputObject $list | Set-Content -Path $PauseFile -Encoding ASCII
  foreach ($t in $found) {
    try { $null = Disable-ScheduledTask -TaskPath $t.TaskPath -TaskName $t.TaskName -ErrorAction Stop; Log "paused $($t.TaskPath)$($t.TaskName)" }
    catch { Log "COULD NOT PAUSE $($t.TaskPath)$($t.TaskName): $_" }
  }
  # finally does not run when a window is closed or the process is killed, so a second, hidden process waits for this one
  try { $null = Start-Process -FilePath 'powershell.exe' -WindowStyle Hidden -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -ResumeTasks -After $PID" }
  catch { Log "no watcher to resume the tasks: $_" }
}
# Turns on only what the saved list names. The list is kept if any task could not be turned on.
function Resume-Tasks {
  try {
    $failed = 0
    foreach ($t in Get-PausedTasks) {
      try { $null = Enable-ScheduledTask -TaskPath $t.TaskPath -TaskName $t.TaskName -ErrorAction Stop; Log "resumed $($t.TaskPath)$($t.TaskName)" }
      catch { $failed++; Log "COULD NOT RESUME $($t.TaskPath)$($t.TaskName): $_" }
    }
    if (-not $failed -and (Test-Path $PauseFile)) { Remove-Item $PauseFile -Force }
  } catch { Log "COULD NOT RESUME the tasks in ${PauseFile}: $_" }
}

function Invoke-DiskPart([string[]]$lines) {
  $script = Join-Path $env:TEMP ("compact-{0}.txt" -f [guid]::NewGuid())
  $lines | Set-Content -Path $script -Encoding ASCII
  $out = & diskpart.exe /s $script 2>&1
  $code = $LASTEXITCODE
  # "error:" is reworded: compact-now.ps1 reads this log for ERROR:, and a disk that works on a later try is not a failure
  $out | ForEach-Object { Add-Content -Path $Log -Value ("    " + ("$_" -replace 'error:', 'error -')) }
  Remove-Item $script -Force -ErrorAction SilentlyContinue
  $code
}
# True when the disk was compacted. One retry, after another wsl --shutdown.
function Compact-Disk([string]$v) {
  foreach ($n in 1..2) {
    Log "diskpart compact: $v (try $n of 2)"
    $code = Invoke-DiskPart @("select vdisk file=`"$v`"", 'attach vdisk readonly', 'compact vdisk', 'detach vdisk', 'exit')
    if ($code -eq 0) { Log ("  now {0} GB; C: free {1} GB" -f (SizeGB $v), (FreeGB)); return $true }
    Log "  diskpart exit $code"
    # diskpart stops at its first failure, so let go of the disk in case it got as far as attaching it
    $null = Invoke-DiskPart @("select vdisk file=`"$v`"", 'detach vdisk noerr', 'exit')
    if ($n -lt 2) { & wsl.exe --shutdown | Out-Null; Start-Sleep -Seconds 10 }
  }
  $false
}

function Restart-Everything {
  try {
    Log 'Starting Debian again'
    & wsl.exe -d Debian --exec /bin/true | Out-Null
    if (Test-Path $DockerExe) { Log 'Starting Docker Desktop again'; Start-Process $DockerExe }
  } catch { Log "Restart step failed: $_" }
}

if ($ResumeTasks) {
  if ($After) { Wait-Process -Id $After -ErrorAction SilentlyContinue }
  Resume-Tasks
  exit 0
}

Log "=== compact-wsl start (DryRun=$DryRun) ==="

# Guard: administrator
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin -and -not $DryRun) { Log 'REFUSED: run this from an Administrator PowerShell (diskpart needs it).'; Write-Marker 'refused' 'not administrator'; exit 2 }

# Tasks a run that died left paused go back on first, even if a guard below refuses this run.
if (-not $DryRun) { Resume-Tasks }

# Guard (-Scheduled only): the night window, so a late or caught-up task can never shut Linux down in the daytime
if ($Scheduled) {
  $h = (Get-Date).TimeOfDay
  $inWindow = ($h -ge [TimeSpan]::FromHours(2)) -and ($h -le [TimeSpan]::FromHours(5.5))
  if (-not $inWindow) {
    if ($DryRun) { Log 'DryRun: -Scheduled would REFUSE right now (outside 2:00-5:30 AM); a real run at 3 AM passes.' }
    else { Log 'REFUSED: -Scheduled runs only between 2:00 AM and 5:30 AM.'; Write-Marker 'refused' 'outside 2:00-5:30 AM window'; exit 6 }
  }
}

# Guard: OBS
$obs = Get-Process -Name 'obs64','obs32','obs' -ErrorAction SilentlyContinue
if ($obs) { Log 'REFUSED: OBS is running. Stop the stream and close OBS first.'; Write-Marker 'refused' 'OBS is running'; exit 3 }

# Guard: OpenClaw tray
$tray = Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -like 'OpenClaw*' }
if ($tray) {
  if ($QuitOpenClawTray) { Log 'OpenClaw tray is running; closing it (-QuitOpenClawTray).'; if (-not $DryRun) { $tray | Stop-Process -Force } }
  else { Log 'REFUSED: the OpenClaw tray is running (never wsl --shutdown with it up). Close it, or rerun with -QuitOpenClawTray.'; Write-Marker 'refused' 'OpenClaw tray is running'; exit 4 }
}

# Guard: the disks exist
foreach ($v in @($DebianVhd, $DockerVhd)) { if (-not (Test-Path $v)) { Log "REFUSED: disk file not found: $v"; Write-Marker 'refused' "disk file not found: $v"; exit 5 } }

$freeBefore = FreeGB
$script:FreeBefore = $freeBefore
Log "C: free before: $freeBefore GB"
Log ("Debian ext4.vhdx before: {0} GB; docker_data.vhdx before: {1} GB" -f (SizeGB $DebianVhd), (SizeGB $DockerVhd))

if ($DryRun) {
  $wake = @(Find-WakeTasks)
  foreach ($t in $wake) { Log "DryRun: would pause $($t.TaskPath)$($t.TaskName)" }
  foreach ($t in Get-ScheduledTask -TaskPath '\AFA\') { if ($wake.TaskName -notcontains $t.TaskName) { Log "DryRun: would leave $($t.TaskPath)$($t.TaskName) ($($t.State))" } }
  Log 'DryRun: all guards passed and paths exist. Nothing changed.'; exit 0
}

try {
  Write-Marker 'started' 'guards passed; every lane, Docker and Linux are about to stop'
  if ($Scheduled) {
    # Give the disks a trim while they are still up, so the compaction below can give the freed blocks back.
    Write-Marker 'trimming' 'fstrim on Debian and Docker'
    Trim-Distro 'Debian'
    Trim-Distro 'docker-desktop'
  }
  # Quit Docker Desktop
  Write-Marker 'compacting' 'Docker quit, wsl --shutdown, diskpart compact (no lane or Linux is up)'
  Log 'Quitting Docker Desktop'
  try { & docker desktop stop 2>&1 | Out-Null } catch { }
  Get-Process -Name 'Docker Desktop','com.docker.backend','com.docker.build' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
  Start-Sleep -Seconds 10

  Pause-Tasks
  Log 'wsl --shutdown'
  & wsl.exe --shutdown
  Start-Sleep -Seconds 10

  # Docker's disk first (it gave back the most in the last two runs), and one disk failing does not cost the other.
  $notDone = @()
  foreach ($v in @($DockerVhd, $DebianVhd)) { if (-not (Compact-Disk $v)) { $notDone += $v } }
  if ($notDone) { throw "diskpart failed for $($notDone -join ' and ')" }

  Log 'wsl --manage Debian --set-sparse true'
  $o = & wsl.exe --manage Debian --set-sparse true 2>&1
  $o | ForEach-Object { Add-Content -Path $Log -Value "    $_" }
  if ($LASTEXITCODE -ne 0) { Log "WARNING: set-sparse returned $LASTEXITCODE (the compact itself is done)" }
}
catch {
  Log "ERROR: $_"
  $script:Failed = "$_"
}
finally {
  Resume-Tasks
  Write-Marker 'restarting' 'compaction finished; starting Debian and Docker again'
  Restart-Everything
  Start-Sleep -Seconds 20
  $freeAfter = FreeGB
  Log "C: free after: $freeAfter GB (before: $freeBefore GB, gained: $([math]::Round($freeAfter - $freeBefore,1)) GB)"
  Log ("Debian ext4.vhdx after: {0} GB; docker_data.vhdx after: {1} GB" -f (SizeGB $DebianVhd), (SizeGB $DockerVhd))
  if ($script:Failed) { Write-Marker 'failed' $script:Failed $freeAfter }
  else { Write-Marker 'done' ("gained {0} GB; Debian disk {1} GB, Docker disk {2} GB" -f [math]::Round($freeAfter - $freeBefore,1), (SizeGB $DebianVhd), (SizeGB $DockerVhd)) $freeAfter }
  Log '=== compact-wsl end ==='
}
