import type { LeasePush } from './lib'

// Asking git whether one `git push --force-with-lease=BRANCH:SHA` is safe to run without a dialog (1 Dec 2026, band-tracks' score-tracks push).
// Safe means all of: the remote is one of our own GitHub repositories, the branch is not a default-like one, and every commit the push would
// drop is still on another remote-tracking branch of that remote. The questions are read-only, asked in the repository folder, and any answer
// that is missing, odd or too long is "not safe": the caller then holds the push, as before.
export type GitRun = (argv: string[]) => Promise<{ exitCode: number; stdout: string }>

const DEFAULT_LIKE = new Set(['main', 'master', 'trunk', 'develop', 'development', 'dev', 'production', 'prod', 'stable', 'release', 'HEAD', 'default'])
const OWN_REPO = /^(?:git@github\.com:|https:\/\/github\.com\/|ssh:\/\/git@github\.com\/)TortoiseWolfe\/[A-Za-z0-9_.-]+$/
const MAX_DROPPED = 200

export async function leaseIsSafe(push: LeasePush | undefined, cwd: string | undefined, run: GitRun): Promise<boolean> {
  if (!push || !cwd || !cwd.startsWith('/')) return false
  try {
    const git = async (...args: string[]): Promise<string | undefined> => {
      const r = await run(['git', '-C', cwd, '--no-optional-locks', ...args])
      return r.exitCode === 0 ? r.stdout.trim() : undefined
    }
    if (DEFAULT_LIKE.has(push.ref)) return false
    // a push with no branch named (or HEAD) goes where git's own settings send the checked-out branch: it must be the leased one, on a plain setting
    if (push.bare) {
      if ((await git('symbolic-ref', '--short', 'HEAD')) !== push.ref) return false
      const pd = await git('config', '--get', 'push.default')
      if (pd !== undefined && pd !== 'simple' && pd !== 'current') return false
    }
    const remote = push.remote ?? (await git('config', '--get', `branch.${push.ref}.remote`))
    if (!remote || !/^[A-Za-z0-9_][A-Za-z0-9_.-]*$/.test(remote)) return false
    // the address a push goes to (a pushurl, or an insteadOf rewrite, can differ from the fetch address)
    const url = await git('remote', 'get-url', '--push', remote)
    if (!url) return false
    if (!OWN_REPO.test(url.replace(/\.git$/, ''))) return false
    const head = await git('symbolic-ref', '--short', `refs/remotes/${remote}/HEAD`)
    if (head !== undefined && head === `${remote}/${push.ref}`) return false
    const lease = await git('rev-parse', '--verify', `${push.sha}^{commit}`)
    const src = await git('rev-parse', '--verify', `${push.src}^{commit}`)
    if (!lease || !src || !/^[0-9a-f]{40}$/.test(lease) || !/^[0-9a-f]{40}$/.test(src) || !lease.startsWith(push.sha)) return false
    const dropped = await git('rev-list', `--max-count=${MAX_DROPPED + 1}`, lease, `^${src}`)
    if (dropped === undefined) return false
    const commits = dropped === '' ? [] : dropped.split('\n')
    if (commits.length > MAX_DROPPED || commits.some(c => !/^[0-9a-f]{40}$/.test(c))) return false
    if (commits.length === 0) return true
    // the lease commit is the newest thing the push overwrites; held by another remote branch, it holds everything below it
    const holders = await git('for-each-ref', `--contains=${lease}`, '--format=%(refname)', `refs/remotes/${remote}/`)
    if (holders === undefined) return false
    return holders
      .split('\n')
      .filter(Boolean)
      .some(r => r !== `refs/remotes/${remote}/${push.ref}` && r !== `refs/remotes/${remote}/HEAD`)
  } catch {
    return false
  }
}
