# session-meter

A Claude Code skill that tells you what work costs in percent of your 5-hour session.

## The problem

Anything that plans work against the meter, such as a daily job that has to stay under 70% of the session, needs to know what a unit of work costs in percent. The tools report tokens and dollars. The meter reports a whole number.

Nobody publishes how one becomes the other, the answer can differ by plan and by model, and it can change without notice. So the conversion has to be measured, and measured again when things change.

## What it does

- Tells you what a piece of work costs in percent of your 5-hour session, alongside Claude's usual estimate in tokens or time. Each model gets its own figure.
- Learns that figure from your real work. A status line and a small background poller keep a log of the meter, and each night it prices every move of the meter from your session transcripts.
- Checks itself. Estimates can be logged before the work and scored after, and eight KPIs show how close it is getting (see "Measuring how well it works").
- A one-off test run gives a starting figure before there is any real-work data. It takes a few minutes and about 2 points of your meter.
- One Python script and three small helpers, standard library only.

## Install

**What you need**

1. **Claude Code**, with the `claude` command working in your terminal. Check with:

```bash
claude --version
```

If it is not found, install it from Anthropic's setup page (docs.claude.com, search "Claude Code setup"), then sign in once by running `claude`.

2. **Python 3.8 or newer.** The script uses only Python's built-in library, so there is nothing else to install. Check with:

```bash
python3 --version
```

If it is missing or older, install it:
- **Mac:** `xcode-select --install` (installs Apple's Command Line Tools, which include Python 3), or `brew install python` if you use Homebrew.
- **Windows:** `winget install Python.Python.3.12`, or download it from python.org and tick "Add Python to PATH". On Windows the command may be `python` instead of `python3`.
- **Linux:** `sudo apt install python3` (Debian and Ubuntu) or `sudo dnf install python3` (Fedora).

3. **A Claude subscription (Pro, Max or similar).** The automatic run reads the meter from the usage figure each reply carries, which comes with subscription sign-in. Nothing else to install. For the manual way, you type the percent from the claude.ai usage page when the script asks.

**Install the skill**

Copy this folder to `~/.claude/skills/session-meter`, or ask Claude Code to do it and to read the script to you first:

```bash
cp -R session-meter ~/.claude/skills/session-meter
```

Then turn on background measuring (next step). If you also want a starting figure right away, ask Claude to run the session-meter skill.

**Turn on background measuring (recommended, Mac and Linux)**

This is what ties the figure to your real work. It has three parts, and you can turn on any of them:

- `statusline`: Claude Code's status line logs each meter reading, for free. Terminal sessions only; the desktop app shows no status line. A status line you already have keeps running, and its output is shown first.
- `poller`: one tiny Haiku call reads the meter every 5 minutes while a Claude Code session is active, every 15 minutes otherwise. About $0.0002 a reading; in testing it came to about 0.02 points of the meter a day.
- `nightly`: at 4:30 AM, scores the day's meter moves and your logged estimates against your transcripts, refits, and writes the KPI page. It runs on your computer and uses no tokens.

It takes two steps. First, write the files:

```bash
python3 ~/.claude/skills/session-meter/scripts/install.py all
```

The status line starts with your next terminal session. The poller and the nightly job don't run until you do the second step: run each command the installer printed. On a Mac they are:

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.session-meter.poll.plist
```

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.session-meter.nightly.plist
```

On Linux the installer prints two crontab lines instead; add them with `crontab -e`. Windows isn't supported for the poller or the nightly job yet.

To check that it's running on a Mac, both `com.session-meter.poll` and `com.session-meter.nightly` should show up here:

```bash
launchctl list | grep session-meter
```

After a few minutes of using Claude Code, the meter log should have new lines:

```bash
tail -3 ~/.claude/skills/session-meter/runs/meter_log.jsonl
```


**The prompt guard (optional, Mac and Linux)**

`scripts/meter_guard.py` holds prompts sent to other sessions while a check runs, so they don't land on the meter, and lets each one through by itself when the check ends. Add it to `~/.claude/settings.json` under `UserPromptSubmit`, with a timeout longer than its 90-minute limit:

```json
{"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command",
  "command": "python3 ~/.claude/skills/session-meter/scripts/meter_guard.py", "timeout": 5700}]}]}}
```

Without the `timeout`, Claude Code's default (60 seconds) cuts the hold short and the prompt goes through early, during the check.

**Always-on sessions**

Some sessions must never be paused, such as one that relays messages or re-arms a watcher on a timer. List them in `~/.claude/session-meter-config.json`, by session name (the name set with `/rename`, any letter case) or session id:

```json
{"always_on": ["Session relay"]}
```

A listed session is never paused and its prompts are never held. Pausing works on processes, so the guard notes the process of a listed session each time it takes a prompt; a listed session that hasn't taken a prompt since you added it may still be paused once (it restarts with the others when the check ends).

## Using it

**Estimates in percent.** Ask Claude something like "how much of my session will this take?" and it uses the skill. To get a percent with every estimate, in every conversation, add this line to `~/.claude/CLAUDE.md` (the skill offers to after its first run):

```
Whenever you estimate how big or costly a piece of work is (in tokens, time, dollars or number of calls), also give a rough percent of the 5-hour session, from the latest session-meter calibration (`python3 ~/.claude/skills/session-meter/scripts/session_meter.py estimate --model <model> --cost-usd <dollars>`). Use the figure for the model doing the work; if that model isn't measured, say so. Say it is rough when the work differs from what was measured. Log each such estimate before the work with `python3 ~/.claude/skills/session-meter/scripts/session_meter.py guess --label "<what>" --points <N> --five-hour <meter now>`.
```

The last sentence is what lets the estimates be scored. Without it, Claude rarely logs them.

**Checking an estimate.** Log it before the work:

```bash
python3 ~/.claude/skills/session-meter/scripts/session_meter.py guess --label "refactor" --points 3
```

Run from inside Claude Code, it records which session is doing the work and the meter's latest reading from the background log (pass `--five-hour 40` if background measuring is off). The nightly job then scores every logged estimate by itself: the work runs from the guess until that session's next guess, its first 20-minute pause, or 6 hours. It shares the meter's move out among the sessions that ran, or, when the move is too small to read, uses the session's own transcript. To score them now, `autocheck` (add `--dry-run` to look without saving).

To check one by hand right after the work, give the meter's percent again:

```bash
python3 ~/.claude/skills/session-meter/scripts/session_meter.py check --label "refactor" --five-hour-end 44
```

It lists every session that ran in that window with its share of the meter's move, and prints how far off the estimate was. `accuracy` summarizes all the checks so far.

**Seeing how well it's doing.** The nightly job does this for you. To see it now:

```bash
python3 ~/.claude/skills/session-meter/scripts/session_meter.py kpi
```

That prints the eight KPIs against their targets. `page` writes the chart page to `runs/kpi.html`, and `nightly` runs the whole nightly pass by hand.

**Turning it off.** On a Mac:

```bash
launchctl bootout gui/$(id -u)/com.session-meter.poll
```

```bash
launchctl bootout gui/$(id -u)/com.session-meter.nightly
```

On Linux, remove the two lines with `crontab -e`. For the status line, the installer saved your old settings beside `~/.claude/settings.json` as `settings.json.bak-session-meter-<date>`; put that file back, or remove the `statusLine` entry.

## Questions

**Does it use my meter?** A test run does: about 2 points, up to one to reach the starting gun and then one measured. Once 3 points are used it starts no new jobs; the few already running finish, a small fraction of a point. Background measuring barely does: the poller came to about 0.02 points a day in testing, and the nightly job uses no tokens.

**Do I need to run it for each model I use (Sonnet, Opus and so on)?** Yes. Each model uses the meter at a different rate, so a figure measured on one doesn't apply to another. The skill keeps a separate figure for each.

**Can I leave other work running?** No, it will temporarily pause any running sessions and auto-resume them afterwards, except the always-on ones you list (see Install). A prompt sent to a session during a check waits and goes through by itself when the check ends; there is nothing to answer. To interrupt the check instead, press Esc in that session and send `1`: the run is discarded and everything resumes.

**What if a check crashes or is killed?** Nothing stays stuck. A watchdog started with the pause restarts paused sessions within about 15 seconds of the run dying, and in any case after 90 minutes. A held prompt goes through as soon as the run is gone, when the check is 15 minutes past its own latest expected end, or after 90 minutes.

**Do always-on sessions spoil the reading?** Only if they work during the run. Their turns aren't subtracted; instead the run checks their transcripts afterwards. If one took any turns during the run, the result is saved and marked approximate, with the reason, and estimates made from it say so. If they sat idle, the reading stands as clean.

**How reliable is the number?** Based on limited initial testing, runs on the same plan and kind of work have landed within about 15% of each other, so one run gives a fair figure and three or four give a solid one. It's quick to run, but Anthropic can change how usage is counted at any time, so you may want to schedule it to run regularly, and especially if a result seems off (see Notes on use).

## How it works

The skill runs small jobs, several at a time, with nothing else using the account. Every reply from Claude carries the live 5-hour figure in the header `anthropic-ratelimit-unified-5h-utilization`, so each job is also a meter reading. Jobs run on your active model unless you name another with `--model`, and the result is saved under that model. It doesn't use `claude /usage`, which can be up to 5 minutes behind (see Learnings from testing).

The first time the meter moves up a point is the starting gun; the work before it is thrown away, since the run started partway into a point. The next move is the end. The work in between is exactly one point.

So a run costs about 2 points: up to one to reach the starting gun, plus the one measured. A cap (3 points by default, `--max-points`) stops it early if something else on the account is spending.

Repeat runs to check the figure is steady. If runs of the same work differ by more than about a quarter, something else was using the account; throw that run out.

The script also checks whether points track the cost each job reports. If they do, one number per plan is enough.

## Notes on use

### General

Don't use Claude on your phone, the web, voice or another computer during a run. The skill can't pause those, and their use lands on the same meter.

Rerun it after changing plan, after a Claude Code update, and whenever an estimate in percent seems off.

### Time of day

Anthropic has made the session drain faster on weekdays from 8am to 2pm Eastern (5am to 11am Pacific), and says that no longer applies to Claude Code on Pro and Max. To check your account, run it once in that window and once outside it, and compare.

## Settings

`~/.claude/session-meter-config.json`, all optional:

| Key | What it does |
|---|---|
| `always_on` | Session names or ids never paused or held during a run. |
| `headless_logs` | Logs from your own headless jobs run with `--no-session-persistence`, which keep no transcript: `[{"name": "...", "path": "..."}]`, one JSON line per request with `t`, `cost_usd`, `models`. Without them, their spend shows as unexplained. |
| `backcheck_logs` | Logs of long runs that note the meter at start and end: `[{"path": "...", "prefix": "..."}]`, one JSON line per run with `start`, `end`, `meter_start`, `meter_end`. `nightly` checks each new run against the estimate. |
| `surface_file` | If you keep a record of when you used claude.ai chat, voice or the phone (one JSON line per use: `at`, `surface`), meter moves in those minutes are left out of the fit. |
| `chat_surfaces` | The surface names in that file to treat as Claude use. |
| `poll_model` | The model the poller uses (default Haiku). |
| `statusline_chain` | Set by the installer: your earlier status line command. |

## Measuring how well it works

The earlier releases had no measure of success. This one has eight, checked every night by `session_meter.py nightly` and drawn by `session_meter.py page` as one panel per measure, its daily readings against the target band:

![KPI page](docs/kpi.png)

| Measure | Target | What it shows |
|---|---|---|
| Estimate accuracy | within 25% median error, 10 a month | Percent-of-session guesses Claude logged before work, scored against the meter after. |
| Conversion accuracy | within 15% | The calibration's dollars-to-points figure against real work. |
| Coverage | 90% to 110% over a week | How much of the meter's movement the transcripts explain. |
| Data volume | 50 intervals a week | Meter moves with readings close enough to price. |
| Reading uptime | 95% | Share of active periods with a meter reading. |
| Freshness | 28 days at most | Age of the oldest per-model calibration. |
| Guess logging rate | 80% | Share of percent-of-session figures in Claude's replies that were logged first. Rough. |
| Cost of measuring | 0.5 points a day at most | What the poller spends. |

The first readings, on 2026-12-06, met 3 of 8. The headless calibration overstated real agent work by about half (median 53% over four runs), which is what the per-tick fit is for.

## Changes

**v0.3.2, 2026-12-07**

- Logged estimates are now scored by the nightly job (`autocheck`), so the estimate-accuracy KPI fills in without a manual `check`.
- `guess` fills in the session from Claude Code and the meter from the background log when they aren't given.

**v0.3.1, 2026-12-07**

- README: setup for background measuring with the second step spelled out and a check that it's running; a new "Using it" section (estimates in percent, checking an estimate, the KPI report, turning it off); the opening describes how it works now.
- The suggested CLAUDE.md line now also logs each estimate with `guess`, so estimates can be scored.

**v0.3.0, 2026-12-06**

- Measures itself: eight KPIs with targets, checked nightly and drawn as a chart page (`kpi`, `page`, `nightly`).
- Checks estimates after the fact: `guess` logs a percent-of-session figure before work, `check` scores it after, sharing the meter's move across every session that ran. `backcheck` does the same for logged runs; `accuracy` summarizes.
- Learns from real work, not only test runs: the status line and a background poller log the meter; `ticks` prices each one-point move from every session's transcript, and `fitreal` fits points per dollar per model from them. `estimate` shows the real-work figure once there is one.
- `window` shows points and dollars per session for any span; `prices` fits list prices per model, with a shipped default table.
- `scripts/install.py` sets up the status line, poller and nightly job. Personal paths moved into the settings file.

**v0.2.3, 2026-12-03**

- A run that stops before it starts measuring (its first job fails, the meter can't be read, or the session is too close to its limit) now ends the check at once: held prompts go through and paused sessions restart. Before, they waited for the 20-minute backstop.
- A run that dies during its first job is now noticed within seconds, the same as one that dies later.

**v0.2.2, 2026-12-02**

- A prompt sent during a check now waits and goes through by itself when the check ends, instead of being stopped with a question that needed an answer. This had left a session that re-arms a watcher stuck all night.
- The run restarts the sessions it paused as soon as it ends, instead of waiting for `quiet resume`. A watchdog does the same within about 15 seconds if the run crashes or is killed; 90 minutes is the outer limit for both pauses and held prompts.
- Always-on sessions: listed in `~/.claude/session-meter-config.json`, never paused or held. A run during which one of them took turns is marked approximate.
- Install now shows the prompt guard's settings entry, with the timeout it needs.

**v0.2.1, 2026-11-24**

- One kind of run: the "quick" and "standard" tiers are gone. To compare kinds of work, run once per kind.
- Runs on your active model by default, and keeps a separate figure for each model; estimates use the figure for the model doing the work.
- Passive mode is gone from the docs; a run always pauses your other sessions.
- The spending cap is described as it works: at 3 points no new jobs start, and the few already running finish.
- README reorganized: install near the top, shorter throughout, and a Learnings from testing section with a fourth lesson (ask for percent alongside tokens, not instead of them).

**v0.2.0, 2026-11-24**

- Reads the live meter from each reply instead of `claude /usage`, which can be up to 5 minutes behind.
- A quick run now costs about 2 points: the starting gun plus one point measured, with a hard cap of 3 (`--max-points`).
- Correction: the versions published on 2026-11-23 could spend 8 to 12 points on a quick run, not the 4 to 6 this page promised.
- Pauses every other Claude Code session during a run, with a Mac notification when they pause and resume. While a run is going, a new prompt is stopped and asked whether to discard the run or wait.
- The time estimate uses the last measured cost per point.
- Claude gives estimates in percent of the session alongside tokens or time, through a one-line CLAUDE.md rule offered after calibrating.
- `scripts/peak_run.sh` starts a run by hand, for peak-hour measurements.
- New section: Learnings from testing.

**v0.1.0, 2026-11-18**

- First release.

## Our testing

As of 2026-11-24, on a Max plan. The test jobs are short and output-heavy, on Sonnet 5.5: each about 960 output tokens, plus about 1,900 written to the cache and 3,300 read from it.

**Tested**

- **Live meter reading:** quiet account, 4 workers, 156 jobs. The meter moved one point at a time, every 43 and 50 jobs: about 41,000 and 48,000 output tokens per point (`runs/live-headers-2026-11-24.jsonl`).
- **Real run:** starting gun at 74%, stopped at 75%, 2 points used, about 42,000 output tokens per point (`runs/quick-2026-11-24-1419.jsonl`).
- **Run replayed on recorded replies:** found the same point as a count by hand.
- **Spending cap, and replies with no usage figure:** both stop the run as they should, on made-up readings.
- **Prompt guard:** on during the real run and cleared afterwards. Both replies, discarding a run and the time shown were checked against a simulated run.
- **Holding and releasing prompts, always-on sessions, crash recovery (v0.2.2):** checked on 2026-12-02 on Linux with stand-in sessions and a stand-in `claude -p` that reports a rising meter, running the real pause, run, guard and fit code. A held prompt went through within 5 seconds of the run ending; an always-on session was neither paused nor held; the paused session restarted when the run ended; after `kill -9` of the run, the held prompt went through and the paused session restarted within 7 seconds; a check stuck past its latest end released prompts at once; the run was marked approximate when the always-on session took a turn.
- **Pausing other sessions:** 33 sessions paused and all resumed on 2026-11-18; a busy session paused and resumed during a run on 2026-11-23.
- **Per-point calculation:** recovered a known figure within a few percent, on made-up data.
- **Earlier runs read through `/usage`** (2026-11-18 by hand, 2026-11-23 automatic): about 47,000 to 49,000 output tokens per point on 2026-11-23, in line with the live figures. Their 2-point steps were the `/usage` delay.
- **Percent in estimates:** with the CLAUDE.md line, Claude gave percent for both a usage question and a "how long will this take" question.

**Not tested yet**

- Peak hours: no clean peak-hour run yet.
- `scripts/peak_run.sh`, the one-line start for a run by hand.
- The v0.2.2 hold inside real Claude Code: that Claude Code honours the guard's long timeout, and what Esc does to a prompt being held.
- Other models and kinds of work. Bigger models use more meter per token (Fable most, then Opus, Sonnet, Haiku), so a point is fewer tokens on Opus than on Sonnet; how many fewer isn't measured. Nor is work that mostly rereads a long context.
- Running jobs one at a time. Every run so far ran 4 at once; the same work done one after another might use the meter differently.
- Other plans, Windows, Linux.

## Learnings from testing

Checked on a Max plan with Claude Code 2.1.236 in November 2026. None of it is documented by Anthropic, so it can change; each check takes a minute to rerun.

**1. Where the live meter figure is.** Every reply to a subscription account carries the account's usage in response headers. The one that matters is `anthropic-ratelimit-unified-5h-utilization`: the 5-hour session as a fraction, so `"0.69"` means 69%. Its neighbours are `-5h-reset` (reset time, in seconds since 1970), `-5h-status`, and the same for the weekly limit (`-7d-`).

Claude Code prints the headers when `ANTHROPIC_LOG` is set to `debug`. To see it (this spends a tiny amount of meter):

```bash
echo "Say OK." | ANTHROPIC_LOG=debug claude -p --model haiku | grep -o 'unified-5h-utilization[^,]*'
```

When you parse it: the debug log shares standard output with the reply, so with `--output-format json` the result is the last line that starts with `{`. A reply can print the header more than once; take the highest. With several jobs running, replies finish out of order, so keep the highest figure seen so far.

**2. Don't use `claude /usage` for this.** It shows a figure Claude Code saves in `~/.claude.json` (`cachedUsageUtilization`, with the fetch time in `fetchedAtMs`), refreshes at most every 5 minutes (300,000 milliseconds in the code), and will show a saved figure up to an hour old. Asked every 2 to 3 seconds, its fetch time stayed fixed for 5 minutes 32 seconds, then the figure jumped from 63% to 64%. Polled fast, it makes the meter look as if it jumps several points at a time on a 5-minute beat.

To check your version, watch `fetchedAtMs` while asking `/usage` repeatedly.

Other routes fall short too: the endpoint behind `/usage` (`/api/oauth/usage`) is widely reported to refuse frequent requests (HTTP 429); the `rate_limit_event` lines in `--output-format stream-json` carry the status but not the percent; and the status line's `rate_limits` field is reported to update only on that session's own replies.

**3. The meter moves one point at a time.** Read live on a quiet account, it went 68% to 69% to 70% to 71%, 2 minutes 16 seconds and 2 minutes 33 seconds apart at a steady load. There is no fixed clock and no multi-point step. Jumps of 2 or more points mean a delayed reader or something else on the account spending.

**4. Ask for percent alongside tokens, not instead of them.** With only the skill installed, Claude answered in percent when asked about usage, but fell back to tokens when asked whether a job was big. Talking in tokens is probably deeply ingrained, so an instruction to replace it loses some of the time.

The fix was to ask for percent of the session alongside any estimate in tokens or time. That doesn't fight the old habit, and it turns the old habit into the trigger: whenever Claude reaches for tokens, the percent comes with it. Retested, both kinds of question gave percent.

**5. Measure every model you plan to use.** This one was more an initial oversight from releasing quickly than a discovery: every model uses up the session at a different rate, and we first measured only Sonnet. A figure measured on one model doesn't carry over to another, so the skill now runs on your active model and saves a separate figure for each.

## Related tools

[ccmeter](https://github.com/iteebz/ccmeter) uses the same tick idea, but passively. It runs in the background, checks the usage percent every 2 minutes, matches each tick against Claude Code's local logs, and after a few days of normal use reports a budget in dollars. It costs nothing extra.

session-meter does the measurement on demand, in one sitting, with a controlled workload and your other sessions paused. That costs about 2 points, and afterwards Claude talks in percent of the 5-hour session.

Because you choose when it runs, you can also measure the busy weekday window and off-peak separately with the same work, and see whether time of day changes the figure (see Time of day).

If you can wait a few days and would rather not spend the points, ccmeter is the cheaper route.

## License and disclaimer

MIT; see [LICENSE](LICENSE). A personal project shared as is, not affiliated with Anthropic. It spends your own usage on purpose. You are responsible for what it spends.

Made by Michael Tuminello. If something doesn't work, open an issue on this repository.
