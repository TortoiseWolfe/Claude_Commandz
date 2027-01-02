#!/usr/bin/env bash
# clip_put.sh "<text>": put the text on the Windows clipboard and read it back; the output says only whether the read-back matched.
#
#   clip_put.sh "step text"        prints  CLIPBOARD OK <first 40 characters>  and exits 0
#   printf %s "text" | clip_put.sh  the same, with the text on standard input (no argument)
#
# What a caller may do and say (Jonathan, 16 Dec 2026): any command, key, URL or text he needs to run or paste goes on his clipboard every time with this
# script, as one line with wrapped lines joined and no line break inside a command; say "on your clipboard" only after the read-back matches; a failed copy
# is said in one line and the text is still given as one line in its own fenced block; any question for him goes on its own line at the very bottom of the
# reply, starting "Question:".
# Both outcomes print one line on standard error that says this (standard output is unchanged: the OK line, or nothing).
# Exits 1 for no text, 2 when the clipboard does not hold exactly the text afterwards, 3 when PowerShell cannot be reached.
# Why a script: under the wall lock the sandbox closes the bridge to Windows (clip.exe fails with "UtilBindVsockAnyPort: socket failed"), so a hub
# step to the owner's clipboard has to run outside it. install_wall_lock.py lists this script in its excluded commands, by name and by full path;
# ~/.claude/scripts is tamper-guarded, so a session cannot swap it. The text is never put in a command line or evaluated: it goes to PowerShell as
# base64 on standard input, so quotes, newlines and non-English letters arrive unchanged, and the read-back is compared byte for byte.
# This script runs outside the sandbox, so it trusts nothing from the caller's environment: PowerShell is called by its absolute path and PATH is fixed. There is no
# override variable (a security review of the first version found one); the tests run a copy of this file with the PS= line below swapped for a stand-in.
set -u
PATH=/usr/bin:/bin
LC_ALL=C.UTF-8
export PATH LC_ALL
PS=/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe

# Refuse to run from a lane: only the hub may put things on the clipboard.
if [ -n "${AFA_LANE:-}" ] && [ "$AFA_LANE" = "1" ]; then
    echo "clip_put.sh: only the hub puts things on the clipboard; lanes must not call clip_put.sh" >&2
    exit 4
fi
case "$PWD" in
    */.claude/state/lanes/*)
        echo "clip_put.sh: only the hub puts things on the clipboard; lanes must not call clip_put.sh" >&2
        exit 4
        ;;
    */.worktrees/*-lane-*|*/.worktrees/*-lane)
        echo "clip_put.sh: only the hub puts things on the clipboard; lanes must not call clip_put.sh" >&2
        exit 4
        ;;
esac

if [ "$#" -gt 1 ]; then
    echo "clip_put.sh: give the text as ONE argument (quote it)" >&2
    exit 1
fi
if [ "$#" -eq 1 ]; then
    text="$1"
else
    text="$(cat; printf x)"
    text="${text%x}"
fi
if [ -z "$text" ]; then
    echo "clip_put.sh: no text" >&2
    exit 1
fi
want="$(printf '%s' "$text" | base64 -w0)"
# Set, then read back; the script prints the clipboard's UTF-8 text as base64 on its one line of output.
got="$(printf '%s' "$want" | "$PS" -NoProfile -NonInteractive -Command '
$b = [Console]::In.ReadToEnd().Trim()
$t = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b))
Set-Clipboard -Value $t
$r = Get-Clipboard -Raw
if ($null -eq $r) { $r = "" }
[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($r))
' 2>/dev/null | tr -d '\r\n ')" || {
    echo "clip_put.sh: copy failed, PowerShell could not be reached; say the copy failed in one line, do not say it is on your clipboard; give the text as one line (wrapped lines joined) in its own fenced block" >&2
    exit 3
}
if [ -z "$got" ] && [ -n "$want" ]; then
    echo "clip_put.sh: copy failed, PowerShell gave no answer; say the copy failed in one line, do not say it is on your clipboard; give the text as one line (wrapped lines joined) in its own fenced block" >&2
    exit 3
fi
if [ "$got" != "$want" ]; then
    echo "clip_put.sh: copy failed, the clipboard does not hold the text after setting it; say the copy failed in one line, do not say it is on your clipboard; give the text as one line (wrapped lines joined) in its own fenced block" >&2
    exit 2
fi
head40="$(printf '%s' "$text" | tr '\r\n\t' '   ')"
head40="${head40:0:40}"
echo "clip_put.sh: the read-back matched, so you may say it is on your clipboard (only after a match like this); any command, key, URL or text he runs or pastes goes on his clipboard every time, as one line with wrapped lines joined, and any question goes on its own line at the very bottom starting Question:" >&2
echo "CLIPBOARD OK $head40"
