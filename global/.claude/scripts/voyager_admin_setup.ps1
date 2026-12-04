<#
voyager_admin_setup.ps1: ONE administrator step on NCC-74656 (Voyager, the second tower) that gives NX-01 (Enterprise, the main PC) a file drop and nothing else.

Use when: Jonathan, sitting at NCC-74656, sets up the nx01 sftp account after the pull request that adds voyager_send.py is merged and the merge-lists lock (issue 474) is done, and Hatch (Muse) has been told, because the sshd restart drops Hatch's open ssh sessions. Never run by a session.
Usage: powershell -ExecutionPolicy Bypass -File C:\Users\JonPo\voyager-admin\voyager_admin_setup.ps1 -PublicKeyFile C:\Users\JonPo\voyager-admin\nx01_key.pub   (an elevated PowerShell on NCC-74656; the script and the key file both live in that one folder, which only JonPo and the administrators can write)
The last line it prints is RESULT: PASS or RESULT: FAIL - <why>.
What it does, in this order, stopping at the first thing that is not as expected:
  1. Checks, changing nothing: elevated; sshd.exe found from the sshd service itself (not a guessed path); the key file is in the voyager-admin folder and its fingerprint is the one the sender made; C:\ProgramData\voyager does not exist; no nx01 account; sshd_config is exactly as expected. Asks before it would overwrite an existing nx01_authorized_keys.
  2. Builds the new sshd_config as a CANDIDATE COPY and checks it: sshd -t, and delta's (Hatch's) effective settings before and after must be identical except the AllowUsers lines, which are checked on their own (exactly "allowusers delta" and "allowusers nx01@<sender>"). Nothing has been created yet, so a stop here leaves nothing behind and the script can simply be run again.
  3. Asks once: has Hatch been told and does Muse have no open ssh session. Only on yes does it change anything.
  4. Makes C:\ProgramData\voyager and \inbox owned by Administrators with no inheritance (SYSTEM and Administrators full, JonPo modify), then checks the folder holds only an empty inbox and neither is a link.
  5. Makes the standard account nx01 (long random password nobody keeps); on voyager it may only list; on inbox it may list and create files and read and rewrite only the files it created (never delete, no subfolders); OWNER RIGHTS is read-only so it cannot change an ACL. Windows cannot give write-once, so installs must always work from a copy taken out of the inbox.
  6. Puts the key in C:\ProgramData\ssh\nx01_authorized_keys as restrict,from="<sender>" (Administrators own it; nx01 can only read it).
  7. Restarts sshd inside try/catch. If it will not start, the old sshd_config is put back, sshd is started again, and everything this run made is undone, so the script can be run again. If sshd is still stopped after that, it says so loudly.
  8. Asks, then moves C:\voyager-bootstrap into C:\ProgramData\voyager-quarantine (administrators-only, checked). The moved folder keeps its old permissions, so this is not a lock.
  9. Prints the ed25519 host key fingerprint for NX-01 to pin (voyagerpin), the checks that must hold, and the Tailscale rule to add by hand. Then RESULT: PASS only if sshd is Running, nx01 is not an administrator, delta's settings are unchanged, and nx01's effective ForceCommand is internal-sftp.
Uploads must write the final name directly: a client that uploads to a temp name and then renames fails, because nx01 cannot delete (voyager_send.py puts straight to /inbox/NAME). nx01 can list the file names in the inbox, though it cannot read other people's files.
It never prints the nx01 password. It reads only the one key file in the voyager-admin folder, nothing else under a user's profile.
#>
param(
    [Parameter(Mandatory = $true)][string]$PublicKeyFile,
    [string]$AdminUser = 'JonPo',
    [string]$SenderAddress = '100.78.128.6'
)
$ErrorActionPreference = 'Stop'
$ExpectedFingerprint = 'SHA256:aE/AzbzEPYKKNGDF+ldNNsp93k1riwsJWxVziBAjC6I'
$AdminDir = "C:\Users\$AdminUser\voyager-admin"
$Root = 'C:\ProgramData\voyager'
$Inbox = Join-Path $Root 'inbox'
$KeyFile = 'C:\ProgramData\ssh\nx01_authorized_keys'
$Sshd = 'C:\ProgramData\ssh\sshd_config'
$AdminsSid = '*S-1-5-32-544'
$SystemSid = '*S-1-5-18'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$script:undo = New-Object System.Collections.ArrayList   # what this run made, undone in reverse if a later step fails

function Stop-Here($why) {
    Write-Host "STOPPED: $why" -ForegroundColor Red
    for ($i = $script:undo.Count - 1; $i -ge 0; $i--) { try { & $script:undo[$i] } catch { Write-Host "  (undo step failed: $($_.Exception.Message); look at it by hand)" -ForegroundColor Yellow } }
    if ($script:undo.Count -gt 0) { Write-Host "Everything this run made was undone (see any undo-step warnings above)." -ForegroundColor Yellow }
    Write-Host "RESULT: FAIL - $why" -ForegroundColor Red
    exit 1
}
# Catch-all: any other error ends here with the undo and a RESULT line, never half-way. Stop-Here ends with exit 1, so this cannot fall through.
trap { Stop-Here "unexpected error: $($_.Exception.Message)" }
function Ask($q) { return ((Read-Host "$q (type yes)") -eq 'yes') }
function Icacls-Run([string[]]$a) { & icacls.exe @a | Out-Null; if ($LASTEXITCODE -ne 0) { Stop-Here "icacls failed: $($a -join ' ')" } }
function Is-Link([string]$p) { return [bool]((Get-Item -LiteralPath $p -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) }
function Sid-Of($identity) { return $identity.Translate([Security.Principal.SecurityIdentifier]).Value }
function Without-AllowUsers([string]$t) { return (($t -split "`r?`n") | Where-Object { $_ -notmatch '^allowusers\b' }) -join "`n" }

# 1. Checks only; nothing is changed in this step
$me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { Stop-Here 'run this in an elevated (administrator) PowerShell' }
# the sshd that really runs: read from the service, never a guessed path
$svc = Get-CimInstance Win32_Service -Filter "Name='sshd'"
if (-not $svc) { Stop-Here 'there is no sshd service on this machine' }
if ($svc.PathName -notmatch '^\s*"?([^"]+?\.exe)') { Stop-Here "cannot read the sshd path from the service: $($svc.PathName)" }
$SshdExe = $Matches[1]
if (-not (Test-Path -LiteralPath $SshdExe)) { Stop-Here "the sshd service points at $SshdExe, which does not exist" }
$Keygen = Join-Path (Split-Path -Parent $SshdExe) 'ssh-keygen.exe'
if (-not (Test-Path -LiteralPath $Keygen)) { Stop-Here "ssh-keygen.exe is not beside $SshdExe" }
if (Test-Path -LiteralPath $Root) { Stop-Here "$Root already exists (a standard user may have made it, or this ran before); look at it first" }
if (-not (Test-Path -LiteralPath $Sshd)) { Stop-Here "$Sshd not found" }
if (-not (Test-Path -LiteralPath $PublicKeyFile)) { Stop-Here "key file $PublicKeyFile not found" }
# the key file must sit in the one folder only the admin user and administrators can write, and must not be a link
$keyFull = (Resolve-Path -LiteralPath $PublicKeyFile).ProviderPath
if (-not $keyFull.StartsWith($AdminDir + '\', [StringComparison]::OrdinalIgnoreCase)) { Stop-Here "the key file must be inside $AdminDir (a folder any other user cannot write); it is $keyFull" }
if ((Is-Link $AdminDir) -or (Is-Link $keyFull)) { Stop-Here "$AdminDir or the key file is a link or junction; look at it by hand" }
$keyLines = @(Get-Content -LiteralPath $keyFull | Where-Object { $_.Trim() -ne '' })
if ($keyLines.Count -ne 1 -or $keyLines[0].Trim() -cnotmatch '^(ssh-ed25519) ([A-Za-z0-9+/]{1,200}={0,2})( [A-Za-z0-9@._-]{0,80})?$') { Stop-Here 'the key file must hold exactly one ssh-ed25519 public key line (comment: letters, digits, @ . _ - only)' }
# The fingerprint is computed here, from the very text that will be written, so a file changed after this check cannot slip in.
$keyText = $keyLines[0].Trim()
$blob = [Convert]::FromBase64String(($keyText -split ' ')[1])
$sha = [Security.Cryptography.SHA256]::Create().ComputeHash($blob)
$fp = 'SHA256:' + [Convert]::ToBase64String($sha).TrimEnd('=')
if ($fp -cne $ExpectedFingerprint) { Stop-Here "key fingerprint is not $ExpectedFingerprint (got: $fp)" }
if (Get-LocalUser -Name 'nx01' -ErrorAction SilentlyContinue) { Stop-Here 'a local account nx01 already exists' }
$keyFileBackup = $null
if (Test-Path -LiteralPath $KeyFile) {
    if (-not (Ask "$KeyFile already exists. Overwrite it (a copy is kept)")) { Stop-Here "$KeyFile already exists and was not overwritten" }
    $keyFileBackup = "$KeyFile.bak-$stamp"
}
$sshdText = [IO.File]::ReadAllText($Sshd)
if ($sshdText -notmatch '(?m)^[ \t]*AllowUsers[ \t]+delta[ \t]*\r?$') { Stop-Here 'the AllowUsers line is not exactly "AllowUsers delta"; edit by hand' }
if ($sshdText -match '(?mi)^[ \t]*Match[ \t]') { Stop-Here 'sshd_config already has a Match block; the new one must be last, edit by hand' }

# 2. The candidate sshd_config, built and checked BEFORE anything is created
$candidate = "$Sshd.nx01-candidate-$stamp"
$new = [regex]::Replace($sshdText, '(?m)^([ \t]*AllowUsers[ \t]+delta)[ \t]*(\r?)$', ('$1 nx01@' + $SenderAddress + '$2'))
$block = @(
    '', 'Match User nx01',
    '    AuthorizedKeysFile C:/ProgramData/ssh/nx01_authorized_keys',
    '    ForceCommand internal-sftp',
    '    ChrootDirectory C:\ProgramData\voyager',
    '    PermitTTY no', '    AllowTcpForwarding no', '    AllowAgentForwarding no',
    '    AllowStreamLocalForwarding no', '    PermitTunnel no', '    X11Forwarding no', '    GatewayPorts no', '')
$new = $new.TrimEnd("`r", "`n") + "`r`n" + ($block -join "`r`n")
[IO.File]::WriteAllText($candidate, $new, (New-Object Text.UTF8Encoding $false))
& $SshdExe -t -f $candidate
if ($LASTEXITCODE -ne 0) { Stop-Here "sshd -t refused the candidate file $candidate; nothing was created" }
$ctx = "user=delta,host=voyager,addr=$SenderAddress"
$before = (& $SshdExe -T -f $Sshd -C $ctx) -join "`n"
$afterCand = (& $SshdExe -T -f $candidate -C $ctx) -join "`n"
if ((Without-AllowUsers $before) -ne (Without-AllowUsers $afterCand)) { Stop-Here "delta's effective sshd settings would change apart from AllowUsers; compare $Sshd and $candidate by hand; nothing was created" }
$au = @(($afterCand -split "`r?`n") | Where-Object { $_ -match '^allowusers\b' })
if ($au.Count -ne 2 -or ($au -notcontains 'allowusers delta') -or ($au -notcontains "allowusers nx01@$SenderAddress")) { Stop-Here "the AllowUsers lines would not be exactly 'allowusers delta' and 'allowusers nx01@$SenderAddress' (got: $($au -join ' | ')); nothing was created" }
Write-Host "sshd -t passed on the candidate; delta's settings are identical before and after apart from the nx01 AllowUsers entry (checked on its own). Nothing has been created yet."

# 3. The one question
if (-not (Ask 'Has Hatch (Muse) been told, and does Muse have NO open ssh session? The sshd restart drops Hatch (delta) sessions. Create the folders, the nx01 account and the key and restart sshd now')) {
    Write-Host "Nothing was changed. The candidate file is $candidate (delete it if you do not run this again). Run the script again when Hatch has been told."
    Write-Host 'RESULT: FAIL - not run, you answered no (nothing was changed)'
    exit 1
}

# 4. Folders first, locked before the account exists
# the question above may have waited a long time; any signed-in user can create folders in C:\ProgramData, so look again
if (Test-Path -LiteralPath $Root) { Stop-Here "$Root appeared while the question was waiting (a standard user can create folders in C:\ProgramData); look at it first. Nothing was changed." }
New-Item -ItemType Directory -Path $Root | Out-Null
[void]$script:undo.Add({ if (Test-Path -LiteralPath $Root) { [IO.Directory]::Delete($Root, $false) } })   # non-recursive: refuses if anything else is in it
New-Item -ItemType Directory -Path $Inbox | Out-Null
[void]$script:undo.Add({ if (Test-Path -LiteralPath $Inbox) { [IO.Directory]::Delete($Inbox, $false) } })
foreach ($p in @($Root, $Inbox)) {
    Icacls-Run @($p, '/setowner', $AdminsSid)
    Icacls-Run @($p, '/inheritance:r')
    Icacls-Run @($p, '/grant:r', "${SystemSid}:(OI)(CI)F", "${AdminsSid}:(OI)(CI)F", "${AdminUser}:(OI)(CI)M")
}
# a short window existed before inheritance was removed: nothing but an empty inbox may be there, and neither may be a link
$kids = @(Get-ChildItem -LiteralPath $Root -Force)
if ($kids.Count -ne 1 -or $kids[0].Name -ne 'inbox') { Stop-Here "$Root holds something besides inbox: $($kids.Name -join ', ')" }
if ((Is-Link $Root) -or (Is-Link $Inbox)) { Stop-Here "$Root or $Inbox is a link or junction" }
if (@(Get-ChildItem -LiteralPath $Inbox -Force).Count -ne 0) { Stop-Here "$Inbox is not empty" }

# 5. The account (standard user, a password nobody keeps)
$bytes = New-Object byte[] 48
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$pw = ConvertTo-SecureString -String (([Convert]::ToBase64String($bytes)) + 'aA1!') -AsPlainText -Force
New-LocalUser -Name 'nx01' -Password $pw -PasswordNeverExpires -UserMayNotChangePassword -AccountNeverExpires -Description 'NX-01 file drop (sftp inbox only)' | Out-Null
[void]$script:undo.Add({ Remove-LocalUser -Name 'nx01' -ErrorAction Stop })
Remove-Variable pw, bytes
Add-LocalGroupMember -Group (Get-LocalGroup -SID 'S-1-5-32-545').Name -Member 'nx01'   # Users, by SID
# voyager: nx01 may only look. inbox: list, create files, read and rewrite the files it made; no delete, no subfolders.
Icacls-Run @($Root, '/grant', 'nx01:(RX)')
Icacls-Run @($Inbox, '/grant', 'nx01:(RD,WD,REA,RA,S)')
Icacls-Run @($Inbox, '/grant', '*S-1-3-0:(OI)(IO)(RD,WD,AD,REA,WEA,RA,WA,S)')   # CREATOR OWNER: on a new file this becomes whoever made it, so nx01 touches only its own files
Icacls-Run @($Inbox, '/grant', '*S-1-3-4:(OI)(CI)(R)')   # OWNER RIGHTS read-only: a file's owner cannot change its ACL

# 6. The key, owned by Administrators; nx01 can read it, never write it
if ($keyFileBackup) { Copy-Item -LiteralPath $KeyFile -Destination $keyFileBackup; $kb = $keyFileBackup; [void]$script:undo.Add({ Copy-Item -LiteralPath $kb -Destination $KeyFile -Force; & icacls.exe $KeyFile /remove nx01 | Out-Null }) }
else { [void]$script:undo.Add({ if (Test-Path -LiteralPath $KeyFile) { Remove-Item -LiteralPath $KeyFile -Force } }) }
$line = 'restrict,from="' + $SenderAddress + '" ' + $keyText
[IO.File]::WriteAllText($KeyFile, $line + "`r`n", (New-Object Text.UTF8Encoding $false))
Icacls-Run @($KeyFile, '/setowner', $AdminsSid)
Icacls-Run @($KeyFile, '/inheritance:r')
Icacls-Run @($KeyFile, '/grant:r', "${SystemSid}:F", "${AdminsSid}:F", 'nx01:R')

# 7. Go live: restart inside try/catch, the old file comes back if sshd will not run
$backup = "$Sshd.bak-$stamp"
Copy-Item -LiteralPath $Sshd -Destination $backup
$restartError = $null
try {
    Copy-Item -LiteralPath $candidate -Destination $Sshd -Force
    Restart-Service sshd -ErrorAction Stop
    Start-Sleep -Seconds 5
    if ((Get-Service sshd).Status -ne 'Running') { throw 'sshd is not Running after the restart' }
} catch {
    $restartError = $_.Exception.Message
}
if ($restartError) {
    Copy-Item -LiteralPath $backup -Destination $Sshd -Force
    try { Restart-Service sshd -ErrorAction Stop; Start-Sleep -Seconds 3 } catch { }   # restart, not start: if sshd came up on the new file, this makes it load the old one
    if ((Get-Service sshd).Status -ne 'Running') {
        Write-Host '!!! sshd IS STOPPED AND COULD NOT BE STARTED: Hatch has no ssh until it runs. Start it by hand (Start-Service sshd); the old config is back in place. !!!' -ForegroundColor Red
        Stop-Here "sshd did not start with the new file ($restartError), the old file was put back ($backup), and sshd is STILL STOPPED"
    }
    Stop-Here "sshd did not start with the new file ($restartError); the old file is back ($backup) and sshd is Running again. Fallback to try by hand: remove the ChrootDirectory line, keep ForceCommand internal-sftp"
}
Write-Host 'sshd is running with the new file.'
$script:undo.Clear()   # live now; a failure below no longer unwinds the account and files

# 8. Move the old setup-script folder out of reach (asks first). No user-writable tree is ever walked or re-permissioned in place:
# any signed-in user can write C:\voyager-bootstrap today, so a link, junction or hard link may sit inside it. A rename on the
# same volume touches only the top folder, so there is nothing to race. The moved folder keeps its old permissions.
if (Test-Path 'C:\voyager-bootstrap') {
    if (Ask 'Move C:\voyager-bootstrap into an administrators-only folder (any signed-in user can write it today)') {
        $bs = 'C:\voyager-bootstrap'
        if (Is-Link $bs) { Stop-Here "$bs is itself a link or junction; look at it by hand" }
        $quar = 'C:\ProgramData\voyager-quarantine'
        if (-not (Test-Path -LiteralPath $quar)) {
            New-Item -ItemType Directory -Path $quar | Out-Null
            Icacls-Run @($quar, '/setowner', $AdminsSid)
            Icacls-Run @($quar, '/inheritance:r')
            Icacls-Run @($quar, '/grant:r', "${SystemSid}:(OI)(CI)F", "${AdminsSid}:(OI)(CI)F")
        }
        # the quarantine folder must be a real folder and administrators-only before anything goes in: read its ACL back (by SID)
        if (Is-Link $quar) { Stop-Here "$quar is a link or junction; look at it by hand" }
        $acl = Get-Acl -LiteralPath $quar
        $extra = @($acl.Access | Where-Object { (Sid-Of $_.IdentityReference) -notin @('S-1-5-18', 'S-1-5-32-544') })
        $ownerSid = Sid-Of ($acl.GetOwner([Security.Principal.SecurityIdentifier]))
        if ($extra.Count -gt 0 -or $ownerSid -ne 'S-1-5-32-544') { Stop-Here "$quar is not administrators-only (owner $ownerSid, extra: $($extra.IdentityReference -join ', ')); fix it by hand and run again" }
        $dest = Join-Path $quar "voyager-bootstrap-$stamp"
        Move-Item -LiteralPath $bs -Destination $dest -ErrorAction Stop
        if (Test-Path -LiteralPath $bs) { Stop-Here "$bs is still there after the move" }
        Write-Host "$bs was moved to $dest. The folder itself is administrators-only, but its contents keep their old permissions, and Windows lets a user who already knows an exact file path open it without listing the folders above it. So this is NOT a lock: treat everything in it as untrusted, run nothing from it, and delete it when nothing needs it." -ForegroundColor Yellow
    }
}

# 9. What NX-01 pins, what to do by hand, and the verdict
Write-Host ''
Write-Host 'Host key fingerprint for NX-01 to pin (give this line to the hub; NX-01 runs voyagerpin with it):'
& $Keygen -l -E sha256 -f 'C:\ProgramData\ssh\ssh_host_ed25519_key.pub'
Write-Host ''
Write-Host 'Checks to run after this, in this order (from NX-01):'
Write-Host '  1. ssh nx01@100.68.80.71 hostname must FAIL (no command, no shell). If it prints a name, stop and tell the hub.'
Write-Host '  2. voyagerpin with the fingerprint above, then sftp put works only into /inbox; get of anything outside it fails'
Write-Host '  3. delta (Hatch) logs in as before'
Write-Host "  - old config kept at $backup; remove the candidate file $candidate when satisfied"
Write-Host '  - BY HAND, Tailscale admin page (Jonathan signs in): add a rule so only 100.78.128.6 (NX-01) can reach 100.68.80.71 (NCC-74656) on port 22'
Write-Host '  - BY HAND if you want it: C:\tmp and C:\OneDriveTemp are writable by any user; lock them when nothing relies on them'

$fail = @()
if ((Get-Service sshd).Status -ne 'Running') { $fail += 'sshd is not Running' }
if (@(Get-LocalGroupMember -SID 'S-1-5-32-544' -ErrorAction SilentlyContinue | Where-Object { $_.Name -like '*\nx01' }).Count -ne 0) { $fail += 'nx01 is in Administrators' }
$afterLive = (& $SshdExe -T -f $Sshd -C $ctx) -join "`n"
if ((Without-AllowUsers $afterLive) -ne (Without-AllowUsers $before)) { $fail += "delta's live sshd settings differ from before" }
$nx = (& $SshdExe -T -f $Sshd -C "user=nx01,host=voyager,addr=$SenderAddress") -join "`n"
if ($nx -notmatch '(?m)^forcecommand internal-sftp\s*$') { $fail += "nx01's effective ForceCommand is not internal-sftp" }
Write-Host ''
if ($fail.Count -eq 0) { Write-Host 'RESULT: PASS' -ForegroundColor Green } else { Write-Host ("RESULT: FAIL - " + ($fail -join '; ')) -ForegroundColor Red; exit 1 }
