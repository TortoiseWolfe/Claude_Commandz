# Lane board

A picture of the fleet at **http://localhost:8421/**. One screen: a count for each state (the red Blocked box pulses when a lane has been blocked over 3 days), small gauges for the week, today's spend, the Deck and the Console key, five closed sections (Blocked, Working, Done, Idle, Past runs; one open at a time) and the tiles that need Jonathan now, including the ordered list from the newest hub hand-off. The Working gauge names ready jobs for the open lane slots. Hover or focus a lane tile for its full report line, repo, model, age, what blocks it and what moves it forward.

| Color | State | Meaning |
|---|---|---|
| red | Blocked | the lane's report says BLOCKED, at any age (the number on the card); a failed lane from the last 7 days shows beside them and is not counted |
| amber | Ready for Jonathan | the lane is waiting on him, within 3 days |
| blue | Working | the lane is working now |
| green | Done | a lane with a live window said DONE or QUEUE EMPTY; only the last 48 hours are listed, the rest are folded into the count |
| grey | Idle | a lane with a live window that is neither working, blocked nor done: ended or closed lanes, old blocked ones |
| dark grey | Past runs | a finished or dead one-shot run (Copilot, OpenCode, Codex, Gemini, local): it exited and cannot be reused, so it is one count and a list of names, never a tile. Hover a name for what happened |

Only a lane with a live window can be reused, so Done and Idle show only those. A headless run that finished, never wrote a report, or died moves to Past runs.

A blocked tile says **Moves it** (the next action the lane's own report names), **Takes it** (who: Jonathan, Hatch, William, Greg or the hub) and **Link** (the first GitHub address in the report). When the report names none of these the tile says "unknown (the report does not say)"; nothing is guessed from the cause. The Blocked section groups lanes by what blocks them (a guard refusal, an engine out of usage, a model too small, an input missing).

## How it runs

- `site/` is the page (plain HTML, CSS and JavaScript, no build step). It reads `data/model.json` and `data/next.json` every minute (the data itself is rebuilt every 5 minutes by the Windows task) and draws them. It also reads again the moment a hidden or sleeping tab is shown, gives up a read that gets no answer in 15 seconds, and reloads itself when `board.js` on the server changes (the server tells the browser to re-check the page files on every load); text from the data is only ever inserted as text.
- `server.py` and the `Dockerfile` serve `site/` with Python's web server plus three differences: a request whose Host header is not `localhost:8421` or `127.0.0.1:8421` gets 421 (this closes DNS rebinding, where another site's page points its own name at 127.0.0.1), only GET and HEAD are answered with no folder listings, and a Content-Security-Policy allows the page's own files only. A lane's own files (`data/files/`, read-only copies the Windows task makes of files a report names, from lane folders and the lane's repos only) open as they are: a PDF in the browser's viewer, a picture, text, and an HTML page in a sandbox with no scripts. Every card shows the links its report holds as labelled chips (draft, pull request, issue, card, file, page); a card waiting on Jonathan shows them first.
- The container is called `lane-board`, binds `127.0.0.1:8421` only, and sees one folder, `~/.claude/state/lane-board/web/`, read-only, which holds `model.json` and `next.json` and nothing else.
- `data/search.json` is every open item of incoming work (co-op Deck cards as number, title, board and link only; GitHub issues; dated rows; hub-list lines; lanes), made by `global/.claude/scripts/lane_board_search.py` in the task's add_next step (not the 5-minute tick) and read by the page's search box, which filters in the browser by words and by source. It stays on this machine and is ignored by git like the rest of `data/`.
- `model.json` is made by `global/.claude/scripts/lane_board.py`; `next.json` by `global/.claude/scripts/lane_board_next.py`, which reads each blocked lane's report.md with patterns only (no model). Generated state stays out of git: `web/` and `data/` are ignored here.
- **Is it going down?** Each tick, `lane_board.py` counts the headline numbers (Blocked, an old column that now reads 0, Waiting on Jonathan, Failed, Parked) and appends one row to `~/.claude/state/lane-board/history.tsv` only when a count changed (epoch, then the five counts, tab separated; rows older than 60 days are dropped). `model.json` carries them as `trend` (now, yesterday, change, and 14 end-of-day values), and the Blocked and Waiting cards print "Blocked 7, yesterday 9, down 2" with a line. PARKED is its own count and never part of Blocked. The first day has no yesterday, so the card says "first reading" instead.
- **One count.** `blocked_lanes.blocked_state` is the only rule for what is blocked, and the board, the digest and `blocked_lanes.py` all use it: line 1 starts BLOCKED, at any age. A blocked part that is parked until a later date, or whose "Takes it" says nobody because it is dropped, is listed as parked and not counted. All three print NX-01, the tower and the total; the tower figure comes from the board's last reading of the tower's lane list, and says "not read" when there is none. Update NX-01 before the tower: the tower's list carries one new field that an older NX-01 refuses.
- **Keeping lanes from sitting stuck.** A BLOCKED or STEP-FOR-JONATHAN line 1 carries "Takes it: <who>. Moves it: <one action>. Link: <url>. Re-check: <date>." (`lane_board_next.py` reads all four; the page tile shows them). `lane_watch.sh` runs `blocked_lanes.py recheck-due` every 10 minutes and wakes the hub once per lane per date when a Re-check date has passed, or two days after the report when none is given (only for reports under 7 days old, so a first run does not wake every old block). `hub_digest.py`'s Machines section adds "Tower silent N days, M waiting" when the tower's newest note is over 48 hours old and open lines wait on it.
- A Windows task, `\AFA\LaneBoard`, runs `lane_board_task.py run` every 5 minutes (it carries on after a reboot, and catches up on a missed run). That starts the container if it is down, runs a full `lane_board.py tick`, and writes both data files into the web folder. It does not depend on the 15-minute status refresh.

## Commands

```
python3 ~/.claude/scripts/lane_board_task.py build    # build the image from this folder
python3 ~/.claude/scripts/lane_board_task.py run      # start the container and refresh the data once
python3 ~/.claude/scripts/lane_board_task.py install  # register the Windows task (a person runs this)
python3 ~/.claude/scripts/lane_board_task.py url
python3 -I ~/.claude/scripts/lane_board_next.py list --days 7   # blocked lanes, oldest first, with next action, who and link
```

After changing anything under `site/` or `server.py`, run `build`, then `docker rm -f lane-board` and `run`.

## Page test

`global/.claude/scripts/tests/test_lane_board_page.js` runs the real `site/index.html` and `site/board.js` in a node vm against a small fake DOM written in the test (no browser, no npm package), so CI runs it with the other node tests. It checks that a refresh redraws in place (scroll and open sections kept, ended lanes never Blocked, stale-data banner, Past runs). Run it in a container from the repo root:

```
docker run --rm --network none --cpus 1 --memory 512m -v "$PWD:$PWD:ro" -w "$PWD/global/.claude/scripts" node:22-slim node --test tests/test_lane_board_page.js
```
