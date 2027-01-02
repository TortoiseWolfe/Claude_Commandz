// Issue 803. Jonathan's yes (2 Jan): a lane may delete its own temporary folders without asking. The first half of this file is what must
// STILL ask (these passed before the change and pass after it); the second half is the change.
import { describe, expect, mock, test } from 'claude-code/testing'

const HOME = '/home/t'
const HAND = `${HOME}/handoff/x`
const MADE = '/var/tmp/job-803.a1b2c3'
const MAKE = 'mktemp -d /var/tmp/job-803.XXXXXX'

const answer = (e: any, label: string) => ({ result: { answers: { [e.questions[0].question]: label } }, text: label })

type Opts = {
  vars?: Record<string, string>
  exists?: string[] // folders already there when the session starts
  links?: Record<string, string> // path -> where the link points
  prints?: string[] // what a mktemp command prints; each is a folder that exists afterwards (default: MADE)
}

// A small stand-in for the machine: which folders exist (each with its own inode), which paths are links.
const box = (on: any, opts: Opts = {}) => {
  mock.env(on, { HOME, ...opts.vars })
  mock.clock(on, { now: Date.parse('2027-01-02T12:00:00Z') })
  let ino = 100
  const dirs = new Map<string, number>([['/tmp', 1], ['/var/tmp', 2]])
  for (const d of opts.exists ?? []) dirs.set(d, (ino += 1))
  const links = opts.links ?? {}
  const seen = { asked: 0, ran: [] as string[] }
  const real = (path: string) => {
    let p = path.replace(/\/+$/, '') || '/'
    for (const [from, to] of Object.entries(links)) if (p === from || p.startsWith(`${from}/`)) p = to + p.slice(from.length)
    return p
  }
  on('process.run', (_$: any, e: any) => {
    const ok = (stdout: string) => ({ value: { exitCode: 0, stdout, stderr: '' } })
    const no = { value: { exitCode: 1, stdout: '', stderr: 'no' } }
    const path: string = e.argv.at(-1)
    if (e.argv[0] === 'realpath') return ok(`${real(path)}\n`)
    if (e.argv[0] === 'stat') {
      if (path in links) return ok('symbolic link:9:9\n')
      return dirs.has(path) ? ok(`directory:1:${dirs.get(path)}\n`) : no
    }
    if (e.argv[0] === 'ls') return ok([...dirs.keys()].filter(d => d.startsWith(`${path}/`)).map(d => d.slice(path.length + 1)).join('\n'))
    return no
  })
  on('fs.exists', ($: any, e: any) => ({ value: dirs.has(e.path) }))
  on('fs.read', () => ({ value: '' }))
  on('fs.write', () => ({ value: undefined }))
  on('fs.stat', () => ({ value: { kind: 'directory', size: 0, mtimeMs: 0, isLink: false } }))
  on('fs.list', () => ({ value: [] }))
  on('session.surfaces', () => ({ value: ['terminal'] }))
  on('tool.call', { tool: 'AskUserQuestion' }, ($: any, e: any) => {
    seen.asked += 1
    return answer(e, 'Hold, ask me again')
  })
  on('tool.call', { tool: 'Bash' }, ($: any, e: any) => {
    seen.ran.push(e.command)
    for (const m of e.command.matchAll(/\bmkdir (?:-\S+ )*(\/[^\s;&|]+)/g)) if (!dirs.has(m[1])) dirs.set(m[1], (ino += 1))
    const printed = /\bmktemp\b/.test(e.command) ? (opts.prints ?? [MADE]) : []
    for (const p of printed) if (!dirs.has(p)) dirs.set(p, (ino += 1))
    const stdout = printed.join('\n')
    return { result: { stdout, stderr: '', interrupted: false }, text: stdout }
  })
  return {
    seen,
    dirs,
    remake: (d: string) => dirs.set(d, (ino += 1)),
    // runs each command in turn; true when the LAST one was stopped to ask (or refused)
    held: async ($: any, ...commands: string[]) => {
      for (const command of commands.slice(0, -1)) await $.tool.call({ tool: 'Bash', command })
      const before = seen.asked
      const r: any = await $.tool.call({ tool: 'Bash', command: commands.at(-1) })
      return seen.asked > before || Boolean(r.deny)
    },
  }
}

describe('issue 803: still asks', () => {
  const ALWAYS: [string, string[]][] = [
    ['an empty variable', [MAKE, 'P=; rm -rf $P']],
    ['an unset variable', [MAKE, 'rm -rf $NOPE/build']],
    ['a pattern inside a made folder', [MAKE, `rm -rf ${MADE}/*`]],
    ['the home folder', [MAKE, `rm -rf ${HOME}/x`]],
    ['a repo', [MAKE, `rm -rf ${HOME}/repos/ScriptHammer`]],
    ['a Windows folder', [MAKE, 'rm -rf /mnt/c/Users/x/Documents']],
    ['a Windows delete through PowerShell', [MAKE, `powershell.exe -Command "Remove-Item -LiteralPath 'C:\\Users\\x' -Recurse -Force"`]],
    ['a /var/tmp folder nobody here made', ['rm -rf /var/tmp/somebody-else']],
    ['/var/tmp itself', [MAKE, 'rm -rf /var/tmp']],
    ['a made folder together with a repo', [MAKE, `rm -rf ${MADE} ${HOME}/repos/ScriptHammer`]],
    ['a path that climbs out of a made folder', [MAKE, `rm -rf ${MADE}/../other`]],
    ['a neighbour whose name starts the same', [MAKE, `rm -rf ${MADE}-2`]],
    ['a delete on another machine', [MAKE, `ssh box "rm -rf ${MADE}"`]],
    ['a delete sent to another machine in a heredoc', [MAKE, `ssh box bash <<'EOF'\nrm -rf ${MADE}\nEOF`]],
    ['a delete inside docker run', [MAKE, `docker run --rm --cpus 1 -v ${MADE}:/w alpine sh -c 'rm -rf /w/x'`]],
    ['a variable holding a made folder', [MAKE, `D=$OTHER; rm -rf "$D"`]],
    ['a folder made with mkdir, which does not prove who made it', [`mkdir /var/tmp/plain`, `rm -rf /var/tmp/plain`]],
    ['xargs running rm', ['find . -name x | xargs -I{} sh -c "rm -rf {}"']],
    ['env running a shell that deletes', [`env A=1 sh -c "rm -rf ${HOME}/x"`]],
    ['docker exec running a shell that deletes', ['docker exec box sh -c "rm -rf /data"']],
    ['a search whose output is run by a shell', ['xargs grep -h "rm -rf /home/t" f | sh']],
    ['a heredoc fed to a shell', [`bash <<'EOF'; echo ok\nrm -rf ${HOME}/x\nEOF`]],
    ['a Python heredoc piped to a shell', [`python3 - <<'EOF' | bash\nrm -rf ${HOME}/x\nEOF`]],
    ['a real delete after a Python heredoc', [`python3 - <<'EOF'; rm -rf ${HOME}/x\nprint(1)\nEOF`]],
    ['a real delete under a Python heredoc', [`python3 - <<'EOF' && echo ok\nprint(1)\nEOF\nrm -rf ${HOME}/x`]],
  ]
  for (const [what, commands] of ALWAYS) {
    test(what, async ($, on) => {
      const { held } = box(on)
      expect(await held($, ...commands)).toBe(true)
    })
  }
  test('a printed path that was already there', async ($, on) => {
    const { held } = box(on, { exists: [MADE] })
    expect(await held($, MAKE, `rm -rf ${MADE}`)).toBe(true)
  })
  test('a mktemp whose path was never printed', async ($, on) => {
    const { held, dirs } = box(on, { prints: [] })
    await held($, 'D=$(mktemp -d /var/tmp/job-803.XXXXXX)')
    dirs.set(MADE, 555)
    expect(await held($, `rm -rf ${MADE}`)).toBe(true)
  })
  test('more new paths printed than mktemp calls: none is trusted', async ($, on) => {
    const other = '/var/tmp/job-803.zzzzzz'
    const { held } = box(on, { prints: [MADE, other] })
    expect(await held($, MAKE, `rm -rf ${other}`)).toBe(true)
  })
  test('a printed path that does not fit the template', async ($, on) => {
    const { held } = box(on, { prints: ['/var/tmp/other-lane'] })
    expect(await held($, MAKE, 'rm -rf /var/tmp/other-lane')).toBe(true)
  })
  test('a made folder that was replaced since', async ($, on) => {
    const { held, remake } = box(on)
    await held($, MAKE)
    remake(MADE)
    expect(await held($, `rm -rf ${MADE}`)).toBe(true)
  })
  test('a link inside a made folder that leads out', async ($, on) => {
    const { held } = box(on, { links: { [`${MADE}/out`]: `${HOME}/repos` } })
    expect(await held($, MAKE, `rm -rf ${MADE}/out/ScriptHammer`)).toBe(true)
    expect(await held($, `rm -rf ${MADE}/out/`)).toBe(true)
  })
  test('a link the same command makes before deleting through it', async ($, on) => {
    const { held } = box(on)
    expect(await held($, MAKE, `ln -s ${HOME} ${MADE}/h && rm -rf ${MADE}/h/repos`)).toBe(true)
  })
  test('unattended lane: a /var/tmp folder nobody here made is refused', async ($, on) => {
    const { held } = box(on, { vars: { AFA_LANE_UNATTENDED: '1', AFA_LANE_HAND: HAND } })
    expect(await held($, 'rm -rf /var/tmp/somebody-else')).toBe(true)
  })
})

describe('issue 803: its own temporary folders', () => {
  const OWN: [string, string[]][] = [
    ['a folder this session made', [MAKE, `rm -rf ${MADE}`]],
    ['a folder inside one it made', [MAKE, `rm -rf ${MADE}/build "${MADE}/out"`]],
    ['a made folder named with a trailing slash', [MAKE, `rm -rf ${MADE}/`]],
    ['a made folder beside a /tmp one', [MAKE, `rm -rf /tmp/a ${MADE}`]],
  ]
  for (const [what, commands] of OWN) {
    test(what, async ($, on) => {
      const { held, seen } = box(on)
      expect(await held($, ...commands)).toBe(false)
      expect(seen.ran).toContain(commands.at(-1))
    })
  }
  for (const make of ['mktemp -d /var/tmp/job.XXXXXX', 'mktemp -d -p /var/tmp', 'D=$(mktemp -d --tmpdir=/var/tmp job.XXXXXX); echo "$D"']) {
    test(`a folder printed by: ${make}`, async ($, on) => {
      const path = make.includes('job.') ? '/var/tmp/job.a1b2c3' : '/var/tmp/tmp.Ab12Cd34Ef'
      const { held } = box(on, { prints: [path] })
      expect(await held($, make, `rm -rf ${path}`)).toBe(false)
    })
  }
  test('unattended lane: a folder it made itself is not refused', async ($, on) => {
    const { held } = box(on, { vars: { AFA_LANE_UNATTENDED: '1', AFA_LANE_HAND: HAND } })
    expect(await held($, MAKE, `rm -rf ${MADE}`)).toBe(false)
  })
})

// A /tmp path already passed on its words alone. A link on the way that leads out of the temp folders now asks.
describe('issue 803: a /tmp path that leads out through a link', () => {
  for (const command of ['rm -rf /tmp/a/out/ScriptHammer', 'rm -rf /tmp/out/', 'rm -rf /tmp/out/ScriptHammer']) {
    test(command, async ($, on) => {
      const { held } = box(on, { links: { '/tmp/a/out': `${HOME}/repos`, '/tmp/out': `${HOME}/repos` } })
      expect(await held($, command)).toBe(true)
    })
  }
  test('removing the link itself is not held', async ($, on) => {
    const { held } = box(on, { links: { '/tmp/out': `${HOME}/repos` } })
    expect(await held($, 'rm -rf /tmp/out')).toBe(false)
  })
})

describe('issue 803: a delete that is only text', () => {
  for (const command of [
    'xargs grep -l "rm -rf" < files',
    'find . -name "*.sh" | xargs -0 grep -n "rm -rf" | head -20',
    'env LC_ALL=C grep "rm -rf /" x.log',
    'nice -n 10 grep -c "rm -rf" x.log',
    'docker exec box grep "rm -rf /x" /var/log/a.log',
    "python3 - <<'EOF' ; echo ok\n# don't match\np = re.compile(r'(rm -rf)')\nEOF",
    "python3 - <<'EOF' > /tmp/o.txt; head /tmp/o.txt\n# it's a scan\np = r'x|rm -rf'\nEOF",
  ]) {
    test(command.replace(/\n/g, ' / '), async ($, on) => {
      const { held } = box(on)
      expect(await held($, command)).toBe(false)
    })
  }
})
