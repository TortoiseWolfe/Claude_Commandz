# Lane board

A picture of the fleet at **http://localhost:8421/**: one tile per lane, colored by state, with a "Needs you" section on top and small gauges for the week, today's spend, the Deck and the Console key.

| Color | State | Meaning |
|---|---|---|
| red | Blocked | the lane's report says BLOCKED or it failed, within 7 days |
| amber | Ready for Jonathan | the lane is waiting on him, within 3 days |
| blue | Working | the lane is working now |
| green | Done | the lane said DONE or QUEUE EMPTY |
| grey | Idle | everything else, including lanes with no report line |

## How it runs

- `site/` is the page (plain HTML, CSS and JavaScript, no build step). It reads `data/model.json` every minute and draws it; text from the data is only ever inserted as text.
- `Dockerfile` serves `site/` with Python's built-in web server. The container is called `lane-board`, binds `127.0.0.1:8421` only, and sees one folder, `~/.claude/state/lane-board/web/`, read-only, which holds a copy of `model.json` and nothing else.
- The data is made by `global/.claude/scripts/lane_board.py` (not in git as output). Generated state stays out of git: `web/` and `data/` are ignored here.
- A Windows task, `\AFA\LaneBoard`, runs `lane_board_task.py run` every 5 minutes (it carries on after a reboot, and catches up on a missed run). That starts the container if it is down, runs a full `lane_board.py tick`, and copies `model.json` into the web folder. It does not depend on the 15-minute status refresh.

## Commands

```
python3 ~/.claude/scripts/lane_board_task.py build    # build the image from this folder
python3 ~/.claude/scripts/lane_board_task.py run      # start the container and refresh the data once
python3 ~/.claude/scripts/lane_board_task.py install  # register the Windows task (a person runs this)
python3 ~/.claude/scripts/lane_board_task.py url
```

After changing anything under `site/`, run `build`, then `docker rm -f lane-board` and `run`.
