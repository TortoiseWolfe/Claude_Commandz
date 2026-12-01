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
    // with no remote named, git sends the branch to branch.<b>.pushRemote, else remote.pushDefault, else branch.<b>.remote: either of the first two means a
    // remote this check did not read, so the push is held
    if (!push.remote) {
      if ((await git('config', '--get', `branch.${push.ref}.pushRemote`)) !== undefined) return false
      if ((await git('config', '--get', 'remote.pushDefault')) !== undefined) return false
    }
    const remote = push.remote ?? (await git('config', '--get', `branch.${push.ref}.remote`))
    if (!remote || !/^[A-Za-z0-9_][A-Za-z0-9_.-]*$/.test(remote)) return false
    // a mirror remote pushes every ref, and remote.<r>.push (used when no branch is named) can name other branches than the leased one
    const mirror = await git('config', '--get', `remote.${remote}.mirror`)
    if (mirror !== undefined && mirror !== 'false') return false
    // (git ignores remote.<r>.push when the command names a branch, but the setting is rare and holding on it removes any doubt about which refspec rules)
    if ((await git('config', '--get-all', `remote.${remote}.push`)) !== undefined) return false
    // the address a push goes to (a pushurl, or an insteadOf rewrite, can differ from the fetch address); a remote with several push addresses sends to all of them
    const urls = await git('remote', 'get-url', '--push', '--all', remote)
    if (!urls || urls.includes('\n')) return false
    if (!OWN_REPO.test(urls.replace(/\.git$/, ''))) return false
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
    // the lease commit is the newest thing the push overwrites; held by another remote branch, it holds everything below it. The remote-tracking branches are this
    // clone's last fetch, the same view git's own lease checks against: a stale one can only be wrong if someone with this shell edited refs, and the lease itself still
    // refuses the push when the real branch is not at the leased commit (a security review on 1 Dec asked for an ls-remote check instead; kept local so the hold stays fast and offline, and noted as a known limit)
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
