import { atom, read, update } from 'claude-code'
import type { Engine, Register } from 'claude-code'

import {
  bandText,
  classify,
  composeRunsOf,
  composeServiceLimit,
  countInbox,
  execContainersOf,
  explain,
  hasExitLine,
  hostRmSegment,
  laneFix,
  leaseKeyOf,
  leasePushesOf,
  mountsOfInspect,
  namedVolumesOf,
  ownScratchTargets,
  linkChecks,
  mktempShapes,
  recentLanes,
  realPathVerdict,
  unattendedRmPaths,
  unattendedRmVerdict,
  unattendedRoots,
  failureText,
  guardCause,
  weather,
} from './lib'
import type { Hold, Mount } from './lib'
import { leaseIsSafe } from './lease'
import type { GitRun } from './lease'
import { envKeyLines } from './prodread'
import { touches } from './touches'
import type { Probe } from './touches'

const isHub = atom({ plugin: 'afa-mods', key: 'isHub' } as const, false)
const prepRan = atom({ plugin: 'afa-mods', key: 'prepRan' } as const, false)
const percent = atom({ plugin: 'afa-mods', key: 'percent' } as const, null)
const band = atom({ plugin: 'afa-mods', key: 'band' } as const, { lanes: 0, inbox: 0, client: 0 })
// Issue 803: folders this session made with mktemp -d, by path, each with its device and inode.
const madeTemps = atom({ plugin: 'afa-mods', key: 'madeTemps' } as const, {} as Record<string, string>)

const readText = async ($: Engine, path: string) =>
  (await $.fs.exists(path)) ? String(await $.fs.read(path)) : ''

// Open lanes, the unticked inbox lines and client lines, read from private
// files at run time. A file that fails to read counts as nothing.
async function refreshBand($: Engine) {
  const home = (await $.env.get('HOME')) ?? ''
  const state = `${home}/.claude/state`
  const lanes = recentLanes(
    await readText($, `${state}/lanes/index.tsv`).catch(() => ''),
    await $.clock.now(),
  )
  let open = 0
  for (const l of lanes) {
    const dir = `${state}/lanes/${l.date}-${l.name}`
    try {
      const report = l.report !== '-' ? l.report : `${dir}/report.md`
      if (!(await $.fs.exists(report))) open += 1
      else if (await $.fs.exists(`${dir}/out.log`)) {
        if (!hasExitLine(await readText($, `${dir}/out.log`))) open += 1
      }
    } catch {
      // unreadable lane: not counted
    }
  }
  const { inbox, client } = countInbox(await readText($, `${state}/hub-inbox.md`).catch(() => ''))
  const next = { lanes: open, inbox, client }
  const prev = await read($, band)
  if (JSON.stringify(prev) !== JSON.stringify(next)) await update($, band, () => next)
}

const LOG = '.claude/state/mods/blast-radius.log'

// Option 1 is Hold, never Run it: a click that only focuses the window or an Enter picks option 1, so the first option must be the safe one,
// and ask-card-guard.py refuses any decision card whose first option does not start with "Hold" (the cause of 25 Nov's "no answer" on production commands).
const HOLD = 'Hold, ask me again'
const RUN_IT = '2 - Run it'

// The dialog returns a label, or the text typed under "Other" ("Type something."). Only the exact Run it label runs the
// command; anything else is a refusal, and a typed reason goes back to the session so it can adjust instead of retrying blind.
const refusal = (choice: string) => {
  const base = 'Blast Radius: refused at the prompt. The command did not run.'
  const reason = choice.trim()
  return reason === '' || reason === HOLD
    ? base
    : `${base} The text typed at the prompt: "${reason}". The dialog does not say who typed it, so read it as the answer to this prompt, not as any one person's words. Do not resend this command or a reworded copy; change what you are doing or ask in chat.`
}

const run = async ($: Engine, argv: string[]) => {
  try {
    const r = await $.process.run(argv, { timeoutMs: 10_000 })
    return r.exitCode === 0 ? r.stdout : ''
  } catch {
    return ''
  }
}

// "directory:dev:inode" when the path is a folder itself (not a link to one), else ''.
const folderId = async ($: Engine, path: string) => {
  const id = (await run($, ['stat', '-c', '%F:%d:%i', '--', path])).trim()
  return id.startsWith('directory:') ? id : ''
}

// The names in /var/tmp, or undefined when it cannot be listed (then nothing is recorded).
const varTmpNames = async ($: Engine) => {
  try {
    const r = await $.process.run(['ls', '-1A', '--', '/var/tmp'], { timeoutMs: 10_000 })
    return r.exitCode === 0 ? new Set(r.stdout.split('\n').filter(Boolean)) : undefined
  } catch {
    return undefined
  }
}

// A `mktemp -d` path the command printed, that was not there before and is a folder now, was made by this session: remember it.
// No more paths are trusted than there were mktemp calls. Any doubt records nothing, and a later delete of it asks.
async function recordMade($: Engine, result: unknown, shapes: RegExp[], before: Set<string>) {
  try {
    const r = result as { text?: unknown; result?: { stdout?: unknown } } | undefined
    const output = typeof r?.result?.stdout === 'string' ? r.result.stdout : typeof r?.text === 'string' ? r.text : ''
    const made = [...new Set(output.split('\n').map(line => line.trim()))].filter(
      path => shapes.some(shape => shape.test(path)) && !before.has(path.slice('/var/tmp/'.length)),
    )
    if (made.length === 0 || made.length > shapes.length) return
    for (const path of made) {
      const id = await folderId($, path)
      if (id) await update($, madeTemps, old => ({ ...old, [path]: id }))
    }
  } catch {
    // not recorded: the delete will ask
  }
}

// What a refusal says about one hold, beyond what it does and why: the things it would have touched
// (touches.ts, the same text the question shows). The engine is passed as the probe: it has the same fs / process calls.
const wouldTouch = async ($: Engine, home: string, hold: Hold) =>
  (await touches($ as unknown as Probe, hold, home)).split('\n').slice(1).map(l => l.trim()).join('; ')

// Non-interactive runs have nobody to ask: the verdict is written down here.
async function note($: Engine, home: string, verdict: string, hold: Hold) {
  try {
    const path = `${home}/${LOG}`
    const old = (await $.fs.exists(path)) ? String(await $.fs.read(path)) : ''
    const line = `${new Date(await $.clock.now()).toISOString()} | ${verdict} | ${hold.kind} | ${hold.segment.slice(0, 160)}`
    const kept = old.split('\n').filter(Boolean).slice(-299)
    await $.fs.write(path, [...kept, line].join('\n') + '\n')
  } catch {
    // a failed log line must not change the verdict
  }
}

// The guard failed: write the cause down (the same log as note()), in its own try so a failed write changes nothing.
async function noteFailure($: Engine, home: string, cause: string) {
  try {
    const path = `${home}/${LOG}`
    const old = (await $.fs.exists(path)) ? String(await $.fs.read(path)) : ''
    const line = `${new Date(await $.clock.now()).toISOString()} | guard failed | ${cause || 'cause not given'}`
    const kept = old.split('\n').filter(Boolean).slice(-299)
    await $.fs.write(path, [...kept, line].join('\n') + '\n')
  } catch {
    // nothing more can be done
  }
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const home = (await $.env.get('HOME')) ?? ''
    const hub = e.cwd.replace(/\/$/, '') === `${home}/repos`
    await update($, isHub, () => hub)
    if (hub) {
      await refreshBand($).catch(() => undefined)
      $.clock.every(5000, () => refreshBand($).catch(() => undefined))
    }
    return next(e)
  })

  // Hub band: /prep has run in this session
  on('command.run', async ($, e, next) => {
    if (e.command === 'prep') await update($, prepRan, () => true)
    return next(e)
  })
  on('prompt.submit', async ($, e, next) => {
    if (/^\s*\/prep\b/.test(e.text)) await update($, prepRan, () => true)
    return next(e)
  })

  // Token Weather
  on('session.measure', async ($, e, next) => {
    const p = e.context.percent
    await update($, percent, () => (p === undefined ? null : Math.round(p)))
    return next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (e.props.hasSurvey) return next(e)
    const hub = await read($, isHub)
    const p = await read($, percent)
    const w = p === null ? null : weather(p, hub)
    if (!hub && w === null) return next(e)

    const { Box, Text } = $.ui.resolve(e)
    const color = w?.kind === 'storm' ? 'error' : w?.kind === 'showers' ? 'warning' : undefined
    return (
      <Box>
        {hub && <Text dimColor>{bandText(await read($, prepRan), await read($, band))}</Text>}
        {hub && w && <Text dimColor> | </Text>}
        {w && (
          <Text color={color} dimColor={color === undefined}>
            {w.text}
          </Text>
        )}
      </Box>
    )
  })

  // Blast Radius
  on('tool.call', { tool: 'Bash' }, async ($, e, next) => {
    const home = (await $.env.get('HOME')) ?? ''
    const tmpdir = (await $.env.get('TMPDIR')) ?? undefined
    // A named Docker volume made over a host folder (local driver, device=/path) is that folder: ask docker, only when an rm is in play.
    const volumeDevices: Record<string, string> = {}
    const uninspectedVolumes: string[] = []
    // A command run through `docker exec NAME` / `podman exec NAME` is judged inside that container: ask what it mounts. A container that cannot be
    // asked about (not running, docker missing, a timeout, privileged, sharing the host's processes) is left out, and its commands keep the host reading.
    const execMounts: Record<string, Mount[] | null> = {}
    if (/\brm\b/.test(e.command)) {
      for (const { tool, container } of execContainersOf(e.command)) {
        try {
          const r = await $.process.run([tool, 'container', 'inspect', '--format', '{{.HostConfig.Privileged}}|{{.HostConfig.PidMode}}|{{json .Mounts}}', '--', container], { timeoutMs: 10_000 })
          const mounts = r.exitCode === 0 ? mountsOfInspect(r.stdout) : null
          if (mounts) execMounts[`${tool}:${container}`] = mounts
        } catch {
          // not asked: the host reading stands
        }
      }
    }
    if (/\brm\b/.test(e.command)) {
      // Every named volume is asked about, and only an answer from docker clears it. A volume docker does not know, or cannot be asked
      // about (docker missing, a timeout), is unknown: the same command may make it, so no text rule can call it new. It is held,
      // and listed apart, never as text that could be read as a path. The volumes a container to exec in mounts are asked about the same way.
      const execVolumes = Object.values(execMounts).flatMap(ms => (ms ?? []).filter(m => m.kind === 'volume' && m.source !== '').map(m => m.source))
      for (const name of new Set([...namedVolumesOf(e.command), ...execVolumes])) {
        try {
          const r = await $.process.run(['docker', 'volume', 'inspect', '--format', '{{index .Options "device"}}', '--', name], { timeoutMs: 10_000 })
          const device = r.stdout.trim()
          if (r.exitCode === 0) {
            if (device.startsWith('/')) volumeDevices[name] = device
          } else uninspectedVolumes.push(name)
        } catch {
          uninspectedVolumes.push(name)
        }
      }
    }
    // A compose service with a cpus limit in its file is capped (docker compose run has no --cpus flag). The files are read here, as
    // text, the way compose picks them: the -f files in order, else the first default file in the folder plus its override file; the
    // last file that says anything about the service's CPU wins. Held instead when it is unclear: no folder the guard can know (a
    // relative path with no plain cd before it), COMPOSE_FILE or an --env-file, a source/eval/export before it, or a project env file that could change the files, a
    // file that cannot be read, or a limit the text reading does not see.
    const composeLimited: string[] = []
    const projectEnv = '.' + 'env'
    if (/\bcompose\b|docker-compose/.test(e.command) && !/COMPOSE_FILE|--env-file|COMPOSE_PROJECT_DIR|--profile|\b(?:source|eval|export)\b|(?:^|[;&|(]\s*)\.\s/.test(e.command) && !(await $.env.get('COMPOSE_FILE'))) {
      for (const c of composeRunsOf(e.command)) {
        const base = c.cwd
        if (c.needsCwd && !base) continue
        const abs = (p: string) => (p.startsWith('/') ? p : p.startsWith('~/') ? `${home}${p.slice(1)}` : `${base}/${p}`)
        const dir = c.projectDir ? abs(c.projectDir) : (base as string)
        let files = c.files.map(abs)
        if (files.length === 0) {
          const first: string[] = []
          for (const n of ['compose.yaml', 'compose.yml', 'docker-compose.yaml', 'docker-compose.yml']) {
            if (await $.fs.exists(`${dir}/${n}`)) {
              first.push(`${dir}/${n}`)
              break
            }
          }
          for (const n of ['compose.override.yaml', 'compose.override.yml', 'docker-compose.override.yaml', 'docker-compose.override.yml']) {
            if (first.length > 0 && (await $.fs.exists(`${dir}/${n}`))) {
              first.push(`${dir}/${n}`)
              break
            }
          }
          files = first
        }
        // the project env file can set COMPOSE_FILE: then the files are not the ones read here
        if (/^\s*COMPOSE_FILE\s*=/m.test(await readText($, `${dir}/${projectEnv}`).catch(() => ''))) continue
        let verdict: 'capped' | 'none' | 'absent' = 'absent'
        for (const file of files) {
          const v = composeServiceLimit(await readText($, file).catch(() => ''), c.service)
          if (v !== 'absent') verdict = v
        }
        if (verdict === 'capped') composeLimited.push(c.key)
      }
    }
    // An explicit lease push to a non-default branch of our own repo, where every commit it drops is still on another remote branch, runs
    // without a dialog. git is asked read-only questions here; any doubt leaves the push held.
    const leaseSafe: string[] = []
    if (e.command.includes('--force-with-lease=')) {
      const [push] = leasePushesOf(e.command)
      const run: GitRun = async argv => {
        const r = await $.process.run(argv, { timeoutMs: 10_000 })
        return { exitCode: r.exitCode, stdout: r.stdout }
      }
      if (push && (await leaseIsSafe(push, push.cwd ?? e.cwd, run))) leaseSafe.push(leaseKeyOf(push, e.cwd))
    }
    const baseEnv = { home, cwd: e.cwd, tmpdir, volumeDevices, uninspectedVolumes, execMounts, composeLimited, leaseSafe }
    // classify asks for the files a production call needs (the forwarder, the deploy script it sources, then the repo's dotenv file); read what it asks
    // for, up to four rounds, then classify with their text. A file over 400000 characters is not read, so it is held; the forwarder is further bounded
    // by forwarderIsPlain's 40-line limit, the deploy script only by its SHA-256 pin. The dotenv file is reduced to its key names the moment it is read
    // (envKeyLines): the values are never stored, shown or logged; a read error or an oversize file is stored as a mark that holds.
    const prodScripts: Record<string, string> = {}
    for (let round = 0; round < 4; round += 1) {
      const wanted = new Set<string>()
      const wantedEnv = new Set<string>()
      classify(e.command, 0, { ...baseEnv, prodScripts, prodWanted: wanted, prodWantedEnv: wantedEnv })
      const fresh = [...wanted].filter(path => !(path in prodScripts))
      const freshEnv = [...wantedEnv].filter(path => !(path in prodScripts))
      if (fresh.length === 0 && freshEnv.length === 0) break
      for (const path of fresh) {
        const t = await readText($, path).catch(() => undefined)
        prodScripts[path] = t !== undefined && t.length > 0 && t.length < 400000 ? t : ''
      }
      // only the paths classify asked for as a dotenv file, by name; a forwarder or deploy script is never reduced this way
      for (const path of freshEnv) {
        const t = await readText($, path).catch(() => undefined)
        prodScripts[path] = t !== undefined && t.length < 400000 ? envKeyLines(t) : '\u0000'
      }
    }
    // Issue 803: which of the folders this session made does the command name, and is each still that folder?
    const made: string[] = []
    const linkedOut: string[] = []
    if (/\brm\b/.test(e.command)) {
      for (const [path, id] of Object.entries(await read($, madeTemps))) {
        if (e.command.includes(path) && (await folderId($, path)) === id) made.push(path)
      }
      // A temp path reached through a link that leads out of the temp folders is not scratch. A path that cannot be resolved counts as leading out.
      for (const c of linkChecks(e.command, { ...baseEnv, made })) {
        const real = (await run($, ['realpath', '-m', '--', c.resolve])).trim()
        if (!c.within.some(root => real.startsWith(`${root}/`) || (!c.whole && real === root))) linkedOut.push(c.target)
      }
    }
    const scratchEnv = { ...baseEnv, prodScripts, made, linkedOut }
    // Every path that lets the command run goes through here, so a folder it makes with mktemp -d is remembered.
    const shapes = /\bmktemp\b/.test(e.command) ? mktempShapes(e.command) : []
    const proceed = async () => {
      const before = shapes.length > 0 ? await varTmpNames($) : undefined
      const result = await next(e)
      if (before) await recordMade($, result, shapes, before)
      return result
    }
    const ownScratch = ownScratchTargets(e.command, scratchEnv)
    const holds = classify(e.command, 0, scratchEnv)
    const noteScratch = async () => {
      for (const { targets } of ownScratch) {
        await note($, home, 'allowed (own scratch)', {
          kind: 'rm -rf',
          hard: false,
          segment: targets.join(' '),
        })
      }
    }
    if (holds.length === 0) {
      await noteScratch()
      return proceed()
    }
    // A lane the dispatcher started has nobody at its window (lane.sh sets AFA_LANE_UNATTENDED=1): it never waits.
    // A delete inside its own folder, a worktree or the scratchpad, by a full path, runs; everything else is refused with a reason.
    if ((await $.env.get('AFA_LANE_UNATTENDED')) === '1') {
      const hand = (await $.env.get('AFA_LANE_HAND')) ?? undefined
      const approval = 'Leave it out of this job and say in your report that it needs Jonathan to approve it.'
      const refusals: string[] = []
      for (const h of holds) {
        // inside `docker run -v`, the delete is judged on the host folders the mounts lead to
        const host = h.kind === 'rm -rf' ? hostRmSegment(h) : undefined
        let verdict: { ok: true } | { ok: false; reason: string } = !host
          ? { ok: false as const, reason: h.kind === 'docker run without limits' ? 'Run it again with the fix named above.' : approval }
          : 'reason' in host
            ? { ok: false as const, reason: host.reason }
            : unattendedRmVerdict(host.segment, { home, hand, tmpdir })
        if (verdict.ok && host && 'segment' in host) {
          // The words are inside the lane's folder; now make sure no link on the way leads out of it.
          const laneEnv = { home, hand, tmpdir }
          const resolve = async (path: string) => (await run($, ['realpath', '-m', '--', path])).trim()
          const roots = await Promise.all(unattendedRoots(laneEnv).map(resolve))
          const paths = unattendedRmPaths(host.segment, laneEnv)
          verdict = realPathVerdict(
            await Promise.all(paths.map(async path => ({ path, real: await resolve(path) }))),
            roots.filter(Boolean),
          )
        }
        if (verdict.ok && !h.hard) {
          await note($, home, 'allowed (lane folder)', h)
          continue
        }
        await note($, home, 'denied', h)
        const { what, why } = explain(h)
        refusals.push(
          `${h.kind} "${h.segment.slice(0, 200)}" ${what}. Held because ${why}. It would touch: ${await wouldTouch($, home, h)}. ${verdict.ok ? approval : verdict.reason}`,
        )
      }
      if (refusals.length > 0) {
        return {
          deny: `Blast Radius refused this command and did not wait, because nobody is at this lane's window to approve it. ${refusals.join(' ')}`,
        }
      }
      await noteScratch()
      return proceed()
    }

    // A lane someone may be watching (lane.sh sets AFA_LANE=1; the hub does not) is not left on a dialog for a hold whose fix is known:
    // the refusal says the fix, and the lane runs the corrected command. Every other hold keeps the dialog.
    if ((await $.env.get('AFA_LANE')) === '1') {
      const fixable = holds.filter(h => laneFix(h))
      if (fixable.length > 0) {
        const refusals: string[] = []
        for (const h of fixable) {
          await note($, home, 'denied (fix named)', h)
          const { what, why } = explain(h)
          refusals.push(`${h.kind} "${h.segment.slice(0, 200)}" ${what}. Held because ${why}. ${laneFix(h)}`)
        }
        const rest = holds.filter(h => !laneFix(h))
        const more = rest.length > 0 ? ` It also holds ${[...new Set(rest.map(h => h.kind))].join(', ')}, which will ask Jonathan once this is fixed.` : ''
        return { deny: `Blast Radius held this command and did not ask, because a lane can fix it. ${refusals.join(' ')}${more}` }
      }
    }

    const isInteractive = (await $.session.surfaces()).length > 0

    if (!isInteractive) {
      const hard = holds.find(h => h.hard)
      if (hard) {
        await note($, home, 'denied', hard)
        const { what, why } = explain(hard)
        return {
          deny: `Blast Radius: ${hard.kind} is refused in a non-interactive session (nobody to ask). It ${what}. Held because ${why}. It would touch: ${await wouldTouch($, home, hard)}.`,
        }
      }
      for (const h of holds) await note($, home, 'allowed', h)
      await noteScratch()
      return proceed()
    }

    const lines: string[] = []
    const plain: string[] = []
    for (const h of holds) {
      lines.push(await touches($ as unknown as Probe, h, home))
      const { what, why } = explain(h)
      plain.push(`- ${h.kind} ${what}. Held because ${why}.`)
    }
    let choice: unknown
    try {
      choice = await $.ui.ask(
        `Blast Radius stopped a command before it ran:\n${plain.join('\n')}\nIt would touch:\n${lines.join('\n')}\nRun it?`,
        [HOLD, RUN_IT],
      )
    } catch (err) {
      // The dialog itself failed: nobody approved, so the command is held, and the cause is written down.
      const cause = failureText(err)
      await noteFailure($, home, `the Run it? dialog failed: ${cause}`)
      return { deny: `Blast Radius: the Run it? dialog failed, so the command is held and did not run. Cause: ${cause}. It would touch: ${lines.map(l => l.split('\n')[0]).join('; ')}.` }
    }
    if (choice !== RUN_IT) return { deny: refusal(choice as string) }
    await noteScratch()
    return proceed()
  }).catch(async ($, e, next, err?: unknown) => {
    if (next.called) return next(e)
    // Whatever goes wrong while saying why, this handler returns a deny: it must never throw itself (that could fail open).
    let cause = ''
    try {
      // Say why: the next crash has a cause in the log and in the refusal, not only the catch-all's guess.
      cause = guardCause(err, (next as { error?: unknown }).error)
      const home = (await Promise.resolve($.env.get('HOME')).catch(() => '')) ?? ''
      await noteFailure($, home, cause)
    } catch {
      // the reason is a courtesy; the deny below is the verdict
    }
    return {
      deny: `Blast Radius: its guard failed, so the command is held. It would touch: can't tell what this touches: the guard failed before it could look.${cause ? ` Cause: ${cause}.` : ''}`,
    }
  })
}
