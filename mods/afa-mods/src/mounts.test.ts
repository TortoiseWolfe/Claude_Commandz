import { describe, expect, test } from 'claude-code/testing'

import { classify, execCallOf, execContainersOf, hostRmSegment, mountsOfInspect, namedVolumesOf } from './lib'
import type { Hold, Mount } from './lib'
import { touches } from './touches'
import type { Probe } from './touches'

const HOME = '/home/t'
// these tests are about the rm; the CPU-limit hold has its own tests (limits.test.ts)
const held = (command: string, home = HOME): Hold[] => classify(command, 0, { home }).filter(h => h.kind !== 'docker run without limits')
const WT = `${HOME}/repos/.worktrees/ScriptHammer--skip-conformance`

// 19 Oct: both of these froze a lane on "can't tell what this touches" and the hub dug through transcripts to clear them.
const SCRIPTHAMMER = `cd ~/repos/.worktrees && docker run --rm -v "$PWD/ScriptHammer--skip-conformance:/w" alpine sh -c 'rm -rf /w/* /w/.[!.]* /w/..?*'`
const CHATTANOOGA = `docker run --rm -v cd-repro-core:/work cd-repro sh -c 'rm -rf /work/.good'`

const probe = (files: Record<string, [string, number, number]> = {}): Probe => ({
  fs: {
    stat: async path => {
      if (!(path in files)) throw new Error('not found')
      return { kind: files[path][0], size: files[path][1] }
    },
    list: async path => Array.from({ length: files[path]?.[2] ?? 0 }, (_, i) => ({ name: `e${i}` })),
    read: async () => '',
    exists: async () => false,
  },
  process: { run: async () => ({ exitCode: 1, stdout: '' }) },
})

describe('rm -rf inside docker run: the mounts say what it touches', () => {
  test('ScriptHammer: a bind mount through $PWD after cd resolves to the worktree folder, and still holds like a host rm', () => {
    const holds = held(SCRIPTHAMMER)
    expect(holds.map(h => h.kind)).toEqual(['rm -rf'])
    const mapped = holds[0].container ?? []
    expect(mapped.map(m => m.kind)).toEqual(['host', 'host', 'host'])
    expect(mapped.map(m => (m.kind === 'host' ? m.host : ''))).toEqual([`${WT}/*`, `${WT}/.[!.]*`, `${WT}/..?*`])
    expect(mapped.every(m => m.kind === 'host' && m.folder === WT && m.mountAt === '/w')).toBe(true)
  })
  test('Chattanooga: a named Docker volume is not a host deletion, so nothing is held', () => {
    expect(held(CHATTANOOGA)).toEqual([])
    expect(held(`docker run --rm -v cd-repro-core:/work cd-repro bash -c 'rm -rf /work/.good'`)).toEqual([])
    expect(held(`docker run --rm -v cd-repro-core:/work:ro cd-repro sh -c 'rm -rf /work/.good'`)).toEqual([])
    expect(held(`docker compose run --rm -v cd-repro-core:/work app sh -c 'rm -rf /work/.good'`)).toEqual([])
    expect(held(`docker-compose run -v cd-repro-core:/work app sh -c 'rm -rf /work/.good'`)).toEqual([])
    expect(held(`docker run --rm --volume cd-repro-core:/work cd-repro sh -c 'rm -rf /work/.good'`)).toEqual([])
    expect(held(`docker run --rm --volume=cd-repro-core:/work cd-repro sh -c 'rm -rf /work/.good'`)).toEqual([])
    expect(held(`docker run --rm --mount type=volume,source=cd-repro-core,target=/work cd-repro sh -c 'rm -rf /work/.good'`)).toEqual([])
    expect(held(`docker run --rm --mount source=cd-repro-core,target=/work cd-repro sh -c 'rm -rf /work/.good'`)).toEqual([])
    expect(held(`docker run --rm -v /scratchvol cd-repro sh -c 'rm -rf /scratchvol/x'`)).toEqual([])
    expect(held(`docker run --rm --tmpfs /w --mount type=tmpfs,target=/t cd-repro sh -c 'rm -rf /t/x'`)).toEqual([])
  })
  test('a dot source (compose reads it as a path) and a volume made over a host folder are host folders, not volumes', () => {
    expect(held(`cd ${HOME}/p && docker compose run -v .:/w app sh -c 'rm -rf /w/x'`)[0].container?.[0]).toMatchObject({ kind: 'host', host: `${HOME}/p/x` })
    expect(held(`docker compose run -v ./sub:/w app sh -c 'rm -rf /w/x'`)[0].container?.[0].kind).toBe('unresolved')
    expect(
      held(`docker run --rm --mount type=volume,target=/w,volume-opt=type=none,volume-opt=o=bind,volume-opt=device=${HOME}/p alpine sh -c 'rm -rf /w/x'`)[0].container?.[0],
    ).toMatchObject({ kind: 'host', host: `${HOME}/p/x` })
  })
  test('a mount of $HOME or ~/repos still holds, however it is written', () => {
    for (const mount of [
      '-v $HOME:/h',
      '-v "$HOME":/h',
      '-v ${HOME}:/h',
      '-v ~:/h',
      `-v ${HOME}:/h`,
      '-v ~/repos:/h',
      `-v ${HOME}/repos:/h:rw`,
      '--volume=$HOME:/h',
      '--mount type=bind,source=$HOME,target=/h',
      '--mount type=bind,src=/home/t/repos,dst=/h',
      '--mount source=/home/t,target=/h',
    ]) {
      const holds = held(`docker run --rm ${mount} alpine sh -c 'rm -rf /h/x'`)
      expect(holds.map(h => h.kind), mount).toEqual(['rm -rf'])
      const m = holds[0].container?.[0]
      expect(m?.kind, mount).toBe('host')
      expect(m && m.kind === 'host' ? m.host : '', mount).toMatch(/^\/home\/t(\/repos)?\/x$/)
    }
  })
  test('docker run through the whole $HOME, with its own scratch name inside the container, does not slip through as /tmp', () => {
    const holds = held(`docker run --rm -v $HOME:/tmp alpine sh -c 'rm -rf /tmp/x'`)
    expect(holds.map(h => h.kind)).toEqual(['rm -rf'])
    expect(holds[0].container?.[0]).toMatchObject({ kind: 'host', host: `${HOME}/x` })
  })
  test('a source that cannot be resolved keeps holding and names the mount', () => {
    for (const source of ['$X', '${X}/w', '$PWD/w']) {
      const holds = held(`docker run --rm -v ${source}:/w alpine sh -c 'rm -rf /w/x'`)
      expect(holds.map(h => h.kind), source).toEqual(['rm -rf'])
      expect(holds[0].container?.[0], source).toMatchObject({ kind: 'unresolved', source, mountAt: '/w' })
    }
  })
  test('a source built by $( ) or backticks holds and names the mount; the splitter used to lose the whole command', () => {
    for (const mount of ['"$(pwd)/x:/w"', '$(pwd)/x:/w', '`pwd`:/w', '--volume="$(git rev-parse --show-toplevel):/w"', '--mount type=bind,source="$(pwd)",target=/w']) {
      const flag = mount.startsWith('--') ? mount : `-v ${mount}`
      const holds = held(`docker run --rm ${flag} alpine sh -c 'rm -rf /w/x'`)
      expect(holds.map(h => h.kind), mount).toEqual(['rm -rf'])
      expect(holds[0].container?.[0], mount).toMatchObject({ kind: 'unresolved', mountAt: '/w' })
      expect(holds[0].container?.[0].kind === 'unresolved' && holds[0].container[0].source, mount).toContain('$(...)')
    }
    // a substitution elsewhere on the line changes nothing for a volume, and the substitution's own commands are still read
    expect(held(`docker run --rm -v data:/w alpine sh -c 'rm -rf /w/x' "$(date)"`)).toEqual([])
    expect(held(`docker run --rm -v "$(rm -rf /home/t/y):/w" alpine true`).map(h => h.kind)).toEqual(['rm -rf'])
    // a host rm on the same line is reported once
    expect(held(`docker run --rm -v "$(pwd):/w" alpine true; rm -rf /home/t/y`).map(h => h.segment)).toEqual(['rm -rf /home/t/y'])
  })
  test('$PWD is trusted only after a plain cd to a full path, not after a subshell, pushd or an unknown path', () => {
    const run = (before: string) => `${before} docker run --rm -v $PWD:/w alpine sh -c 'rm -rf /w/x'`
    expect(held(run('cd /home/t/a &&'))[0].container?.[0]).toMatchObject({ kind: 'host', host: '/home/t/a/x' })
    expect(held(run('cd /tmp/a &&'))).toEqual([]) // scratch, as a host rm of /tmp/a/x would be
    expect(held(run('cd ~/repos/App &&'))[0].container?.[0]).toMatchObject({ kind: 'host', host: `${HOME}/repos/App/x` })
    for (const before of ['(cd /tmp/a &&', 'pushd /tmp/a &&', 'cd $SOMEWHERE &&', 'cd rel &&', 'cd - &&', '']) {
      const holds = held(before.startsWith('(') ? `${before} docker run --rm -v $PWD:/w alpine sh -c 'rm -rf /w/x')` : run(before))
      expect(holds[0].container?.[0].kind, before).toBe('unresolved')
    }
  })
  test('a variable the command sets to a plain path resolves; one made by mktemp does not', () => {
    const lit = held(`D=${HOME}/repos/.worktrees/App--x; docker run --rm -v $D:/w alpine sh -c 'rm -rf /w/old'`)
    expect(lit[0].container?.[0]).toMatchObject({ kind: 'host', host: `${HOME}/repos/.worktrees/App--x/old` })
    const tmp = held(`D=$(mktemp -d); docker run --rm -v $D:/w alpine sh -c 'rm -rf /w/old'`)
    expect(tmp[0].container?.[0].kind).toBe('unresolved')
  })
  test('a host folder is judged as a host rm would be: scratch folders pass, patterns and everything else hold', () => {
    expect(held(`docker run --rm -v /tmp/x:/w alpine sh -c 'rm -rf /w/old'`)).toEqual([])
    expect(held(`docker run --rm -v /tmp/x:/w alpine sh -c 'rm -rf /w/*'`).map(h => h.kind)).toEqual(['rm -rf'])
    expect(held(`docker run --rm -v /tmp:/w alpine sh -c 'rm -rf /w'`).map(h => h.kind)).toEqual(['rm -rf'])
    expect(held(`docker run --rm -v ${HOME}/repos/App:/w alpine sh -c 'rm -rf /w/node_modules/.cache'`)).toEqual([])
    expect(held(`docker run --rm -v ${HOME}/repos/App:/w alpine sh -c 'rm -rf /w/src'`).map(h => h.kind)).toEqual(['rm -rf'])
  })
  test('the longest mount holds the path; a mount below the path is reached too', () => {
    const under = held(`docker run --rm -v ${HOME}:/w -v data:/w/data alpine sh -c 'rm -rf /w/data/x'`)
    expect(under).toEqual([])
    const above = held(`docker run --rm -v ${HOME}/p:/w/sub alpine sh -c 'rm -rf /w'`)
    expect(above.map(h => h.kind)).toEqual(['rm -rf'])
    expect(above[0].container?.[0]).toMatchObject({ kind: 'host', folder: `${HOME}/p`, host: `${HOME}/p` })
    const pattern = held(`docker run --rm -v data:/w -v ${HOME}/p:/w/sub alpine sh -c 'rm -rf /w/*'`)
    expect(pattern[0].container?.map(m => m.kind)).toEqual(['volume', 'host'])
  })
  test('a path no mount covers, a climb out of the mount and a relative path still hold', () => {
    const rest = held(`docker run --rm -v data:/w alpine sh -c 'rm -rf /etc/x'`)
    expect(rest.map(h => h.kind)).toEqual(['rm -rf'])
    expect(rest[0].container?.[0].kind).toBe('uncovered')
    expect(held(`docker run --rm -v data:/w alpine sh -c 'rm -rf /w/../etc'`)[0].container?.[0].kind).toBe('uncovered')
    expect(held(`docker run --rm -v data:/w alpine sh -c 'rm -rf build'`)[0].container?.[0].kind).toBe('uncovered')
    expect(held(`docker run --rm -v data:/w alpine sh -c 'rm -rf $OUT'`)[0].container?.[0].kind).toBe('uncovered')
    // the mount does not hide a second, host path in the same rm
    expect(held(`docker run --rm -v data:/w -v ${HOME}:/h alpine sh -c 'rm -rf /w/a /h/b'`)[0].container?.map(m => m.kind)).toEqual(['volume', 'host'])
  })
  test('docker exec and a docker run with no mounts are unchanged: held, with no mount to read', () => {
    for (const command of [
      `docker exec app sh -c 'rm -rf /w/x'`,
      `docker compose exec app sh -c 'rm -rf /w/x'`,
      `docker run --rm alpine sh -c 'rm -rf /w/x'`,
    ]) {
      const holds = held(command)
      expect(holds.map(h => h.kind), command).toEqual(['rm -rf'])
      expect(holds[0].container, command).toBeUndefined()
    }
    // a mount on a docker run does not leak into a later docker exec
    const later = held(`docker run --rm -v data:/w alpine true; docker exec app sh -c 'rm -rf /w/x'`)
    expect(later.map(h => h.kind)).toEqual(['rm -rf'])
    expect(later[0].container).toBeUndefined()
  })
  test('hostRmSegment turns the mapped paths into one host rm, or says why it cannot', () => {
    expect(hostRmSegment(held(`docker run --rm -v ${HOME}/p:/w alpine sh -c 'rm -rf /w/a /w/b'`)[0])).toEqual({ segment: `rm -rf ${HOME}/p/a ${HOME}/p/b` })
    expect(hostRmSegment(held(`docker run --rm -v data:/w alpine sh -c 'rm -rf /w/a /etc/b'`)[0])).toMatchObject({ reason: expect.stringContaining('/etc/b') })
    expect(hostRmSegment(held(`docker run --rm -v $X:/w alpine sh -c 'rm -rf /w/a'`)[0])).toMatchObject({ reason: expect.stringContaining('"$X:/w"') })
    expect(hostRmSegment(held('rm -rf /home/t/x')[0])).toEqual({ segment: 'rm -rf /home/t/x' })
  })
})

// Automated security review of #74
describe('review of #74: the mount reading fails closed', () => {
  test('only the options before the image are mounts: a -v in the container\'s own arguments is not one', () => {
    const holds = held(`docker run --rm -v ${HOME}:/w alpine tool -v data:/w/deep sh -c 'rm -rf /w/deep/x'`)
    expect(holds.map(h => h.kind)).toEqual(['rm -rf'])
    expect(holds[0].container?.[0]).toMatchObject({ kind: 'host', host: `${HOME}/deep/x` })
    expect(held(`docker run --rm -v ${HOME}:/w alpine -- -v data:/w/deep sh -c 'rm -rf /w/deep/x'`)[0].container?.[0].kind).toBe('host')
  })
  test('value flags before -v are skipped, not read as the image', () => {
    for (const before of ['-e A=b', '--name n', '-p 80:80', '-w /w', '--network host', '-u 0', '--env=A=b', '-it', '--rm -d']) {
      const holds = held(`docker run ${before} -v ${HOME}:/h alpine sh -c 'rm -rf /h/x'`)
      expect(holds[0]?.container?.[0].kind, before).toBe('host')
    }
  })
  test('grouped short flags that end in v, and -v with its value attached, are read', () => {
    for (const flags of ['-dv', '-itv', '-iv', '-v' + HOME + ':/h', '-it -v' + HOME + ':/h']) {
      const text = flags.includes(':') ? `docker run ${flags}` : `docker run ${flags} ${HOME}:/h`
      const holds = held(`${text} alpine sh -c 'rm -rf /h/x'`)
      expect(holds[0]?.container?.[0], flags).toMatchObject({ kind: 'host', host: `${HOME}/x` })
    }
  })
  test('when the mount list may be incomplete, a path no mount covers is not treated as the container\'s own scratch', () => {
    for (const command of [
      `docker compose run app sh -c 'rm -rf /tmp/x'`,
      `docker-compose run --rm app sh -c 'rm -rf /tmp/x'`,
      `docker run --rm --volumes-from data alpine sh -c 'rm -rf /tmp/x'`,
      `docker run --rm --weird-flag -v data:/w alpine sh -c 'rm -rf /tmp/x'`,
      `docker run --rm --mount type=bind,target=/w alpine sh -c 'rm -rf /tmp/x'`,
      `docker run --rm -v data alpine sh -c 'rm -rf /tmp/x'`,
    ]) {
      expect(held(command).map(h => h.kind), command).toEqual(['rm -rf'])
    }
    // a complete list: the container's own /tmp is still scratch
    expect(held(`docker run --rm -v data:/w alpine sh -c 'rm -rf /tmp/x'`)).toEqual([])
    expect(held(`docker run --rm alpine sh -c 'rm -rf /tmp/x'`)).toEqual([])
  })
  test('a quote left in an option word, or an image that is not one, marks the list incomplete', () => {
    for (const command of [
      `docker run -e "A=b c" -v data:/w alpine sh -c 'rm -rf /tmp/x'`,
      `docker run --name 'a b' -v data:/w alpine sh -c 'rm -rf /tmp/x'`,
      `docker run -v data:/w $IMG sh -c 'rm -rf /tmp/x'`,
    ]) expect(held(command).map(h => h.kind), command).toEqual(['rm -rf'])
  })
  test('-v=src:dst is read, and a source that is not a volume name is judged as a folder', () => {
    expect(held(`docker run --rm -v=${HOME}:/h alpine sh -c 'rm -rf /h/x'`)[0]?.container?.[0]).toMatchObject({ kind: 'host', host: `${HOME}/x` })
    expect(held(`docker run --rm -v=data:/w alpine sh -c 'rm -rf /w/x'`)).toEqual([])
    for (const src of ['-data', '_data', 'da ta', 'da!ta']) {
      const holds = held(`docker run --rm --mount type=volume,source=${src},target=/w alpine sh -c 'rm -rf /w/x'`)
      expect(holds.map(h => h.kind), src).toEqual(['rm -rf'])
    }
    expect(namedVolumesOf(`docker run -v -data:/w alpine true`)).toEqual([])
  })
  test('a named volume that docker says is a host folder is that folder', () => {
    const env = { home: HOME, volumeDevices: { data: `${HOME}/p` } }
    const holds = classify(`docker run --rm --cpus 1 -v data:/w alpine sh -c 'rm -rf /w/x'`, 0, env)
    expect(holds.map(h => h.kind)).toEqual(['rm -rf'])
    expect(holds[0].container?.[0]).toMatchObject({ kind: 'host', folder: `${HOME}/p`, host: `${HOME}/p/x` })
    expect(classify(`docker run --rm --cpus 1 -v other:/w alpine sh -c 'rm -rf /w/x'`, 0, env)).toEqual([])
  })
  test('namedVolumesOf lists the volume names a command mounts, through sh -c and substitutions', () => {
    expect(namedVolumesOf(`docker run -v data:/w -v ${HOME}:/h --mount source=cache,target=/c alpine true`).sort()).toEqual(['cache', 'data'])
    expect(namedVolumesOf(`bash -c "docker run -v data:/w alpine true"`)).toEqual(['data'])
    expect(namedVolumesOf(`docker run -v "$(pwd):/h" -v data:/w alpine true`)).toEqual(['data'])
    expect(namedVolumesOf('ls -la')).toEqual([])
  })
})

describe('what the dialog says about an rm inside docker run', () => {
  test('ScriptHammer: shows the resolved host folder for /w, and what is in it', async () => {
    const text = await touches(probe({ [WT]: ['directory', 4096, 3] }), held(SCRIPTHAMMER)[0], HOME)
    expect(text).toContain('/w is ~/repos/.worktrees/ScriptHammer--skip-conformance on this machine')
    expect(text).toContain('a host folder mounted into the container')
    expect(text).toContain('3 entries at the top level')
    expect(text).not.toContain("can't tell")
  })
  test('a mount of $HOME shows the home folder', async () => {
    const text = await touches(probe({ [HOME]: ['directory', 4096, 40] }), held(`docker run --rm -v $HOME:/h alpine sh -c 'rm -rf /h'`)[0], HOME)
    expect(text).toContain('/h is ~ on this machine')
    expect(text).toContain('40 entries at the top level, all removed')
  })
  test('a $(...) mount source reads as $(...) in the dialog, never the internal placeholder', async () => {
    const text = await touches(probe(), held(`docker run --rm -v "$(pwd)/x:/w" alpine sh -c 'rm -rf /w/x'`)[0], HOME)
    expect(text).toContain('/w is mounted from "$(...)/x", a host folder that is built by another command')
    expect(text).not.toContain('CMDSUBST')
  })
  test('an unresolved mount names the mount it could not read', async () => {
    const text = await touches(probe(), held(`docker run --rm -v $X:/w alpine sh -c 'rm -rf /w/x'`)[0], HOME)
    expect(text).toContain("can't tell what this touches: /w is mounted from \"$X\"")
    expect(text).toContain('goes through $X')
  })
  test('a volume mixed with a host path says which is which', async () => {
    const text = await touches(probe({ [`${HOME}/b`]: ['directory', 4096, 1] }), held(`docker run --rm -v data:/w -v ${HOME}:/h alpine sh -c 'rm -rf /w/a /h/b'`)[0], HOME)
    expect(text).toContain('/w/a: /w is the Docker volume "data", not a folder on this machine')
    expect(text).toContain('/h/b: /h is ~ on this machine')
  })
  test('docker exec still gets the plain host reading it had', async () => {
    const text = await touches(probe(), held(`docker exec app sh -c 'rm -rf /w/x'`)[0], HOME)
    expect(text).toContain('/w/x (not found)')
  })
})
// 14 Dec: agent-e2e ran `timeout 200 docker exec agent-e2e-bed bash -c '... rm -rf /run/afa-probe ...'` and Blast Radius held it as a delete of
// /run/afa-probe on this machine ("not found"). The rm runs in the disposable container. docker exec is judged through that container's mounts.
describe('rm -rf inside docker exec: judged in the container, not on this machine', () => {
  const E2E = `timeout 200 docker exec agent-e2e-bed bash -c 'mkdir -p /run/afa-probe; touch /run/afa-probe/x; rm -rf /run/afa-probe'`
  const inContainer = (command: string, mounts: Record<string, Mount[] | null> = { 'agent-e2e-bed': [] }): Hold[] =>
    classify(command, 0, { home: HOME, execMounts: Object.fromEntries(Object.entries(mounts).flatMap(([k, v]) => [[`docker:${k}`, v], [`podman:${k}`, v]])) }).filter(h => h.kind !== 'docker run without limits')
  const bind = (source: string, target: string): Mount => ({ source, target, kind: 'host' })

  test("the agent-e2e command: a path the container's mounts do not cover is the container's own, so nothing is held", () => {
    expect(inContainer(E2E)).toEqual([])
    expect(inContainer(`docker exec agent-e2e-bed sh -c 'rm -rf /run/afa-probe'`)).toEqual([])
    expect(inContainer(`podman exec -it agent-e2e-bed sh -c 'rm -rf /run/afa-probe /var/tmp/x'`)).toEqual([])
    expect(inContainer(`docker container exec -u root -e A=b agent-e2e-bed sh -c 'rm -rf /run/afa-probe'`)).toEqual([])
    expect(inContainer(`docker exec agent-e2e-bed sh -c 'rm -rf /run/afa-probe/*'`)).toEqual([])
  })
  test('the same rm typed on this machine is still held', () => {
    expect(held(`rm -rf /run/afa-probe`).map(h => h.kind)).toEqual(['rm -rf'])
    expect(held(`bash -c 'rm -rf /run/afa-probe'`).map(h => h.kind)).toEqual(['rm -rf'])
    // a docker exec of a container nobody asked docker about keeps the host reading it always had
    expect(classify(E2E, 0, { home: HOME }).map(h => h.kind)).toEqual(['rm -rf'])
    expect(inContainer(E2E, { other: [] }).map(h => h.kind)).toEqual(['rm -rf'])
    expect(inContainer(E2E, { 'agent-e2e-bed': null }).map(h => h.kind)).toEqual(['rm -rf'])
  })
  test('a path the container bind-mounts from this machine is a host path and stays held', () => {
    const holds = inContainer(`docker exec agent-e2e-bed sh -c 'rm -rf /data/old'`, { 'agent-e2e-bed': [bind(`${HOME}/work`, '/data')] })
    expect(holds.map(h => h.kind)).toEqual(['rm -rf'])
    expect(holds[0].container).toEqual([{ path: '/data/old', kind: 'host', mountAt: '/data', folder: `${HOME}/work`, host: `${HOME}/work/old` }])
    // the rm of the whole mount, and a pattern inside it
    expect(inContainer(`docker exec c sh -c 'rm -rf /data'`, { c: [bind(`${HOME}/work`, '/data')] }).map(h => h.kind)).toEqual(['rm -rf'])
    expect(inContainer(`docker exec c sh -c 'rm -rf /data/*'`, { c: [bind(`${HOME}/work`, '/data')] }).map(h => h.kind)).toEqual(['rm -rf'])
    // a path above the mount reaches into it
    expect(inContainer(`docker exec c sh -c 'rm -rf /'`, { c: [bind(`${HOME}/work`, '/data')] }).map(h => h.kind)).toEqual(['rm -rf'])
  })
  test('a bind mount of this machine own scratch is not held, like a host rm of it', () => {
    expect(inContainer(`docker exec c sh -c 'rm -rf /w/x'`, { c: [bind('/tmp/probe', '/w')] })).toEqual([])
  })
  test('only the paths that reach this machine are named: the container own file beside them is left out', () => {
    const holds = inContainer(`docker exec c sh -c 'rm -rf /run/afa-probe /data/old'`, { c: [bind(`${HOME}/work`, '/data')] })
    expect(holds[0].container?.map(m => m.path)).toEqual(['/data/old'])
    expect(hostRmSegment(holds[0])).toEqual({ segment: `rm -rf ${HOME}/work/old` })
  })
  test('a Docker volume the container mounts is not a folder on this machine', () => {
    expect(inContainer(`docker exec c sh -c 'rm -rf /var/lib/pg/old'`, { c: [{ source: 'pgdata', target: '/var/lib/pg', kind: 'volume' }] })).toEqual([])
    expect(inContainer(`docker exec c sh -c 'rm -rf /t/x'`, { c: [{ source: '', target: '/t', kind: 'volume' }] })).toEqual([])
  })
  test('a volume docker reports as a host folder, or could not be asked about, is held', () => {
    const vol: Mount[] = [{ source: 'pgdata', target: '/var/lib/pg', kind: 'volume' }]
    const cmd = `docker exec c sh -c 'rm -rf /var/lib/pg/old'`
    expect(classify(cmd, 0, { home: HOME, execMounts: { 'docker:c': vol }, volumeDevices: { pgdata: `${HOME}/pg` } }).map(h => h.container?.[0]?.kind)).toEqual(['host'])
    expect(classify(cmd, 0, { home: HOME, execMounts: { 'docker:c': vol }, uninspectedVolumes: ['pgdata'] }).map(h => h.container?.[0]?.kind)).toEqual(['unresolved'])
  })
  test('a relative path or one built by a variable could land in a mount, so it is held', () => {
    expect(inContainer(`docker exec c sh -c 'rm -rf build'`, { c: [] }).map(h => h.kind)).toEqual(['rm -rf'])
    expect(inContainer(`docker exec c sh -c 'rm -rf $DIR/x'`, { c: [] }).map(h => h.kind)).toEqual(['rm -rf'])
    expect(inContainer(`docker exec c sh -c 'rm -rf /a/../data/x'`, { c: [bind(`${HOME}/work`, '/data')] }).map(h => h.kind)).toEqual(['rm -rf'])
  })
  test('an exec this reading does not trust keeps the host reading', () => {
    const mounts = { c: [] as Mount[] }
    for (const cmd of [
      `docker exec --privileged c sh -c 'rm -rf /x'`,
      `docker exec --made-up c sh -c 'rm -rf /x'`,
      `docker exec $NAME sh -c 'rm -rf /x'`,
      `env DOCKER_HOST=tcp://h docker exec c sh -c 'rm -rf /x'`,
    ]) {
      expect(inContainer(cmd, mounts).map(h => h.kind)).toEqual(['rm -rf'])
    }
  })
  test('a docker run started from inside an exec is judged by its own mounts again', () => {
    const holds = inContainer(`docker exec c sh -c 'docker run --rm --cpus 1 -v /home/t/work:/w alpine sh -c "rm -rf /w/x"'`, { c: [] })
    expect(holds.map(h => h.kind)).toEqual(['rm -rf'])
  })
  test('the other holds are untouched by exec: a force push or a prune still holds', () => {
    expect(inContainer(`docker exec c sh -c 'git push --force'`, { c: [] }).map(h => h.kind)).toEqual(['git push --force'])
    expect(inContainer(`docker exec c sh -c 'docker system prune -af'`, { c: [] }).map(h => h.kind)).toEqual(['docker system prune'])
  })
})

describe('docker exec: which container, and what docker says it mounts', () => {
  test('execCallOf reads the container behind timeout, options and grouped flags', () => {
    expect(execCallOf('timeout 200 docker exec agent-e2e-bed bash -c x')).toEqual({ tool: 'docker', container: 'agent-e2e-bed' })
    expect(execCallOf('timeout -k 5 60 nohup docker exec -it -u root c.1 sh')).toEqual({ tool: 'docker', container: 'c.1' })
    expect(execCallOf('podman container exec -itu root c sh')).toEqual({ tool: 'podman', container: 'c' })
    expect(execCallOf('docker exec -e A=b --workdir /w -- c sh')).toEqual({ tool: 'docker', container: 'c' })
    expect(execCallOf('docker exec -uroot c sh')).toEqual({ tool: 'docker', container: 'c' })
  })
  test('execCallOf says nothing for anything it does not read exactly', () => {
    for (const seg of ['docker run c sh', 'docker exec', 'docker exec -it', 'docker exec $C sh', 'docker --context x exec c sh', 'timeout docker exec c sh', 'docker exec --privileged c sh', 'docker exec -z c sh', 'docker exec -itz c sh', 'echo docker exec c'])
      expect(execCallOf(seg)).toBeUndefined()
  })
  test('execContainersOf finds the containers in a command, inside sh -c and quotes too', () => {
    expect(execContainersOf(`docker exec a sh -c 'rm -rf /x' && podman exec b sh -c 'rm -rf /y'`).map(c => c.container)).toEqual(['a', 'b'])
    expect(execContainersOf(`timeout 200 bash -c "docker exec c rm -rf /y"`).map(c => c.container)).toEqual(['c'])
    expect(execContainersOf('rm -rf /x')).toEqual([])
    expect(execContainersOf(Array.from({ length: 8 }, (_, i) => `docker exec c${i} true`).join(' ; '))).toHaveLength(5)
  })
  test('a docker container and a podman container with the same name are two containers: each is asked about and judged by its own mounts', () => {
    expect(execContainersOf(`docker exec c true; podman exec c true`).map(c => `${c.tool}:${c.container}`)).toEqual(['docker:c', 'podman:c'])
    const cmd = `docker exec c sh -c 'rm -rf /run/x'`
    expect(classify(cmd, 0, { home: HOME, execMounts: { 'podman:c': [] } }).map(h => h.kind)).toEqual(['rm -rf'])
    expect(classify(cmd, 0, { home: HOME, execMounts: { 'docker:c': [] } }).filter(h => h.kind !== 'docker run without limits')).toEqual([])
  })
  test('execContainersOf answers only when every docker word is an exec call: what docker reports now must be what the command sees', () => {
    for (const cmd of [
      `docker rm -f c && docker run -d --name c -v $HOME:/h alpine sleep 9 && docker exec c sh -c 'rm -rf /h/x'`,
      `docker compose up -d && docker exec c sh -c 'rm -rf /h/x'`,
      `docker exec c sh -c 'docker rm -f c; rm -rf /h/x'`,
      `docker exec a sh -c 'docker exec b rm -rf /h/x'`,
      `DOCKER_HOST=unix:///other.sock docker exec c sh -c 'rm -rf /x'`,
      `export DOCKER_CONTEXT=remote; docker exec c sh -c 'rm -rf /x'`,
      `docker exec c sh -c 'rm -rf /x' && echo docker`,
      `/usr/bin/docker rm -f c && docker exec c sh -c 'rm -rf /h/x'`,
      `./docker run -d --name c -v $HOME:/h alpine sleep 9; docker exec c sh -c 'rm -rf /h/x'`,
    ])
      expect(execContainersOf(cmd)).toEqual([])
  })
  const mountsJson = JSON.stringify([
    { Type: 'bind', Source: '/home/t/work', Destination: '/data', Mode: '', RW: true },
    { Type: 'volume', Name: 'pgdata', Source: '/var/lib/docker/volumes/pgdata/_data', Destination: '/var/lib/pg' },
    { Type: 'tmpfs', Destination: '/t' },
  ])
  test('mountsOfInspect reads bind, volume and tmpfs mounts', () => {
    expect(mountsOfInspect(`false||${mountsJson}\n`)).toEqual([
      { source: '/home/t/work', target: '/data', kind: 'host' },
      { source: 'pgdata', target: '/var/lib/pg', kind: 'volume' },
      { source: '', target: '/t', kind: 'volume' },
    ])
    expect(mountsOfInspect('false|private|[]')).toEqual([])
    expect(mountsOfInspect('false||null')).toEqual([])
  })
  test('mountsOfInspect gives up on a privileged container, one sharing the host processes, and anything it does not understand', () => {
    expect(mountsOfInspect(`true||${mountsJson}`)).toBeNull()
    expect(mountsOfInspect(`false|host|${mountsJson}`)).toBeNull()
    expect(mountsOfInspect('')).toBeNull()
    expect(mountsOfInspect('false||not json')).toBeNull()
    expect(mountsOfInspect('false||{"a":1}')).toBeNull()
    expect(mountsOfInspect('false||[{"Type":"bind","Source":"rel","Destination":"/d"}]')).toBeNull()
    expect(mountsOfInspect('false||[{"Type":"bind","Source":"/h","Destination":"d"}]')).toBeNull()
  })
})
