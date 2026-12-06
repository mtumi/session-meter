# Peak versus off-peak: running record

Same settings on every run, so the rows compare: `run --mix output-fast --model claude-sonnet-5-5 --prompt-file workloads/output-fast.md --workers 4 --plan Max`, other sessions quiet. From 2026-11-24 the run reads the live meter from each job's reply (one point measured after the starting gun); earlier rows read `claude /usage`, which is refreshed at most every 5 minutes, so they are averages over 5-minute jumps.
Peak means weekdays 8am to 2pm Eastern (Anthropic's March 2026 window). A lower dollar figure per point means the meter drains faster.
One row per run, appended by the run itself. No conclusion until there are at least 3 clean runs of each kind.

| Run | Local time (ET) | Kind | Dollars per point, each interval | Mean | Meter step | Clean? | Notes |
|---|---|---|---|---|---|---|---|
| e2e-2026-11-23 | Mon 6:13pm | off-peak | 1.33, 1.33, 1.33 (within 1%) | 1.33 | 2 | yes | |
| offpeak-2026-11-23 | Mon 11:13pm | off-peak | 4 intervals within 3% | 1.36 | 2 | yes | |
| peak-2026-11-24 | Tue 12:43pm | peak | 0.67 (one interval) | 0.67 | 4 | no | Several other sessions were active during it and none were paused (the busy check counts processor use only, so sessions waiting on a reply were missed). Also stopped early on a one-reading flicker (fixed 2026-11-24); no steadiness check. Leave out of averages. |
| live-headers-2026-11-24 | Tue 2:05pm | off-peak (just after the window) | 1.19, 1.36 | 1.28 | 1 | yes | Live reply readings, quiet account; hand-built load, not the run command. |
| quick-2026-11-24-1419 | Tue 2:19pm | off-peak (just after the window) | 1.18 | 1.18 | 1 | yes | First real run of the live-reading run command; 2 points used. |
| offpeak-2026-11-26-0130 | Thu 1:30am | off-peak | 1.33 (one interval) | 1.33 | 1 | yes | Scheduled overnight run; 2 points used, 63 jobs, no errors. No other session busy; 42 other Claude Code sessions open (idle). Nothing paused. |
| offpeak-2026-11-28-0138 | Sat 1:38am | off-peak | none (no full interval) | none | 1 | no | Hit the time limit after one meter move (1% to 2%), so nothing was measured. 23 jobs, no errors, $0.66 reported, but replies were very slow: the pilot job took 12 minutes and one job ran 3.5 hours. No other session busy; 8 other Claude Code sessions open (idle). Nothing paused. Its calibration file is the unchanged 2026-11-24 figure. |
| offpeak-2026-11-30-0131 | Mon 1:31am | off-peak | 0.99 (one interval) | 0.99 | 1 | yes | Scheduled overnight run; 2 points used (40% to 42%), 58 jobs, no errors, about 3 minutes. No other session busy; 17 other Claude Code sessions open (idle). Nothing paused. Lowest off-peak figure so far (others 1.18 to 1.36); weekly meter was at 80%. |
