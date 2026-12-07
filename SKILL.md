---
name: session-meter
description: Measure what a unit of work costs on Claude's 5-hour usage meter, by finding the exact moments the live meter moves up a point. Use when someone wants token counts translated into percent of the session, or when the meter's rules may have changed. Also use whenever sizing, planning or estimating any piece of work (a batch of jobs, agents, a long task, "is this a big job?"), so the answer is given in percent of the 5-hour session rather than tokens.
---

# Session meter

The usage meter shows whole percents and does not publish its weights, and the weights can change at any time. This skill measures them fresh. Each time the meter moves from N to N+1, the work done since the previous move cost exactly one point. Every reply from Claude carries the live figure, so each measuring job is also a meter reading. Never measure with `claude /usage`: Claude Code saves that figure and refreshes it at most every 5 minutes, which makes the meter look as if it jumps several points at a time.

Everything is done by `scripts/session_meter.py` (Python standard library only). Records go to `runs/<run>.jsonl`.

## Before starting
0. **Quiet the account.** Ask the user in chat: "Pause your other Claude Code sessions while we measure? They pick up where they left off afterwards." On a yes, run `session_meter.py quiet pause --all --yes`. It pauses every other Claude Code session and prints which ones. Use `--all`: without it only sessions using the processor right now are paused, and a session waiting on a reply from Claude uses almost none while still spending meter. The run restarts them itself when it ends, and a watchdog does if the run crashes; run `session_meter.py quiet resume` at the end anyway if you used the manual way. Sessions listed as always-on in `~/.claude/session-meter-config.json` are never paused; if one took turns during the run, the result is marked approximate. Not available on Windows. In the Claude desktop app, also pause scheduled tasks that would fire during the run and turn the same ones back on afterwards. Phone, web, voice and other computers cannot be paused from here: ask the user to stop using them.
1. Check the reset time. A run takes a few minutes; do not start within 15 minutes of a reset.
2. Check the session is below about 95%, so a 3-point run fits.
3. Note the plan, and whether extra usage is on.

## Procedure
The automatic way (run on the real meter 2026-11-24): `session_meter.py run --run <name> --mix output-fast --prompt-file workloads/output-fast.md --workers 4`. It runs on the active model unless you add `--model <full model id>`, and saves the figure under the model that answered; each model needs its own run. The script runs jobs in parallel and reads the live meter from each job's reply. The first move of the meter is the starting gun; it measures from there to the next point (`--points`, default 1) and stops at a spending cap of 3 points (`--max-points`). It prints a time estimate first and a line at each move, then fits. Start it in the background and wait for it to finish; do not take turns while it runs, since this session's own turns spend meter. If the replies carry no usage figure (off a Claude subscription), it says so before spending; use the manual way below.

The manual way:
1. `session_meter.py init --run <name> --plan <plan> --paused`.
2. Record a reading: `session_meter.py read --run <name>` (type the percent shown), or pass `--five-hour N --weekly-all N --weekly-model N --reset <time>` when a tool supplies them. Take the figure from the claude.ai usage page, not `claude /usage`, which can be up to 5 minutes old.
3. Run one small job, then read the meter twice. Repeat. Keep each job to about a tenth to a third of a point, so a tick is located within one job. Start rough, estimate the size of one point, then size jobs to fit.
   - Output-heavy: `session_meter.py job --run <name> --mix output-heavy --model <full model id> --prompt-file workloads/output-heavy.md`
   - Reread-heavy: add `--mix reread-heavy --prompt-file workloads/reread-heavy.md --filler-words 30000`
4. After the first move (the starting gun), keep going until the meter has moved one more point.
5. `session_meter.py fit --run <name>`.

Run jobs one at a time. Name the model in full; the script refuses to trust a reply from a different model.

## What a run measures
- **One run, about 2 points, capped at 3:** one kind of work; up to one point to reach the starting gun (thrown away), then one point measured. The spending cap (3 by default) stops the run wherever it is. Steadiness comes from repeating runs, not from more points in one run.
- **Other kinds of work:** run once per kind, with its own `--mix` and `--prompt-file` (reread-heavy: `workloads/reread-heavy.md` with `--filler-words 30000`; another model: `--model`).
- **Dollar-cost test:** the headless report includes a dollar cost. If points per dollar come out the same for every kind of work, one number per plan is enough.

## Stop rules
- Intervals for the same kind of work differ by more than about 25%: something else is using the account, or the meter is not linear. Stop, switch to clean, repeat.
- The percent drops at any point: a reset or aging-out. Discard the interval.
- A job failed or was retried: discard any interval that contains it.
- A reply came from a different model than the one asked for: discard that job.

## Report
Say the date, the plan, the mode, how many intervals, the cost of one point per kind of work, the steadiness, and what the numbers cannot tell (other devices, rule changes). Weights are true only for the date and plan measured.

## Checking estimates after the fact
The meter is account-wide, so every check accounts for what else ran. Each Claude Code session on this machine logs tokens per reply in its transcript; `prices` fits list dollars per million tokens per model from the recorded headless jobs (`runs/prices.json`), and `window --since --until` turns that into points and dollars per session for any span, so you can see which sessions were running and how much each used. Phone, web, voice and other computers keep no transcript here; whatever the meter moved beyond what the transcripts explain shows as "unseen".

- **Before work you size:** log the guess: `session_meter.py guess --label "<what>" --points <N>`. Inside Claude Code the session comes from `CLAUDE_CODE_SESSION_ID` and the meter from the background log; pass `--five-hour <now>` (from `mcp__ccd_session_mgmt__get_usage`) and `--session` when those aren't available.
- **Scoring:** the nightly pass runs `autocheck`, which scores every unchecked guess from the guess to the session's next guess, its first 20-minute pause, or 6 hours.
- **By hand, after it:** read the meter again and run `session_meter.py check --label "<what>" --five-hour-end <now>`. It lists every session active in the window with its points, shares the meter's move out by those shares, and prints the guess's error. A window that crosses a 5-hour reset is refused; one under 3 points is logged but left out of the summary (whole-percent rounding).
- **Runs that log meter start and end** (a JSON line per run with `start`, `end`, `meter_start`, `meter_end`): `session_meter.py backcheck --log <file> --prefix <name>` checks each new one. List such logs under `backcheck_logs` in the settings file and `nightly` checks them for you.
- **Summary:** `session_meter.py accuracy` gives the conversion error (transcript dollars through the calibration vs the meter), points per dollar on real work, and the error of logged guesses.

First back-check, 2026-12-06, four long agent runs (92 points): the calibration overstated the meter by 44% to 66% (median 53%). Real work came to 0.64 points per dollar against 0.85 to 0.88 for Opus and Sonnet in the headless calibration. When giving a percent of the session for long agent work, give the calibrated figure and say the back-checks put real work about a third lower, until more checks settle it.

## The free meter log and real-work figures
Measuring is folded into ordinary work rather than separate runs. Two writers keep `runs/meter_log.jsonl`, a reading each time the meter is seen:
- `scripts/meter_statusline.py`, the Claude Code status line (`statusLine` in `~/.claude/settings.json`). Free, but it runs only in terminal sessions; the desktop app runs no status line.
- `scripts/meter_poll.py`, run every 5 minutes by launchd or cron (`scripts/install.py poller` writes the job). It reads every 5 minutes while a Claude Code transcript changed in the last 10 minutes and every 15 minutes otherwise: one tiny Haiku call (about $0.0002, no transcript) reads the meter from the reply headers. Errors go to `runs/meter_poll_errors.log`.

Each poll record also carries how many Claude Code sessions are open (`sessions_open`), how many wrote to their transcript since the last poll (`sessions_writing`), whether nothing here was active (`idle`; idle polls run every 15 minutes), when the Mac last woke (`mac_woke`), extra-usage use, the weekly warning status and which limit binds.

Headless runs that keep no transcript are counted from their own request logs, listed under `headless_logs` in the settings file (each line needs `t`, `cost_usd`, `models`).

`session_meter.py ticks` turns every move from N to N+1 into an interval priced from the transcripts of every session that ran (`runs/ticks.jsonl`); a tick is only known at the next reading, so each carries its lag. Fast-mode replies are kept under their own key (`<model> fast`). A tick with no Claude Code spend on this Mac is marked `no_code`: it came from claude.ai chat, voice, the phone or another computer; `surfaces` counts activity from voice, chat and phone in the window, if you keep a record of it (`surface_file` in the settings file: one JSON line per use, `{"at": <ISO time>, "surface": <name>}`). `session_meter.py fitreal` reports those moves by surface, leaves them and any tick with chat or voice activity out of the fit, joins the rest into blocks of about 5 points and fits points per dollar per model; once there are three blocks per unknown it also fits points per million tokens of each kind per model directly, and keeps whichever predicts better (`runs/calibration_real.json`). Once that file exists, `estimate` prints the real-work figure under the headless one. `session_meter.py nightly` runs `ticks`, the back-checks, `autocheck`, `fitreal`, `kpi` and `page` in one go (`scripts/install.py nightly` schedules it for 4:30 AM). A weekly 2-point headless run, rotating models, catches drift in the meter's rules.

## KPIs
`session_meter.py kpi` prints the release's success measures against their targets and appends them to `runs/kpi.jsonl`; `session_meter.py page` draws them as a chart page (`runs/kpi.html`), one panel per KPI with its daily readings against the target band. `nightly` does both.

| KPI | Target |
| --- | --- |
| Estimate accuracy: median error of logged guesses against what was measured (small jobs against the session's own transcript, through the real-work figure) | within 25%, at least 10 scored a month |
| Conversion accuracy: transcript cost turned into points, against the meter (the better of back-checks and the real-work fit) | within 15% |
| Coverage: share of the points moved in Code-only windows that transcripts and headless logs explain | 90% to 110% over a week |
| Data volume: usable meter-move intervals | 50 a week |
| Reading uptime: active 5-minute periods with a meter reading | 95% |
| Freshness: age of each model's newest calibration | 28 days at most |
| Guess logging rate: session-percent figures Claude gave against guesses logged with `guess` (rough text match) | 80% |
| Cost of measuring: the poller's spend | 0.5 points a day at most |

Whenever you give a percent of the 5-hour session for work you are about to do, also log it with `session_meter.py guess`, with the meter reading from `mcp__ccd_session_mgmt__get_usage`; the guess logging rate counts the ones you skip.

## After calibrating: talk in percent of the session
Once `runs/calibration.json` exists, whenever you estimate how big or costly a piece of work is (in tokens, time, dollars or number of calls), also give it as a rough percent of the 5-hour session, for the rest of the conversation and in later ones while the calibration is still current: "this will use about 6% of your 5-hour session". Get the number with `session_meter.py estimate --model <the model doing the work> --cost-usd <dollar figure from the job report or the plan>`. If that model has no figure yet, say so and offer to measure it; never borrow another model's figure. Say "about" and give a range when the estimate is loose. Say the calibration date and plan when it matters, and recommend re-measuring if the plan or the rules may have changed.

**Make it stick.** This section only loads when the skill is in use. Tested 2026-11-23: with the skill installed, Claude answered in percent when asked about usage, but answered in tokens when asked "is this a big job?" The line below adds to Claude's usual estimate rather than replacing it, so it rides on a habit Claude already has instead of fighting it. After saving a calibration, ask the user: "Add one line to your CLAUDE.md so Claude also gives every cost estimate in percent of the 5-hour session, in every conversation?" On a yes, append this line to `~/.claude/CLAUDE.md` (create the file if it is missing), with the skill's real path:

```
Whenever you estimate how big or costly a piece of work is (in tokens, time, dollars or number of calls), also give a rough percent of the 5-hour session, from the latest session-meter calibration (`python3 ~/.claude/skills/session-meter/scripts/session_meter.py estimate --model <model> --cost-usd <dollars>`). Use the figure for the model doing the work; if that model isn't measured, say so. Say it is rough when the work differs from what was measured. Log each such estimate before the work with `python3 ~/.claude/skills/session-meter/scripts/session_meter.py guess --label "<what>" --points <N> --five-hour <meter now>`.
```
