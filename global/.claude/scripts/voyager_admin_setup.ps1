<#
voyager_admin_setup.ps1: ONE administrator step on the tower (NCC-74656) that gives NX-01 a file drop and nothing else.

Use when: Jonathan, sitting at the tower, sets up the nx01 sftp account after the pull request that adds voyager_send.py is merged and the merge-lists lock (issue 474) is done. Never run by a session.
Usage: powershell -ExecutionPolicy Bypass -File voyager_admin_setup.ps1 -PublicKeyFile C:\ProgramData\nx01_voyager.pub   (an elevated PowerShell on the tower)
What it does, in this order, stopping at the first thing that is not as expected:
  1. Refuses unless it is elevated, C:\ProgramData\voyager does not exist yet, and the key file's fingerprint is the one the sender made.
  2. Makes C:\ProgramData\voyager and \inbox owned by Administrators with no inheritance (SYSTEM and Administrators full, JonPo modify).
  3. Makes the standard account nx01 (long random password nobody keeps), then grants it list on voyager and, on inbox, list plus create-and-read-and-write-its-own-files, never delete, no subfolders; OWNER RIGHTS is read-only so nx01 cannot change an ACL.
  4. Puts the key in C:\ProgramData\ssh\nx01_authorized_keys as restrict,from="100.78.128.6" (Administrators own it; nx01 can only read it).
  5. Edits sshd_config on a copy: AllowUsers delta nx01@100.78.128.6, and a LAST Match User nx01 block (internal-sftp, chroot, no tty, no forwarding). Runs sshd -t on the copy and compares delta's effective settings before and after; any difference or error stops here, nothing live has changed.
  6. Asks before it restarts sshd (the restart drops Hatch's open ssh sessions; do it when Muse has none). If sshd does not come back, the old file is put back.
  7. Moves C:\voyager-bootstrap into C:\ProgramData\voyager-quarantine (SYSTEM and Administrators only, checked) (asks first); never walks or re-permissions it in place. The contents keep their old permissions, so they stay untrusted.
  8. Prints the tower's ed25519 host key fingerprint for NX-01 to pin (voyagerpin), and the checks that must hold afterwards.
It never prints the nx01 password and never reads anything under a user's profile.
#>
param(
    [Parameter(Mandatory = $true)][string]$PublicKeyFile,
    [string]$AdminUser = 'JonPo',
    [string]$SenderAddress = '100.78.128.6'
)
$ErrorActionPreference = 'Stop'
$ExpectedFingerprint = 'SHA256:aE/AzbzEPYKKNGDF+ldNNsp93k1riwsJWxVziBAjC6I'
$Root = 'C:\ProgramData\voyager'
$Inbox = Join-Path $Root 'inbox'
$KeyFile = 'C:\ProgramData\ssh\nx01_authorized_keys'
$Sshd = 'C:\ProgramData\ssh\sshd_config'
$SshdExe = 'C:\Windows\System32\OpenSSH\sshd.exe'
$Keygen = 'C:\Windows\System32\OpenSSH\ssh-keygen.exe'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'

function Stop-Here($why) { Write-Host "STOPPED: $why" -ForegroundColor Red; exit 1 }
function Ask($q) { return ((Read-Host "$q (type yes)") -eq 'yes') }
function Icacls-Run([string[]]$a) { & icacls.exe @a | Out-Null; if ($LASTEXITCODE -ne 0) { Stop-Here "icacls failed: $($a -join ' ')" } }

# 1. Preconditions
$me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { Stop-Here 'run this in an elevated (administrator) PowerShell' }
if (Test-Path $Root) { Stop-Here "$Root already exists (a standard user may have made it, or this ran before); look at it first" }
if (-not (Test-Path $Sshd)) { Stop-Here "$Sshd not found" }
if (-not (Test-Path $PublicKeyFile)) { Stop-Here "key file $PublicKeyFile not found" }
$keyLines = @(Get-Content -LiteralPath $PublicKeyFile | Where-Object { $_.Trim() -ne '' })
if ($keyLines.Count -ne 1 -or $keyLines[0].Trim() -cnotmatch '^(ssh-ed25519) ([A-Za-z0-9+/]{1,200}={0,2})( [A-Za-z0-9@._-]{0,80})?$') { Stop-Here 'the key file must hold exactly one ssh-ed25519 public key line (comment: letters, digits, @ . _ - only)' }
# The fingerprint is computed here, from the very text that will be written, so a file changed after this check cannot slip in.
$keyText = $keyLines[0].Trim()
$blob = [Convert]::FromBase64String(($keyText -split ' ')[1])
$sha = [Security.Cryptography.SHA256]::Create().ComputeHash($blob)
$fp = 'SHA256:' + [Convert]::ToBase64String($sha).TrimEnd('=')
if ($fp -cne $ExpectedFingerprint) { Stop-Here "key fingerprint is not $ExpectedFingerprint (got: $fp)" }
if (Get-LocalUser -Name 'nx01' -ErrorAction SilentlyContinue) { Stop-Here 'a local account nx01 already exists' }
$sshdText = [IO.File]::ReadAllText($Sshd)
if ($sshdText -notmatch '(?m)^[ \t]*AllowUsers[ \t]+delta[ \t]*\r?$') { Stop-Here 'the AllowUsers line is not exactly "AllowUsers delta"; edit by hand' }
if ($sshdText -match '(?mi)^[ \t]*Match[ \t]') { Stop-Here 'sshd_config already has a Match block; the new one must be last, edit by hand' }

# 2. Folders first, locked before the account exists
New-Item -ItemType Directory -Path $Root | Out-Null
New-Item -ItemType Directory -Path $Inbox | Out-Null
foreach ($p in @($Root, $Inbox)) {
    Icacls-Run @($p, '/setowner', 'Administrators')
    Icacls-Run @($p, '/inheritance:r')
    Icacls-Run @($p, '/grant:r', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F', "${AdminUser}:(OI)(CI)M")
}

# 3. The account (standard user, a password nobody keeps)
$bytes = New-Object byte[] 48
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$pw = ConvertTo-SecureString -String (([Convert]::ToBase64String($bytes)) + 'aA1!') -AsPlainText -Force
New-LocalUser -Name 'nx01' -Password $pw -PasswordNeverExpires -UserMayNotChangePassword -AccountNeverExpires -Description 'NX-01 file drop (sftp inbox only)' | Out-Null
Add-LocalGroupMember -Group 'Users' -Member 'nx01'
Remove-Variable pw, bytes
# voyager: nx01 may only look. inbox: list, create files, read and write the files it made; no delete, no subfolders.
Icacls-Run @($Root, '/grant', 'nx01:(RX)')
Icacls-Run @($Inbox, '/grant', 'nx01:(RD,WD,REA,RA,S)')
Icacls-Run @($Inbox, '/grant', '*S-1-3-0:(OI)(IO)(RD,WD,AD,REA,WEA,RA,WA,S)')   # CREATOR OWNER: on a new file this becomes whoever made it, so nx01 touches only its own files
Icacls-Run @($Inbox, '/grant', '*S-1-3-4:(OI)(CI)(R)')   # OWNER RIGHTS read-only: a file's owner cannot change its ACL

# 4. The key, owned by Administrators; nx01 can read it, never write it
$line = 'restrict,from="' + $SenderAddress + '" ' + $keyText
[IO.File]::WriteAllText($KeyFile, $line + "`r`n", (New-Object Text.UTF8Encoding $false))
Icacls-Run @($KeyFile, '/setowner', 'Administrators')
Icacls-Run @($KeyFile, '/inheritance:r')
Icacls-Run @($KeyFile, '/grant:r', '*S-1-5-18:F', '*S-1-5-32-544:F', 'nx01:R')

# 5. sshd_config on a copy, checked before it goes live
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
if ($LASTEXITCODE -ne 0) { Stop-Here "sshd -t refused the candidate file $candidate; nothing live changed" }
$ctx = "user=delta,host=voyager,addr=$SenderAddress"
$before = (& $SshdExe -T -f $Sshd -C $ctx) -join "`n"
$after = (& $SshdExe -T -f $candidate -C $ctx) -join "`n"
if ($before -ne $after) { Stop-Here "delta's effective sshd settings would change; compare $Sshd and $candidate by hand" }
Write-Host "sshd -t passed and delta's effective settings are identical before and after."

# 6. Go live (asks first)
if (-not (Ask 'Restart sshd now? This drops Hatch (delta) open ssh sessions; do it when Muse has none')) { Write-Host "Not restarted. The candidate file is $candidate; nothing live has changed except the folders, the account and the key file."; exit 0 }
$backup = "$Sshd.bak-$stamp"
Copy-Item -LiteralPath $Sshd -Destination $backup
Copy-Item -LiteralPath $candidate -Destination $Sshd -Force
Restart-Service sshd
Start-Sleep -Seconds 5
if ((Get-Service sshd).Status -ne 'Running') {
    Copy-Item -LiteralPath $backup -Destination $Sshd -Force
    Start-Service sshd
    Stop-Here "sshd did not start with the new file; the old file is back ($backup). Fallback to try by hand: remove the ChrootDirectory line, keep ForceCommand internal-sftp"
}
Write-Host 'sshd is running with the new file.'

# 7. Move the old setup-script folder out of reach (asks first). No user-writable tree is ever walked or re-permissioned in place:
# any signed-in user can write C:\voyager-bootstrap today, so a link, junction or hard link may sit inside it. A rename on the
# same volume touches only the top folder, so there is nothing to race.
if (Test-Path 'C:\voyager-bootstrap') {
    if (Ask 'Move C:\voyager-bootstrap into an administrators-only folder (any signed-in user can write it today)') {
        $bs = 'C:\voyager-bootstrap'
        if ((Get-Item -LiteralPath $bs -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { Stop-Here "$bs is itself a link or junction; look at it by hand" }
        $quar = 'C:\ProgramData\voyager-quarantine'
        if (-not (Test-Path -LiteralPath $quar)) {
            New-Item -ItemType Directory -Path $quar | Out-Null
            Icacls-Run @($quar, '/setowner', 'Administrators')
            Icacls-Run @($quar, '/inheritance:r')
            Icacls-Run @($quar, '/grant:r', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F')
        }
        # the quarantine folder must be admin-only before anything goes in: read its ACL back and refuse on any other entry
        $acl = Get-Acl -LiteralPath $quar
        $extra = @($acl.Access | Where-Object { $_.IdentityReference.Value -notin @('NT AUTHORITY\SYSTEM', 'BUILTIN\Administrators') })
        if ($extra.Count -gt 0 -or $acl.Owner -ne 'BUILTIN\Administrators') { Stop-Here "$quar is not administrators-only (owner $($acl.Owner), extra: $($extra.IdentityReference -join ', ')); fix it by hand and run again" }
        $dest = Join-Path $quar "voyager-bootstrap-$stamp"
        Move-Item -LiteralPath $bs -Destination $dest -ErrorAction Stop
        if (Test-Path -LiteralPath $bs) { Stop-Here "$bs is still there after the move" }
        Write-Host "$bs was moved to $dest. The folder itself is administrators-only, but its contents keep their old permissions, and Windows lets a user who already knows an exact file path open it without listing the folders above it. So this is NOT a lock: treat everything in it as untrusted, run nothing from it, and delete it when nothing needs it." -ForegroundColor Yellow
    }
}

# 8. What NX-01 pins, and what must now hold
Write-Host ''
Write-Host 'Host key fingerprint for NX-01 to pin (give this line to the hub; NX-01 runs voyagerpin with it):'
& $Keygen -l -E sha256 -f 'C:\ProgramData\ssh\ssh_host_ed25519_key.pub'
Write-Host ''
Write-Host 'Must hold now:'
Write-Host '  - from NX-01, ssh nx01@100.68.80.71 hostname FAILS (no command, no shell)'
Write-Host '  - from NX-01, sftp put works only into /inbox; get of anything outside it fails'
Write-Host '  - delta (Hatch) logs in as before'
Write-Host "  - old config kept at $backup; remove the candidate file $candidate when satisfied"
Write-Host '  - still to do by hand if you want it: C:\tmp and C:\OneDriveTemp are writable by any user; lock them when nothing relies on them'
