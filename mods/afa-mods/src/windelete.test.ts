import { describe, expect, test } from 'claude-code/testing'

import { classify, hostRmSegment } from './lib'

// Issue 136: `rm -rf "$S"` was held, then the same delete sent as `powershell.exe ... Remove-Item -LiteralPath $s -Recurse -Force` ran.
// A recursive delete through powershell, pwsh or cmd is held under the rule rm -rf uses: a variable, a pattern, a relative word or a path the
// check cannot read holds; a path written out in full inside a Windows Temp folder passes.
describe('recursive delete through PowerShell or cmd', () => {
  const kinds = (c: string) => classify(c).map(h => h.kind)

  test('holds Remove-Item -Recurse with a variable target, however it is wrapped', () => {
    for (const c of [
      'powershell.exe -NoProfile -Command "Remove-Item -LiteralPath $s -Recurse -Force"',
      "powershell.exe -Command 'Remove-Item -LiteralPath $s -Recurse -Force'",
      'pwsh -c "Remove-Item -Path $d -Recurse"',
      'timeout 60 powershell.exe -Command "Remove-Item -LiteralPath $s -Recurse -Force"',
      '/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -Command "Remove-Item $s -Recurse"',
      'powershell.exe -Command "remove-item $s -rec -force"',
    ]) expect(kinds(c), c).toEqual(['rm -rf'])
  })

  test('holds the aliases and the cmd forms', () => {
    for (const c of [
      'powershell.exe -Command "ri $s -Recurse"',
      'powershell.exe -Command "rm -r $s"',
      'powershell.exe -Command "rmdir $s -Recurse"',
      'powershell.exe -Command "del $s -Recurse -Force"',
      'cmd.exe /c rd /s /q $s',
      'cmd.exe /c "rmdir /s /q $s"',
      'cmd /c del /s /q $f',
      'cmd.exe /c rd /s /q %TEMP%\\foo',
    ]) expect(kinds(c), c).toEqual(['rm -rf'])
  })

  test('holds [System.IO.Directory]::Delete(path, $true) with a variable target', () => {
    expect(kinds("powershell.exe -Command '[System.IO.Directory]::Delete($p, $true)'")).toEqual(['rm -rf'])
    expect(kinds("pwsh -Command '[IO.Directory]::Delete(\"C:/Users/x/Documents\", $true)'")).toEqual(['rm -rf'])
  })

  test('holds a glob, a relative word, a path outside Temp, a path with .., and a delete with no target', () => {
    for (const c of [
      'powershell.exe -Command "Remove-Item C:\\Users\\x\\AppData\\Local\\Temp\\* -Recurse"',
      'powershell.exe -Command "Remove-Item build -Recurse"',
      'powershell.exe -Command "Remove-Item -LiteralPath \'C:\\Users\\x\\Documents\' -Recurse -Force"',
      'powershell.exe -Command "Remove-Item -LiteralPath \'C:\\Users\\x\\AppData\\Local\\Temp\\..\\Documents\' -Recurse"',
      'powershell.exe -Command "Remove-Item -LiteralPath \'C:\\Users\\x\\AppData\\Local\\Temp\' -Recurse"',
      'powershell.exe -Command "Get-ChildItem C:\\x | Remove-Item -Recurse -Force"',
      'powershell.exe -Command "Remove-Item -LiteralPath \'C:\\Temp\\a\' -Recurse -Include *.log"',
    ]) expect(kinds(c), c).toEqual(['rm -rf'])
  })

  test('holds a path with backslashes that bash would strip (unquoted)', () => {
    expect(kinds('cmd.exe /c rd /s /q C:\\Windows\\Temp\\job1')).toEqual(['rm -rf'])
  })

  test('passes a literal absolute path in a Windows Temp folder', () => {
    for (const c of [
      'powershell.exe -Command "Remove-Item -LiteralPath \'C:\\Users\\x\\AppData\\Local\\Temp\\unity-scratch\' -Recurse -Force"',
      'powershell.exe -Command "Remove-Item -LiteralPath C:/Users/x/AppData/Local/Temp/unity-scratch -Recurse -Force -ErrorAction SilentlyContinue"',
      'cmd.exe /c "rd /s /q C:\\Windows\\Temp\\job1"',
      "powershell.exe -Command '[System.IO.Directory]::Delete(\"C:/Users/x/AppData/Local/Temp/p\", $true)'",
    ]) expect(kinds(c), c).toEqual([])
  })

  test('passes what is not a recursive delete, and text that only mentions one', () => {
    for (const c of [
      'powershell.exe -Command "Remove-Item C:\\x\\file.txt"',
      'powershell.exe -Command "Get-ChildItem C:\\x"',
      'echo "powershell.exe Remove-Item -Recurse $s"',
      'grep -n "Remove-Item -Recurse" notes.md',
      'git commit -m "hold Remove-Item -Recurse"',
      'powershell.exe -Command "Get-Date"',
    ]) expect(kinds(c), c).toEqual([])
  })

  test('the hold names its targets, and an unwatched lane is refused with a reason', () => {
    const [h] = classify('powershell.exe -Command "Remove-Item -LiteralPath $s -Recurse -Force"')
    expect(h.windows).toEqual(['$s'])
    const v = hostRmSegment(h)
    expect('reason' in v && v.reason).toContain('PowerShell or cmd')
  })

  test('still sees an rm -rf in the same line', () => {
    expect(kinds('rm -rf $s; powershell.exe -Command "Remove-Item $s -Recurse"')).toEqual(['rm -rf', 'rm -rf'])
  })
})

// Blind review of the first version (29 Nov): ten ways the net let a recursive delete through, each fixed here with its own case.
describe('recursive delete through PowerShell or cmd: review blockers', () => {
  const kinds = (c: string) => classify(c).map(h => h.kind)
  const held = (cs: string[]) => { for (const c of cs) expect(kinds(c), c).toEqual(['rm -rf']) }

  test('1. a single quote is not a quote in cmd text: a spaced target is held', () => {
    held([
      `cmd.exe /c "rd /s /q 'C:\\Windows\\Temp\\x \\Users\\me\\project x'"`,
    ])
  })

  test('2. a last part Windows trims to nothing is held', () => {
    held([
      'cmd.exe /c "rd /s /q C:\\Windows\\Temp\\..."',
      'cmd.exe /c "rd /s /q C:\\Windows\\Temp\\ "',
      'cmd.exe /c "rd /s /q C:\\Windows\\Temp\\a."',
      `powershell.exe -Command "Remove-Item -LiteralPath 'C:\\Windows\\Temp\\ ' -Recurse"`,
    ])
  })

  test('3. a quoted delete word still counts', () => {
    held([
      `powershell.exe -Command "Remove-Item" -LiteralPath '$s' -Recurse -Force`,
      'cmd.exe /c "rd" /s /q %X%',
      'powershell.exe -Command "& \\"Remove-Item\\" $s -Recurse"',
      'powershell.exe -Command "& ri $s -Recurse"',
    ])
  })

  test('4. a delete word glued to a separator is found', () => {
    held([
      'powershell.exe -Command "C:\\;Remove-Item $s -Recurse"',
      'powershell.exe -Command "&{Remove-Item $s -Recurse}"',
      'powershell.exe -Command "(Remove-Item $s -Recurse)"',
      'powershell.exe -Command "gci C:\\x|Remove-Item -Recurse -Force"',
      'cmd.exe /c "cd /d C:\\x&&rd /s /q build"',
    ])
  })

  test('5. cmd switches joined together are recursive too', () => {
    held([
      'cmd.exe /c "rd /s/q x"',
      'cmd.exe /c "rmdir /S/Q %USERPROFILE%\\p"',
      'cmd.exe /c "del /f/s/q %X%"',
      'cmd.exe /c "rd/s/q x"',
    ])
  })

  test('6. every shape of Directory.Delete with a second argument holds unless it is a quoted literal and $true', () => {
    held([
      `powershell.exe -Command "[System.IO.Directory]::Delete('C:\\x', \\$true)"`,
      `powershell.exe -Command '[System.IO.Directory]::Delete((Get-Location), $true)'`,
      `powershell.exe -Command '[System.IO.Directory]::Delete("C:/Users/x/Documents", 1)'`,
      `powershell.exe -Command '[System.IO.Directory]::Delete("C:/x/y", $recurse)'`,
    ])
    expect(kinds(`powershell.exe -Command "[System.IO.Directory]::Delete(\\"C:/Users/x/AppData/Local/Temp/p\\", \\$true)"`)).toEqual([])
    expect(kinds(`powershell.exe -Command '[System.IO.Directory]::Delete("C:/x/file")'`)).toEqual([])
  })

  test('7. launchers outside the old prefix list are seen through', () => {
    held([
      'env FOO=1 powershell.exe -Command "Remove-Item $s -Recurse"',
      'timeout -k 5 60 powershell.exe -Command "Remove-Item $s -Recurse"',
      'nice -n 5 pwsh -Command "Remove-Item $s -Recurse"',
      'exec cmd.exe /c "rd /s /q $s"',
      'setsid powershell.exe -Command "Remove-Item $s -Recurse"',
      'stdbuf -oL powershell.exe -Command "Remove-Item $s -Recurse"',
      '"/mnt/c/Program Files/PowerShell/7/pwsh.exe" -Command "Remove-Item $s -Recurse"',
    ])
    expect(kinds('echo powershell.exe Remove-Item -Recurse $s')).toEqual([])
  })

  test('8. a command the check cannot read is held', () => {
    const enc = (s: string) => btoa([...s].map(ch => String.fromCharCode(ch.charCodeAt(0) & 255, ch.charCodeAt(0) >> 8)).join(''))
    held([
      `powershell.exe -EncodedCommand ${enc('Remove-Item $s -Recurse')}`,
      `pwsh -enc ${enc('Remove-Item C:\\x -Recurse')}`,
      'powershell.exe -ec not-base64!!',
      'powershell.exe -Command - <<\'EOF\'\nRemove-Item $s -Recurse\nEOF',
      'powershell.exe -c -',
    ])
    expect(kinds(`powershell.exe -EncodedCommand ${enc('Get-Date')}`)).toEqual([])
    expect(kinds(`powershell.exe -EncodedCommand ${enc("Remove-Item -LiteralPath 'C:\\Users\\x\\AppData\\Local\\Temp\\p' -Recurse")}`)).toEqual([])
  })
})

// Second blind review (29 Nov) and the plugin's automated security review: more ways past the net, each held.
describe('recursive delete through PowerShell or cmd: second review', () => {
  const kinds = (c: string) => classify(c).map(h => h.kind)
  const held = (cs: string[]) => { for (const c of cs) expect(kinds(c), c).toEqual(['rm -rf']) }
  const enc = (s: string) => btoa([...s].map(ch => String.fromCharCode(ch.charCodeAt(0) & 255, ch.charCodeAt(0) >> 8)).join(''))

  test('an encoded or stdin command is held under either shell, at any depth, with the option quoted or not', () => {
    const e = enc('Remove-Item C:\\Users\\me -Recurse')
    held([
      `cmd.exe /c powershell -EncodedCommand ${e}`,
      `powershell.exe -Command "pwsh -enc ${e}"`,
      'cmd.exe /c "type C:\\x.ps1 | powershell -Command -"',
      "pwsh -File -",
      "powershell.exe -",
      "pwsh -NoProfile -",
      `powershell.exe "-EncodedCommand" ${e}`,
      "powershell.exe -Command '-' < /mnt/c/x.ps1",
      "powershell.exe -NoProfile -File - <<'EOF'\nRemove-Item -Recurse -Force C:\\Users\\me\nEOF",
      'cmd.exe',
      'cmd.exe < /mnt/c/x.cmd',
    ])
    expect(kinds('pwsh --version')).toEqual([])
    expect(kinds('cmd.exe /?')).toEqual([])
  })

  test('a splat hides the flags: held', () => {
    held([
      `powershell.exe -Command '$p=@{Recurse=$true}; Remove-Item C:\\Users\\me -Force @p'`,
      `powershell.exe -Command '$p=@{LiteralPath="C:\\Users\\me";Recurse=$true}; Remove-Item @p'`,
    ])
  })

  test('DirectoryInfo.Delete($true) is held', () => {
    held([
      `powershell.exe -Command "(Get-Item 'C:\\Users\\me').Delete(\\$true)"`,
      `powershell.exe -Command '([IO.DirectoryInfo]"C:\\Users\\me").Delete($true)'`,
    ])
    expect(kinds(`powershell.exe -Command '(Get-Item "C:\\x\\f.txt").Delete()'`)).toEqual([])
  })

  test('other spellings of the same word and flag are held', () => {
    held([
      'powershell.exe -Command "Remove-Item \u2013Recurse \u2013Force C:\\Users\\me"',
      'powershell.exe -Command "Remove-Item \u2014Recurse C:\\Users\\me"',
      'powershell.exe -Command "Microsoft.PowerShell.Management\\Remove-Item -Recurse -Force C:\\Users\\me"',
      "powershell.exe -Command 'Rem`ove-Item -Recurse -Force C:\\Users\\me'",
      'cmd.exe /c "r^d /s /q C:\\Users\\me"',
      `cmd.exe /c "powershell -Command 'Remove-Item C:\\Users\\me -Recurse'"`,
    ])
  })

  test('text nested too deep to read is held, not passed', () => {
    held([
      `powershell.exe -c "pwsh -c 'pwsh -c \\"pwsh -c ''Remove-Item -Recurse -Force C:\\Users\\me''\\"'"`,
    ])
  })

  test('xargs, doas, watch and flock launch a shell too', () => {
    held([
      'xargs -I{} powershell.exe -Command "Remove-Item -LiteralPath $s -Recurse -Force"',
      'doas pwsh -Command "Remove-Item $s -Recurse"',
      'flock /tmp/l powershell.exe -Command "Remove-Item $s -Recurse"',
    ])
  })
})

// 30 Nov (band-tracks lane): `timeout 30 grep -n -i "cmd.exe" routes.md` was held as a recursive delete through cmd. Behind a wrapper every quoted word is read as
// a command line (fail closed), so the search word "cmd.exe" was judged on its own as a cmd launch with no command. A search or print command behind
// timeout, nohup or time takes its quoted words as text. A cmd or PowerShell that is really run behind the same wrappers is still held.
describe('recursive delete through PowerShell or cmd: a quoted word given to a text command is data', () => {
  const kinds = (c: string) => classify(c).map(h => h.kind)

  test('a search or print behind timeout, nohup or time is not a launch of the word it names', () => {
    for (const c of [
      'timeout 30 grep -n -i "cmd.exe" /home/turtle_wolfe/repos/hub/routes.md',
      "timeout 30 grep -n -i 'cmd.exe' routes.md",
      'timeout -k 5 30 grep -n "powershell.exe" routes.md',
      'timeout --kill-after=5 --signal=KILL 30 grep -c "pwsh" routes.md',
      'timeout 30s egrep "cmd.exe|powershell" routes.md',
      'nohup grep -n "cmd.exe" routes.md',
      'time grep -n "cmd.exe" routes.md',
      'timeout 30 echo "cmd.exe /c rmdir /s /q C:\\Users\\x"',
      'timeout 30 cat "cmd.exe.log"',
      'nohup timeout 30 grep -n "cmd.exe" routes.md',
    ]) expect(kinds(c), c).toEqual([])
  })

  test('a cmd or PowerShell delete behind the same wrappers is still held', () => {
    for (const c of [
      'timeout 30 cmd.exe /c rmdir /s /q C:\\Users\\x\\Foo',
      'timeout 30 cmd.exe /c "rmdir /s /q $s"',
      'nohup timeout 30 powershell.exe -Command "Remove-Item -LiteralPath $s -Recurse -Force"',
      'timeout 30 sh -c "cmd.exe /c rd /s /q $s"',
      'timeout 30 bash -c \'powershell.exe -Command "Remove-Item $s -Recurse"\'',
      'timeout 30 xargs -I{} cmd.exe /c rd /s /q {}',
      'timeout 30 sed -e "s/a/b/" routes.md; timeout 30 cmd.exe /c rd /s /q $s',
      'timeout 30 grep -n x routes.md | xargs -I{} cmd.exe /c rd /s /q {}',
    ]) expect(kinds(c), c).toEqual(['rm -rf'])
  })

  test('a wrapper whose command this reading cannot name keeps the old, fail-closed reading', () => {
    for (const c of [
      'timeout 30 "cmd.exe" /c rd /s /q $s',
      'timeout 30 env cmd.exe /c rd /s /q $s',
    ]) expect(kinds(c).includes('rm -rf'), c).toBe(true)
  })
})

// 23 Dec 2026: `cat <files>; command -v clip.exe powershell.exe` was held as rm -rf through PowerShell. `command -v` and `-V` only print
// where a word is; nothing is run. A shell that IS run beside one, or from what one printed, still holds.
describe('command -v only looks a shell up', () => {
  const kinds = (c: string) => classify(c).map(h => h.kind)

  test('looking PowerShell or cmd up is not a delete', () => {
    for (const c of [
      'cat a.txt b.txt; command -v clip.exe powershell.exe',
      'command -v clip.exe powershell.exe',
      'command -v powershell.exe',
      'command -V pwsh',
      'command -pv cmd.exe powershell.exe',
      'command -p -v clip.exe cmd.exe',
      'timeout 5 command -v powershell.exe cmd.exe',
      'command -v powershell.exe >/dev/null 2>&1 || echo none',
      'command -v clip.exe powershell.exe | head -5',
    ]) expect(kinds(c), c).toEqual([])
  })

  test('command without -v still runs the shell, and holds', () => {
    for (const c of [
      'command powershell.exe -Command "Remove-Item $s -Recurse"',
      'command -p cmd.exe /c rd /s /q $s',
      'command -- powershell.exe -Command "Remove-Item $s -Recurse"',
      'command cmd.exe /c rd /s /q -v',
      'command -v powershell.exe; powershell.exe -Command "Remove-Item $s -Recurse"',
      'command -v powershell.exe && cmd.exe /c rd /s /q $s',
      'command -v powershell.exe | xargs -I{} {} -Command "Remove-Item $s -Recurse"',
      'command -v powershell.exe & powershell.exe -Command "Remove-Item $s -Recurse"',
      'command -v powershell.exe\ncmd.exe /c rd /s /q $s',
      'command -v powershell.exe 2>&1 || cmd.exe /c rd /s /q $s',
    ]) expect(kinds(c).includes('rm -rf'), c).toBe(true)
  })

  // Before this change such a line was held only because the lookup itself read as a launch. It must stay held.
  test('a shell run from what command -v printed holds as before', () => {
    for (const c of [
      '$(command -v powershell.exe) -Command "Remove-Item $s -Recurse"',
      '"$(command -v powershell.exe)" -Command "Remove-Item $s -Recurse"',
      '`command -v powershell.exe` -Command "Remove-Item $s -Recurse"',
      'PS=$(command -v powershell.exe); "$PS" -Command "Remove-Item $s -Recurse"',
      'bash -c "command -v powershell.exe; powershell.exe -Command \'Remove-Item $s -Recurse\'"',
      'bash -c "command -v powershell.exe" | xargs -I{} {} -Command "Remove-Item $s -Recurse"',
      '(command -v powershell.exe) | xargs -I{} {} -Command "Remove-Item $s -Recurse"',
      'command -v powershell.exe | head -1 | xargs -I{} {} -Command "Remove-Item $s -Recurse"',
      '{ command -v powershell.exe; } | xargs -I{} {} -Command "Remove-Item $s -Recurse"',
      // the splitter does not know comments, so a quote in one glues the next line onto the lookup
      'command -v powershell.exe # don\'t\npowershell.exe -Command "Remove-Item $s -Recurse" #\'',
      // `$_` is the last word of the command before, and a variable as the command word can be the shell just looked up
      'command -v powershell.exe; $_ -Command "Remove-Item $s -Recurse"',
      'command -v powershell.exe; "${_}" -Command "Remove-Item $s -Recurse"',
      'command -v powershell.exe && eval "$_ -c x"',
      'command -v powershell.exe; $PS -Command "Remove-Item $s -Recurse"',
      'read PS < <(command -v powershell.exe); "$PS" -Command "Remove-Item $s -Recurse"',
    ]) expect(kinds(c).includes('rm -rf'), c).toBe(true)
  })

  // Fresh reader, 23 Dec 2026: each of these really started a stand-in PowerShell with the delete, and the first draft let them run.
  const del = '-Command "Remove-Item C:/work -Recurse -Force"'
  const bare = '-Command Remove-Item C:/work -Recurse -Force'
  const look = 'command -v powershell.exe'

  test('a variable, function or alias beside a lookup still holds', () => {
    for (const c of [
      `PS=powershell.exe; ${look} && env "$PS" ${del}`,
      `PS=powershell.exe; ${look} && timeout 60 "$PS" ${del}`,
      `PS=powershell.exe; ${look} && nohup "$PS" ${del}`,
      `PS=powershell.exe; ${look} && X=1 "$PS" ${del}`,
      `PS=powershell.exe\n${look} || exit 1\ntimeout 60 "$PS" ${del}`,
      `${look}; bash -c 'env "$0" "$@"' powershell.exe ${del}`,
      `command() { env "\${@:2}"; }; ${look} ${bare}`,
      `function command { shift; env "$@"; }\n${look} ${bare}`,
      `shopt -s expand_aliases\nalias command='env -u'\n${look} ${bare}`,
      `shopt -s expand_aliases\nalias command=env\n${look} ${bare}`,
    ]) expect(kinds(c).includes('rm -rf'), c).toBe(true)
  })

  // The exception is for lines made only of lookups and programs that run nothing, so a shell named in a way the check cannot read holds.
  test('a shell named by a wildcard, braces, a backslash or find -exec still holds', () => {
    for (const c of [
      `${look} && /tmp/bin/powershell.ex? ${del}`,
      `${look} && /tmp/bin/powershel*.exe ${del}`,
      `${look} && timeout 60 /tmp/bin/p[o]wershell.exe ${del}`,
      `${look}; powershell.{exe,} ${del}`,
      `${look}; power\\shell.exe ${del}`,
      `${look}; find . -maxdepth 0 -exec powershell.exe ${del} \\;`,
      `${look}; cat a.txt; (/tmp/bin/powershell.ex? ${del})`,
    ]) expect(kinds(c).includes('rm -rf'), c).toBe(true)
  })

  test('a lookup beside plain reading commands is still let through', () => {
    for (const c of [
      'cat *.txt; command -v clip.exe powershell.exe',
      'cd /tmp && ls -la | grep clip; command -v powershell.exe',
      'uname -a; which clip.exe; command -v powershell.exe || echo none',
    ]) expect(kinds(c), c).toEqual([])
  })
})

// 26 Dec: a Python heredoc piped into our own output masker was held as a delete, because the Python variable `cmd` was read as cmd.exe.
describe('a Python heredoc piped into the secret masker', () => {
  const kinds = (c: string) => classify(c).map(h => h.kind)
  const body = 'import json\ncmd = r["input"].get("command") or json.dumps(r["input"])\nprint(cmd[:600])\nEOF'
  const mask = 'python3 -I /home/x/.claude/scripts/secret_scrubber.py --filter'
  const heredoc = (tail: string, lead = 'cd /home/x/cases && python3 -I -') => `${lead} <<'EOF' ${tail}\n${body}`

  test('is let through: the body is Python and the masker only reads its output', () => {
    for (const c of [
      heredoc(`| ${mask}`),
      heredoc(`2>&1 | ${mask} | head -20`),
      heredoc('| python3 ~/.claude/scripts/secret_scrubber.py --filter'),
    ]) expect(kinds(c), c).toEqual([])
  })

  test('is still held when anything after it could run the text', () => {
    for (const c of [
      heredoc(`| ${mask} | bash`),
      heredoc('| python3 -I /tmp/secret_scrubber.py --filter'),
      heredoc('| python3 -I ./.claude/scripts/secret_scrubber.py --filter'),
      heredoc('| python3 -I /home/x/.claude/scripts/secret_scrubber.py'),
      heredoc('| python3 -I /home/../.claude/scripts/secret_scrubber.py --filter'),
      heredoc(`| ${mask}`, 'bash'),
    ]) expect(kinds(c).includes('rm -rf'), c).toBe(true)
  })

  test('a real delete beside it is still held', () => {
    for (const c of [
      `${heredoc(`| ${mask}`)}\nrm -rf /home/x/project`,
      `${heredoc(`| ${mask}`)}\ncmd.exe /c rd /s /q $s`,
    ]) expect(kinds(c), c).toEqual(['rm -rf'])
  })
})
