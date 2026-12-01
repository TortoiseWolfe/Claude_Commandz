import { describe, expect, mock, test } from 'claude-code/testing'

import { classify, leaseKeyOf, leasePushesOf } from './lib'
import type { ScratchEnv } from './lib'
import { leaseIsSafe } from './lease'
import type { GitRun } from './lease'

// 1 Dec 2026, hub: band-tracks' `git push --force-with-lease=feat/count-me-in-score-tracks:7652c8d` on scripthammer-stage-play was held by Blast
// Radius, though every commit it would drop (d1bc401, 4304f72, 8b1c4ff, 7652c8d) is on origin/feat/count-me-in-reed-notes. An explicit lease to a
// branch that is not the default one, of our own repo, whose dropped commits are all on another remote branch, must run without a dialog.
// Everything else stays held: a plain --force, -f, +refspec, a lease without a value, the default branch, a foreign remote, a commit that is only here.
const HOME = '/home/t'
const REPO = `${HOME}/repos/.worktrees/scripthammer-stage-play--score-tracks`
const REF = 'feat/count-me-in-score-tracks'
const SHA = '7652c8d'
const PUSH = `git push --force-with-lease=${REF}:${SHA} origin ${REF}`
const CD = `cd ${REPO} && `
const KIND = 'git push --force'
const held = (command: string, env: ScratchEnv = { home: HOME }) => classify(command, 0, env).filter(h => h.kind === KIND)

describe('lease push: reading the command', () => {
  test('an explicit lease to a plain branch is read, with the folder it runs in', () => {
    const [p] = leasePushesOf(CD + PUSH)
    expect(p).toMatchObject({ remote: 'origin', ref: REF, sha: SHA, src: REF, cwd: REPO })
  })
  test('the same push with HEAD, HEAD:branch, no branch, or no remote is read too', () => {
    expect(leasePushesOf(CD + `git push --force-with-lease=${REF}:${SHA} origin HEAD`)).toHaveLength(1)
    expect(leasePushesOf(CD + `git push --force-with-lease=${REF}:${SHA} origin HEAD:${REF}`)).toHaveLength(1)
    expect(leasePushesOf(CD + `git push --force-with-lease=${REF}:${SHA} origin`)).toHaveLength(1)
    expect(leasePushesOf(CD + `git push -u --force-with-lease=${REF}:${SHA}`)).toHaveLength(1)
  })
  test('without a cd the folder is the one the session is in', () => {
    const [p] = leasePushesOf(PUSH)
    expect(p.cwd).toBeUndefined()
    expect(p.moved).toBe(false)
  })
  for (const [what, command] of [
    ['a plain --force', `git push --force origin ${REF}`],
    ['-f', `git push -f origin ${REF}`],
    ['a lease with no value', `git push --force-with-lease origin ${REF}`],
    ['a lease with a branch and no commit', `git push --force-with-lease=${REF} origin ${REF}`],
    ['a lease and a plus refspec', `git push --force-with-lease=${REF}:${SHA} origin +${REF}`],
    ['a lease and --force together', `git push --force --force-with-lease=${REF}:${SHA} origin ${REF}`],
    ['a lease and -f together', `git push -f --force-with-lease=${REF}:${SHA} origin ${REF}`],
    ['two leases', `git push --force-with-lease=${REF}:${SHA} --force-with-lease=other:abc1234 origin ${REF}`],
    ['a delete', `git push --force-with-lease=${REF}:${SHA} --delete origin ${REF}`],
    ['--mirror', `git push --force-with-lease=${REF}:${SHA} --mirror origin`],
    ['--all', `git push --force-with-lease=${REF}:${SHA} --all origin`],
    ['--receive-pack', `git push --force-with-lease=${REF}:${SHA} --receive-pack=/tmp/x origin ${REF}`],
    ['a url for a remote', `git push --force-with-lease=${REF}:${SHA} https://example.com/x/y.git ${REF}`],
    ['a refspec to another branch', `git push --force-with-lease=${REF}:${SHA} origin ${REF}:main`],
    ['a refspec with a path', `git push --force-with-lease=${REF}:${SHA} origin ${REF}:refs/heads/other`],
    ['a sha that is not hex', `git push --force-with-lease=${REF}:zzzzzzz origin ${REF}`],
    ['a branch with a dot-dot', `git push --force-with-lease=a/../b:${SHA} origin a/../b`],
    ['git -C before push', `git -C ${REPO} push --force-with-lease=${REF}:${SHA} origin ${REF}`],
    ['a quoted word', `git push --force-with-lease=${REF}:${SHA} origin '${REF}'`],
  ] as const) {
    test(`${what} is not a lease push`, () => {
      expect(leasePushesOf(CD + command)).toEqual([])
    })
  }
  test('a push after an unreadable cd has no known folder and is not read', () => {
    expect(leasePushesOf(`cd $X && ${PUSH}`)).toEqual([])
  })
})

describe('lease push: the hold', () => {
  const key = (command: string) => leaseKeyOf(leasePushesOf(command)[0])
  test('is held when nothing has proven it safe (the old behaviour)', () => {
    expect(held(CD + PUSH)).toHaveLength(1)
  })
  test('is not held when the caller proved this exact push safe', () => {
    expect(held(CD + PUSH, { home: HOME, leaseSafe: [key(CD + PUSH)] })).toEqual([])
  })
  test('a proof for one push does not clear another branch, another commit, another folder or a plain --force', () => {
    const env = { home: HOME, leaseSafe: [key(CD + PUSH)] }
    expect(held(CD + `git push --force-with-lease=other:${SHA} origin other`, env)).toHaveLength(1)
    expect(held(CD + `git push --force-with-lease=${REF}:abc1234 origin ${REF}`, env)).toHaveLength(1)
    expect(held(`cd /home/t/repos/other && ${PUSH}`, env)).toHaveLength(1)
    expect(held(CD + `git push --force origin ${REF}`, env)).toHaveLength(1)
    expect(held(CD + `git push -f --force-with-lease=${REF}:${SHA} origin ${REF}`, env)).toHaveLength(1)
  })
  test('a proof does not clear the same push when it is wrapped or comes after a cd the proof never saw', () => {
    const env = { home: HOME, leaseSafe: [key(CD + PUSH)] }
    expect(held(CD + `bash -c '${PUSH}'`, env)).toHaveLength(1)
    expect(held(`cd /tmp && cd ${REPO} && ${PUSH}`, env)).toHaveLength(1)
  })
  test('a plain force push beside a proven lease push is still held', () => {
    const env = { home: HOME, leaseSafe: [key(CD + PUSH)] }
    expect(held(CD + `${PUSH} && git push --force origin main`, env).length).toBeGreaterThan(0)
    expect(held(`git push --force origin main && ${PUSH}`, env).length).toBeGreaterThan(0)
  })
})

// A pretend git: `repo` says what the folder holds. Every call it cannot answer fails, as git would outside a repository.
type Repo = {
  branch?: string // the checked-out branch
  remote?: string // the remote's name
  url?: string
  head?: string // refs/remotes/<remote>/HEAD
  pushDefault?: string
  commits?: Record<string, string> // the names git can resolve, to a full sha
  src?: string // what the pushed branch points at
  dropped?: string[] // commits on the lease commit that the pushed branch lacks
  onRemote?: string[] // remote-tracking branches that hold the lease commit
  urls?: string[] // several push addresses for the one remote
  config?: Record<string, string> // other settings, by name, as `git config --get` would answer
}
const FULL = '7652c8d' + 'a'.repeat(33)
const SRC = 'b'.repeat(40)
const GOOD: Repo = {
  branch: REF,
  remote: 'origin',
  url: 'git@github.com:TortoiseWolfe/scripthammer-stage-play.git',
  head: 'origin/main',
  commits: { [SHA]: FULL, HEAD: SRC, [REF]: SRC },
  src: SRC,
  dropped: [FULL],
  onRemote: [`refs/remotes/origin/${REF}`, 'refs/remotes/origin/feat/count-me-in-reed-notes'],
}
const fakeGit = (repo: Repo, seen: string[][] = []): GitRun => async argv => {
  seen.push(argv)
  const a = argv.slice(argv.indexOf('--no-optional-locks') + 1)
  const ok = (stdout: string) => ({ exitCode: 0, stdout: stdout + '\n' })
  const no = { exitCode: 1, stdout: '' }
  const line = a.join(' ')
  if (a[0] === 'symbolic-ref' && a.at(-1) === 'HEAD') return repo.branch ? ok(repo.branch) : no
  if (a[0] === 'symbolic-ref' && a.at(-1)?.startsWith('refs/remotes/')) return repo.head ? ok(repo.head) : no
  if (a[0] === 'config' && /push\.default$/.test(line)) return repo.pushDefault ? ok(repo.pushDefault) : no
  if (a[0] === 'config' && repo.config?.[a.at(-1)!] !== undefined) return ok(repo.config[a.at(-1)!])
  if (a[0] === 'config' && /\.remote$/.test(line)) return repo.remote ? ok(repo.remote) : no
  if (a[0] === 'remote' && a[1] === 'get-url') return (repo.urls ?? (repo.url ? [repo.url] : [])).length && a.at(-1) === repo.remote ? ok((repo.urls ?? [repo.url!]).join('\n')) : no
  if (a[0] === 'rev-parse') {
    const name = a.at(-1)!.replace(/\^\{commit\}$/, '')
    const full = repo.commits?.[name]
    return full ? ok(full) : no
  }
  if (a[0] === 'rev-list') return ok((repo.dropped ?? []).join('\n'))
  if (a[0] === 'for-each-ref') return ok((repo.onRemote ?? []).join('\n'))
  return no
}
const safe = async (repo: Repo, command = CD + PUSH) => leaseIsSafe(leasePushesOf(command)[0], REPO, fakeGit(repo))

describe('lease push: asking git', () => {
  test('the band-tracks case is safe: every dropped commit is on another remote branch', async () => {
    expect(await safe(GOOD)).toBe(true)
  })
  test('a push that drops nothing is safe', async () => {
    expect(await safe({ ...GOOD, dropped: [], onRemote: [] })).toBe(true)
  })
  test('the commit being only on the branch that is overwritten is not safe', async () => {
    expect(await safe({ ...GOOD, onRemote: [`refs/remotes/origin/${REF}`, 'refs/remotes/origin/HEAD'] })).toBe(false)
    expect(await safe({ ...GOOD, onRemote: [] })).toBe(false)
  })
  test('the default branch is not safe, whatever the remote says its name is', async () => {
    const cmd = `git push --force-with-lease=main:${SHA} origin main`
    expect(await safe({ ...GOOD, branch: 'main', commits: { ...GOOD.commits, main: SRC } }, CD + cmd)).toBe(false)
    const odd = `git push --force-with-lease=release/2:${SHA} origin release/2`
    expect(await safe({ ...GOOD, head: 'origin/release/2', commits: { ...GOOD.commits, 'release/2': SRC } }, CD + odd)).toBe(false)
    for (const name of ['master', 'trunk', 'develop', 'production', 'prod', 'stable']) {
      const c = `git push --force-with-lease=${name}:${SHA} origin ${name}`
      expect(await safe({ ...GOOD, branch: name, commits: { ...GOOD.commits, [name]: SRC } }, CD + c), name).toBe(false)
    }
  })
  test('a remote that is not our own repository is not safe', async () => {
    for (const url of ['git@github.com:someone-else/x.git', 'https://github.com/TortoiseWolfeX/x.git', 'https://example.com/TortoiseWolfe/x.git', 'git@github.com:TortoiseWolfe/x.git;rm', '']) {
      expect(await safe({ ...GOOD, url }), url).toBe(false)
    }
    expect(await safe({ ...GOOD, url: 'https://github.com/TortoiseWolfe/x' })).toBe(true)
    expect(await safe({ ...GOOD, url: 'https://github.com/TortoiseWolfe/x.git' })).toBe(true)
  })
  test('a lease commit this clone does not hold, or a pushed branch it cannot read, is not safe', async () => {
    expect(await safe({ ...GOOD, commits: { HEAD: SRC, [REF]: SRC } })).toBe(false)
    expect(await safe({ ...GOOD, commits: { [SHA]: FULL } })).toBe(false)
  })
  test('no remote head and no remote name: only the name list guards, and a missing remote fails', async () => {
    expect(await safe({ ...GOOD, head: undefined })).toBe(true)
    expect(await safe({ ...GOOD, remote: undefined, url: undefined }, CD + `git push --force-with-lease=${REF}:${SHA}`)).toBe(false)
  })
  test('with no branch named, the checked-out branch must be the leased one and push.default must be plain', async () => {
    const bare = CD + `git push --force-with-lease=${REF}:${SHA} origin`
    expect(await safe(GOOD, bare)).toBe(true)
    expect(await safe({ ...GOOD, branch: 'other' }, bare)).toBe(false)
    expect(await safe({ ...GOOD, branch: undefined }, bare)).toBe(false)
    expect(await safe({ ...GOOD, pushDefault: 'upstream' }, bare)).toBe(false)
    expect(await safe({ ...GOOD, pushDefault: 'matching' }, bare)).toBe(false)
    expect(await safe({ ...GOOD, pushDefault: 'simple' }, bare)).toBe(true)
    expect(await safe({ ...GOOD, pushDefault: 'current' }, bare)).toBe(true)
  })
  test('settings that send the push somewhere this check did not read hold it (security review, 1 Dec)', async () => {
    const bare = CD + `git push --force-with-lease=${REF}:${SHA} origin`
    const noRemote = CD + `git push --force-with-lease=${REF}:${SHA}`
    // a remote with two push addresses sends to both, and only one is ours
    expect(await safe({ ...GOOD, urls: [GOOD.url!, 'git@github.com:someone-else/x.git'] })).toBe(false)
    expect(await safe({ ...GOOD, urls: [GOOD.url!] })).toBe(true)
    // a mirror remote, or a push refspec on the remote with no branch named, can send other branches
    expect(await safe({ ...GOOD, config: { 'remote.origin.mirror': 'true' } })).toBe(false)
    expect(await safe({ ...GOOD, config: { 'remote.origin.mirror': 'false' } })).toBe(true)
    expect(await safe({ ...GOOD, config: { 'remote.origin.push': '+refs/heads/*:refs/heads/*' } }, bare)).toBe(false)
    expect(await safe({ ...GOOD, config: { 'remote.origin.push': '+refs/heads/*:refs/heads/*' } })).toBe(true) // a branch is named: the refspec in the command rules
    // with no remote in the command, a pushRemote or pushDefault would send it to a remote that was not read
    expect(await safe(GOOD, noRemote)).toBe(true)
    expect(await safe({ ...GOOD, config: { [`branch.${REF}.pushRemote`]: 'fork' } }, noRemote)).toBe(false)
    expect(await safe({ ...GOOD, config: { 'remote.pushDefault': 'fork' } }, noRemote)).toBe(false)
    expect(await safe({ ...GOOD, config: { 'remote.pushDefault': 'fork' } }, bare)).toBe(true) // the remote is named, so pushDefault is not used
  })
  test('git failing, timing out or answering nonsense is never safe', async () => {
    const dead: GitRun = async () => ({ exitCode: 128, stdout: '' })
    const boom: GitRun = async () => {
      throw new Error('timeout')
    }
    const junk: GitRun = async () => ({ exitCode: 0, stdout: 'x y z\n' })
    for (const run of [dead, boom, junk]) expect(await leaseIsSafe(leasePushesOf(CD + PUSH)[0], REPO, run)).toBe(false)
  })
  test('git is asked read-only questions in the repository folder, and nothing else', async () => {
    const seen: string[][] = []
    await leaseIsSafe(leasePushesOf(CD + PUSH)[0], REPO, fakeGit(GOOD, seen))
    expect(seen.length).toBeGreaterThan(3)
    for (const argv of seen) {
      expect(argv.slice(0, 4)).toEqual(['git', '-C', REPO, '--no-optional-locks'])
      expect(['symbolic-ref', 'config', 'remote', 'rev-parse', 'rev-list', 'for-each-ref']).toContain(argv[4])
    }
  })
})

// The whole hook, in a lane nobody watches (lane.sh sets AFA_LANE_UNATTENDED): a held command is refused, never asked.
describe('lease push: the hook', () => {
  const run = async ($: any, on: any, repo: Repo, command: string, vars: Record<string, string> = {}) => {
    mock.env(on, { HOME, AFA_LANE_UNATTENDED: '1', AFA_LANE_HAND: `${HOME}/handoff/x`, ...vars })
    mock.clock(on, { now: Date.parse('2026-12-01T12:00:00Z') })
    on('fs.exists', () => ({ value: false }))
    on('fs.read', () => ({ value: '' }))
    on('session.surfaces', () => ({ value: ['terminal'] }))
    const asked: string[] = []
    on('tool.call', { tool: 'AskUserQuestion' }, (_$: any, e: any) => {
      asked.push(e.questions[0].question)
      return { result: { answers: { [e.questions[0].question]: '2 - Run it' } }, text: '2 - Run it' }
    })
    const git = fakeGit(repo)
    on('process.run', async (_$: any, e: any) => ({ value: await git(e.argv) }))
    let log = ''
    on('fs.write', (_$: any, e: any) => {
      log += e.text
      return { value: undefined }
    })
    on('tool.call', { tool: 'Bash' }, () => ({ result: 'ok', text: 'ok' }))
    const r: any = await $.tool.call({ tool: 'Bash', command, cwd: REPO })
    return { r, asked, log }
  }
  test('the band-tracks push runs: no refusal, no dialog', async ($, on) => {
    const { r, asked, log } = await run($, on, GOOD, PUSH)
    expect(r.deny).toBeUndefined()
    expect(asked).toEqual([])
    expect(log).not.toContain('denied')
  })
  test('the same push after a cd runs too', async ($, on) => {
    const { r } = await run($, on, GOOD, CD + PUSH)
    expect(r.deny).toBeUndefined()
  })
  test('the same push is refused when the dropped commit is only on the overwritten branch', async ($, on) => {
    const { r, log } = await run($, on, { ...GOOD, onRemote: [`refs/remotes/origin/${REF}`] }, PUSH)
    expect(r.deny).toBeDefined()
    expect(log).toContain('git push --force')
  })
  test('a push to the default branch, a foreign remote, or a plain --force is still refused', async ($, on) => {
    const main = await run($, on, { ...GOOD, branch: 'main', commits: { ...GOOD.commits, main: SRC } }, `git push --force-with-lease=main:${SHA} origin main`)
    expect(main.r.deny).toBeDefined()
  })
  test('a foreign remote is refused', async ($, on) => {
    const { r } = await run($, on, { ...GOOD, url: 'git@github.com:someone-else/x.git' }, PUSH)
    expect(r.deny).toBeDefined()
  })
  test('a plain --force is refused even when the lease would have been safe', async ($, on) => {
    const { r } = await run($, on, GOOD, `git push --force origin ${REF}`)
    expect(r.deny).toBeDefined()
  })
  test('git is not asked when the command holds no lease push', async ($, on) => {
    mock.env(on, { HOME })
    const asked: string[][] = []
    on('process.run', (_$: any, e: any) => {
      asked.push(e.argv)
      return { value: { exitCode: 1, stdout: '' } }
    })
    on('session.surfaces', () => ({ value: [] }))
    on('fs.write', () => ({ value: undefined }))
    await $.tool.call({ tool: 'Bash', command: `git push --force origin ${REF}` }).catch(() => undefined)
    // the hold's own wording asks git two things (branch, remote url); the lease questions all start with git -C
    expect(asked.filter(a => a[0] === 'git' && a[1] === '-C')).toEqual([])
  })
})
