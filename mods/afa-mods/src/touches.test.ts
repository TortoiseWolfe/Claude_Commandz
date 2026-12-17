import { describe, expect, test } from 'claude-code/testing'

import { HELD_KINDS, classify, explain } from './lib'
import type { Hold } from './lib'
import { RULE_SAMPLES, cantTell, touches } from './touches'
import type { Probe } from './touches'

const HOME = '/home/t'

// A stand-in for the engine's read-only calls. `files` maps a path to [kind, size, entries]; `programs` maps
// "docker volume ls ..." (the argv joined by spaces, up to the first flag the test cares about) to stdout.
const probe = (
  files: Record<string, [string, number, number]> = {},
  programs: Record<string, string> = {},
  docker = true,
): Probe => ({
  fs: {
    stat: async path => {
      if (!(path in files)) throw new Error('not found')
      return { kind: files[path][0], size: files[path][1] }
    },
    list: async path => Array.from({ length: files[path]?.[2] ?? 0 }, (_, i) => ({ name: `e${i}` })),
    read: async path => (path === 'package.json' ? '{"scripts":{"deploy":"vercel --prod"}}' : ''),
    exists: async path => path === 'package.json',
  },
  process: {
    run: async argv => {
      const key = argv.join(' ')
      const hit = Object.keys(programs).find(k => key.startsWith(k))
      const dockerCall = argv[0] === 'docker'
      if (hit === undefined || (dockerCall && !docker)) return { exitCode: dockerCall && !docker ? 1 : 0, stdout: '' }
      return { exitCode: 0, stdout: programs[hit] }
    },
  },
})

const PROGRAMS: Record<string, string> = {
  'docker system df': 'Images 3 1.2GB\nContainers 2 10MB',
  'docker ps -a': 'old-db (postgres:16)\n',
  'docker image ls': 'repo:tag (200MB)\n',
  'docker volume ls --filter': 'dangling-vol\n',
  'docker volume ls --format': 'pgdata\nuploads\n',
  'docker compose': 'pgdata\nredis\n',
  'git branch --show-current': 'feat/x\n',
  'git config --get branch.feat/x.remote': 'origin\n',
  'git remote get-url origin': 'https://ghp_SECRET@github.com/Org/repo.git\n',
}

const hold = (command: string): Hold => {
  const found = classify(command)
  if (found.length === 0) throw new Error(`no rule holds: ${command}`)
  return found[0]
}

// a fragment of code: a regex literal, a quoted array of commands, an arrow function, a template placeholder
const CODE_FRAGMENT = /=>|\/\^|\\s\+|\$\{|\.test\(|\[\s*['"`]|\bexpect\(|\bconst\b|\bfunction\b/

describe('what a held command would touch, for every rule', () => {
  for (const [kind, samples] of Object.entries(RULE_SAMPLES)) {
    for (const command of samples) {
      test(`${kind}: ${command} says what it does and names targets or says it cannot tell`, async () => {
        const h = classify(command).find(x => x.kind === kind)
        expect(h).toBeDefined()
        const files = { '/home/t/build': ['directory', 4096, 3] as [string, number, number] }
        const text = await touches(probe(files, PROGRAMS), h as Hold, HOME)
        const [head, ...targets] = text.split('\n')
        // (a) the command in plain words
        expect(explain(h as Hold).what.length).toBeGreaterThan(10)
        expect(head.startsWith(kind)).toBe(true)
        // (b) at least one target line, concrete or the plain "can't tell" with a reason
        expect(targets.length).toBeGreaterThan(0)
        for (const line of targets) {
          expect(line.trim().length).toBeGreaterThan(0)
          expect(CODE_FRAGMENT.test(line)).toBe(false)
        }
        const said = targets.join('\n')
        const concrete = /\((dir|file|not found|volume)|\/|branch|container|volume|image|service|host|disk|session|window/.test(said)
        const cant = said.includes("can't tell what this touches: ")
        expect(concrete || cant).toBe(true)
        if (cant) expect(said.split("can't tell what this touches: ")[1].trim().length).toBeGreaterThan(5)
      })
    }
  }

  test('a rule missing from RULE_SAMPLES fails here: every kind classify or explain names is described', () => {
    for (const kind of HELD_KINDS) {
      expect(Object.keys(RULE_SAMPLES)).toContain(kind)
      // explain has plain words for it (its fallback answers with the bare kind)
      expect(explain({ kind, hard: false, segment: '' }).what).not.toBe(kind)
    }
    expect(Object.keys(RULE_SAMPLES).sort()).toEqual([...HELD_KINDS].sort())
    // and the other way: every sample command is held by the rule it is filed under
    for (const [kind, samples] of Object.entries(RULE_SAMPLES)) {
      for (const s of samples) expect(classify(s).map(x => x.kind)).toContain(kind)
    }
  })

  test('an unknown rule still says it cannot tell and why', async () => {
    const text = await touches(probe(), { kind: 'brand new rule', hard: false, segment: 'x y' }, HOME)
    expect(text).toContain("can't tell what this touches: ")
  })
})

describe('rm -rf names each path the way the prompt always did', () => {
  test('a directory shows its size and what is inside, a missing path says not found', async () => {
    const files = { '/home/t/build': ['directory', 4096, 3] as [string, number, number] }
    const text = await touches(probe(files), hold('rm -rf /home/t/build /home/t/missing'), HOME)
    expect(text).toContain('/home/t/build (dir, 4096 bytes, 3 entries at the top level, all removed)')
    expect(text).toContain('/home/t/missing (not found)')
  })
  test('a file shows its size', async () => {
    const files = { '/home/t/a.log': ['file', 12, 0] as [string, number, number] }
    expect(await touches(probe(files), hold('rm -rf /home/t/a.log'), HOME)).toContain('/home/t/a.log (file, 12 bytes)')
  })
  test('~ is read as the home folder', async () => {
    const files = { '/home/t/x': ['directory', 4096, 0] as [string, number, number] }
    expect(await touches(probe(files), hold('rm -rf ~/x'), HOME)).toContain('/home/t/x (dir, 4096 bytes')
  })
  test('a variable or a pattern says it cannot tell, and why', async () => {
    const v = await touches(probe(), hold('rm -rf "$BUILD_DIR"/old'), HOME)
    expect(v).toContain(cantTell('the path goes through $BUILD_DIR, which is only read when the command runs'))
    const g = await touches(probe(), hold('rm -rf dist/*'), HOME)
    expect(g).toContain("can't tell what this touches: the pattern only expands when the command runs")
  })
  test('lists at most 8 targets and says how many were left out', async () => {
    const many = Array.from({ length: 11 }, (_, i) => `/home/t/d${i}`).join(' ')
    const text = await touches(probe(), hold(`rm -rf ${many}`), HOME)
    expect(text).toContain('3 more targets not listed')
  })
})

describe('other rules name their real targets', () => {
  test('tmux holds name every shared lane window and, for kill-server, the rest of the server', async () => {
    const session = await touches(probe(), hold('tmux kill-session -t=lanes'), HOME)
    expect(session).toContain("closes every lane window (the tmux session 'lanes'), with no undo")
    const server = await touches(probe(), hold('tmux kill-server'), HOME)
    expect(server).toContain("closes every lane window (the tmux session 'lanes'), with no undo")
    expect(server).toContain('every other session and window on the default tmux server')
    expect(explain(hold('tmux kill-session -t lanes')).what).toContain("the tmux session 'lanes'")
    expect(explain(hold('tmux kill-server')).what).toContain('every other session and window')
  })
  test('docker volume rm names each volume and whether it exists', async () => {
    const text = await touches(probe({}, PROGRAMS), hold('docker volume rm pgdata cache'), HOME)
    expect(text).toContain('pgdata (volume exists, its data goes)')
    expect(text).toContain('cache (volume not found)')
  })
  test('docker prune names the containers, images or volumes and the disk use; with docker down it says so', async () => {
    const sys = await touches(probe({}, PROGRAMS), hold('docker system prune -af'), HOME)
    expect(sys).toContain('old-db (postgres:16)')
    expect(sys).toContain('Images 3 1.2GB')
    const vol = await touches(probe({}, PROGRAMS), hold('docker volume prune -f'), HOME)
    expect(vol).toContain('dangling-vol')
    const down = await touches(probe({}, PROGRAMS, false), hold('docker volume prune -f'), HOME)
    expect(down).toContain("can't tell what this touches: docker did not answer")
  })
  test('compose down -v lists the volumes the stack declares', async () => {
    const text = await touches(probe({}, PROGRAMS), hold('docker compose down -v'), HOME)
    expect(text).toContain('pgdata')
    expect(text).toContain('redis')
  })
  test('git push --force names branch and remote host, and never a token in the address', async () => {
    const text = await touches(probe({}, PROGRAMS), hold('git push --force origin main'), HOME)
    expect(text).toContain('branch main on remote origin (github.com/Org/repo.git)')
    expect(text).not.toContain('ghp_SECRET')
  })
  test('a force push with no branch named uses the current branch and its remote', async () => {
    const text = await touches(probe({}, PROGRAMS), hold('git push -f'), HOME)
    expect(text).toContain('branch feat/x on remote origin')
  })
  test('a deploy tool names the service; an npm script shows what it runs; an unknown tool says it cannot tell', async () => {
    const v = await touches(probe(), hold('vercel --prod'), HOME)
    expect(v).toContain('service: Vercel')
    const n = await touches(probe(), hold('npm run deploy --production'), HOME)
    expect(n).toContain('script "deploy" in this folder\'s package.json runs: vercel --prod')
    const u = await touches(probe(), hold('mystery-tool --prod'), HOME)
    expect(u).toContain("can't tell what this touches: ")
  })
})

describe('the classifier judges the command itself, not text it only carries', () => {
  for (const command of [
    'claude plugin test mods/afa-mods',
    'cd ~/repos/Claude_Commandz/mods/afa-mods && claude plugin test . 2>&1 | tail -20',
    'bun test src/hooks.test.ts',
    'grep -n -- "--prod" mods/afa-mods/src/lib.ts',
    "cat > notes.txt <<'EOF'\nvercel --prod\nrm -rf /\nEOF",
    "tee out.txt <<EOF\nnetlify deploy --prod\nEOF",
    "cat <<EOF >> notes.md 2>&1\nvercel --prod\nEOF",
    "python3 - <<'EOF' | head -20\nprint('vercel --prod and rm -rf /')\nEOF",
    "python3 - <<'EOF' 2>&1 | grep -v x | sort | uniq -c | tail -5\nprint('git push --force')\nEOF",
    'git commit -m "redeploy prod notes"',
    'tmux send-keys -t lane "I held vercel --prod and git push --force; try again" Enter',
    'echo "do not run vercel --prod yet"',
    "printf '%s\\n' 'git push --force origin main'",
    'git commit -m "document why we refuse rm -rf and vercel --prod"',
    'gh pr create --title "x" --body "never run docker volume prune"',
  ]) {
    test(`holds nothing for: ${command.split('\n')[0]}`, () => {
      expect(classify(command)).toEqual([])
    })
  }
  for (const [command, kind] of [
    ['bash <<EOF\nvercel --prod\nEOF', 'production deploy'],
    ['ssh host "vercel --prod"', 'production deploy'],
    ['bash -c "vercel --prod"', 'production deploy'],
    ['cd x && vercel --prod', 'production deploy'],
    ['git push --force origin main', 'git push --force'],
    ['echo hi; docker volume prune -f', 'docker volume prune'],
    ['cat <<EOF | bash\nvercel --prod\nEOF', 'production deploy'],
    ['cat <<EOF | sh\ngit push --force origin main\nEOF', 'git push --force'],
    ["python3 - <<'EOF' | sh\nvercel --prod\nEOF", 'production deploy'],
    ["python3 - <<'EOF' | head -5 | bash\nvercel --prod\nEOF", 'production deploy'],
    ["cat <<EOF | head -3; bash\nvercel --prod\nEOF", 'production deploy'],
    ["cat <<EOF | tee x || sh\nvercel --prod\nEOF", 'production deploy'],
    ["cat <<EOF | ./run-it\nvercel --prod\nEOF", 'production deploy'],
    ["python3 - <<'EOF' | sort --compress-program=sh\nvercel --prod\nEOF", 'production deploy'],
    ["python3 - <<'EOF' | sort --compress-program sh\nvercel --prod\nEOF", 'production deploy'],
    ["python3 - <<'EOF' | head -5 > out.txt\nvercel --prod\nEOF", 'production deploy'],
    ["python3 - <<'EOF' | grep -f x --exec=y\nvercel --prod\nEOF", 'production deploy'],
    ['sudo bash <<EOF\nvercel --prod\nEOF', 'production deploy'],
    ['env bash <<EOF\nvercel --prod\nEOF', 'production deploy'],
    ['ssh host "ls; docker volume prune -f"', 'docker volume prune'],
    ['ssh host "git push --force origin main"', 'git push --force'],
    ['xargs sh -c "vercel --prod"', 'production deploy'],
    ['docker exec app sh -c "vercel --prod"', 'production deploy'],
    ['cat <<EOF > >(bash)\nvercel --prod\nEOF', 'production deploy'],
    ['bash <(cat <<EOF\nvercel --prod\nEOF\n)', 'production deploy'],
    ['env -i A=b ssh host "vercel --prod"', 'production deploy'],
    ['timeout 30 bash -c "vercel --prod"', 'production deploy'],
    ['nohup ssh host "git push --force origin main"', 'git push --force'],
    ['docker compose exec app sh -c "vercel --prod"', 'production deploy'],
    ['podman exec app sh -c "vercel --prod"', 'production deploy'],
    ['$(echo bash) <<EOF\nvercel --prod\nEOF', 'production deploy'],
    ['"bash" <<EOF\nvercel --prod\nEOF', 'production deploy'],
    ['doas -u root ssh host "vercel --prod"', 'production deploy'],
    ['vercel "--prod"', 'production deploy'],
    ["npm run deploy '--production'", 'production deploy'],
  ] as const) {
    test(`still holds: ${command.split('\n')[0]}`, () => {
      expect(classify(command).map(h => h.kind)).toContain(kind)
    })
  }
})

// 19 Oct, 10:08 AM and 10:09 AM: two read-only `for d in ... Chattanooga-Digital--prod-lock ...` loops were held as a
// "production deploy" and refused by hand. A folder name is not a command word; quoted text is not a command.
describe('19 Oct refusals: a folder name or quoted text is not a deploy', () => {
  const LOOP =
    'for d in ~/repos/.worktrees/Chattanooga-Digital--live-lock ~/repos/.worktrees/Chattanooga-Digital--prod-lock ~/repos/Chattanooga-Digital /tmp/x/scratchpad; do [ -d "$d" ] && echo "$d exists; scratch: $([ -e "$d/scratch" ] && echo PRESENT || echo none)"; done'
  for (const command of [
    LOOP,
    `${LOOP}; grep -n 'rm -rf scratch' ~/repos/Chattanooga-Digital/scripts/fix-settings/*.sh ~/repos/.worktrees/Chattanooga-Digital--*/scripts/fix-settings/*.sh 2>/dev/null | head -5`,
    'ls ~/repos/.worktrees/Chattanooga-Digital--prod-lock',
    'cd ~/repos/.worktrees/Chattanooga-Digital--prod-lock && git status',
    'git -C ~/repos/.worktrees/Chattanooga-Digital--prod-lock log --oneline',
    'cat ~/repos/.worktrees/App--redeploy-prod/notes.md',
    'ls /srv/redeploy/prod',
    'git worktree add ../App--prod-hotfix main',
  ]) {
    test(`a folder name holds nothing: ${command.slice(0, 70)}`, () => {
      expect(classify(command)).toEqual([])
    })
  }
  for (const command of [
    'grep -rn "rm -rf" mods/',
    "rg 'git push --force' mods/",
    'grep -rn "docker volume prune" ~/.claude && echo done',
    'echo "rm -rf /tmp/x then vercel --prod"',
    "printf '%s\n' 'docker compose down -v'",
    'git commit -m "fix push -f handling, never docker volume prune"',
    'git commit -m "$(cat <<\'EOF\'\nfix: the deploy gate\n\nvercel --prod is held; git push --force too.\nrm -rf is held.\nEOF\n)"',
    "git commit -F - <<'EOF'\nvercel --prod\nrm -rf /\nEOF",
    "gh pr create --title t --body \"$(cat <<'EOF'\nWe hold rm -rf and vercel --prod.\nEOF\n)\"",
    "cat > /tmp/note.md <<'EOF'\nredeploy production\nEOF",
  ]) {
    test(`quoted text holds nothing: ${command.split('\n')[0].slice(0, 70)}`, () => {
      expect(classify(command)).toEqual([])
    })
  }
  for (const [command, kind] of [
    ['vercel --prod', 'production deploy'],
    ['vercel deploy --prod --yes', 'production deploy'],
    ['cd ~/repos/.worktrees/Chattanooga-Digital--prod-lock && vercel --prod', 'production deploy'],
    ['./scripts/portainer-deploy.sh --prod', 'production deploy'],
    ['npm run deploy -- --production', 'production deploy'],
    ['app redeploy production', 'production deploy'],
    ['./scripts/redeploy.sh prod', 'production deploy'],
    ['portainer-deploy.sh --env=prod redeploy', 'production deploy'],
    ['rm -rf build', 'rm -rf'],
    ['rm -rf *', 'rm -rf'],
    ['rm -rf ~/repos/Chattanooga-Digital/scripts/*.sh', 'rm -rf'],
    ['rm -rf $UNSET/old', 'rm -rf'],
    ['cd ~/repos/.worktrees/Chattanooga-Digital--prod-lock && rm -rf scratch', 'rm -rf'],
    ['git push origin main --force', 'git push --force'],
    ['git -C ~/x push -f origin main', 'git push --force'],
    ['git push --force-with-lease origin x', 'git push --force'],
    ['git push origin +main', 'git push --force'],
    ['git commit -m "x"; git push -f', 'git push --force'],
    ['echo ok; docker compose -p x down -v', 'docker compose down -v'],
    ['bash <<EOF\nvercel --prod\nEOF', 'production deploy'],
    ['git commit -m "$(cat <<\'EOF\'\nmsg\nEOF\n)" && vercel --prod', 'production deploy'],
  ] as const) {
    test(`still holds: ${command.split('\n')[0].slice(0, 70)}`, () => {
      expect(classify(command).map(h => h.kind)).toContain(kind)
    })
  }
})

// Security review of #65: three ways to slip a real command past the narrower reading.
describe('review of #65: the narrower reading still fails closed', () => {
  for (const [command, kind] of [
    ['NAME="$(cat <<\'EOF\'\nvercel --prod\nEOF\n)"; $NAME', 'production deploy'],
    ['echo "$(cat <<\'EOF\'\nvercel --prod\nEOF\n)" | sh', 'production deploy'],
    ['vercel \'#\' --prod', 'production deploy'],
    ['vercel "#" --prod', 'production deploy'],
    ['vercel --prod=/x', 'production deploy'],
    ['vercel --prod=a/b', 'production deploy'],
    ['vercel --pro\\d', 'production deploy'],
    ['vercel --"prod"', 'production deploy'],
    ['vercel -"-prod"', 'production deploy'],
  ] as const) {
    test(`still holds: ${command.split('\n')[0]}`, () => {
      expect(classify(command).map(h => h.kind)).toContain(kind)
    })
  }
  for (const prefix of ['git -c core.hooksPath=/x', 'git --config-env=core.editor=X', 'git --exec-path=/x', 'FOO=1 git -c alias.x=y']) {
    test(`${prefix} commit keeps the heredoc body`, () => {
      expect(classify(`${prefix} commit -m "$(cat <<'EOF'\nvercel --prod\nEOF\n)"`).map(h => h.kind)).toContain('production deploy')
    })
  }
  test('a commit message heredoc is still message text', () => {
    expect(classify('git commit -m "$(cat <<\'EOF\'\nvercel --prod\nEOF\n)"')).toEqual([])
    expect(classify('git -C ~/x commit -m "$(cat <<\'EOF\'\nvercel --prod\nEOF\n)"')).toEqual([])
  })
})
