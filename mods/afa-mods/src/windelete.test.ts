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
