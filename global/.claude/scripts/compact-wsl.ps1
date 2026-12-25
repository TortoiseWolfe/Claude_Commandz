<#
compact-wsl.ps1  (prepared 6 Dec 2026 by the c-drive-cleanup lane; NOT run yet; the hub picks the time)

WHAT IT DOES
  1. Refuses to run while OBS is running (a stream must never drop).
  2. Refuses to run while the OpenClaw tray is running (memory note: never wsl --shutdown with the tray up),
     unless you pass -QuitOpenClawTray, which closes the tray first.
  3. Records C: free space.
  4. Quits Docker Desktop, then wsl --shutdown.
  5. Compacts two virtual disks with diskpart (compact vdisk):
       %LOCALAPPDATA%\Packages\TheDebianProject.DebianGNULinux_76v4gfsz19hv4\LocalState\ext4.vhdx   (Debian, ~886 GB file)
       %LOCALAPPDATA%\Docker\wsl\disk\docker_data.vhdx                                              (Docker, ~347 GB file)
  6. Turns on sparse mode for Debian:  wsl --manage Debian --set-sparse true
     (so Debian's disk gives space back by itself from now on)
  7. Starts Debian and Docker Desktop again.
  8. Logs everything, with C: free space before and after, to C:\AFA\logs\compact-<date>.log

RUN IT (Administrator PowerShell, because diskpart needs it):
  powershell -ExecutionPolicy Bypass -File C:\AFA\scripts\compact-wsl.ps1
  Add -DryRun to check the guards and paths without changing anything.

UNDO / IF SOMETHING GOES WRONG
  - Compacting only rewrites the disk file's empty blocks. It does not change any file inside Linux.
  - Nothing is deleted. If a step fails, the script stops, logs why, and tries to start Debian and Docker again.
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
  [switch]$Scheduled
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

function Restart-Everything {
  try {
    Log 'Starting Debian again'
    & wsl.exe -d Debian --exec /bin/true | Out-Null
    if (Test-Path $DockerExe) { Log 'Starting Docker Desktop again'; Start-Process $DockerExe }
  } catch { Log "Restart step failed: $_" }
}

Log "=== compact-wsl start (DryRun=$DryRun) ==="

# Guard: administrator
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin -and -not $DryRun) { Log 'REFUSED: run this from an Administrator PowerShell (diskpart needs it).'; Write-Marker 'refused' 'not administrator'; exit 2 }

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

if ($DryRun) { Log 'DryRun: all guards passed and paths exist. Nothing changed.'; exit 0 }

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

  Log 'wsl --shutdown'
  & wsl.exe --shutdown
  Start-Sleep -Seconds 10

  foreach ($v in @($DebianVhd, $DockerVhd)) {
    Log "diskpart compact: $v"
    $script = Join-Path $env:TEMP ("compact-{0}.txt" -f [guid]::NewGuid())
    @("select vdisk file=`"$v`"", 'attach vdisk readonly', 'compact vdisk', 'detach vdisk', 'exit') | Set-Content -Path $script -Encoding ASCII
    $out = & diskpart.exe /s $script 2>&1
    $out | ForEach-Object { Add-Content -Path $Log -Value "    $_" }
    Remove-Item $script -Force -ErrorAction SilentlyContinue
    if ($LASTEXITCODE -ne 0) { throw "diskpart failed for $v (exit $LASTEXITCODE)" }
    Log ("  now {0} GB; C: free {1} GB" -f (SizeGB $v), (FreeGB))
  }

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
