// Pure helpers for the three mods: text in, text out, no engine calls.
import { type DeployPins, deployEnvIsPlain, deployIsPinned, deployScript, forwarderIsPlain, hasDotPart, parseDeployCall, parseProdCall, prodLineShape, readOnlyActions, remoteIsRead } from './prodread'

export type Band = { lanes: number; inbox: number; client: number }

// Open lines (- [ ]) in hub-inbox.md. Client mail and client alerts are
// counted apart from the rest so a line never shows twice.
export function countInbox(md: string): { inbox: number; client: number } {
  let inbox = 0
  let client = 0
  for (const line of md.split('\n')) {
    if (!/^- \[ \]/.test(line)) continue
    if (/Client mail:|Client alert:/.test(line)) client += 1
    else inbox += 1
  }
  return { inbox, client }
}

// Lane rows from the last `days` days: { name, report } from index.tsv
// (date, name, folder, model, billing, prompt, report, ...).
export function recentLanes(
  tsv: string,
  nowMs: number,
  days = 3,
): { date: string; name: string; report: string }[] {
  const cutoff = new Date(nowMs - days * 86_400_000).toISOString().slice(0, 10)
  const rows: { date: string; name: string; report: string }[] = []
  for (const line of tsv.split('\n')) {
    const c = line.split('\t')
    if (c.length < 2 || !/^\d{4}-\d{2}-\d{2}$/.test(c[0]) || c[0] < cutoff) continue
    rows.push({ date: c[0], name: c[1], report: c[6] ?? '-' })
  }
  return rows
}

// out.log of a headless lane ends with "exit <code>" when the process is done.
export function hasExitLine(log: string): boolean {
  const last = log.trimEnd().split('\n').pop() ?? ''
  return /^exit \d+$/.test(last)
}

export function bandText(prepRan: boolean, band: Band): string {
  const parts: string[] = []
  if (!prepRan) parts.push('/prep not run')
  if (band.lanes > 0) parts.push(`${band.lanes} lane${band.lanes === 1 ? '' : 's'} open`)
  if (band.inbox > 0) parts.push(`Muse inbox: ${band.inbox} open`)
  if (band.client > 0) parts.push(`Client mail: ${band.client} new`)
  return parts.length > 0 ? parts.join(' | ') : 'hub quiet'
}

// The text of whatever was thrown, on one line and cut to 300 characters, for the log and the refusal. It never throws, whatever was thrown
// (a null-prototype object, a toString that throws, an Error whose message getter throws): the guard's catch-all relies on that.
// It is the engine's own error text, so it can carry a path that was in the command; it is not a copy of the command.
export function failureText(err: unknown): string {
  try {
    if (err === undefined) return ''
    const msg = err instanceof Error ? `${err.name}: ${err.message}` : String(err)
    const where = err instanceof Error ? (err.stack ?? '').split('\n').filter(l => /\bat\b/.test(l))[0] : undefined
    return `${msg}${where ? ` ${where.trim()}` : ''}`.replace(/\s+/g, ' ').slice(0, 300)
  } catch {
    return 'something that could not be read as text was thrown'
  }
}

// The cause of a guard failure, for the catch-all. The engine does not hand the Error over as a 4th argument (probed in `claude plugin test`, 17 Dec 2026:
// it is undefined, and the docs do not promise it); it records the failure on the `next` it passes, as `next.error` ({ kind: 'throw' | 'timeout', ... }; the
// docs promise `kind`, the test engine also gives a `message`). So: an Error given as the 4th argument wins, otherwise the kind and message of `next.error`.
// Like failureText it never throws and never returns more than 300 characters on one line.
export function guardCause(err: unknown, nextError: unknown): string {
  try {
    if (err !== undefined) return failureText(err)
    if (nextError === undefined || nextError === null) return ''
    if (typeof nextError === 'object') {
      const o = nextError as { kind?: unknown; message?: unknown }
      const text = [o.kind, o.message].filter((p): p is string => typeof p === 'string' && p !== '').join(': ')
      return text.replace(/\s+/g, ' ').slice(0, 300)
    }
    return failureText(nextError)
  } catch {
    return 'something that could not be read as text was thrown'
  }
}

export type Weather = { kind: 'clear' | 'showers' | 'storm'; text: string }

// Clear under 40%, showers 40-60%, storm past 60%. The hub hands off past 60%;
// every other folder hands off past 80%.
export function weather(percent: number, isHub: boolean): Weather {
  const kind = percent < 40 ? 'clear' : percent <= 60 ? 'showers' : 'storm'
  const handOff = (isHub && percent > 60) || percent > 80
  return {
    kind,
    text: `Weather: ${kind} ${percent}%${handOff ? ' - hand off and end' : ''}`,
  }
}

// Every rule classify can raise. `add` takes only these, and a test fails when one has no description of its
// targets (touches.ts RULE_SAMPLES) or no plain words (explain), so a new rule cannot ship undescribed.
export const HELD_KINDS = [
  'rm -rf',
  'docker system prune',
  'docker image prune',
  'docker volume prune',
  'docker volume rm',
  'docker compose down -v',
  'docker run without limits',
  'git push --force',
  'production deploy',
  'tmux shared lanes',
] as const
export type HeldKind = (typeof HELD_KINDS)[number]

// windows: a recursive delete sent through powershell, pwsh or cmd (issue 136); the targets as written, so the card can name them
export type Hold = { kind: string; hard: boolean; segment: string; container?: Mapped[]; windows?: string[] }
// volumeDevices: named Docker volumes that are really a host folder (local driver, device=/path), read by the caller with docker volume inspect
// uninspectedVolumes: named volumes docker could not be asked about; they are held as unresolved, never resolved as text
// deployEnvKeys: names the repo's dotenv file may hold (default DEPLOY_ENV_KEYS; a test injects its own)
// deployPins: SHA-256 list, by repo folder, of the deploy scripts a production proof may source (default DEPLOY_PINS; a test injects its own)
// composeLimited: keys (composeKey) of the compose services whose file gives them a cpus limit, read by the caller
export type LeasePush = { remote?: string; ref: string; sha: string; spec: string; src: string; bare: boolean; cwd?: string; moved: boolean }

// `git push --force-with-lease=BRANCH:SHA [remote [refspec]]`, alone or after one `cd /full/path &&`, and nothing else: no quote, variable,
// substitution, wrapper, second command or other option. Anything this does not read exactly is not a lease push, so it stays held.
const LEASE_OPTIONS = new Set(['-u', '--set-upstream', '-q', '--quiet', '-v', '--verbose'])
const leaseRefOk = (r: string) => /^[A-Za-z0-9][A-Za-z0-9_./-]*$/.test(r) && !/\.\.|\/\/|\/$|\.$|\.lock(?:\/|$)/.test(r)
export function leasePushesOf(command: string): LeasePush[] {
  const text = command.trim()
  if (!/^[A-Za-z0-9_./:=@ &-]+$/.test(text)) return []
  const parts = text.split(' && ')
  if (parts.length > 2 || parts.some(p => /&/.test(p) || p.trim() === '')) return []
  let cwd: string | undefined
  let moved = false
  if (parts.length === 2) {
    const m = /^cd +(\/[A-Za-z0-9_./-]*)$/.exec(parts[0].trim())
    if (!m || m[1].split('/').some(x => x === '.' || x === '..')) return []
    cwd = m[1].length > 1 ? m[1].replace(/\/+$/, '') : m[1]
    moved = true
  }
  const words = parts[parts.length - 1].trim().split(/ +/)
  if (words[0] !== 'git' || words[1] !== 'push') return []
  let lease: { ref: string; sha: string } | undefined
  const positional: string[] = []
  for (const w of words.slice(2)) {
    const l = /^--force-with-lease=([^:]+):([0-9a-f]{7,40})$/.exec(w)
    if (l) {
      if (lease || !leaseRefOk(l[1])) return []
      lease = { ref: l[1], sha: l[2] }
    } else if (w.startsWith('-')) {
      if (!LEASE_OPTIONS.has(w)) return []
    } else positional.push(w)
  }
  if (!lease || positional.length > 2) return []
  const [remote, spec = ''] = positional
  if (remote !== undefined && !/^[A-Za-z0-9_][A-Za-z0-9_.-]*$/.test(remote)) return []
  // the refspec is the leased branch, HEAD, or HEAD:branch: never another name, a path, a +, or a colon to somewhere else
  let src = spec
  if (spec === '') src = lease.ref
  else if (spec.includes(':')) {
    const [from, to, ...rest] = spec.split(':')
    if (from !== 'HEAD' || to !== lease.ref || rest.length > 0) return []
    src = 'HEAD'
  } else if (spec !== 'HEAD' && spec !== lease.ref) return []
  return [{ remote, ref: lease.ref, sha: lease.sha, spec, src, bare: spec === '' || spec === 'HEAD', cwd, moved }]
}
// What the caller proved: this exact push, in this exact folder. The folder is the session's own when the command did not cd.
export const leaseKeyOf = (p: LeasePush, fallbackCwd?: string): string => JSON.stringify([p.cwd ?? fallbackCwd ?? '', p.remote ?? null, p.ref, p.sha, p.spec])

export type ScratchEnv = { leaseSafe?: string[]; home?: string; cwd?: string; tmpdir?: string; volumeDevices?: Record<string, string>; uninspectedVolumes?: string[]; execMounts?: Record<string, Mount[] | null> /* keyed `tool:container` */; composeLimited?: string[]; prodScripts?: Record<string, string>; prodWanted?: Set<string>; prodWantedEnv?: Set<string>; deployPins?: DeployPins; deployEnvKeys?: ReadonlySet<string>; made?: string[] /* /var/tmp folders this session made with mktemp -d, still the same folder */; linkedOut?: string[] /* temp targets that a link leads out of */ }

const strip = (s: string) =>
  s
    .trim()
    .replace(/^(?:\w+=\S*\s+)+/, '')
    .replace(/^(?:sudo|command|time)\s+/, '')

// Words a heredoc body is run as shell for: the body of `cat <<EOF` is text being written, the body of `bash <<EOF` is run.
const SHELL_WORDS = new Set(['sh', 'bash', 'zsh', 'dash', 'ksh', 'ssh', 'su', 'eval', 'source', '.'])
// Commands that only show, search or send text: a deploy command inside their arguments does nothing.
const TEXT_CARRIERS = new Set(['echo', 'printf', 'cat', 'grep', 'egrep', 'fgrep', 'rg', 'ag', 'sed', 'awk', 'head', 'tail', 'wc', 'less', 'more', 'tmux', 'screen', 'diff', 'tee'])
// Commands that run the text they are given, so a quoted deploy command inside their arguments is real.
const RUNS_ITS_ARGS = new Set(['ssh', 'eval', 'xargs', 'watch', 'su', 'sh', 'bash', 'zsh', 'dash', 'ksh'])

const firstWord = (seg: string) => (strip(seg).replace(/^\\/, '').split(/\s+/)[0] ?? '').split('/').pop() ?? ''

function tmuxInvocation(tokens: string[]): { command: string; index: number; privateSocket: boolean } {
  let index = 1
  let privateSocket = false
  while (index < tokens.length) {
    const arg = tokens[index]
    if (arg === '-L' || arg === '-S') {
      privateSocket = true
      index += 2
    } else if (/^-[LS]=?.+/.test(arg)) {
      privateSocket = true
      index += 1
    } else if (arg === '-f' || arg === '-T') {
      index += 2
    } else if (/^-[2CluvVND]+$/.test(arg)) {
      index += 1
    } else if (arg.startsWith('-')) {
      index += 1
    } else {
      return { command: arg, index, privateSocket }
    }
  }
  return { command: '', index, privateSocket }
}

// Commands a heredoc-fed pipe may end in: they read text and never run it.
const PIPE_SINK_STAGE = /^\s*[a-z]+(?:\s+(?:-[A-Za-z0-9]+|[\w.,:+@%/~][\w.,:+@%/~-]*|'[^'$`\\]*'|"[^"$`\\]*"))*\s*$/
const PIPE_TEXT_SINKS = new Set(['head', 'tail', 'cut', 'grep', 'egrep', 'fgrep', 'wc', 'sort', 'uniq', 'tee', 'cat', 'less', 'more', 'column', 'nl'])

// Heredoc bodies that only write a file (cat, tee, python ... <<EOF) are not commands: drop them. A body fed to a shell is kept.
function withoutTextHeredocs(command: string): string {
  const lines = command.split('\n')
  const out: string[] = []
  for (let i = 0; i < lines.length; i += 1) {
    out.push(lines[i])
    const m = /<<-?\s*(['"]?)([A-Za-z_]\w*)\1/.exec(lines[i])
    if (!m || /<<</.test(lines[i])) continue
    const end = lines.findIndex((l, j) => j > i && l.trim() === m[2])
    if (end < 0) continue
    const lead = lines[i].slice(0, m.index).split(/&&|\|\||[;&|]/).pop() ?? ''
    const after = lines[i].slice(m.index + m[0].length).replace(/\d*>&-?\d*|&>>?/g, '')
    // a shell anywhere in the lead (`sudo bash`, `env bash`), or a pipe/and/semicolon after the marker (`cat <<EOF | bash`): the body is run
    const plain = (w: string) => (w.replace(/^(?:\$\(|[<>]?\(|`|\{)+/, '').replace(/["'\\]/g, '').split('/').pop() ?? '')
    const runs = (w: string) => SHELL_WORDS.has(plain(w)) || RUNS_ITS_ARGS.has(plain(w)) || WRAPPERS.has(plain(w)) || /^(?:powershell|pwsh|cmd)(?:\.exe)?$/i.test(plain(w)) // issue 136: a body fed to PowerShell or cmd is run
    const shellIn = (s: string) => s.split(/\s+/).some(runs) || /^(?:docker(?:\s+compose)?|docker-compose|podman|kubectl)\s+(?:exec|run)\b/.test(s.trim())
    // `git commit -m "$(cat <<'EOF' ... EOF )"`: only a known text sink (git commit, gh pr/issue/release) takes the body as one message word; anywhere else it may be run, so it is kept
    const textSink = /^\s*(?:\w+=\S*\s+)*(?:git(?:\s+-C\s+\S+)?\s+commit|gh\s+(?:pr|issue|release)\s+\S+)\b/.test(lead)
    const quotedMessage = textSink && /\$\(\s*(?:cat|tee)\s*$/.test(lead) && ((lead.replace(/\\./g, '').match(/"/g) ?? []).length % 2 === 1)
    const leadRest = quotedMessage ? lead.replace(/\$\(\s*(?:cat|tee)\s*$/, '') : lead
    // fail closed: the body is dropped only when nothing around the marker could run it (no shell word, pipe, substitution or backtick)
    // a plain pipe after the marker is let through when every command it feeds only shows, filters or counts text (`python3 - <<'EOF' | head -20`): the body is that text's input, not a command
    const pipedText = (a: string) => {
      if (/;|&|`|\|\||[$<>]\(/.test(a)) return false
      const parts = a.split('|')
      // each stage is the bare sink name, then only short flags (-n), plain words (20, a filename) or a simple quoted pattern: a long option (`sort --compress-program sh`), a redirect or anything else is not understood, so the body is kept
      return parts.slice(1).every((p) => PIPE_SINK_STAGE.test(p) && PIPE_TEXT_SINKS.has(p.trim().split(/\s+/)[0]) && !shellIn(p))
    }
    if (shellIn(lead) || shellIn(after) || (/[|;&`]|[$<>]\(/.test(after) && !pipedText(after)) || /[`]|[$<>]\(/.test(leadRest)) continue
    i = end // skip the body and its delimiter line
  }
  return out.join('\n')
}

// The command split at shell separators (& | ; newline ( ) ` $( ), but not inside quotes: "a; b" is one word. Inside double
// quotes, $( ) and backticks still run, so they still split. Heredoc bodies that only write a file are left out.
export function segmentsWithSeps(command: string): Array<{ text: string; sep: string }> {
  const text = withoutTextHeredocs(command)
  const out: Array<{ text: string; sep: string }> = []
  let cur = ''
  let q: '' | "'" | '"' = ''
  const resume: { close: string; depth: number }[] = [] // a double quote waiting for its $( ) or ` ` to close
  const flush = (sep: string) => {
    out.push({ text: cur, sep })
    cur = ''
  }
  for (let i = 0; i < text.length; i += 1) {
    const c = text[i]
    if (q === "'") {
      cur += c
      if (c === "'") q = ''
      continue
    }
    if (c === '\\') {
      cur += c + (text[i + 1] ?? '')
      i += 1
      continue
    }
    if (q === '"') {
      if (c === '"') {
        q = ''
        cur += c
      } else if (c === '`' || (c === '$' && text[i + 1] === '(')) {
        flush(c === '`' ? '`' : '$(')
        resume.push({ close: c === '`' ? '`' : ')', depth: 0 })
        q = ''
        if (c === '$') i += 1
      } else cur += c
      continue
    }
    const top = resume.at(-1)
    if (top) {
      if (c === '(' && top.close === ')') top.depth += 1
      if (c === top.close && top.depth > 0 && c === ')') {
        top.depth -= 1
        flush(')')
        continue
      }
      if (c === top.close) {
        flush(c)
        resume.pop()
        q = '"'
        continue
      }
    }
    if (c === "'" || c === '"') {
      q = c
      cur += c
    } else if (c === '$' && text[i + 1] === '(') {
      flush('$(')
      i += 1
    } else if ('&|;\n()`'.includes(c)) flush(c)
    else cur += c
  }
  flush('')
  return out
}

export const segmentsOf = (command: string): string[] => segmentsWithSeps(command).map(x => x.text)

// A quoted piece that is one word (`"--prod"`) is an argument the shell would unquote, so it stays; a quoted message with spaces is text and goes.
const QUOTED = /'([^']*)'|"((?:\\.|[^"\\])*)"/g
const withoutQuoted = (seg: string) => seg.replace(QUOTED, (_m, a?: string, b?: string) => ((a ?? b ?? '') !== '' && /^\S+$/.test(a ?? b ?? '') ? (a ?? b ?? '') : ''))

// Commands that run the quoted text they are given (`ssh host "a; b"`, `docker exec c "..."`): each quoted piece is a command line to judge too.
const WRAPPERS = new Set(['env', 'nohup', 'exec', 'nice', 'ionice', 'stdbuf', 'doas', 'timeout', 'setsid', 'chrt', 'command', 'time', 'xargs'])
// Fail closed: behind a wrapper (`env -i A=b ssh ...`, `timeout 5 bash -c ...`) we do not try to work out which word runs, so its quoted text is read as commands.
// Exception (30 Nov, band-tracks: `timeout 30 grep -n -i "cmd.exe" routes.md` was held as a cmd launch): behind timeout, nohup or time, a command that only
// searches or prints text (grep, echo, cat ...) takes its quoted words as text. Only that exact shape is let through: the wrapper's options and its one duration
// are read, and anything else (a variable, a quote, another wrapper such as env, a command not on the list) keeps the fail-closed reading above.
const TEXT_ONLY = new Set(['grep', 'egrep', 'fgrep', 'echo', 'printf', 'cat', 'head', 'tail', 'wc'])
const TIMEOUT_VALUE_OPTION = /^(?:-k|-s|--kill-after|--signal)$/
function textUnderWrapper(seg: string): boolean {
  const words = strip(seg).replace(/^\\/, '').split(/\s+/)
  let i = 0
  for (let step = 0; step < 4 && i < words.length; step += 1) {
    const w = words[i]
    if (/["'$`\\]/.test(w)) return false
    if (w === 'nohup' || w === 'time') { i += 1; continue }
    if (w !== 'timeout') break
    i += 1
    while (i < words.length && words[i].startsWith('-')) {
      if (/["'$`\\]/.test(words[i])) return false
      i += TIMEOUT_VALUE_OPTION.test(words[i]) ? 2 : 1
    }
    if (!/^\d+(?:\.\d+)?[smhd]?$/.test(words[i] ?? '')) return false
    i += 1
  }
  const command = words[i] ?? ''
  return i > 0 && TEXT_ONLY.has(command)
}
const runsQuoted = (seg: string) =>
  !textUnderWrapper(seg) &&
  (RUNS_ITS_ARGS.has(firstWord(seg)) || WRAPPERS.has(firstWord(seg)) || /^(?:docker(?:\s+compose)?|docker-compose|podman|kubectl)\s+(?:exec|run)\b/.test(strip(seg)))
// Issue 803: `xargs grep -l "rm -rf"` searches for the words. Behind xargs, env, nice, timeout or `docker exec NAME`, a grep takes its quoted
// words as a pattern, so no delete is read out of them. Each wrapper's options are read exactly; anything else keeps the fail-closed reading.
const SEARCHERS = new Set(['grep', 'egrep', 'fgrep'])
function searchUnderWrapper(seg: string): boolean {
  const words = strip(seg).replace(/^\\/, '').split(/\s+/)
  let i = 0
  const word = () => words[i] ?? ''
  for (let step = 0; step < 4; step += 1) {
    const w = word()
    if (w === 'nohup') i += 1
    else if (w === 'nice') {
      i += 1
      if (word() === '-n' && /^-?\d+$/.test(words[i + 1] ?? '')) i += 2
      else if (/^-n?\d+$/.test(word())) i += 1
    } else if (w === 'env') {
      i += 1
      while (/^(?:LC_\w+|LANG|TZ)=[\w.@-]*$/.test(word())) i += 1
    } else if (w === 'timeout') {
      i += 1
      while (word().startsWith('-')) {
        if (/["'$`\\]/.test(word())) return false
        i += TIMEOUT_VALUE_OPTION.test(word()) ? 2 : 1
      }
      if (!/^\d+(?:\.\d+)?[smhd]?$/.test(word())) return false
      i += 1
    } else if (w === 'xargs') {
      i += 1
      while (word().startsWith('-')) {
        if (/^-[nPLs]$/.test(word()) && /^\d+$/.test(words[i + 1] ?? '')) i += 2
        else if (word() === '-I' && words[i + 1] === '{}') i += 2
        else if (/^(?:-(?:0|r|t|[nPLs]\d+|I\{\})|--null|--no-run-if-empty|--max-args=\d+|--max-procs=\d+)$/.test(word())) i += 1
        else return false
      }
    } else if ((w === 'docker' || w === 'podman') && words[i + 1] === 'exec') {
      i += 2
      while (word().startsWith('-')) {
        if (/^-[itd]+$/.test(word())) i += 1
        else if (/^(?:-u|--user|-w|--workdir)$/.test(word()) && /^[\w./:-]+$/.test(words[i + 1] ?? '')) i += 2
        else return false
      }
      if (!/^[A-Za-z0-9][\w.-]*$/.test(word())) return false
      i += 1
    } else break
  }
  return i > 0 && SEARCHERS.has(word())
}
// The search exception holds only when what grep prints is just shown: the command is one pipeline, with no second command, group,
// substitution or output file, and every stage after the search is a text filter. (`(env grep ... ; ) | sh` runs the lines.)
// An escaped quote, `$'`, a `#` or a second line can make the quote reading differ from the shell's, so any of them asks.
function onlyShown(command: string, later: Array<{ text: string }>): boolean {
  if (/`|\$\(|#|\\["'\\]|\$['"]/.test(command) || command.trim().includes('\n')) return false
  if (/[;&\n(){}>]|\|\|/.test(withoutQuoted(command).replace(/\d?>&\d|\d?>\s*\/dev\/null|\{\}/g, ' '))) return false
  return later.every(({ text }) => PIPE_SINK_STAGE.test(text) && PIPE_TEXT_SINKS.has(firstWord(text)))
}
const quotedPieces = (seg: string): string[] => Array.from(seg.matchAll(QUOTED), m => m[1] ?? m[2] ?? '').filter(s => s.trim() !== '')

// 16 Dec 2026 (twice): `find`, `git log --grep` and `gh search` that only LOOK for the words "redeploy" and "prod" were held as a production deploy.
// A program that cannot change anything is judged as what it is, not on the words it searches for. The test is on the program and its action word:
// find without an action that runs or changes something, git and gh with a read-only subcommand (gh api only as a plain GET). Anything else,
// and any segment of a pipeline or a `;` list that runs a deploy script, is still judged on its words (the caller splits those into segments first).
const FIND_ACTIONS = /^-(?:exec|execdir|ok|okdir|delete|fprint0?|fprintf|fls)$/
const GIT_READ = new Set(['log', 'grep', 'show', 'diff', 'status', 'ls-files', 'ls-tree', 'blame', 'shortlog', 'rev-parse', 'rev-list', 'describe', 'cat-file', 'reflog'])
// Only these dash words are read as harmless on a read-only git subcommand; any other dash word (a short bundle holding O, an abbreviated long option such as
// --open-files, --ext, --exec, --out) may start a pager, an external diff or a remote helper, so it keeps the old reading. A word without a dash is a value.
const GIT_HARMLESS = /^(?:--|-n|-\d+|-n\d+|-[SG]|-[eilwFEprsvhHInz]|--(?:oneline|stat|name-only|name-status|graph|all|decorate|no-color|no-merges|merges|follow|cached|staged|no-pager|abbrev-commit|reverse|count|line-number|ignore-case|files-with-matches|fixed-strings|extended-regexp|word-regexp|invert-match|full-name|untracked|all-match)|--(?:max-count|grep|since|until|after|before|author|committer|format|pretty|date|abbrev|diff-filter|grep-reflog)=[^=]*)$/
const GH_READ_ACTIONS = new Set(['list', 'view', 'diff', 'checks', 'status'])
const GH_READ_GROUPS = new Set(['issue', 'pr', 'run', 'release', 'repo', 'gist', 'label', 'workflow', 'project', 'cache', 'variable'])
// gh api is a GET unless a method, a field, an input file or a method-override header is given; any short flag cluster holding X, f or F counts
const GH_WRITE_FLAGS = /^(?:-[A-Za-z]*[XfF].*|--method(?:=.*)?|--field(?:=.*)?|--raw-field(?:=.*)?|--input(?:=.*)?)$/
// Fail closed on the rest of the line: a read-only search keeps its pass only when every OTHER part of the command line is a known-inert command
// (a denylist of environment-changing words cannot be complete: functions, eval, source, a write into .git/config). Anything else keeps the old reading.
const INERT_FIRST = new Set(['cd', 'ls', 'pwd', 'echo', 'printf', 'cat', 'head', 'tail', 'wc', 'grep', 'egrep', 'fgrep', 'rg', 'true', 'false', 'date', 'whoami'])
function otherPartsInert(whole: string, seg: string): boolean {
  if (/[`$<]/.test(whole.replace(/\$\{?\w+\}?/g, ''))) return false
  const dup = (x: string) => x.replace(/\d?>&\d/g, ' ').replace(/\s+/g, ' ').trim()
  for (const part of dup(whole.replace(/\n/g, ';')).split(/&&|\|\||;|\||&/)) {
    const text = part.trim()
    if (text === '' || strip(text) === dup(seg)) continue
    if (/^\w+=/.test(text) || /\s--pre\b|--hostname-bin/.test(text)) return false
    if (/>/.test(text.replace(/\d?>&\d|\d?>\s*\/dev\/null/g, ''))) return false
    const first = firstWord(text)
    if (INERT_FIRST.has(first)) continue
    if (first === 'git' || first === 'gh' || first === 'find') {
      if (isReadOnlySearch(first, strip(text), text, text, false)) continue
    }
    return false
  }
  return true
}
function isReadOnlySearch(word: string, seg: string, raw = seg, whole = seg, checkRest = true): boolean {
  // NAME=value before the program (GIT_PAGER=... git log) can make a read-only command run a program; the caller strips it from seg, so read it in raw
  if (/^\s*\w+=/.test(raw) || (checkRest && !otherPartsInert(whole, seg))) return false
  const body = strip(seg).split(/\s+/).slice(1).join(' ')
  // a variable, a substitution or a backslash can hide what the shell really runs: judge such a command on its words as before
  if (/[$`\\]/.test(body)) return false
  const plain = body.split(/\s+/).filter(Boolean).map(x => x.replace(/["']/g, ''))
  if (word === 'find') return !plain.some(x => FIND_ACTIONS.test(x))
  if (word === 'git') {
    // the only global option read here is -C <folder>: -c sets any config (a pager, an external diff), so it keeps the old reading
    let i = 0
    while (plain[i] === '-C') i += 2
    const sub = plain[i] ?? ''
    return GIT_READ.has(sub) && plain.slice(i + 1).every(x => !x.startsWith('-') || GIT_HARMLESS.test(x))
  }
  if (word === 'gh') {
    const [group = '', action = ''] = plain
    if (group === 'search') return true
    if (group === 'api') return !plain.some(x => GH_WRITE_FLAGS.test(x) || /override/i.test(x))
    return GH_READ_GROUPS.has(group) && GH_READ_ACTIONS.has(action)
  }
  return false
}

// Would this segment ship to production? Judged on what the command runs: its quoted text is data unless the command runs
// its arguments, and a word with a "/" is a path (a folder called App--prod-lock or /srv/redeploy/prod is not a flag).
const PROD_FLAG = /^--prod(?:uction)?(?:=.*)?$/i
const PROD_WORD = /^(?:--[\w-]+=)?(?:--)?prod(?:uction)?$/i
function isProdDeploy(seg: string, raw = seg, whole = seg): boolean {
  const word = firstWord(seg)
  if (!/^[A-Za-z0-9_.-]+$/.test(word) || TEXT_CARRIERS.has(word) || isReadOnlySearch(word, seg, raw, whole)) return false
  const body = RUNS_ITS_ARGS.has(word) || /^(?:docker|kubectl)\s+(?:exec|run)\b/.test(seg) ? seg : withoutQuoted(seg)
  // the words as the shell would unquote them: no quotes, no backslashes. A "#" is not stripped as a comment: `vercel '#' --prod` runs.
  const words = body
    .split(/\s+/)
    .map(w => w.replace(/["'\\]/g, ''))
    .filter(Boolean)
  const args = words.filter(w => w.startsWith('-') || !w.includes('/'))
  if (args.some(w => PROD_FLAG.test(w))) return true
  return /redeploy/i.test(word) || args.some(w => /redeploy/i.test(w)) ? args.some(w => PROD_WORD.test(w)) : false
}

// ---- docker run -v / --mount: what a path inside the container is on this machine ----

// A mount of a `docker run`: `kind` says whether its source is a folder on this machine ('host') or a Docker
// volume ('volume': named, anonymous or tmpfs). The source is the text as written, not yet resolved.
export type Mount = { source: string; target: string; kind: 'host' | 'volume' }
// incomplete: the mount list may miss mounts (a compose file, --volumes-from, a flag not read), so an unlisted path is not known to be the container's own
type Scope = { home: string; cwd?: string; vars: Map<string, string | null>; mounts?: Mount[]; incomplete?: boolean; devices: Record<string, string>; uninspected: string[]; timeout?: boolean; exec?: boolean }

// One path an rm names inside a container, seen through the mounts: where it really is.
export type Mapped =
  | { path: string; kind: 'host'; mountAt: string; folder: string; host: string } // folder: the mount's source here; host: the path here (may hold a pattern)
  | { path: string; kind: 'volume'; mountAt: string; volume: string } // a Docker volume, not a folder on this machine
  | { path: string; kind: 'unresolved'; mountAt: string; source: string; why: string } // a host source that cannot be worked out
  | { path: string; kind: 'uncovered'; why: string } // no mount covers it

const newScope = (command: string, env: ScratchEnv): Scope => ({ home: env.home ?? '', vars: assignmentsOf(command, env), devices: env.volumeDevices ?? {}, uninspected: env.uninspectedVolumes ?? [] })

const SUBSTITUTION = /\$\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)|`[^`]*`/g
const SUBST_WORD = '$CMDSUBST'

// The rest of each docker run line with every $( ) and backtick substitution replaced by one unresolvable word
function foldSubstitutionsInDockerRuns(command: string): string {
  return command.replace(/((?:^|[\s;&|(])(?:(?:docker|podman)\s+(?:(?:compose|container)\s+)?run|docker-compose\s+run)\b)([^\n]*)/g, (_m, head: string, tail: string) =>
    head + tail.replace(SUBSTITUTION, SUBST_WORD),
  )
}

const DOCKER_RUN = /^(?:docker|podman)\s+(?:compose\s+|container\s+)?run\b|^docker-compose\s+run\b/

// ---- a container started with no CPU cap and no timeout in front ----
// 19 Oct: one `docker run` with neither took 14.6 of 16 cores and the machine thrashed. Held with the one-line fix.
const DOCKER_WORDS = new Set(['docker', 'podman', 'docker-compose'])
const baseName = (w: string) => w.split('/').pop() ?? w
const COMPOSE_GLOBAL_VALUE = new Set(['-f', '--file', '-p', '--project-name', '--project-directory', '--profile', '--env-file', '--ansi', '--progress', '-H', '--host', '--context'])
const DOCKER_GLOBAL_VALUE = new Set(['-H', '--host', '--context', '-c', '--config', '-l', '--log-level'])
// a flag only caps the container when its value does: --cpus 0 and --cpu-quota -1 mean no limit, and $X is not known to be a number
const CPU_FLAG = /^--(cpus|cpu-quota|cpuset-cpus)(?:=(.*))?$/
const capValue = (flag: string, value: string | undefined): boolean => {
  const v = unquote(value ?? '')
  if (flag === 'cpus') return /^\d+(?:\.\d+)?$/.test(v) && Number(v) > 0
  if (flag === 'cpu-quota') return /^\d+$/.test(v) && Number(v) > 0
  return /^\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*$/.test(v)
}
const isTimeout = (w: string) => /^g?timeout$/.test(baseName(w))
// `timeout [options] DURATION` among the words in front of what runs: the duration must be a positive number of seconds, minutes, hours
// or days, at most a day (`timeout 0` means no limit). Stops at the first shell or docker word.
function timeoutIn(words: string[]): boolean {
  for (let k = 0; k < words.length; k += 1) {
    if (isTimeout(words[k])) {
      let j = k + 1
      while (j < words.length && words[j].startsWith('-')) j += ['-s', '-k', '--signal', '--kill-after'].includes(words[j]) ? 2 : 1
      const m = /^(\d+(?:\.\d+)?)([smhd]?)$/.exec(unquote(words[j] ?? ''))
      if (!m) return false
      const seconds = Number(m[1]) * ({ s: 1, '': 1, m: 60, h: 3600, d: 86400 } as Record<string, number>)[m[2]]
      return seconds > 0 && seconds <= 86400
    }
    if (SHELL_WORDS.has(baseName(words[k])) || DOCKER_WORDS.has(baseName(words[k]))) return false
  }
  return false
}

export const UNLIMITED_FIX =
  'add --cpus N (and a timeout in front), as "timeout <secs> docker run --cpus <n> --memory <m> ...", or run it through "~/.claude/scripts/docker-heavy.sh -- docker ..."'

// detached: -d / --detach, so the container outlives a timeout in front of the docker command and only a cap limits it
export type RunCall = { mode: 'run' | 'compose'; timeout: boolean; detached: boolean; capped: boolean; service?: string; image?: string; files: string[]; projectDir?: string }

// the files, project directory, service and the folder the command is in: the same service in another folder is another key
export const composeKey = (c: Pick<RunCall, 'files' | 'projectDir' | 'service'>, cwd?: string) => `${c.files.join('|')}::${c.projectDir ?? ''}::${c.service ?? ''}::${cwd ?? ''}`

// A segment that starts a container with `docker run` / `docker compose run` (also podman, docker-compose), looking only at the
// options before the image. undefined: not one, or one run through docker-heavy.sh (it adds the limits, the lock and a timeout).
function parseRunCall(seg: string): RunCall | undefined {
  const t = seg.split(/\s+/).filter(Boolean).map(unquote)
  if (t.length === 0) return undefined
  let at = 0
  if (!DOCKER_WORDS.has(baseName(t[0]))) {
    if (!WRAPPERS.has(baseName(t[0]))) return undefined
    at = t.findIndex(w => DOCKER_WORDS.has(baseName(w)))
    if (at < 0) return undefined
  }
  const prefix = t.slice(0, at)
  // docker-heavy.sh adds the limits, the lock and a timeout; it is called as `docker-heavy.sh [options] -- docker ...`
  if (prefix.some(w => baseName(w) === 'docker-heavy.sh') && t[at - 1] === '--') return undefined
  const timeout = timeoutIn(prefix)
  let i = at + 1
  let mode: 'run' | 'compose'
  const files: string[] = []
  let projectDir: string | undefined
  if (baseName(t[at]) === 'docker-compose') mode = 'compose'
  else {
    while (i < t.length && t[i].startsWith('-')) i += DOCKER_GLOBAL_VALUE.has(t[i]) ? 2 : 1
    if (t[i] === 'compose') {
      mode = 'compose'
      i += 1
    } else {
      if (t[i] === 'container') i += 1
      if (t[i] !== 'run') return undefined
      mode = 'run'
      i += 1
    }
  }
  if (mode === 'compose') {
    while (i < t.length && t[i].startsWith('-')) {
      const w = t[i]
      if (w === '-f' || w === '--file') {
        files.push(t[i + 1] ?? '')
        i += 2
      } else if (w.startsWith('--file=')) {
        files.push(w.slice(7))
        i += 1
      } else if (/^-f./.test(w)) {
        files.push(w.slice(2))
        i += 1
      } else if (w === '--project-directory') {
        projectDir = t[i + 1]
        i += 2
      } else if (w.startsWith('--project-directory=')) {
        projectDir = w.slice(20)
        i += 1
      } else i += COMPOSE_GLOBAL_VALUE.has(w) ? 2 : 1
    }
    if (t[i] !== 'run') return undefined
    i += 1
  }
  let capped = false
  let detached = false
  for (; i < t.length; i += 1) {
    const w = t[i]
    if (w === '--') {
      i += 1
      break
    }
    if (!w.startsWith('-')) break
    const flag = CPU_FLAG.exec(w)
    if (flag && capValue(flag[1], flag[2] ?? t[i + 1])) capped = true
    if (w === '--detach' || w.startsWith('--detach=')) detached = true
    else if (!w.startsWith('--') && w.length > 1) {
      // grouped short flags (-itd): a d before the first flag that takes a value
      for (const c of w.slice(1)) {
        if (c === 'd') detached = true
        if (SHORT_VALUE.has(c) || c === 'v') break
      }
    }
    if (w.startsWith('--')) {
      if (!w.includes('=') && RUN_VALUE_ALL.has(w)) i += 1
    } else if (w.length === 2) {
      if (SHORT_VALUE.has(w[1]) || w[1] === 'v') i += 1
    } else {
      const takes = (c: string) => SHORT_VALUE.has(c) || c === 'v'
      if (takes(w[w.length - 1]) && !takes(w[1])) i += 1
    }
  }
  return { mode, timeout, detached, capped, service: mode === 'compose' ? t[i] : undefined, image: mode === 'run' ? t[i] : undefined, files, projectDir }
}

// What an uncapped run starts: its image, or its compose service
export const runTargetOf = (seg: string): string | undefined => {
  const c = parseRunCall(strip(seg))
  return c?.image ?? c?.service
}

// What a compose file says about a service's CPU: 'capped' (cpus, cpu_quota or cpuset as a direct key, or deploy.resources.limits.cpus,
// with a positive value: a `${X}` value never counts), 'none' (a CPU key whose value is no cap, such as 0), 'absent'. Read as text:
// anchors, `extends` and includes are not followed, so a limit set that way is 'absent' and the run stays held.
export function composeServiceLimit(yaml: string, service: string): 'capped' | 'none' | 'absent' {
  // text the reader cannot follow: an include, or a service that merges, extends or resets keys. Such a file is 'none', so the run is held.
  if (/^include\s*:/m.test(yaml)) return 'none'
  const lines = yaml.split('\n')
  const live = (l: string) => l.trim() !== '' && !l.trim().startsWith('#')
  const indentOf = (l: string) => l.length - l.trimStart().length
  const top = lines.findIndex(l => live(l) && /^services\s*:\s*(#.*)?$/.test(l))
  if (top < 0) return 'absent'
  let svcIndent = -1
  let start = -1
  for (let k = top + 1; k < lines.length && start < 0; k += 1) {
    const l = lines[k]
    if (!live(l)) continue
    if (indentOf(l) === 0) break
    if (svcIndent < 0) svcIndent = indentOf(l)
    if (indentOf(l) === svcIndent && /^["']?([^"':\s]+)["']?\s*:/.exec(l.trim())?.[1] === service) {
      // the service must be a plain block: `web: {...}`, `web: *base` or `web: &a` hides its keys from this reader
      if (!/^["']?[^"':\s]+["']?\s*:\s*(#.*)?$/.test(l.trim())) return 'none'
      start = k
    }
  }
  if (start < 0) return 'absent'
  const stack: { indent: number; key: string }[] = []
  let found = false
  for (let k = start + 1; k < lines.length; k += 1) {
    const l = lines[k]
    if (!live(l)) continue
    const indent = indentOf(l)
    if (indent <= svcIndent) break
    if (/<<\s*:|\bextends\s*:|!reset|!override/.test(l)) return 'none'
    while (stack.length > 0 && stack[stack.length - 1].indent >= indent) stack.pop()
    const m = /^\s*["']?([\w.-]+)["']?\s*:\s*(.*?)\s*(?:#.*)?$/.exec(l)
    if (!m) continue
    const path = [...stack.map(x => x.key), m[1]].join('.')
    stack.push({ indent, key: m[1] })
    if (!['cpus', 'cpu_quota', 'cpuset', 'deploy.resources.limits.cpus'].includes(path)) continue
    // a ${VAR} value is unknown (the variable may be set elsewhere), so it never counts as a cap
    const v = unquote(m[2])
    found = true
    if (path === 'cpuset' ? /^\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*$/.test(v) : /^\d+(?:\.\d+)?$/.test(v) && Number(v) > 0) return 'capped'
  }
  return found ? 'none' : 'absent'
}

export const composeServiceCapped = (yaml: string, service: string): boolean => composeServiceLimit(yaml, service) === 'capped'

export type ComposeRun = { key: string; service: string; files: string[]; projectDir?: string; cwd?: string; needsCwd: boolean }

// The `docker compose run` calls in a command that have no timeout in front, so the caller can read each one's compose file for a cpus limit.
export function composeRunsOf(command: string, depth = 0, timeoutFront = false, scope: Scope = newScope(command, {})): ComposeRun[] {
  const out: ComposeRun[] = []
  for (const raw of segmentsOf(command)) {
    const seg = strip(raw).replace(/^\\/, '')
    if (seg === '') continue
    trackCd(seg, command, scope)
    const call = parseRunCall(seg)
    if (call?.mode === 'compose' && call.service && ((!call.timeout && !timeoutFront) || call.detached)) {
      const absolute = (p: string) => p.startsWith('/') || p.startsWith('~/')
      out.push({
        key: composeKey(call, scope.cwd),
        service: call.service,
        files: call.files,
        projectDir: call.projectDir,
        cwd: scope.cwd,
        // a relative -f or project directory, or the default files of the folder, depend on where the shell is
        needsCwd: call.files.length === 0 || call.files.some(f => !absolute(f)) || (call.projectDir !== undefined && !absolute(call.projectDir)),
      })
    }
    const wrapped = /^(?:ba|z)?sh\s+-c\s+(.*)$/.exec(seg)
    const front = timeoutFront || segmentTimeout(seg)
    if (depth < 3 && wrapped) out.push(...composeRunsOf(wrapped[1].replace(/^["']|["']$/g, ''), depth + 1, front, scope))
    else if (depth < 3 && runsQuoted(seg)) for (const piece of quotedPieces(seg)) out.push(...composeRunsOf(piece, depth + 1, front, scope))
  }
  return out
}

// a timeout among the words in front of what the segment runs (`timeout 600 bash -c '...'`), which then covers the quoted text it runs
function segmentTimeout(seg: string): boolean {
  return timeoutIn(seg.split(/\s+/).filter(Boolean))
}

// `cd /full/path` before the command gives it a known $PWD. Anything that may have run in another shell (a "(" in the
// command, pushd, popd, a path that is not plain) leaves $PWD unknown, so a source that uses it keeps holding.
function trackCd(seg: string, command: string, scope: Scope): void {
  if (scope.mounts) return // inside a container its own cd says nothing about this machine
  const m = /^(?:(cd)|pushd|popd)\b\s*(.*)$/.exec(seg)
  if (!m) return
  const arg = unquote(m[2].trim())
  const dir = m[1] && arg !== '' && !/\s/.test(arg) && !withoutTextHeredocs(command).includes('(') ? resolveHostPath(arg, scope) : undefined
  scope.cwd = dir && 'path' in dir ? dir.path : undefined
}

// A path word on this machine: ~ and $HOME, $PWD after a cd, and variables the command set to a plain value. `why` says what blocked it.
function resolveHostPath(word: string, scope: Scope): { path: string } | { why: string } {
  let w = unquote(word)
  if (/`|\$\(/.test(w)) return { why: 'is built by another command when the command runs' }
  if (w === '~' || w.startsWith('~/')) {
    if (!scope.home) return { why: 'starts with ~ and this session does not say where home is' }
    w = scope.home + w.slice(1)
  } else if (w.startsWith('~')) return { why: "starts with another user's ~" }
  let missing = ''
  if (w.includes(SUBST_WORD)) return { why: 'is built by another command when the command runs' }
  w = w.replace(/\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))/g, (_m, a?: string, b?: string) => {
    const name = (a ?? b) as string
    const value = name === 'HOME' ? scope.home || undefined : name === 'PWD' ? scope.cwd : scope.vars.get(name)
    if (value == null) missing = missing || name
    return value ?? ''
  })
  if (missing) {
    return {
      why:
        missing === 'PWD'
          ? 'uses $PWD, which depends on the folder the shell is in, and no `cd` to a full path came before it'
          : `goes through $${missing}, which is not set to a plain path earlier in this command (it may be empty, set elsewhere, or made by mktemp)`,
    }
  }
  if (/[$`]/.test(w)) return { why: 'uses a shell expansion that is only worked out when the command runs' }
  if (!w.startsWith('/')) {
    if (!scope.cwd) return { why: 'is a relative path, which depends on the folder the shell is in' }
    w = `${scope.cwd}/${w}`
  }
  return { path: normalizePath(w) }
}

// Split `SRC:DST:opts` at the colons that are not inside ${...}
function splitColons(spec: string): string[] {
  const parts: string[] = []
  let cur = ''
  let depth = 0
  for (let i = 0; i < spec.length; i += 1) {
    if (spec[i] === '$' && spec[i + 1] === '{') depth += 1
    else if (spec[i] === '}' && depth > 0) depth -= 1
    if (spec[i] === ':' && depth === 0) {
      parts.push(cur)
      cur = ''
    } else cur += spec[i]
  }
  parts.push(cur)
  return parts
}

// a source with a / ~ or $ in it, or starting with a dot (compose reads `.` and `./x` as a path), is a folder here; anything else is a volume name
const HOSTY = /[/~$]|^\./

// what docker accepts as a volume name; any other non-path source is not known to be a volume, so it is judged as a folder
export const VOLUME_NAME = /^[A-Za-z0-9][\w.-]*$/
const kindOf = (source: string): 'host' | 'volume' => (HOSTY.test(source) || !VOLUME_NAME.test(source) ? 'host' : 'volume')

// docker run / compose run flags, so the scan stops at the image and never reads the container's own arguments as mounts
const RUN_BOOL = new Set(['-d', '-i', '-t', '-q', '-P', '-T', '--detach', '--interactive', '--tty', '--rm', '--privileged', '--init', '--read-only', '--no-healthcheck', '--oom-kill-disable', '--publish-all', '--sig-proxy', '--disable-content-trust', '--quiet', '--no-deps', '--service-ports', '--no-TTY', '--build', '--use-aliases', '--remove-orphans', '--quiet-pull', '--help'])
const RUN_VALUE = new Set(['-a', '-c', '-e', '-h', '-l', '-m', '-p', '-u', '-w', '--add-host', '--annotation', '--attach', '--blkio-weight', '--blkio-weight-device', '--cap-add', '--cap-drop', '--cgroup-parent', '--cgroupns', '--cidfile', '--cpu-period', '--cpu-quota', '--cpu-rt-period', '--cpu-rt-runtime', '--cpu-shares', '--cpus', '--cpuset-cpus', '--cpuset-mems', '--detach-keys', '--device', '--device-cgroup-rule', '--device-read-bps', '--device-read-iops', '--device-write-bps', '--device-write-iops', '--dns', '--dns-option', '--dns-search', '--domainname', '--entrypoint', '--env', '--env-file', '--expose', '--gpus', '--group-add', '--health-cmd', '--health-interval', '--health-retries', '--health-start-period', '--health-timeout', '--hostname', '--ip', '--ip6', '--ipc', '--isolation', '--label', '--label-file', '--link', '--link-local-ip', '--log-driver', '--log-opt', '--mac-address', '--memory', '--memory-reservation', '--memory-swap', '--memory-swappiness', '--name', '--network', '--net', '--network-alias', '--oom-score-adj', '--pid', '--pids-limit', '--platform', '--publish', '--pull', '--restart', '--runtime', '--security-opt', '--shm-size', '--stop-signal', '--stop-timeout', '--storage-opt', '--sysctl', '--tmpfs', '--ulimit', '--user', '--userns', '--uts', '--volume-driver', '--workdir', '--cap', '--entrypoint'])
const SHORT_BOOL = new Set(['d', 'i', 't', 'q', 'P', 'T'])
const SHORT_VALUE = new Set(['a', 'c', 'e', 'h', 'l', 'm', 'p', 'u', 'w'])
const RUN_VALUE_ALL = new Set([...RUN_VALUE, '-v', '--volume', '--mount', '--volumes-from'])

// The mounts a `docker run` / `docker compose run` gives its container: -v, --volume and --mount, in the forms docker accepts,
// read from the options before the image only. `incomplete` says the list may miss mounts: a compose service brings its own,
// --volumes-from and --mount forms or flags not understood are not listed.
function parseMounts(seg: string): { mounts: Mount[]; incomplete: boolean } {
  const t = seg.split(/\s+/).map(unquote)
  const out: Mount[] = []
  let incomplete = /\bcompose\b|^docker-compose\b/.test(seg.split(/\s+run\b/)[0] ?? '')
  const volume = (spec: string) => {
    const [first, second] = splitColons(spec)
    if (second === undefined) {
      if (first.startsWith('/')) out.push({ source: '', target: first, kind: 'volume' }) // anonymous volume
      else incomplete = true
    } else if (second.startsWith('/')) out.push({ source: first, target: second, kind: kindOf(first) })
    else incomplete = true
  }
  const mount = (spec: string) => {
    const kv = new Map(spec.split(',').map(p => [p.slice(0, p.indexOf('=')), p.slice(p.indexOf('=') + 1)] as const))
    const type = kv.get('type') ?? kv.get('Type')
    const source = kv.get('source') ?? kv.get('src') ?? ''
    const target = kv.get('target') ?? kv.get('destination') ?? kv.get('dst')
    if (!target?.startsWith('/') || (type === 'bind' && !source)) {
      incomplete = true
      return
    }
    // a volume made over a host folder with the local driver (volume-opt=device=/path) is that folder
    const device = /device=([^,]+)/.exec(spec)?.[1]
    if (device) out.push({ source: device, target, kind: 'host' })
    else if (type === 'bind') out.push({ source, target, kind: 'host' })
    else if (type === 'tmpfs') out.push({ source, target, kind: 'volume' })
    else if (type === 'volume') out.push({ source, target, kind: source === '' ? 'volume' : kindOf(source) })
    else out.push({ source, target, kind: kindOf(source) })
  }
  // the next word is this flag's value
  const takes = (i: number, use: (v: string) => void): number => {
    if (t[i + 1] === undefined) {
      incomplete = true
      return i
    }
    use(t[i + 1])
    return i + 1
  }
  let i = t.findIndex(w => w === 'run') + 1
  let imageSeen = false
  for (; i < t.length; i += 1) {
    const w = t[i]
    if (/["']/.test(w)) incomplete = true // a quote left in a word: a value with spaces split the words, so what follows may be misread
    if (w === '--' || !w.startsWith('-')) {
      // the image (or the compose service) starts what the container runs; a word that is not a plausible one means the scan lost its place
      const image = w === '--' ? t[i + 1] : w
      if (image === undefined || !/^[\w][\w./:@-]*$/.test(image)) incomplete = true
      imageSeen = true
      break
    }
    if (w === '-v' || w === '--volume') i = takes(i, volume)
    else if (w === '--mount') i = takes(i, mount)
    else if (w.startsWith('--volume=')) volume(unquote(w.slice(9)))
    else if (w.startsWith('--mount=')) mount(unquote(w.slice(8)))
    else if (w.startsWith('--volumes-from')) {
      incomplete = true
      if (w === '--volumes-from') i += 1
    } else if (w.startsWith('--')) {
      if (RUN_BOOL.has(w) || w.includes('=')) continue
      if (RUN_VALUE.has(w)) i += 1
      else incomplete = true // a flag not known: whether it takes a value is a guess
    } else if (w.length === 2) {
      if (SHORT_VALUE.has(w[1])) i += 1
      else if (!SHORT_BOOL.has(w[1])) incomplete = true
    } else {
      // grouped short flags (-it, -dv, -itv src:dst) or one with its value attached (-vsrc:dst, -eNAME=x)
      const first = w[1]
      if (first === 'v') volume(unquote(w.slice(2).replace(/^=/, '')))
      else if (SHORT_VALUE.has(first)) continue
      else {
        const letters = [...w.slice(1)]
        const last = letters[letters.length - 1]
        if (!letters.slice(0, -1).every(c => SHORT_BOOL.has(c))) incomplete = true
        else if (last === 'v') i = takes(i, volume)
        else if (SHORT_VALUE.has(last)) i += 1
        else if (!SHORT_BOOL.has(last)) incomplete = true
      }
    }
  }
  return { mounts: out, incomplete: incomplete || !imageSeen }
}

// The names of the Docker volumes a command mounts into a docker run, so the caller can ask docker whether one is really a host folder
export function namedVolumesOf(command: string, depth = 0): string[] {
  const names = new Set<string>()
  for (const text of depth === 0 ? [command, foldSubstitutionsInDockerRuns(command)] : [command]) {
    for (const raw of segmentsOf(text)) {
      const seg = strip(raw).replace(/^\\/, '')
      if (DOCKER_RUN.test(seg)) {
        for (const m of parseMounts(seg).mounts) if (m.kind === 'volume' && m.source !== '') names.add(m.source)
      }
      const wrapped = /^(?:ba|z)?sh\s+-c\s+(.*)$/.exec(seg)
      if (depth < 3 && wrapped) for (const n of namedVolumesOf(wrapped[1].replace(/^["']|["']$/g, ''), depth + 1)) names.add(n)
      else if (depth < 3 && runsQuoted(seg)) for (const piece of quotedPieces(seg)) for (const n of namedVolumesOf(piece, depth + 1)) names.add(n)
    }
  }
  return [...names]
}

// ---- docker exec / podman exec: the text runs inside a container that already exists ----
// 14 Dec: `timeout 200 docker exec agent-e2e-bed bash -c '... rm -rf /run/afa-probe ...'` was held as a delete of /run/afa-probe on this
// machine. The rm runs in the container, so it is judged through that container's mounts (docker inspect): a path a mount does not cover is
// the container's own, a Docker volume is not a folder here, and a path under a bind mount is the host folder it comes from, held as a host rm.
// What the check cannot read (a docker option before `exec`, a container docker cannot be asked about, a privileged one) keeps the host reading.

const EXEC_BOOL = new Set(['-d', '-i', '-t', '--detach', '--interactive', '--tty'])
const EXEC_VALUE = new Set(['-e', '-u', '-w', '--env', '--env-file', '--user', '--workdir', '--detach-keys'])
const EXEC_SHORT_BOOL = new Set(['d', 'i', 't'])
const EXEC_SHORT_VALUE = new Set(['e', 'u', 'w'])
const CONTAINER_NAME = /^[A-Za-z0-9][\w.-]*$/

// The container a segment runs text in: `[timeout N | nohup | time] docker|podman [container] exec [options] CONTAINER ...`, nothing else.
// undefined: not an exec, or one this reading does not trust (a docker option before `exec`, --privileged, an option it does not know,
// a container word that is not a plain name, such as a variable).
export function execCallOf(seg: string): { tool: 'docker' | 'podman'; container: string } | undefined {
  const t = strip(seg).replace(/^\\/, '').split(/\s+/).filter(Boolean)
  let i = 0
  for (let step = 0; step < 4 && i < t.length; step += 1) {
    if (t[i] === 'nohup' || t[i] === 'time') {
      i += 1
    } else if (t[i] === 'timeout') {
      i += 1
      while (i < t.length && t[i].startsWith('-')) i += TIMEOUT_VALUE_OPTION.test(t[i]) ? 2 : 1
      if (!/^\d+(?:\.\d+)?[smhd]?$/.test(t[i] ?? '')) return undefined
      i += 1
    } else break
  }
  const tool = t[i]
  if (tool !== 'docker' && tool !== 'podman') return undefined
  i += 1
  if (t[i] === 'container') i += 1
  if (t[i] !== 'exec') return undefined
  i += 1
  for (; i < t.length; i += 1) {
    const w = t[i]
    if (w === '--' || !w.startsWith('-')) {
      const name = w === '--' ? t[i + 1] : w
      return name !== undefined && CONTAINER_NAME.test(name) ? { tool, container: name } : undefined
    }
    if (w.startsWith('--')) {
      if (w === '--privileged' || w.startsWith('--privileged=')) return undefined
      if (EXEC_BOOL.has(w) || w.includes('=')) continue
      if (EXEC_VALUE.has(w)) i += 1
      else return undefined
    } else if (w.length === 2) {
      if (EXEC_SHORT_VALUE.has(w[1])) i += 1
      else if (!EXEC_SHORT_BOOL.has(w[1])) return undefined
    } else {
      // grouped short flags (-it, -itu root) or one with its value attached (-uroot)
      const letters = [...w.slice(1)]
      const at = letters.findIndex(c => !EXEC_SHORT_BOOL.has(c))
      if (at < 0) continue
      if (!EXEC_SHORT_VALUE.has(letters[at])) return undefined
      if (at === letters.length - 1) i += 1
    }
  }
  return undefined
}

// Every exec call of a command, in order, found at its top level and inside `sh -c` and wrappers, but not inside another exec's own text.
function execCallsIn(command: string, depth: number): { tool: 'docker' | 'podman'; container: string }[] {
  const calls: { tool: 'docker' | 'podman'; container: string }[] = []
  for (const raw of segmentsOf(command)) {
    const seg = strip(raw).replace(/^\\/, '')
    const call = execCallOf(seg)
    if (call) {
      calls.push(call)
      continue
    }
    const wrapped = /^(?:ba|z)?sh\s+-c\s+(.*)$/.exec(seg)
    if (depth < 3 && wrapped) calls.push(...execCallsIn(wrapped[1].replace(/^["']|["']$/g, ''), depth + 1))
    else if (depth < 3 && runsQuoted(seg)) for (const piece of quotedPieces(seg)) calls.push(...execCallsIn(piece, depth + 1))
  }
  return calls
}

// The containers a command runs text in, so the caller can ask docker (or podman) what each one mounts. At most a handful are asked about.
// What docker reports now is only what the command sees if nothing in the command changes it, so this answers only for a command where every
// docker or podman word is one of these exec calls: a `docker run --name`, `docker rm`, `docker compose up`, `docker cp`, `docker start`, a docker
// word inside the text an exec runs, or a variable that points docker elsewhere (DOCKER_HOST and the like) leaves the host reading in place.
export function execContainersOf(command: string): { tool: 'docker' | 'podman'; container: string }[] {
  const calls = execCallsIn(command, 0)
  // A word after a slash (`/usr/bin/docker rm c`) counts too: counting more words only gives the host reading back.
  const engineWords = command.match(/(?<![\w.-])(?:docker(?:-compose)?|podman(?:-compose)?|nerdctl|buildah|kubectl|ctr|crictl)(?![\w.-])/gi)?.length ?? 0
  if (calls.length === 0 || engineWords !== calls.length || /\b(?:DOCKER|PODMAN|CONTAINER)_[A-Z_]*|--context\b|\bdocker\s+context\b/i.test(command)) return []
  // One entry per engine and container: a docker container and a podman container can share a name and mount different things.
  return [...new Map(calls.map(c => [`${c.tool}:${c.container}`, c])).values()].slice(0, 5)
}

// What `docker container inspect --format {{.HostConfig.Privileged}}|{{.HostConfig.PidMode}}|{{json .Mounts}}` printed, as the mounts of the container.
// null: a privileged container or one sharing the host's process space (it can reach the host without a mount), or an answer that is not understood.
export function mountsOfInspect(stdout: string): Mount[] | null {
  const m = /^(true|false)\|([^|\n]*)\|(.*)$/s.exec(stdout.trim())
  if (!m || m[1] === 'true' || m[2].trim().toLowerCase().startsWith('host')) return null
  let list: unknown
  try {
    list = JSON.parse(m[3] === 'null' ? '[]' : m[3])
  } catch {
    return null
  }
  if (!Array.isArray(list)) return null
  const out: Mount[] = []
  for (const x of list as Record<string, unknown>[]) {
    const target = typeof x?.Destination === 'string' ? x.Destination : ''
    if (!target.startsWith('/')) return null
    const source = typeof x.Source === 'string' ? x.Source : ''
    if (x.Type === 'volume') out.push({ source: typeof x.Name === 'string' ? x.Name : '', target, kind: 'volume' })
    else if (x.Type === 'tmpfs') out.push({ source: '', target, kind: 'volume' })
    else if (source.startsWith('/')) out.push({ source, target, kind: 'host' })
    else return null
  }
  return out
}

// Split an rm path at its first pattern character: `base` is the folder the pattern expands in (the whole path when it has none).
export function globBase(path: string): { base: string; glob: boolean } {
  const g = path.search(/[*?[{]/)
  if (g < 0) return { base: path, glob: false }
  return { base: path.slice(0, path.lastIndexOf('/', g)) || '/', glob: true }
}

const under = (parent: string, child: string) => (parent === '/' ? child !== '/' : child.startsWith(`${parent}/`))

// What each path an rm names is, given the mounts of the container it runs in. The mount with the longest target
// holds the path; a mount sitting below the path (or below the folder a pattern expands in) is reached too, because rm
// goes down into it.
function mapRmTargets(targets: string[], mounts: Mount[], scope: Scope): Mapped[] {
  const out: Mapped[] = []
  for (const path of targets) {
    if (/[$`]/.test(path) || !path.startsWith('/')) {
      out.push({
        path,
        kind: 'uncovered',
        why: /[$`]/.test(path)
          ? 'the path goes through a variable the container fills in when it runs'
          : "the path is relative to the container's working directory, which this command does not show",
      })
      continue
    }
    const p = normalizePath(path)
    const { base } = globBase(p)
    const at = (m: Mount) => normalizePath(m.target)
    const cover = mounts
      .filter(m => at(m) === base || under(at(m), base))
      .sort((a, b) => at(b).length - at(a).length)[0]
    const below = mounts.filter(m => under(base, at(m)))
    const entries: Mapped[] = []
    for (const m of [...(cover ? [cover] : []), ...below]) {
      const mountAt = at(m)
      const device = m.kind === 'volume' ? scope.devices[m.source] : undefined
      if (m.kind === 'volume' && scope.uninspected.includes(m.source)) {
        entries.push({ path, kind: 'unresolved', mountAt, source: m.source, why: 'docker could not be asked what this volume is (it may be a host folder)' })
        continue
      }
      if (m.kind === 'volume' && !device) {
        entries.push({ path, kind: 'volume', mountAt, volume: m.source })
        continue
      }
      const r = resolveHostPath(device ?? m.source, scope)
      if ('why' in r) entries.push({ path, kind: 'unresolved', mountAt, source: m.source.replace(SUBST_WORD, '$(...)'), why: r.why })
      else {
        const rest = m === cover ? p.slice(mountAt === '/' ? 0 : mountAt.length) : ''
        entries.push({ path, kind: 'host', mountAt, folder: r.path, host: normalizePath(`${r.path}${rest}`) })
      }
    }
    out.push(
      ...(entries.length > 0
        ? entries
        : [{ path, kind: 'uncovered' as const, why: scope.exec ? 'no mount of the container covers it, so it is a path inside the container itself' : 'no -v or --mount of this command covers it, so it is a path inside the container itself (or in a volume a compose file adds)' }]),
    )
  }
  return out
}

// Nothing to ask about: a Docker volume is not a folder here; a host folder is judged as a host rm would be (own scratch only);
// a path no mount covers is the container's own, held unless it is scratch by the same text rule a host rm gets.
// In a container that already exists (docker exec) a full path no mount covers is that container's own file, not a file on this machine; a path
// that is relative to a working directory the command does not show, or built by a variable, could land in a mount and stays held.
function containerPathIsHarmless(m: Mapped, env: ScratchEnv, incomplete = false, exec = false): boolean {
  if (m.kind === 'volume') return true
  if (m.kind === 'host') return isOwnScratch(m.host, new Map(), env)
  if (m.kind === 'uncovered') return exec ? m.path.startsWith('/') && !/[$`]/.test(m.path) : !incomplete && isOwnScratch(m.path, new Map(), env)
  return false
}

// A lane nobody watches judges the host side: the host paths of a container rm as one host rm, or the reason it cannot.
export function hostRmSegment(h: Hold): { segment: string } | { reason: string } {
  if (h.windows) {
    return { reason: 'a recursive delete sent through PowerShell or cmd cannot be matched against the lane folder (that folder is a Linux path). Use rm -rf with the full absolute path inside your own folder, or leave it out of this job and say in your report that it needs Jonathan to approve it' }
  }
  if (!h.container) return { segment: h.segment }
  const hosts: string[] = []
  for (const m of h.container) {
    if (m.kind === 'host') hosts.push(m.host)
    else if (m.kind === 'unresolved') return { reason: `the mount "${m.source}:${m.mountAt}" is a host folder that ${m.why}, so what "${m.path}" deletes on this machine is unknown` }
    else if (m.kind === 'uncovered') return { reason: `"${m.path}" inside the container: ${m.why}` }
  }
  return { segment: `rm -rf ${hosts.join(' ')}` }
}

// ---- recursive deletes sent through PowerShell or cmd (issue 136) ----
// 22 Nov: `rm -rf "$S"` was held, then the same delete as `powershell.exe ... Remove-Item -LiteralPath $s -Recurse -Force` ran. The same rule
// applies here: a recursive delete through powershell, pwsh or cmd is held unless every target is written out in full and sits in a Windows
// Temp folder (the scratch place on that side). A variable, a pattern, a relative path, a path the check cannot read, or a flag it does not
// know, holds. A net, not a parser.
// Which shell a segment launches: powershell or pwsh ('ps'), cmd ('cmd'), or none. The shell word may sit behind launchers and their options
// (`env FOO=1`, `timeout -k 5 60`, `nice -n 5`, `exec`, `setsid`, `stdbuf -oL`), and may be a quoted path with spaces.
const WIN_LAUNCHER = /^(?:timeout|sudo|env|command|nohup|time|nice|exec|setsid|stdbuf|ionice|chrt|taskset|unbuffer|xargs|doas|watch|flock)$/i
type WinShell = 'ps' | 'cmd'
type WinTok = { text: string; quoted: boolean; sep?: boolean }

function winLauncher(seg: string): WinShell | undefined {
  let afterOption = false
  for (const w of winWords(seg).slice(0, 10)) {
    if (w.sep) return undefined
    const base = w.text.split(/[\\/]/).pop() ?? ''
    if (/^(?:powershell|pwsh)(?:\.exe)?$/i.test(base)) return 'ps'
    if (/^cmd(?:\.exe)?$/i.test(base)) return 'cmd'
    const plain = WIN_LAUNCHER.test(base) || /^[A-Za-z_]\w*=/.test(w.text) || /^\d+(?:\.\d+)?[smhd]?$/.test(w.text)
    const option = !w.quoted && w.text.startsWith('-')
    if (!plain && !option && !afterOption) return undefined
    afterOption = option || /^flock$/i.test(base) // flock takes the lock file as its next word
  }
  return undefined
}

// Words split on spaces outside quotes, quotes taken off. Inside double quotes a backslash-quote is a quote character. An unquoted `;`, `|` or
// `&` (not the one in `2>&1`) ends the command and comes back as its own word with `sep` set; an unquoted brace or parenthesis only ends a word.
// `sq` is false for cmd text, where a single quote is an ordinary character.
function winWords(text: string, sq = true): WinTok[] {
  const out: WinTok[] = []
  let cur = ''
  let has = false
  let quoted = false
  let q = ''
  const flush = () => {
    if (has || cur) out.push({ text: cur, quoted })
    cur = ''; has = false; quoted = false
  }
  for (let i = 0; i < text.length; i += 1) {
    const c = text[i]
    if (q) {
      if (c === '\\' && q === '"' && text[i + 1] === '"') {
        cur += '"'
        i += 1
      } else if (c === q) {
        q = ''
      } else {
        cur += c
      }
    } else if (c === '"' || (sq && c === "'")) {
      q = c
      has = true
      quoted = true
    } else if (/\s/.test(c)) {
      flush()
    } else if (c === ';' || c === '|' || (c === '&' && text[i - 1] !== '>')) {
      flush()
      out.push({ text: ';', quoted: false, sep: true })
    } else if ('{}()'.includes(c)) {
      flush()
    } else { cur += c; has = true }
  }
  flush()
  return out
}

const WIN_DELETE_WORD = /^(?:remove-item|ri|rm|rmdir|rd|del|erase)$/i
const WIN_RECURSE = /^-r(?:e(?:c(?:u(?:r(?:s(?:e)?)?)?)?)?)?(?::\S*)?$/i
// cmd switches, one or several joined: /s, /q, /s/q, /f/s/q, /a:h
const winSwitches = (t: string): string[] | undefined => {
  if (!t.startsWith('/')) return undefined
  const parts = t.slice(1).split('/')
  return parts.every(p => /^[a-z](?::[^/]*)?$/i.test(p)) ? parts.map(p => p[0].toLowerCase()) : undefined
}
const winRecurse = (t: string): boolean => WIN_RECURSE.test(t) || (winSwitches(t)?.includes('s') ?? false)
const WIN_PLAIN_FLAG = /^-(?:force|verbose|whatif|debug|confirm(?::\S*)?|recurse)$/i

// `[System.IO.Directory]::Delete(path, true)`: every call with a second argument is a recursive delete unless that argument is $false. It passes
// only when the path is one quoted literal and the second argument is `$true`; any other shape (a variable, a nested call, `1`) is not sure.
// `(Get-Item $p).Delete($true)` and `[IO.DirectoryInfo]$p).Delete($true)`: any `.Delete(` with an argument other than $false is held (the path cannot be read).
function winDirDeletes(text: string): Array<{ targets: WinTok[]; sure: boolean }> {
  const t = text.replace(/\\(["$])/g, '$1') // what bash did to \" and \$ inside double quotes
  const found: Array<{ targets: WinTok[]; sure: boolean }> = []
  const callArgs = (from: number): string[] => {
    const args: string[] = []
    let cur = ''
    let depth = 1
    let q = ''
    for (let i = from; i < t.length && depth > 0; i += 1) {
      const c = t[i]
      if (q) { if (c === q) q = ''; cur += c; continue }
      if (c === '"' || c === "'") q = c
      else if (c === '(') depth += 1
      else if (c === ')') { depth -= 1; if (depth === 0) break }
      else if (c === ',' && depth === 1) { args.push(cur.trim()); cur = ''; continue }
      cur += c
    }
    args.push(cur.trim())
    return args
  }
  for (const m of t.matchAll(/\bDirectory\]::Delete\s*\(/gi)) {
    const args = callArgs((m.index ?? 0) + m[0].length)
    if (args.length < 2 || /^\$false$/i.test(args[1])) continue
    const literal = /^(["'])[^"']*\1$/.test(args[0])
    found.push({ targets: [{ text: literal ? unquote(args[0]) : args[0], quoted: true }], sure: literal && /^\$true$/i.test(args[1]) })
  }
  for (const m of t.matchAll(/\.Delete\s*\(/gi)) {
    const args = callArgs((m.index ?? 0) + m[0].length)
    if (args[0] === '' || /^\$false$/i.test(args[0])) continue
    found.push({ targets: [{ text: `<${m[0]}${args.join(', ')})>`, quoted: true }], sure: false })
  }
  return found
}

const WIN_PS_WORD = /^(?:powershell|pwsh)(?:\.exe)?$/i
const WIN_CMD_WORD = /^cmd(?:\.exe)?$/i
const winBase = (t: string): string => t.split(/[\\/]/).pop() ?? ''
// What PowerShell and cmd read as the same word: en, em and horizontal-bar dashes are a dash; a backtick (PowerShell) or caret (cmd) escape and a
// module prefix (`Microsoft.PowerShell.Management\Remove-Item`) are dropped.
function winNorm(t: string, shell: WinShell): string {
  let s = t.replace(/[–—―]/g, '-').replace(/`/g, '')
  if (shell === 'cmd') s = s.replace(/\^/g, '')
  return s.replace(/^[\w.]+\\(?=(?:remove-item|ri|rm|rmdir|rd|del|erase)$)/i, '')
}

// The targets of every recursive delete in this text and any quoted text inside it; `sure` is false when a flag or word was not understood.
function winDeletes(text: string, quotedPiece: boolean, depth: number, shell: WinShell): Array<{ targets: WinTok[]; sure: boolean }> {
  const found: Array<{ targets: WinTok[]; sure: boolean }> = []
  // in cmd text a single quote is an ordinary character, unless a PowerShell is started inside it (its own quotes are then in play)
  const own = winWords(text, !(shell === 'cmd' && depth > 0) || /\b(?:powershell|pwsh)\b/i.test(text)) // a word in quotes holds more text to read; a delete word may itself be quoted (bash takes the quotes off)
  // cmd lets a command word carry its switches (`rd/s/q`): split them off.
  const words: Array<WinTok & { own: boolean }> = []
  for (const w0 of own) {
    const w = w0.sep ? w0 : { ...w0, text: winNorm(w0.text, shell) }
    const m = w.quoted || w.sep ? null : /^(remove-item|ri|rm|rmdir|rd|del|erase)((?:\/[a-z](?::[^/\s]*)?)+)$/i.exec(w.text)
    // what bash did to it: anything inside quotes kept its backslashes
    if (!m) { words.push({ ...w, quoted: w.quoted || quotedPiece, own: w.quoted }); continue }
    words.push({ text: m[1], quoted: quotedPiece, own: false })
    for (const s of m[2].split('/').slice(1)) words.push({ text: `/${s}`, quoted: quotedPiece, own: false })
  }
  const unread = (what: string) => found.push({ targets: [{ text: what, quoted: false }], sure: false })
  // A command the check cannot read is held: base64 that does not decode, text from stdin (`-`, `-File -`, no command at all). A base64 command
  // that decodes is read like any other. This runs on every level of text, under either shell, and on the words as bash left them (quotes off).
  const psAt = words.findIndex(w => !w.sep && WIN_PS_WORD.test(winBase(w.text)))
  const cmdAt = words.findIndex(w => !w.sep && WIN_CMD_WORD.test(winBase(w.text)))
  if (psAt >= 0) {
    for (const [i, w] of words.entries()) {
      if (w.sep) continue
      const next = words[i + 1]
      if (WIN_ENCODED.test(w.text)) {
        const decoded = next && !next.sep ? winDecode(next.text) : undefined
        if (decoded === undefined) unread('<encoded command>')
        else if (depth < 3) found.push(...winDeletes(decoded, true, depth + 1, 'ps'))
        else unread('<encoded command, nested too deep>')
      } else if (w.text === '-') unread('<command from stdin>')
    }
    const rest = []
    for (const w of words.slice(psAt + 1)) { if (w.sep) break; rest.push(w) }
    if (!rest.some(w => !w.text.startsWith('-') || /^--?(?:\?|h|help|version|v)$/i.test(w.text))) unread('<command from stdin>')
  }
  if (cmdAt >= 0) {
    const rest = []
    for (const w of words.slice(cmdAt + 1)) { if (w.sep) break; rest.push(w) }
    if (!rest.some(w => w.text === '/?' || winSwitches(w.text)?.some(s => s === 'c' || s === 'k'))) unread('<command from stdin>')
  }
  for (const [i, w] of words.entries()) {
    if (w.own && /\s/.test(w.text)) {
      if (depth < 3) found.push(...winDeletes(w.text, true, depth + 1, shell))
      else unread(`<text nested too deep: ${w.text.slice(0, 60)}>`) // too deep to read: held, not passed
    }
    if (w.sep || !WIN_DELETE_WORD.test(w.text)) continue
    const args: WinTok[] = []
    for (const a of words.slice(i + 1)) {
      if (a.sep) break
      args.push(a)
    }
    // a splat (`@p`) hides the flags: the delete is held unsure
    const splat = args.some(a => a.text.startsWith('@'))
    if (!splat && !args.some(a => winRecurse(a.text))) continue
    const targets: WinTok[] = []
    let sure = !splat
    for (let k = 0; k < args.length; k += 1) {
      const a = args[k]
      if (winRecurse(a.text) || WIN_PLAIN_FLAG.test(a.text) || winSwitches(a.text)) continue
      if (a.text.startsWith('@')) continue
      if (/^-(?:erroraction|ea)$/i.test(a.text)) { k += 1; continue }
      if (/^-(?:literalpath|path|lp|pspath)$/i.test(a.text)) { if (args[k + 1]) targets.push(args[k + 1]); else sure = false; k += 1; continue }
      if (a.text.startsWith('-')) { sure = false; continue }
      targets.push(a)
    }
    if (targets.length === 0) sure = false
    found.push({ targets, sure })
  }
  found.push(...winDirDeletes(text))
  return found
}

// -EncodedCommand (and its short forms -e, -ec, -enc ...) is base64 of UTF-16LE text: decoded and read, or held when it does not decode.
const WIN_ENCODED = /^-e(?:n(?:c(?:o(?:d(?:e(?:d(?:c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?)?)?)?)?)?)?|c)?$/i
function winDecode(b64: string): string | undefined {
  if (!/^[A-Za-z0-9+/]+={0,2}$/.test(b64) || b64.length % 4 !== 0) return undefined
  let bin: string
  try { bin = atob(b64) } catch { return undefined }
  let s = ''
  for (let i = 0; i + 1 < bin.length; i += 2) s += String.fromCharCode(bin.charCodeAt(i) | (bin.charCodeAt(i + 1) << 8))
  return s !== '' && /^[\t\n\r\x20-\x7e -￿]*$/.test(s) ? s : undefined
}

// A Windows path written out in full, with no variable, pattern, `..`, or doubled backslash, inside a Temp folder (AppData\Local\Temp, Windows\Temp
// or X:\Temp), with something after Temp. A path with backslashes counts only when it was quoted: bash drops the backslashes of an unquoted word.
function winScratch(t: WinTok): boolean {
  const p = t.text
  if (!/^[A-Za-z]:[\\/][\w .\\/-]+$/.test(p) || /\\\\|\/\/|(?:^|[\\/])\.\.?(?:[\\/]|$)/.test(p.slice(2))) return false
  if (p.includes('\\') && !t.quoted) return false
  const raw = p.slice(3).split(/[\\/]+/).filter(Boolean)
  if (raw.some(x => /[. ]$/.test(x))) return false // Windows trims a trailing dot or space: `Temp\...` or `Temp\ ` is Temp itself
  const parts = raw.map(x => x.toLowerCase())
  const i = parts.indexOf('temp')
  if (i < 0 || i >= parts.length - 1) return false
  return i === 0 || (i === 1 && parts[0] === 'windows') || (i >= 2 && parts[i - 1] === 'local' && parts[i - 2] === 'appdata')
}

// The targets of a held recursive delete in one segment, or undefined when there is none or every target is scratch.
export function windowsDeleteHold(seg: string): string[] | undefined {
  const shell = winLauncher(seg)
  if (!shell) return undefined
  const found = winDeletes(seg, false, 0, shell)
  if (found.length === 0) return undefined
  if (found.every(f => f.sure && f.targets.every(winScratch))) return undefined
  return found.flatMap(f => f.targets.map(t => t.text))
}

// Which dangerous patterns a Bash command holds. Best effort, a net and not a
// parser: it splits on shell separators and looks inside sh -c. `hard` ones (force push,
// production deploy) are refused outright where nobody can be asked.
export function classify(command: string, depth = 0, env: ScratchEnv = {}): Hold[] {
  const asWritten = classifyWithEnv(command, depth, env, newScope(command, env))
  // a Python log scan only names a delete: its delete holds are dropped, every other hold is kept
  const holds = depth === 0 && isPythonTextOnly(command) ? asWritten.filter(h => h.kind !== 'rm -rf') : asWritten
  // `docker run -v "$(pwd):/w" img sh -c 'rm ...'`: the splitter cuts the docker run in two at the substitution, so a second
  // look at a copy with each substitution named as one unknown word finds what the cut hid. Only ever adds holds.
  const folded = depth === 0 ? foldSubstitutionsInDockerRuns(command) : command
  if (folded === command) return holds
  const seen = new Set(holds.map(h => `${h.kind}\0${h.segment}`))
  return [...holds, ...classifyWithEnv(folded, depth, env, newScope(folded, env)).filter(h => !seen.has(`${h.kind}\0${h.segment}`))]
}

// A production call counts as a read only when its forwarder script is plain and every remote command is a read.
// The script text comes from env.prodScripts; a path not read yet is asked for through env.prodWanted and held this time. The repo's dotenv file is
// asked for through env.prodWantedEnv instead, so the caller reduces exactly that path, and no other, to its key names.
function prodReadOnly(raw: string, fusedErr: boolean, shape: Map<string, string> | undefined, depth: number, scope: Scope, env: ScratchEnv): boolean {
  // depth 0 only: inside `bash -c` the commands before it are out of sight, and one of them could rewrite the script the hook just read
  if (depth > 0 || !shape || scope.mounts) return false
  const call = parseProdCall(raw.trim(), fusedErr)
  if (!call) return false
  // the script path uses only the assignments the shape check accepted, never the regex over the raw command or the inherited environment
  const script = resolveHostPath(call.script, { ...scope, vars: shape })
  // backstop: the path bash will open is one plain absolute word
  if (!('path' in script) || !/^\/[\w./-]+$/.test(script.path)) return false
  // no hidden last part either (a hidden folder such as .worktrees is fine): the forwarder is a script, never a dotfile such as the dotenv file the caller reduces to key names
  if ((script.path.split('/').pop() ?? '').startsWith('.')) return false
  // no `.` or `..` part, in the word or in any value it expands: the kernel follows a symlink before it folds `..`
  const expanded = call.script.replace(/\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))/g, (_m, a?: string, b?: string) => shape.get((a ?? b) as string) ?? '')
  if (hasDotPart(expanded)) return false
  const text = env.prodScripts?.[script.path]
  if (text === undefined) {
    env.prodWanted?.add(script.path)
    return false
  }
  if (!forwarderIsPlain(text) || !remoteIsRead(call.remote)) return false
  // the one file the forwarder sources must be a version we have reviewed
  const deploy = deployScript(text, scope.home)
  if (deploy === undefined) return false
  return deployCopyIsReviewed(deploy, scope, env) !== undefined
}

// The deploy script at this path must be a reviewed copy (SHA-256 pin) and the dotenv file it loads must hold only allowed key names. Returns the
// pinned text, or undefined; a file not read yet is asked for through env and the answer is "not yet" (held this time).
function deployCopyIsReviewed(deploy: { repo: string; path: string }, scope: Scope, env: ScratchEnv): string | undefined {
  const deployText = env.prodScripts?.[deploy.path]
  if (deployText === undefined) {
    env.prodWanted?.add(deploy.path)
    return undefined
  }
  if (!deployIsPinned(deploy.repo, deployText, env.deployPins)) return undefined
  // the dotenv file it loads: key names only (index.tsx keeps nothing else of the file), every one on the allowlist
  const envPath = `${scope.home}/repos/${deploy.repo}/.env`
  const keys = env.prodScripts?.[envPath]
  if (keys === undefined) {
    env.prodWantedEnv?.add(envPath)
    return undefined
  }
  return deployEnvIsPlain(keys, env.deployEnvKeys) ? deployText : undefined
}

// 26 Oct: the deploy script run straight (`timeout 120 scripts/portainer-deploy.sh deployed-commit --prod`, `bash scripts/portainer-deploy.sh status --prod`) is a read when the script is the reviewed copy and the action is one its own dispatcher marks read-only. `cwd` is where a relative script
// word starts: the session's folder, or the one `cd /abs` the line shape allowed.
function deployReadOnly(raw: string, fusedErr: boolean, shape: Map<string, string> | undefined, depth: number, scope: Scope, env: ScratchEnv, cwd: string | undefined): boolean {
  if (depth > 0 || !shape || scope.mounts || !scope.home.startsWith('/') || hasDotPart(scope.home)) return false
  const call = parseDeployCall(raw.trim(), fusedErr)
  if (!call) return false
  const script = resolveHostPath(call.script, { ...scope, vars: shape, cwd })
  if (!('path' in script)) return false
  const expanded = call.script.replace(/\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))/g, (_m, a?: string, b?: string) => shape.get((a ?? b) as string) ?? '')
  if (hasDotPart(expanded)) return false
  // exactly HOME/repos/NAME/scripts/portainer-deploy.sh, the one place a pin is kept for
  const prefix = `${scope.home}/repos/`
  const suffix = '/scripts/portainer-deploy.sh'
  const repo = script.path.startsWith(prefix) && script.path.endsWith(suffix) ? script.path.slice(prefix.length, script.path.length - suffix.length) : ''
  if (!/^[\w-]+$/.test(repo)) return false
  const text = deployCopyIsReviewed({ repo, path: script.path }, scope, env)
  if (text === undefined) return false
  if (!readOnlyActions(text).has(call.action)) return false
  return call.operand === undefined || ['config-get', 'state-get', 'logs'].includes(call.action)
}

function classifyWithEnv(command: string, depth: number, env: ScratchEnv, scope: Scope): Hold[] {
  const holds: Hold[] = []
  const parts = segmentsWithSeps(command)
  for (const [index, part] of parts.entries()) {
    const raw = part.text
    // `2>&1` is cut at its "&": the piece ends in `2>` and the next one starts with `1`
    const fusedErr = part.sep === '&' && /(?:^|\s)2>\s*$/.test(raw) && /^1\s*$/.test(parts[index + 1]?.text ?? '')
    const seg = strip(raw).replace(/^\\/, '')
    if (seg === '') continue
    trackCd(seg, command, scope)
    // `docker run -v SRC:DST ...`: the text it runs sees its paths through these mounts
    const parsed = DOCKER_RUN.test(seg) ? parseMounts(seg) : undefined
    // `docker exec NAME ...`: the text runs in that container, seen through the mounts docker reported for it (a container docker was not asked about keeps the host reading)
    const exec = parsed ? undefined : execCallOf(seg)
    const execMounts = exec ? env.execMounts?.[`${exec.tool}:${exec.container}`] : undefined
    const inner: Scope = execMounts
      ? { ...scope, mounts: execMounts, incomplete: false, exec: true, timeout: scope.timeout || segmentTimeout(seg) }
      : { ...scope, mounts: parsed ? parsed.mounts : scope.mounts, incomplete: parsed ? parsed.incomplete : scope.incomplete, exec: parsed ? false : scope.exec, timeout: scope.timeout || segmentTimeout(seg) }
    const wrapped = /^(?:ba|z)?sh\s+-c\s+(.*)$/.exec(seg)
    if (wrapped && depth < 3) {
      holds.push(...classifyWithEnv(wrapped[1].replace(/^["']|["']$/g, ''), depth + 1, env, inner))
    } else if (depth < 3 && runsQuoted(seg)) {
      const searching = depth === 0 && searchUnderWrapper(seg) && onlyShown(command, parts.slice(index + 1))
      for (const piece of quotedPieces(seg)) holds.push(...classifyWithEnv(piece, depth + 1, env, inner).filter(h => !(searching && h.kind === 'rm -rf')))
    }
    const t = seg.split(/\s+/)
    const flags = t.filter(x => x.startsWith('-'))
    // the words the command itself gets: a quoted message with spaces (`git commit -m "fix push -f"`) is text, not words
    const bare = withoutQuoted(seg).split(/\s+/).filter(Boolean)
    const add = (kind: HeldKind, hard: boolean) => holds.push({ kind, hard, segment: seg })

    if (/^(?:\S*\/)?tmux$/.test(t[0])) {
      const invocation = tmuxInvocation(t)
      if (!invocation.privateSocket && invocation.command === 'kill-server') {
        add('tmux shared lanes', true)
      } else if (!invocation.privateSocket && invocation.command === 'kill-session') {
        const args = t.slice(invocation.index + 1)
        const targetsLanes = args.some(
          (arg, i) => (arg === '-t' && args[i + 1] === 'lanes') || /^-t=?lanes$/.test(arg),
        )
        if (targetsLanes) add('tmux shared lanes', true)
      }
    }
    if (/^(?:\S*\/)?rm$/.test(t[0])) {
      const r = flags.some(f => /^-[^-]*[rR]/.test(f) || f === '--recursive')
      const f = flags.some(f => /^-[^-]*f/.test(f) || f === '--force')
      if (r && f && scope.mounts && (scope.mounts.length > 0 || scope.incomplete || scope.exec)) {
        // inside a container that has mounts: judge each path by what it really is on this machine
        const mapped = mapRmTargets(targetsOf(seg).map(unquote), scope.mounts, scope)
        const risky = mapped.filter(m => !containerPathIsHarmless(m, env, scope.incomplete, scope.exec))
        // in an existing container the card and a lane's refusal name only the paths that reach this machine, not the container's own files beside them
        if (risky.length > 0) holds.push({ kind: 'rm -rf', hard: false, segment: seg, container: scope.exec ? risky : mapped })
      } else if (r && f && !ownScratchTargets(command, env, depth).some(group => group.segment === seg)) {
        add('rm -rf', false)
      }
    }
    const windows = windowsDeleteHold(seg)
    if (windows) holds.push({ kind: 'rm -rf', hard: false, segment: seg, windows })
    const call = parseRunCall(seg)
    if (call && !((call.timeout || scope.timeout) && !call.detached) && !(call.mode === 'run' ? call.capped : (env.composeLimited ?? []).includes(composeKey(call, scope.cwd)))) add('docker run without limits', false)
    if (/^docker\s+(system|volume|image)\s+prune\b/.test(seg)) add(`docker ${t[1]} prune` as HeldKind, false)
    if (/^docker\s+volume\s+(rm|remove)\b/.test(seg)) add('docker volume rm', false)
    if (/^(docker\s+compose|docker-compose)\b/.test(seg) && bare.includes('down')) {
      const after = bare.slice(bare.indexOf('down'))
      if (after.some(x => x === '--volumes' || /^-[^-]*v/.test(x))) add('docker compose down -v', false)
    }
    if (/^git\b/.test(seg) && bare.includes('push')) {
      const after = bare.slice(bare.indexOf('push'))
      // a lease push the caller proved safe (own repo, not the default branch, every dropped commit kept on another remote branch) runs;
      // only the whole command at depth 0 counts, so a wrapper, a second command or another folder keeps the hold
      const [lease] = depth === 0 && env.leaseSafe?.length ? leasePushesOf(command) : []
      const proved = lease !== undefined && (env.leaseSafe ?? []).includes(leaseKeyOf(lease, env.cwd))
      if (!proved && after.some(x => x === '-f' || x.startsWith('--force') || /^\+\S/.test(x))) add('git push --force', true)
    }
    if (
      isProdDeploy(seg, raw, command) &&
      !prodReadOnly(raw, fusedErr, prodLineShape(command, parts, index, fusedErr), depth, scope, env) &&
      !deployReadOnly(raw, fusedErr, prodLineShape(command, parts, index, fusedErr, 'more'), depth, scope, env, parts.slice(0, index).some(p => /^\s*cd\b/.test(p.text)) ? scope.cwd : env.cwd)
    ) {
      add('production deploy', true)
    }
  }
  return holds
}

type OwnScratchGroup = { segment: string; targets: string[] }

// Returns targets from rm -rf segments that are safe scratch locations. This
// uses the same best-effort segmentation as classify, not a full shell parser.
// A relative target counts only when a literal `cd <full path> &&` leads to it (see cwdTracker); the targets returned are the full paths.
export function ownScratchTargets(command: string, env: ScratchEnv = {}, depth = 0): OwnScratchGroup[] {
  const groups: OwnScratchGroup[] = []
  const failed = new Set<string>() // the same words that failed once (say, with no cd before them) never pass on another line
  const parts = segmentsWithSeps(command)
  const cwdAt = cwdTracker(command, env)
  let before = '' // the command up to this segment: a variable counts only if it was set before the rm that uses it
  for (const [index, { text }] of parts.entries()) {
    const assignments = assignmentsOf(before, env)
    before += text + parts[index].sep
    const cwd = cwdAt(index)
    const seg = strip(text).replace(/^\\/, '')
    if (seg === '') continue
    const wrapped = /^(?:ba|z)?sh\s+-c\s+(.*)$/.exec(seg)
    if (wrapped && depth < 3) {
      groups.push(
        ...ownScratchTargets(wrapped[1].replace(/^["']|["']$/g, ''), env, depth + 1).map(
          targets => ({ segment: seg, targets }),
        ),
      )
    }
    const t = seg.split(/\s+/)
    if (!/^(?:\S*\/)?rm$/.test(t[0])) continue
    const flags = t.filter(x => x.startsWith('-'))
    if (
      !flags.some(f => /^-[^-]*[rR]/.test(f) || f === '--recursive') ||
      !flags.some(f => /^-[^-]*f/.test(f) || f === '--force')
    ) continue
    const targets = t.slice(1).filter(x => !x.startsWith('-')).map(unquote)
    // a folder this session made counts only at the top level of a command with no heredoc: a nested or piped-in text may run on another machine
    const madeHere = (word: string) => {
      const folder = depth === 0 && !command.includes('<<') ? madeFolderOf(word, env) : undefined
      // below the folder (or through a trailing slash) a link could be swapped in by another part of the same command
      return folder !== undefined && (word === folder || otherPartsInert(command, seg))
    }
    // a relative word is joined to the folder a guarded cd led to; with none, it stays relative and is held
    const full = targets.map(x => (cwd && x !== '' && !/^[/~$]/.test(x) ? `${cwd}/${x}` : x))
    if (full.length > 0 && full.every((target, i) => !env.linkedOut?.includes(target) && (isOwnScratch(target, assignments, env) || madeHere(targets[i])))) {
      groups.push({ segment: seg, targets: full })
    } else failed.add(seg)
  }
  return groups.filter(g => !failed.has(g.segment))
}

// ---- issue 803: temp folders this session made, and links that lead out of a temp folder ----

// The made folder a full, plain path is (or is inside): no variable, pattern, quote or `..`.
function madeFolderOf(word: string, env: ScratchEnv): string | undefined {
  if (!/^\/var\/tmp\/[\w.+@,=\/-]+$/.test(word) || word.split('/').includes('..')) return undefined
  const path = normalizePath(word)
  return env.made?.find(folder => path === folder || path.startsWith(`${folder}/`))
}

// The mktemp calls of a command in which nothing but mktemp can print a path: every part is `mktemp ...`, `D=$(mktemp ...)`, or an
// echo of such a D. With anything else beside them, another command could show a folder someone else made, so none is trusted.
function soleMktempCalls(command: string): string[] {
  const calls: string[] = []
  const held = new Set<string>()
  for (const part of command.trim().split(/\s*(?:&&|;|\n)\s*/)) {
    if (part === '') continue
    const echo = /^echo[ \t]+("?)\$\{?([A-Za-z_]\w*)\}?\1$/.exec(part)
    if (echo && held.has(echo[2])) continue
    const set = /^([A-Za-z_]\w*)=\$\(([^()]*)\)$/.exec(part)
    const call = (set ? set[2] : part).replace(/[ \t]+2>(?:&1|[ \t]*\/dev\/null)(?=[ \t]|$)/g, '').trim()
    if (!/^(?:\/usr\/bin\/|\/bin\/)?mktemp(?:[ \t]+(?:[\w.+@,=\/-]+|"[\w.+@,=\/-]+"|'[\w.+@,=\/-]+'))*$/.test(call)) return []
    if (set) held.add(set[1])
    calls.push(call)
  }
  return calls
}

// The shape of the path each `mktemp -d` in the command prints, for folders directly in /var/tmp (/tmp and TMPDIR pass already).
export function mktempShapes(command: string): RegExp[] {
  const shapes: RegExp[] = []
  for (const call of soleMktempCalls(command)) {
    const words = call.split(/\s+/).map(unquote)
    let dir: string | undefined
    let template: string | undefined
    let makesFolder = false
    let unclear = false
    for (let i = 1; i < words.length; i += 1) {
      const w = words[i]
      if (w === '--directory' || /^-q*d[dq]*$/.test(w)) makesFolder = true
      else if (w === '-p') dir = words[(i += 1)]
      else if (w.startsWith('--tmpdir=')) dir = w.slice('--tmpdir='.length)
      else if (w === '-q' || w === '--quiet') continue
      else if (w.startsWith('-') || template !== undefined) unclear = true
      else template = w
    }
    if (!makesFolder || unclear) continue
    const name = template ?? 'tmp.XXXXXXXXXX'
    const full = name.startsWith('/') ? name : dir ? `${dir.replace(/\/+$/, '')}/${name}` : ''
    const m = /^(\/var\/tmp\/(?:[\w.+@,=-]*[\w.+@,=-])?)(?<!X)(X{3,})([\w+@,=-]*(?:\.[\w+@,=-]*)*)$/.exec(full)
    if (!m || m[3].includes('XXX')) continue
    const literal = (x: string) => x.replace(/[.+]/g, '\\$&')
    shapes.push(new RegExp(`^${literal(m[1])}[A-Za-z0-9]{${m[2].length}}${literal(m[3])}$`))
  }
  return shapes
}

// The temp paths an allowed delete would reach through folders that could be links: what index.tsx hands to realpath.
// `resolve` is the folder the delete happens in (the whole path when it ends in a slash); it must stay inside `within`.
export function linkChecks(command: string, env: ScratchEnv): Array<{ target: string; resolve: string; within: string[]; whole: boolean }> {
  const roots = ['/tmp', '/var/tmp', env.tmpdir ? normalizePath(env.tmpdir) : undefined].filter((r): r is string => Boolean(r))
  const assignments = assignmentsOf(command, env)
  const checks: Array<{ target: string; resolve: string; within: string[]; whole: boolean }> = []
  for (const { targets } of ownScratchTargets(command, env)) {
    for (const target of targets) {
      let path = target === '~' || target.startsWith('~/') ? `${env.home ?? '~'}${target.slice(1)}` : target
      path = path.replace(/\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))/g, (m, a?: string, b?: string) => {
        const value = assignments.get((a ?? b) as string)
        return typeof value === 'string' ? value : m
      })
      // a path from mktemp or an unreadable word cannot be resolved; isOwnScratch already judged those
      if (!path.startsWith('/') || /[$*?[\]{}]/.test(path) || !roots.some(root => normalizePath(path).startsWith(`${root}/`))) continue
      const whole = /\/\.?$/.test(path)
      const resolve = whole ? path : path.slice(0, path.lastIndexOf('/'))
      if (!whole && !resolve.split('/').includes('..') && roots.includes(normalizePath(resolve))) continue // directly in a temp root: rm removes a link itself
      const made = env.made?.find(folder => normalizePath(path).startsWith(`${folder}/`))
      checks.push({ target, resolve, within: made ? [made] : roots, whole })
    }
  }
  return checks
}

// A delete written inside a Python program read from stdin (a log scan) is text. Only when ALL of this holds, else the command is
// read as written: the marker is on the FIRST line (no earlier quote or comment can change what it means) after bare `python3` or
// `python3 -` (a script, -m or -c would take the body as data and may run it); the quoted marker ends cleanly; the body has no way
// to start a program; and everything after it, on that line and below, only shows or filters text (nothing runs what Python wrote).
const PYTHON_MARK = /^[ \t]*(?:cd[ \t]+[\w./-]+[ \t]*&&[ \t]*)?(?:timeout[ \t]+\d+[smhd]?[ \t]+)?python(?:3(?:\.\d+)?)?(?:[ \t]+-[uIBqsSE]+)*(?:[ \t]+-(?:[ \t]+(?:[\w./][\w./-]*|"\$\w+"))*)?[ \t]*<<[ \t]*(['"])([A-Za-z_]\w*)\1(?=$|[ \t;&|>])([\w \t./;&|>=-]*)$/
// Words that can start a program, matched anywhere (`exec_command`, `create_subprocess_shell`), and the only modules a log scan needs.
// Also the ways to reach one without writing its name (a dunder, vars(), the loaded-module table, a frame), and any letter outside
// ASCII, which Python may read as a plain one.
const PYTHON_RUNS = /system|popen|subprocess|spawn|exec|eval|fork|startfile|getattr|__(?!(?:name|main)__)\w|\b(?:vars|locals|globals|attrgetter|methodcaller|breakpoint|modules|_os|_sys|unlink|rmdir)\b|_getframe|f_builtins|f_globals|f_locals|[^\x00-\x7f]/i
// `os` and `sys` only where imported under their own names or used to look around: an alias, a passed-on module, `sys.path` or an
// import hook (any of which can load code from a file) is not followed.
const onlyLooksAround = (body: string) => !/\b(?:os|sys)\b/.test(body.split(/\n|;/)
  .filter(line => !/^\s*import\s+[\w.]+(?:\s*,\s*[\w.]+)*\s*$/.test(line))
  .join('\n')
  .replace(/\bos\.(?:path|walk|listdir|environ|scandir|stat|getcwd|sep)\b|\bsys\.(?:argv|stdin|stdout|stderr|exit)\b/g, ''))
// a source-encoding line makes Python read other letters than the ones checked here
const ENCODING_LINE = /^[ \t\f]*#.*coding[:=]/m
const SCAN_MODULES = new Set(['re', 'sys', 'os', 'json', 'glob', 'pathlib', 'collections', 'datetime', 'gzip', 'csv', 'itertools', 'time', 'math', 'io', 'argparse', 'string', 'fnmatch', 'textwrap'])
// every line that says `import` is a plain import of those modules
const onlyScanImports = (body: string) => body.split(/\n|;/).filter(line => /\bimport\b/.test(line)).every(line => {
  const from = /^\s*from\s+(\w+)(?:\.\w+)*\s+import\s+[\w*, ()]+(?:#.*)?$/.exec(line)
  const plain = /^\s*import\s+([\w.]+(?:\s+as\s+\w+)?(?:\s*,\s*[\w.]+(?:\s+as\s+\w+)?)*)\s*(?:#.*)?$/.exec(line)
  const names = from ? [from[1]] : plain ? plain[1].split(',').map(name => name.trim().split(/[.\s]/)[0]) : undefined
  return names !== undefined && names.every(name => SCAN_MODULES.has(name))
})
function isPythonTextOnly(command: string): boolean {
  const lines = command.split('\n')
  const m = PYTHON_MARK.exec(lines[0])
  if (!m) return false
  const end = lines.findIndex((line, i) => i > 0 && line === m[2])
  const body = lines.slice(1, end).join('\n')
  if (end < 0 || PYTHON_RUNS.test(body) || ENCODING_LINE.test(body) || !onlyScanImports(body) || !onlyLooksAround(body)) return false
  const after = [m[3], ...lines.slice(end + 1)].join('\n')
  if (!/^[\w \t./;&|>=\n-]*$/.test(after)) return false
  const plain = after.replace(/\d*>&\d*/g, ' ').replace(/\d?>>?[ \t]*[\w./-]+/g, ' ').replace(/\|\|/g, ';')
  // words straight after the marker are arguments to Python, not a new command
  if (plain.split(/[;&|\n]/)[0].trim() !== '') return false
  // the whole first word, so `/tmp/b/cat` is not `cat`
  return plain.split(/;|&&|&|\n/).every(list => {
    const [first, ...filters] = list.split('|')
    return (first.trim() === '' || INERT_FIRST.has(first.trim().split(/\s+/)[0])) && !/--pre\b|--hostname-bin/.test(list) &&
      filters.every(p => PIPE_SINK_STAGE.test(p) && PIPE_TEXT_SINKS.has(p.trim().split(/\s+/)[0]))
  })
}

// The folder each segment runs in, when a literal `cd <full path>` sets it. A cd counts only on a chain of && that starts a list
// (the start, or after ; or a newline), so the later words run only if it worked: after `cd X; rm -rf a`, `cd X || ...`, a pipe,
// a background `&`, a subshell or a substitution, the folder is unknown and a relative target keeps holding.
function cwdTracker(command: string, env: ScratchEnv): (index: number) => string | undefined {
  const segs = segmentsWithSeps(command)
  let before = ''
  // text a heredoc only writes (a python script's parens) is not shell, so it blinds nothing
  const blind = /(?:^|[^$])\(|`|\$\(\s*(?:cd|pushd|popd)\b/.test(withoutTextHeredocs(command)) // a subshell or substitution may hold its own cd
  const folders: Array<string | undefined> = []
  let cwd: string | undefined
  for (let i = 0; i < segs.length; i += 1) {
    const prev = segs[i - 1]
    // `a && b` splits into `a`, an empty piece between the two &, and `b`: the empty piece changes nothing
    if (i >= 1 && prev.sep === '&' && segs[i].sep === '&' && strip(segs[i].text) === '') {
      folders.push(cwd)
      before += segs[i].text + segs[i].sep
      continue
    }
    const andBefore = i >= 2 && prev.sep === '&' && strip(prev.text) === '' && segs[i - 2].sep === '&'
    const startsList = i === 0 || prev.sep === ';' || prev.sep === '\n'
    if (!andBefore) cwd = undefined // anything but && ends what the last cd promised
    const seg = strip(segs[i].text).replace(/^\\/, '')
    const assignments = assignmentsOf(before, env)
    before += segs[i].text + segs[i].sep
    folders.push(cwd)
    const m = /^(cd|pushd|popd)\b\s*(.*)$/.exec(seg)
    if (m) {
      const word = unquote(m[2].trim())
      const guarded = m[1] === 'cd' && !blind && (startsList || andBefore)
      cwd = guarded && word !== '' && !/\s/.test(word) ? literalFolder(word, cwd, assignments, env) : undefined
    }
  }
  return index => folders[index]
}

// A folder word written out in full, once ~ and the command's own literal variables are filled in; undefined for anything else.
function literalFolder(word: string, cwd: string | undefined, assignments: Map<string, string | null>, env: ScratchEnv): string | undefined {
  let w = word
  if (w === '~' || w.startsWith('~/')) {
    if (!env.home) return undefined
    w = env.home + w.slice(1)
  }
  w = w.replace(/\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))/g, (m, a?: string, b?: string) => {
    const value = assignments.get((a ?? b) as string)
    return typeof value === 'string' ? value : m
  })
  if (/[$*?[\]{}`~]/.test(w)) return undefined
  if (!w.startsWith('/')) {
    if (!cwd) return undefined
    w = `${cwd}/${w}`
  }
  return normalizePath(w)
}

// Variables the command sets itself: a literal value, or null for one set from `mktemp` (a fresh temp folder, path unknown).
// A value that names another variable set earlier to a literal is filled in (S=/tmp/x; P=$S/prof gives P=/tmp/x/prof); one that
// names a variable nothing set keeps its `$`, so a target built from it stays held.
function assignmentsOf(command: string, env: ScratchEnv): Map<string, string | null> {
  const assignments = new Map<string, string | null>()
  if (env.tmpdir) assignments.set('TMPDIR', env.tmpdir)
  const mktemp = /(?:^|[;&|\n]\s*)([A-Za-z_]\w*)=\$\(\s*mktemp(?:\s+[^)]*)?\)/g
  for (const match of command.matchAll(mktemp)) assignments.set(match[1], null)
  const literals = /(?:^|[;&|\n]\s*)(?:export\s+)?([A-Za-z_]\w*)=("[^"]*"|'[^']*'|[^\s;&|]+)/g
  const unsure = new Set<string>() // set twice to different things, or by mktemp and by hand: which one the rm sees depends on how the shell ran
  for (const match of command.matchAll(literals)) {
    if (match[2].startsWith('$(')) continue
    const value = unquote(match[2])
    if (assignments.has(match[1]) && assignments.get(match[1]) !== value) unsure.add(match[1])
    assignments.set(match[1], value)
  }
  for (const name of unsure) assignments.delete(name)
  for (let pass = 0; pass < 5; pass += 1) {
    let changed = false
    for (const [name, value] of assignments) {
      if (typeof value !== 'string' || !value.includes('$')) continue
      const next = value.replace(/\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))/g, (m, a?: string, b?: string) => {
        const ref = (a ?? b) as string
        const other = ref === name ? undefined : assignments.get(ref)
        return typeof other === 'string' && !other.includes('$') ? other : m
      })
      if (next !== value) {
        assignments.set(name, next)
        changed = true
      }
    }
    if (!changed) break
  }
  return assignments
}

export const unquote = (value: string) => value.replace(/^(["'])(.*)\1$/, '$2')

function isOwnScratch(
  input: string,
  assignments: Map<string, string | null>,
  env: ScratchEnv,
): boolean {
  if (!input) return false
  let path = input
  const variable = /^\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))(\/.*)?$/.exec(path)
  if (variable ? /[*?[\]{}]/.test(variable[3] ?? '') : /[*?[\]{}]/.test(input)) {
    return false
  }
  if (variable) {
    const name = variable[1] ?? variable[2]
    if (!assignments.has(name)) return false
    const value = assignments.get(name)
    if (value === null) {
      const suffix = normalizePath((variable[3] ?? '').replace(/^\//, ''))
      return !suffix.startsWith('../') && suffix !== '..' && !suffix.startsWith('/')
    }
    if (value === undefined) return false
    path = `${value}${variable[3] ?? ''}`
  } else if (path.startsWith('$')) {
    return false
  }

  if (path === '~' || path.startsWith('~/')) path = `${env.home ?? '~'}${path.slice(1)}`
  else if (path.startsWith('~')) return false
  if (/[$*?[\]{}]/.test(path)) return false
  const normalized = normalizePath(path)

  const cacheNames = new Set([
    '__pycache__',
    '.pytest_cache',
    '.mypy_cache',
    '.ruff_cache',
    '.expo',
    '.turbo',
  ])
  const parts = normalized.split('/').filter(Boolean)
  // A cache name directly in home is user state, not scratch (~/.expo holds the Expo login).
  const parent = `${normalized.startsWith('/') ? '/' : ''}${parts.slice(0, -1).join('/')}`
  const homeLevel = parent === '~' || (env.home !== undefined && parent === normalizePath(env.home))
  if (
    (!homeLevel && cacheNames.has(parts.at(-1) ?? '')) ||
    (parts.at(-2) === 'node_modules' && parts.at(-1) === '.cache')
  ) return true

  const tmpRoots = ['/tmp', env.tmpdir ? normalizePath(env.tmpdir) : undefined].filter(
    (root): root is string => Boolean(root),
  )
  if (normalized.startsWith('/') && tmpRoots.some(
    root => normalized !== root && normalized.startsWith(`${root}/`),
  )) return true

  const laneRoot = `${normalizePath(`${env.home ?? '~'}/.claude/state/lanes`)}/`
  return normalized.startsWith(laneRoot) && normalized.slice(laneRoot.length).split('/').filter(Boolean).length >= 2
}

function normalizePath(path: string): string {
  const absolute = path.startsWith('/')
  const parts: string[] = []
  for (const part of path.split('/')) {
    if (!part || part === '.') continue
    if (part === '..' && parts.length > 0 && parts.at(-1) !== '..') parts.pop()
    else if (part === '..' && !absolute) parts.push(part)
    else if (part !== '..') parts.push(part)
  }
  return `${absolute ? '/' : ''}${parts.join('/')}` || (absolute ? '/' : '.')
}

// Non-flag words after the command word: what an rm names.
export function targetsOf(segment: string): string[] {
  return segment.split(/\s+/).slice(1).filter(x => !x.startsWith('-'))
}

// In plain words: what a held command does, and why it is held. Shown in the "Run it?" question
// and in every refusal, so nobody has to decode `rm -rf` from the log.
export function explain(hold: Hold): { what: string; why: string } {
  const vars = [...hold.segment.matchAll(/\$\{?([A-Za-z_]\w*)/g)].map(m => m[1])
  switch (hold.kind) {
    case 'rm -rf':
      if (hold.container) {
        return {
          what: 'deletes files inside a Docker container; a path under a mounted host folder is deleted on this machine too, with no undo',
          why: 'a mount ties the container path to a real folder here, and the held command does not say which until the mount is read',
        }
      }
      return {
        what: 'deletes the named files and folders and everything inside them, without asking for each one',
        why:
          vars.length > 0
            ? `there is no undo, and the path goes through $${vars[0]}: if $${vars[0]} is empty or unset the path collapses (for example "$${vars[0]}/build" becomes "/build") and the wrong place is deleted`
            : 'there is no undo, and a wrong or empty path deletes far more than meant',
      }
    case 'docker system prune':
    case 'docker image prune':
      return {
        what: 'deletes every unused Docker container, network and image on this machine',
        why: 'one Docker engine is shared by every project here, and another project may need what it removes',
      }
    case 'docker volume prune':
      return {
        what: 'deletes every Docker volume no running container uses (volumes hold databases and uploads)',
        why: 'the data in a deleted volume cannot be brought back',
      }
    case 'docker volume rm':
      return { what: 'deletes the named Docker volumes and the data in them', why: 'the data cannot be brought back' }
    case 'docker compose down -v':
      return {
        what: 'stops the compose stack and deletes its volumes (its database and uploads)',
        why: 'the data in a deleted volume cannot be brought back',
      }
    case 'docker run without limits':
      return {
        what: 'starts a container with no CPU cap and no timeout in front, so it can take every core and keep them',
        why: 'on 19 Oct one such container took 14.6 of 16 cores and the machine stopped answering',
      }
    case 'git push --force':
      return {
        what: "overwrites the branch on the remote with this machine's history",
        why: 'commits other people or machines pushed can be lost',
      }
    case 'production deploy':
      return { what: 'ships to the live production site', why: 'production changes wait for the agreed window' }
    case 'tmux shared lanes':
      return hold.segment.includes('kill-server')
        ? {
            what: "closes every lane window (the tmux session 'lanes'), with no undo; it also closes every other session and window on the default tmux server",
            why: 'all lanes share the default tmux server, so resetting one server closes every lane',
          }
        : {
            what: "closes every lane window (the tmux session 'lanes'), with no undo",
            why: 'all lanes share this tmux session, so ending it closes every lane',
          }
    default:
      return { what: hold.kind, why: 'it is on the held list' }
  }
}

export type LaneEnv = { home: string; hand?: string; tmpdir?: string }

// A lane (AFA_LANE=1) is not asked "Run it?" about a hold whose fix can be named: the refusal says the fix and the lane runs the
// corrected command. A hold with no fix here keeps the dialog. Three holds have one: a relative path in an rm, a scratch folder cleared through a
// variable, and a docker run without limits.
export function laneFix(hold: Hold): string | undefined {
  if (hold.kind === 'docker run without limits') return `Fix: ${UNLIMITED_FIX}. Then run it again.`
  // A PowerShell or cmd delete is not an rm: its segment is the whole shell line, so "run it as rm -rf" would be wrong. No fix is named; the hub is asked.
  if (hold.windows) return undefined
  // A scratch folder cleared through a variable (`rm -rf $S/build`): the variable may be empty, so the hold stays, and the way out is not to delete at all.
  // Only a plain variable the lane set itself ($S, ${SCRATCH}) gets this: $HOME and $PWD are always set, and a $(...) or backtick path is a command's output, so the advice would be wrong for them.
  // They, like before, have no named fix here and keep the dialog.
  if (hold.kind !== 'rm -rf' || hold.container) return undefined
  const targets = targetsOf(hold.segment).map(unquote)
  const fixes: string[] = []
  if (targets.some(x => /^\$(?:\{(?!(?:HOME|PWD)(?!\w))[A-Za-z_]\w*|(?!(?:HOME|PWD)(?!\w))[A-Za-z_])/.test(x))) {
    fixes.push('a path that goes through a variable can collapse to nothing, so it is held. Do not clear a scratch folder to reuse it: make a fresh one each time with `mktemp -d` (nothing to delete) and never clear and reuse one. A folder that must go is deleted by its full absolute path, written out in full (it must be inside your own hand-off folder, a worktree or your scratchpad).')
  }
  if (targets.some(x => x !== '' && !/^[/~$`]/.test(x))) {  // a backtick path is a command's output, not a relative name
    fixes.push('use the full absolute path, written out in full (for "cd /a/b && rm -rf c" write "rm -rf /a/b/c"): a relative name depends on the folder the shell is in, which the guard cannot confirm.')
  }
  // A command that has both (`rm -rf build $S/x`) gets both fixes in one refusal, so the lane does not need two reruns.
  return fixes.length ? `Fix: ${fixes.join(' Also: ')} Then run it again.` : undefined
}

// A lane nobody watches (AFA_LANE_UNATTENDED=1, set by lane.sh) may delete only inside: its own hand-off
// folder (AFA_LANE_HAND) or a worktree under ~/repos/.worktrees. The path must be written out in full: no
// variable, no pattern, no relative path, no `..`. This check is on the words only; a symlink inside an
// allowed folder that points elsewhere is caught by realPathVerdict, which index.tsx runs on the resolved paths.
export function unattendedRoots(env: LaneEnv): string[] {
  const hand = env.hand ? normalizePath(env.hand) : undefined
  return [hand, `${normalizePath(env.home)}/repos/.worktrees`].filter((r): r is string => Boolean(r))
}

// The full paths an rm names, once the words check passed: what index.tsx hands to realpath.
export function unattendedRmPaths(segment: string, env: LaneEnv): string[] {
  const home = normalizePath(env.home)
  return targetsOf(segment)
    .map(unquote)
    .map(t => normalizePath(t === '~' || t.startsWith('~/') ? `${home}${t.slice(1)}` : t))
}

// `real` maps each named path to what realpath says it is; `roots` are the allowed folders, themselves resolved.
// A path that cannot be resolved (empty) is refused, so a failing realpath never opens the door.
export function realPathVerdict(
  real: Array<{ path: string; real: string }>,
  roots: string[],
): { ok: true } | { ok: false; reason: string } {
  for (const r of real) {
    if (!r.real) return { ok: false, reason: `"${r.path}" could not be resolved to its real location, so the delete is refused` }
    if (!roots.some(root => r.real !== root && r.real.startsWith(`${root}/`))) {
      return {
        ok: false,
        reason: `"${r.path}" really points to ${r.real} (through a link), which is outside this lane's own folder and its worktree`,
      }
    }
  }
  return { ok: true }
}

export function unattendedRmVerdict(segment: string, env: LaneEnv): { ok: true } | { ok: false; reason: string } {
  const targets = targetsOf(segment).map(unquote)
  const hand = env.hand ? normalizePath(env.hand) : undefined
  const home = normalizePath(env.home)
  const where = [
    hand ? `this lane's own folder (${hand})` : null,
    `a worktree under ${home}/repos/.worktrees`,
  ].filter(Boolean).join(', ')
  const refuse = (target: string, why: string) => ({
    ok: false as const,
    reason: `"${target}" ${why}. Delete only by a full path inside ${where}, or leave it and say so in your report.`,
  })
  if (targets.length === 0) return refuse('(nothing named)', 'names no path')
  const roots = unattendedRoots(env)
  for (const target of targets) {
    if (/[$`*?[\]{}]/.test(target)) {
      const v = /\$\{?([A-Za-z_]\w*)/.exec(target)
      return refuse(
        target,
        v
          ? `goes through $${v[1]}, which may be empty or unset, so the delete could land on the wrong folder`
          : 'uses a pattern that expands when it runs, so it could match more than meant',
      )
    }
    const path = target === '~' || target.startsWith('~/') ? `${home}${target.slice(1)}` : target
    if (!path.startsWith('/')) return refuse(target, 'is not a full path, so it depends on where the shell happens to be')
    if (path.split('/').includes('..')) return refuse(target, 'climbs out with "..", so it can leave the folder it starts in')
    const full = normalizePath(path)
    if (!roots.some(root => full !== root && full.startsWith(`${root}/`))) {
      return refuse(target, 'is outside the places a lane may clean up (or is one of those places itself)')
    }
  }
  return { ok: true }
}
