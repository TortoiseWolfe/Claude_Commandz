# Lane board

A picture of the fleet at **http://localhost:8421/**. One screen: a count for each state (the red Blocked box pulses when a lane has been blocked over 3 days), small gauges for the week, today's spend, the Deck and the Console key, five closed sections (Blocked, Working, Done, Idle, Past runs; one open at a time) and the tiles that need Jonathan now, including the ordered list from the newest hub hand-off. The Working gauge names ready jobs for the open lane slots. Hover or focus a lane tile for its full report line, repo, model, age, what blocks it and what moves it forward.

| Color | State | Meaning |
|---|---|---|
| red | Blocked | the lane's report says BLOCKED or it failed, within 7 days; older ones are Idle |
| amber | Handed over | the lane handed something over, within 3 days; what it asks stands under Needs you now |
| blue | Working | the lane is working now |
| green | Done | a lane with a live window said DONE or QUEUE EMPTY; only the last 48 hours are listed, the rest are folded into the count |
| grey | Idle | a lane with a live window that is neither working, blocked nor done: ended or closed lanes, old blocked ones |
| dark grey | Past runs | a finished or dead one-shot run (Copilot, OpenCode, Codex, Gemini, local): it exited and cannot be reused, so it is one count and a list of names, never a tile. Hover a name for what happened |

Only a lane with a live window can be reused, so Done and Idle show only those. A headless run that finished, never wrote a report, or died moves to Past runs.

A blocked tile says **Moves it** (the next action the lane's own report names), **Takes it** (who: Jonathan, Hatch, William, Greg or the hub) and **Link** (the first GitHub address in the report). When the report names none of these the tile says "unknown (the report does not say)"; nothing is guessed from the cause. The Blocked section puts each lane in one group, by what it waits on: him, another person by name, a date, another lane, the hub, or "not said". The groups add up to the Blocked count. Each lane opens with plain words: what it is, why it is stuck, and what it needs and from whom; its name stands below. What nobody said is named so. A lane that waits on him leads to its question, or says that it has none.

## One number for each word

The same word has the same number everywhere on the page, and in the 3D office, because both count by the same rule (`LaneAsk.standOf`, `waitsOn` and `grouped` in `site/ask.js`).

- **Needs you**: questions for him that have no answer yet. What he answered leaves it at once. A prompt for the hub that waits for his yes counts here too: the office reads it from the hub's message board, and the card shows what it does, its orders and its whole text. A session that waits for his OK in its own window counts as well, as a kind of its own, for as long as the office says that it waits; he answers it there. Apart from it, each with its own number: what is answered, and what asks him nothing.
- **Blocked**: the count card, the light in the header and the groups. How many of them have an open window is said beside it.
- **Working**: lanes under Working on the last reading. Lanes at work now and windows that were busy at the reading are other things, and are called that. A lane at work that the reading did not have says what it is on, when the office passes that on.

## Items that wait: links, files, copying and answers

`site/ask.js` finds what an item's words hold (addresses, files, commands and wording to copy, a yes-or-no question or choices), and `site/asks.js` draws it. The 3D office uses the same `ask.js`, byte for byte, so both read an item the same way. Without these two files the page shows the plain words as before.

A hub may write the fields itself, as lines under the item that open with `Ask:`, `About:`, `Changes:`, `Checked:`, `Not checked:`, `Council:`, `Pick:`, `Why:`, `Yes does:`, `No does:`, `Undo:`, `Choice:`, `Group:`, `Risk:`, `Link:`, `File:`, `Item:`, `Copy:` or `Yours:`. An older page shows them as text. `Group: name | size | what is lost | what the hub recommends` gives one line with a tick box; nothing is ticked beforehand.

The card's headline is the question, whole. Under it, what the item does not say is named as missing. Every item with a question has Yes and No (or its choices), a box for his own words, and "I already answered this". An item without a question says so in its headline, is not counted as needing him, and can be answered in words or sent back. An item whose `Risk:` is a send, delete, payment, access or going live says before the press that it also needs his typed yes, and takes a second press.

The buttons above the cards show one kind at a time, each with the number of its cards. "Needs you" comes first; "Answered" and "Without a question" stand apart.

"Answer them all" puts every open question on one page, each with its number, two lines of what it is about, the hub's recommendation and its buttons; the rest opens in its place. Down and up go through it, Y and N answer, W opens the box. An answer is kept, marked as not sent, until "Send all my answers" sends all of them in one go; he can send with some left open. After that one short line stands there for what still needs his typed yes, like "yes to 103 and 105". The numbers come from the office and are the same on both boards. An older office has neither: there a press is sent at once, as before.

A question that a session stopped on by itself, on its own question card, stands first, with a button for each choice and a box for his own words, and goes out with the same Send. The office hands the answer to that session; the hub gets nothing. What sends, deletes, pays, changes access or goes live has no button there. A session that waits for a permission has no buttons at all: the card says what it wants to do in words, where its window is, and gives one command that opens it. Both need an office that passes this on.

Answers are kept by the 3D office's local service on `127.0.0.1:4327`, in one file, so an answer pressed on one board shows on the other, with where it is: saved, picked up (with the link to its record), done, or not picked up yet. This page's own server stays read only and writes nothing. When the office does not run, links and copying still work and the card says why there are no buttons. A saved answer is a pick and proves nothing about who pressed: any program of the same user could send the same request.

## How it runs

- `site/` is the page (plain HTML, CSS and JavaScript, no build step). It reads `data/model.json` and `data/next.json` every minute (the data itself is rebuilt every 5 minutes by the Windows task) and draws them. It also reads again the moment a hidden or sleeping tab is shown, gives up a read that gets no answer in 15 seconds, and reloads itself when `board.js` on the server changes (the server tells the browser to re-check the page files on every load); text from the data is only ever inserted as text.
- `server.py` and the `Dockerfile` serve `site/` with Python's web server plus three differences: a request whose Host header is not `localhost:8421` or `127.0.0.1:8421` gets 421 (this closes DNS rebinding, where another site's page points its own name at 127.0.0.1), only GET and HEAD are answered with no folder listings, and a Content-Security-Policy allows the page's own files only. A lane's own files (`data/files/`, read-only copies the Windows task makes of files a report names, from lane folders and the lane's repos only) open as they are: a PDF in the browser's viewer, a picture, text, and an HTML page in a sandbox with no scripts. Every card shows the links its report holds as labelled chips (draft, pull request, issue, card, file, page); a card waiting on Jonathan shows them first.
- The container is called `lane-board`, binds `127.0.0.1:8421` only, and sees one folder, `~/.claude/state/lane-board/web/`, read-only, which holds `model.json` and `next.json` and nothing else.
- `data/search.json` is every open item of incoming work (co-op Deck cards as number, title, board and link only; GitHub issues; dated rows; hub-list lines; lanes), made by `global/.claude/scripts/lane_board_search.py` in the task's add_next step (not the 5-minute tick) and read by the page's search box, which filters in the browser by words and by source. It stays on this machine and is ignored by git like the rest of `data/`.
- `model.json` is made by `global/.claude/scripts/lane_board.py`; `next.json` by `global/.claude/scripts/lane_board_next.py`, which reads each blocked lane's report.md with patterns only (no model). Generated state stays out of git: `web/` and `data/` are ignored here.
- **Is it going down?** Each tick, `lane_board.py` counts the headline numbers (Blocked within 7 days, Blocked older than 7 days, Waiting on Jonathan, Failed, Parked) and appends one row to `~/.claude/state/lane-board/history.tsv` only when a count changed (epoch, then the five counts, tab separated; rows older than 60 days are dropped). `model.json` carries them as `trend` (now, yesterday, change, and 14 end-of-day values), and the Blocked and Waiting cards print "Blocked 7, yesterday 9, down 2 · plus 14 older" with a line. A block older than 7 days still counts: it shows as "plus N older". PARKED is its own count and never part of Blocked. The first day has no yesterday, so the card says "first reading" instead.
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
