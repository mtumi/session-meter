#!/usr/bin/env python3
"""session_meter.py: measure what a unit of work costs on Claude's 5-hour usage meter.

The meter shows whole percents. Each time it ticks from N to N+1, the work done since the
previous tick cost exactly one point. This script records the work (tokens and dollar cost
per job) and the meter readings, then divides the work between ticks by the points.

Subcommands (all write to one records file per run, runs/<run>.jsonl):
  quiet        pause other Claude Code sessions for the measurement, or restart them
  init         start a run and note the plan, versions and what else is running
  read         record one meter reading (type the numbers, or pass them as options)
  job          run one headless Claude job and record its tokens and cost
  transcripts  add up tokens that Claude Code logged on this machine between two times
  run          measure automatically (parallel jobs, meter polled by the script, progress shown)
  estimate     turn a job's reported dollar cost into percent of the 5-hour session
  fit          find the ticks and report the cost of one point, with a steadiness check
  prices       fit dollars per million tokens per model from the recorded jobs
  window       points and dollars per session between two times (who else was running)
  guess        log a guess before the work
  check        after the work: the meter's move, each session's share, the guess's error
  autocheck    score every logged guess not yet checked (run by nightly)
  backcheck    check every run in a log that recorded meter start and end
  accuracy     summary of all checks
  kpi          the release KPIs against their targets
  ticks        score every move in the free meter log (status line) against the transcripts
  fitreal      fit points per dollar per model from those moves

Standard library only. Python 3.8 or newer.
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.join(os.path.dirname(HERE), "runs")
CATS = ["input", "cache_write", "cache_read", "output"]


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_t(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def path_for(run):
    os.makedirs(RUNS, exist_ok=True)
    return os.path.join(RUNS, run + ".jsonl")


def append(run, rec):
    with open(path_for(run), "a") as f:
        f.write(json.dumps(rec) + "\n")


def load(run):
    out = []
    with open(path_for(run)) as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


# ── init ─────────────────────────────────────────────────────────────────────────────────────

def cmd_init(a):
    rec = {"type": "run", "t": now(), "run": a.run, "plan": a.plan, "tier": a.tier,
           "note": a.note, "scheduled_tasks_paused": a.paused,
           "claude_version": subprocess.run(["claude", "--version"], capture_output=True,
                                            text=True).stdout.strip(),
           "mode": a.mode}
    append(a.run, rec)
    print("run started:", path_for(a.run))


# ── read ─────────────────────────────────────────────────────────────────────────────────────

def ask_int(prompt):
    v = input(prompt).strip()
    return int(v) if v else None


def cmd_read(a):
    five = a.five_hour
    if five is None:
        five = ask_int("5-hour percent shown: ")
        a.weekly_all = a.weekly_all if a.weekly_all is not None else ask_int("weekly all-models percent (blank if unknown): ")
        a.weekly_model = a.weekly_model if a.weekly_model is not None else ask_int("weekly single-model percent (blank if unknown): ")
        a.reset = a.reset or input("reset time, ISO (blank if unknown): ").strip() or None
    rec = {"type": "meter", "t": now(), "five_hour": five, "weekly_all": a.weekly_all,
           "weekly_model": a.weekly_model, "reset": a.reset, "note": a.note}
    append(a.run, rec)
    print("recorded", five, "at", rec["t"])


# ── job ──────────────────────────────────────────────────────────────────────────────────────

def filler(words):
    # Deterministic text that is not worth compressing, used to make a long reread-heavy prompt.
    base = ("The harbour ledger lists cargo, weight and tide for each berth in order of arrival, "
            "and the clerk checks every line against the manifest before the gate opens. ")
    n = max(1, words // len(base.split()))
    return "\n".join("Entry %d: %s" % (i, base) for i in range(n))


def cmd_job(a):
    prompt = open(a.prompt_file).read() if a.prompt_file else a.prompt
    if a.filler_words:
        prompt = filler(a.filler_words) + "\n\n" + prompt
    cmd = ["claude", "-p", "--safe-mode", "--strict-mcp-config", "--tools", "",
           "--setting-sources", "", "--no-session-persistence", "--no-chrome",
           "--disable-slash-commands", "--model", a.model, "--output-format", "json"]
    t0 = now()
    t = time.time()
    p = subprocess.run(cmd, input=prompt, capture_output=True, text=True,
                       cwd=tempfile.gettempdir(), timeout=a.timeout)
    secs = round(time.time() - t, 1)
    rec = {"type": "job", "t_start": t0, "t_end": now(), "mix": a.mix, "model": a.model,
           "seconds": secs, "error": None}
    try:
        d = json.loads(p.stdout)
    except ValueError:
        rec["error"] = (p.stderr or p.stdout)[-300:]
        append(a.run, rec)
        print("JOB FAILED, discard any interval that contains it:", rec["error"])
        return 1
    u = d.get("usage") or {}
    mu = d.get("modelUsage") or {}
    rec.update({"input": u.get("input_tokens", 0),
                "cache_write": u.get("cache_creation_input_tokens", 0),
                "cache_read": u.get("cache_read_input_tokens", 0),
                "output": u.get("output_tokens", 0),
                "cost_usd": d.get("total_cost_usd"), "turns": d.get("num_turns"),
                "session_id": d.get("session_id"), "models": mu,
                "is_error": d.get("is_error")})
    answered = sorted(mu)
    if a.model not in answered:
        rec["error"] = "asked for %s, answered by %s" % (a.model, answered)
    # Sum every model's usage, since a small background model can appear only there.
    rec["all_models_total"] = sum(
        (m.get("inputTokens", 0) + m.get("outputTokens", 0) + m.get("cacheReadInputTokens", 0)
         + m.get("cacheCreationInputTokens", 0)) for m in mu.values())
    append(a.run, rec)
    print("job done: %s in/%s cacheW/%s cacheR/%s out, cost %s, %ss%s" % (
        rec["input"], rec["cache_write"], rec["cache_read"], rec["output"], rec["cost_usd"],
        secs, "  ERROR: " + rec["error"] if rec["error"] else ""))
    return 0


# ── transcripts (passive mode) ────────────────────────────────────────────────────────────────

def cmd_transcripts(a):
    lo, hi = parse_t(a.since), parse_t(a.until)
    seen, tot, by_model = set(), dict((c, 0) for c in CATS), {}
    files = glob.glob(os.path.expanduser("~/.claude/projects/**/*.jsonl"), recursive=True)
    for fp in files:
        try:
            f = open(fp)
        except OSError:
            continue
        with f:
            for line in f:
                if '"usage"' not in line:
                    continue
                try:
                    d = json.loads(line)
                    m = d.get("message") or {}
                    u = m.get("usage")
                    ts = d.get("timestamp")
                    if not u or not ts or m.get("model") == "<synthetic>":
                        continue
                    if not (lo <= parse_t(ts) <= hi):
                        continue
                    key = (m.get("id"), d.get("requestId"))
                    if key in seen and key != (None, None):
                        continue
                    seen.add(key)
                except (ValueError, TypeError):
                    continue
                tot["input"] += u.get("input_tokens", 0)
                tot["cache_write"] += u.get("cache_creation_input_tokens", 0)
                tot["cache_read"] += u.get("cache_read_input_tokens", 0)
                tot["output"] += u.get("output_tokens", 0)
                by_model[m.get("model")] = by_model.get(m.get("model"), 0) + 1
    print(json.dumps({"since": a.since, "until": a.until, "tokens": tot, "requests_by_model": by_model}))
    print("Only logged Claude Code sessions on this machine are counted. Phone, web, voice,\n"
          "other computers and headless runs that keep no transcript are not.", file=sys.stderr)



# ── accuracy: cost per session over a time window, logged guesses, checks after the fact ─────
#
# The meter is account-wide, so a check has to know what else ran. Every Claude Code session on
# this machine keeps a transcript with token counts per reply; priced per model, those give each
# session's share of a window. Phone, web, voice and other computers keep no transcript here: the
# gap between the meter's move and what the transcripts explain is reported as "unseen".

PRICES = os.path.join(RUNS, "prices.json")
PREDICTIONS = os.path.join(RUNS, "predictions.jsonl")
CHECKS = os.path.join(RUNS, "checks.jsonl")
PCATS = ["input", "cache_write_5m", "cache_write_1h", "cache_read", "output"]
SMALL_POINTS = 3  # below this the whole-percent meter is mostly rounding


def job_rows():
    """(model, [tokens per million by PCATS], list dollar cost) for every recorded headless job."""
    out = []
    for fp in glob.glob(os.path.join(RUNS, "*.jsonl")):
        for line in open(fp):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") != "job":
                continue
            for m, u in (d.get("models") or {}).items():
                c = u.get("costUSD")
                if not c:
                    continue
                w5 = u.get("cacheCreationEphemeral5mInputTokens")
                w1 = u.get("cacheCreationEphemeral1hInputTokens")
                if w5 is None and w1 is None:  # older records: write type not split; headless used 5-minute
                    w5 = u.get("cacheCreationInputTokens", 0)
                out.append((model_key(m), [u.get("inputTokens", 0) / 1e6, (w5 or 0) / 1e6, (w1 or 0) / 1e6,
                                           u.get("cacheReadInputTokens", 0) / 1e6, u.get("outputTokens", 0) / 1e6], c))
    return out


def cmd_prices(a):
    """Fit dollars per million tokens per model from the job records (the list costs Claude Code reports)."""
    by = {}
    for m, x, c in job_rows():
        by.setdefault(m, []).append((x, c))
    res = {}
    for m, rows in sorted(by.items()):
        # Fit only categories the records actually exercise; the rest follow the usual ratios to a
        # one-hour cache write (input half of it, five-minute write 0.625 of it).
        used = [i for i in range(len(PCATS)) if sum(r[0][i] for r in rows) > 0.01]
        if len(rows) < 10 or 4 not in used or not (1 in used or 2 in used):
            continue
        p = solve([[r[0][i] for i in used] for r in rows], [r[1] for r in rows])
        price = dict((PCATS[i], round(v, 4)) for i, v in zip(used, p))
        if "cache_write_1h" not in price:
            price["cache_write_1h"] = price["cache_write_5m"] / 0.625
        price.setdefault("input", price["cache_write_1h"] / 2)
        if price["input"] < price["cache_write_1h"] / 4:
            price["input"] = price["cache_write_1h"] / 2
        price.setdefault("cache_write_5m", price["cache_write_1h"] * 0.625)
        if price.get("cache_write_5m", 0) <= 0:
            price["cache_write_5m"] = price["cache_write_1h"] * 0.625
        price.setdefault("cache_read", price["cache_write_1h"] / 20)
        errs = sorted(abs(sum(price[k] * v for k, v in zip(PCATS, r[0])) - r[1]) / r[1] for r in rows)
        price.update({"jobs": len(rows), "median_error": round(errs[len(errs) // 2], 4),
                      "fitted": [PCATS[i] for i in used]})
        res[m] = price
    json.dump({"date": now()[:10], "by_model": res}, open(PRICES, "w"), indent=1)
    for m, p in res.items():
        print("%-20s %s  (%d jobs, median error %.1f%%)" % (
            m, ", ".join("%s $%.3f" % (k, p[k]) for k in PCATS), p["jobs"], 100 * p["median_error"]))
    return 0


def load_prices():
    """Your fitted prices (runs/prices.json), else the dated table shipped with the skill."""
    for path in (PRICES, os.path.join(HERE, "prices_default.json")):
        try:
            return json.load(open(path))["by_model"]
        except (OSError, ValueError, KeyError):
            continue
    return {}


def first_prompt(fp):
    try:
        with open(fp) as f:
            for line in f:
                if '"type":"user"' not in line.replace(" ", ""):
                    continue
                d = json.loads(line)
                c = (d.get("message") or {}).get("content")
                if isinstance(c, list):
                    c = " ".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
                if isinstance(c, str) and c.strip() and not c.lstrip().startswith("<"):
                    return " ".join(c.split())[:70]
    except (OSError, ValueError):
        pass
    return ""


# Your own settings live in ~/.claude/session-meter-config.json (see README, "Settings"):
#   headless_logs   [{"name": ..., "path": ...}]  request logs of headless runs that keep no transcript;
#                   each line needs "t" (ISO time), "cost_usd" (list cost) and "models"; token fields
#                   "input", "cache_write", "cache_read", "output" if known
#   backcheck_logs  [{"path": ..., "prefix": ...}]  run logs with start, end, meter_start, meter_end
#   surface_file    a file of {"at": ISO time, "surface": name} lines: when claude.ai chat, voice or the
#                   phone was in use (default runs/surface_activity.jsonl)
#   chat_surfaces   which surface names count (default voice, chat, phone, mobile chat, desktop)
CONFIG_FILE = os.path.expanduser("~/.claude/session-meter-config.json")


def config():
    try:
        return json.load(open(CONFIG_FILE))
    except (OSError, ValueError):
        return {}


def headless_ledgers():
    return [(h.get("name", "headless"), h["path"]) for h in config().get("headless_logs") or [] if h.get("path")]


def window_costs(since, until):
    """Per session: requests, tokens and list dollars from transcripts between two times."""
    lo, hi = parse_t(since), parse_t(until)
    prices, cal = load_prices(), load_calibration()
    seen, sessions = set(), {}
    files = glob.glob(os.path.expanduser("~/.claude/projects/**/*.jsonl"), recursive=True)
    for fp in files:
        try:
            if datetime.fromtimestamp(os.path.getmtime(fp), timezone.utc) < lo:
                continue
            f = open(fp)
        except OSError:
            continue
        with f:
            for line in f:
                if '"usage"' not in line:
                    continue
                try:
                    d = json.loads(line)
                    m = d.get("message") or {}
                    u = m.get("usage")
                    ts = d.get("timestamp")
                    if not u or not ts or m.get("model") == "<synthetic>":
                        continue
                    if not (lo <= parse_t(ts) <= hi):
                        continue
                    key = (m.get("id"), d.get("requestId"))
                    if key != (None, None) and key in seen:
                        continue
                    seen.add(key)
                except (ValueError, TypeError):
                    continue
                sid = d.get("sessionId") or os.path.basename(fp)[:-6]
                s = sessions.setdefault(sid, {"session": sid, "cwd": d.get("cwd"), "file": fp, "requests": 0,
                                              "usd": 0.0, "points": 0.0, "unpriced": 0, "by_model": {}})
                if not d.get("isSidechain") and s["file"] != fp and os.path.basename(fp)[:-6] == sid:
                    s["file"] = fp
                mk = model_key(m.get("model"))
                cw = u.get("cache_creation") or {}
                w1 = cw.get("ephemeral_1h_input_tokens")
                w5 = cw.get("ephemeral_5m_input_tokens")
                if w1 is None and w5 is None:
                    w5, w1 = u.get("cache_creation_input_tokens", 0), 0
                toks = {"input": u.get("input_tokens", 0), "cache_write_5m": w5 or 0, "cache_write_1h": w1 or 0,
                        "cache_read": u.get("cache_read_input_tokens", 0), "output": u.get("output_tokens", 0)}
                s["requests"] += 1
                s.setdefault("tokens", {})
                tk = mk + (" fast" if u.get("speed") == "fast" else "")
                for k in PCATS:
                    s["tokens"].setdefault(tk, dict((c, 0) for c in PCATS))[k] += toks[k]
                bm = s["by_model"].setdefault(tk, {"requests": 0, "usd": 0.0})
                bm["requests"] += 1
                p = prices.get(mk)
                if not p:
                    s["unpriced"] += 1
                    continue
                usd = sum(p[k] * toks[k] for k in PCATS) / 1e6
                s["usd"] += usd
                bm["usd"] += usd
                c = cal.get(mk)
                if c:
                    s["points"] += usd * c["points_per_usd"]
                else:
                    s["unpriced"] += 1
    # Headless runs that keep no transcript but log each request's time and list cost.
    for name, path in headless_ledgers():
        try:
            f = open(os.path.expanduser(path))
        except OSError:
            continue
        with f:
            for line in f:
                if '"t"' not in line or '"cost_usd"' not in line:
                    continue
                try:
                    d = json.loads(line)
                    if not (lo <= parse_t(d["t"]) <= hi) or not d.get("cost_usd"):
                        continue
                except (ValueError, KeyError, TypeError):
                    continue
                mk = model_key((d.get("models") or ["unknown"])[0])
                s = sessions.setdefault("headless:" + name, {"session": "headless:" + name, "cwd": None, "file": None,
                                                              "requests": 0, "usd": 0.0, "points": 0.0, "unpriced": 0,
                                                              "by_model": {}, "prompt": "headless: " + name})
                s["requests"] += 1
                bm = s["by_model"].setdefault(mk, {"requests": 0, "usd": 0.0})
                bm["requests"] += 1
                bm["usd"] += d["cost_usd"]
                s["usd"] += d["cost_usd"]
                tt = s.setdefault("tokens", {}).setdefault(mk, dict((c, 0) for c in PCATS))
                tt["input"] += d.get("input", 0)
                tt["cache_write_5m"] += d.get("cache_write", 0)
                tt["cache_read"] += d.get("cache_read", 0)
                tt["output"] += d.get("output", 0)
                c = cal.get(mk)
                if c:
                    s["points"] += d["cost_usd"] * c["points_per_usd"]
                else:
                    s["unpriced"] += 1
    for s in sessions.values():
        if s["file"] is None:
            continue
        s["prompt"] = first_prompt(s["file"])
        s["usd"], s["points"] = round(s["usd"], 3), round(s["points"], 2)
        for bm in s["by_model"].values():
            bm["usd"] = round(bm["usd"], 3)
    return sorted(sessions.values(), key=lambda s: -s["points"])


def print_window(rows, target=None):
    for s in rows:
        mark = "*" if target and (target in s["session"] or target in (s["prompt"] or "")) else " "
        print("%s %6.2f pts  $%7.2f  %4d req  %s  %s%s" % (
            mark, s["points"], s["usd"], s["requests"], s["session"][:8], (s["prompt"] or s["cwd"] or "")[:60],
            "  (%d replies unpriced)" % s["unpriced"] if s["unpriced"] else ""))


def cmd_window(a):
    rows = window_costs(a.since, a.until)
    if a.json:
        print(json.dumps(rows, indent=1))
        return 0
    print_window(rows, a.session)
    print("Total explained by transcripts on this machine: %.1f points" % sum(s["points"] for s in rows))
    return 0


def latest_meter(max_age=600):
    """The newest reading in the background meter log, if it is recent enough to trust."""
    rows = meter_readings()
    if rows and time.time() - parse_t(rows[-1]["t"]).timestamp() <= max_age:
        return rows[-1]["five_hour"]
    return None


def cmd_guess(a):
    """Log a guess before the work, so it can be checked afterwards. The session defaults to the
    Claude Code session running the command, and the meter to the latest background reading."""
    session = a.session or os.environ.get("CLAUDE_CODE_SESSION_ID")
    five = a.five_hour if a.five_hour is not None else latest_meter()
    rec = {"label": a.label, "t": now(), "points": a.points, "model": a.model, "session": session,
           "five_hour_start": five, "note": a.note}
    with open(PREDICTIONS, "a") as f:
        f.write(json.dumps(rec) + "\n")
    print("Logged guess %r: %.1f points%s." % (a.label, a.points,
          ", meter at %s%%" % five if five is not None else ""))
    return 0


IDLE_GAP = 20 * 60      # a pause this long in the session ends the work being scored
MAX_WORK = 6 * 3600     # never score more than this after a guess


def _session_reply_times(session):
    """Reply times (epoch seconds) of one Claude Code session, from its transcript."""
    out = []
    for fp in glob.glob(os.path.expanduser("~/.claude/projects/*/%s*.jsonl" % session)):
        for line in open(fp):
            if '"assistant"' not in line:
                continue
            try:
                d = json.loads(line)
                if d.get("type") == "assistant":
                    out.append(parse_t(d["timestamp"]).timestamp())
            except (ValueError, KeyError, TypeError):
                continue
    return sorted(out)


def _meter_near(rows, ts, window=900):
    """The meter reading closest to ts, within window seconds, else None."""
    best = None
    for r in rows:
        d = abs(parse_t(r["t"]).timestamp() - ts)
        if d <= window and (best is None or d < best[0]):
            best = (d, r["five_hour"])
    return best[1] if best else None


def cmd_autocheck(a):
    """Score every logged guess that has not been checked: the work runs from the guess to the
    session's next guess, its first pause of 20 minutes, or 6 hours, whichever comes first."""
    guesses = _rows(PREDICTIONS)
    done = set(r.get("label") for r in _rows(CHECKS))
    meter = meter_readings()
    t_now = time.time()
    n = 0
    for i, g in enumerate(guesses):
        if g.get("label") in done or not g.get("session"):
            continue
        t0 = parse_t(g["t"]).timestamp()
        if t_now - t0 > 30 * 86400:
            continue
        end = t0 + MAX_WORK
        for h in guesses[i + 1:]:
            if h.get("session") == g["session"]:
                end = min(end, parse_t(h["t"]).timestamp())
                break
        times = [t for t in _session_reply_times(g["session"]) if t >= t0]
        last = t0
        for t in times:
            if t > end or t - last >= IDLE_GAP:
                break
            last = t
        if last - t0 < 60 or t_now - last < a.min_age:
            continue  # no work yet, or the session may still be on it
        end = last
        since = datetime.fromtimestamp(t0, timezone.utc).isoformat(timespec="seconds")
        until = datetime.fromtimestamp(end, timezone.utc).isoformat(timespec="seconds")
        m0 = g.get("five_hour_start")
        if m0 is None:
            m0 = _meter_near(meter, t0)
        m1 = _meter_near(meter, end)
        unknown = m0 is None or m1 is None or m1 < m0
        if unknown:  # no usable meter move: score against the session's own transcript
            m0 = m1 = 0
        rec, rows = check_window(g["label"], since, until, m0, m1, g["session"], g["points"], "autocheck")
        rec["meter_unknown"] = unknown
        report_check(rec, rows)
        print()
        if not a.dry_run:
            with open(CHECKS, "a") as f:
                f.write(json.dumps(rec) + "\n")
        n += 1
    print("%d guesses %s." % (n, "would be scored (dry run)" if a.dry_run else "scored"))
    return 0


def find_guess(label):
    try:
        rows = [json.loads(l) for l in open(PREDICTIONS) if l.strip()]
    except OSError:
        return None
    rows = [r for r in rows if r["label"] == label]
    return rows[-1] if rows else None


def check_window(label, since, until, m0, m1, session=None, guess_points=None, source=None):
    rows = window_costs(since, until)
    moved = m1 - m0
    total = sum(s["points"] for s in rows)
    mine = [s for s in rows if session and (session in s["session"] or session in (s["prompt"] or ""))]
    mine_pts = sum(s["points"] for s in mine)
    others = [s for s in rows if s not in mine and s["points"] >= 0.1]
    unseen = moved - total
    # Attribute the meter's move by each session's share of what the transcripts explain.
    attributed = moved * mine_pts / total if (session and total > 0) else None
    rec = {"label": label, "checked": now(), "since": since, "until": until, "source": source,
           "meter_start": m0, "meter_end": m1, "meter_moved": moved,
           "transcripts_points": round(total, 2), "unseen_points": round(unseen, 2),
           "transcripts_usd": round(sum(s["usd"] for s in rows), 2),
           "usd_by_model": dict((mk, round(sum(s["by_model"].get(mk, {}).get("usd", 0) for s in rows), 2))
                                for mk in set(k for s in rows for k in s["by_model"])),
           "conversion_error": round((total - moved) / moved, 3) if moved > 0 else None,
           "session": session, "session_points": round(mine_pts, 2) if session else None,
           "session_attributed": round(attributed, 2) if attributed is not None else None,
           "others": [{"session": s["session"][:8], "points": s["points"], "prompt": s["prompt"]} for s in others][:12],
           "guess_points": guess_points,
           "guess_error": round((guess_points - attributed) / attributed, 3)
                          if (guess_points is not None and attributed) else None,
           "small": moved < SMALL_POINTS, "reset_crossed": m1 < m0}
    return rec, rows


def report_check(rec, rows):
    print("%s: meter %s -> %s (%s points), %s to %s" % (rec["label"], rec["meter_start"], rec["meter_end"],
          rec["meter_moved"], rec["since"], rec["until"]))
    if rec["reset_crossed"]:
        print("The meter went down: a 5-hour reset fell inside the window. Not usable as a check.")
        return
    print_window([s for s in rows if s["points"] >= 0.1], rec["session"])
    print("Transcripts explain %.1f points; the meter moved %s; unseen (phone, web, voice, other computers, "
          "or calibration error): %.1f." % (rec["transcripts_points"], rec["meter_moved"], rec["unseen_points"]))
    if rec["conversion_error"] is not None:
        print("Conversion error (transcripts vs meter): %+.0f%%" % (100 * rec["conversion_error"]))
    if rec["session"]:
        print("Target session: %.1f points from its transcript, %.1f after sharing out the meter's move; "
              "%d other sessions used at least 0.1 points." % (rec["session_points"], rec["session_attributed"] or 0,
                                                               len(rec["others"])))
    if rec["guess_points"] is not None:
        print("Guess was %.1f points; error %s." % (rec["guess_points"],
              "%+.0f%%" % (100 * rec["guess_error"]) if rec["guess_error"] is not None else "not computable"))
    if rec["small"]:
        print("Under %d points: mostly rounding on a whole-percent meter. Logged, left out of the summary." % SMALL_POINTS)


def cmd_check(a):
    g = find_guess(a.label) if a.label else None
    since = a.since or (g and g["t"])
    until = a.until or now()
    m0 = a.five_hour_start if a.five_hour_start is not None else (g and g.get("five_hour_start"))
    if since is None or m0 is None:
        print("Need --since and --five-hour-start (or a logged guess with --five-hour).")
        return 1
    rec, rows = check_window(a.label, since, until, m0, a.five_hour_end, a.session or (g and g.get("session")),
                             g["points"] if g else None, "check")
    report_check(rec, rows)
    if not rec["reset_crossed"]:
        with open(CHECKS, "a") as f:
            f.write(json.dumps(rec) + "\n")
    return 0


def cmd_backcheck(a):
    """Check each run in a log with start, end, meter_start and meter_end (the job list's meter log)."""
    done = set()
    try:
        done = set(json.loads(l)["label"] for l in open(CHECKS) if l.strip())
    except OSError:
        pass
    n = 0
    for line in open(os.path.expanduser(a.log)):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not all(d.get(k) is not None for k in ("start", "end", "meter_start", "meter_end")):
            continue
        label = "%s %s %s" % (a.prefix, d.get("date"), d.get("run"))
        if label in done and not a.redo:
            continue
        rec, rows = check_window(label, d["start"], d["end"], d["meter_start"], d["meter_end"],
                                 a.session, None, a.log)
        report_check(rec, rows)
        print()
        if not rec["reset_crossed"]:
            with open(CHECKS, "a") as f:
                f.write(json.dumps(rec) + "\n")
            n += 1
    print("%d runs checked." % n)
    return 0


def cmd_accuracy(a):
    try:
        rows = [json.loads(l) for l in open(CHECKS) if l.strip()]
    except OSError:
        print("No checks yet.")
        return 0
    use = [r for r in rows if not r["small"] and not r["reset_crossed"] and r["conversion_error"] is not None]
    print("%d checks, %d usable (%d under %d points or across a reset left out)." % (
        len(rows), len(use), len(rows) - len(use), SMALL_POINTS))
    if use:
        ce = sorted(r["conversion_error"] for r in use)
        print("Conversion (transcript dollars to points vs the meter): median %+.0f%%, range %+.0f%% to %+.0f%%." % (
            100 * ce[len(ce) // 2], 100 * ce[0], 100 * ce[-1]))
    real = [r for r in use if r.get("transcripts_usd")]
    if real:
        pts, usd = sum(r["meter_moved"] for r in real), sum(r["transcripts_usd"] for r in real)
        print("Real work: %.0f meter points over $%.2f of transcript cost = %.3f points per dollar, all models "
              "mixed (calibration, headless output-fast: %s)." % (pts, usd, pts / usd, ", ".join(
                  "%s %.3f" % (m, c["points_per_usd"]) for m, c in sorted(load_calibration().items()))))
    gs = sorted(r["guess_error"] for r in use if r.get("guess_error") is not None)
    if gs:
        print("Guesses made before the work: %d, median error %+.0f%%, range %+.0f%% to %+.0f%%." % (
            len(gs), 100 * gs[len(gs) // 2], 100 * gs[0], 100 * gs[-1]))
    else:
        print("No checked guesses yet.")
    for r in rows[-a.last:]:
        print("  %-28s moved %3s  explained %5.1f  unseen %5.1f%s" % (
            r["label"][:28], r["meter_moved"], r["transcripts_points"], r["unseen_points"],
            "  guess %+.0f%%" % (100 * r["guess_error"]) if r.get("guess_error") is not None else ""))
    return 0


# ── ticks: every move of the meter, scored against the transcripts ──────────────────────────
#
# runs/meter_log.jsonl is written for free by scripts/meter_statusline.py (the status line) and,
# where no status line runs, by scripts/meter_poll.py. Each time the 5-hour reading goes from N to N+1
# within one window, the work since the previous move cost one point. `ticks` turns every such
# interval into a record of dollars per model from the transcripts; `fitreal` fits points per dollar
# per model from those records, so estimates rest on real work instead of headless test jobs.

METER_LOG = os.path.join(RUNS, "meter_log.jsonl")
TICKS = os.path.join(RUNS, "ticks.jsonl")
REAL_CAL = os.path.join(RUNS, "calibration_real.json")


def reset_key(v):
    """Reset times come as ISO text (poller) or epoch seconds (status line): one form, to the minute."""
    if v is None:
        return None
    try:
        return datetime.fromtimestamp(int(float(v)), timezone.utc).isoformat()[:16]
    except (TypeError, ValueError):
        try:
            return parse_t(str(v)).astimezone(timezone.utc).isoformat()[:16]
        except ValueError:
            return str(v)


def surface_file():
    return os.path.expanduser(config().get("surface_file") or os.path.join(RUNS, "surface_activity.jsonl"))


def chat_surfaces():
    return tuple(config().get("chat_surfaces") or ("voice", "chat", "phone", "mobile chat", "desktop"))


def surfaces_between(t0, t1, pad=300):
    """Count of life-database calls per claude.ai surface in the window (padded by pad seconds), from
    the settings file's surface_file (one JSON line per use: at, surface)."""
    lo, hi = parse_t(t0).timestamp() - pad, parse_t(t1).timestamp() + pad
    out, cs = {}, chat_surfaces()
    try:
        for line in open(surface_file()):
            try:
                d = json.loads(line)
                if d.get("surface") in cs and lo <= parse_t(d["at"]).timestamp() <= hi:
                    out[d["surface"]] = out.get(d["surface"], 0) + 1
            except (ValueError, KeyError):
                continue
    except OSError:
        return None
    return out


def meter_readings():
    try:
        rows = [json.loads(l) for l in open(METER_LOG) if l.strip()]
    except OSError:
        return []
    rows = [r for r in rows if r.get("five_hour") is not None]
    rows.sort(key=lambda r: r["t"])
    return rows


def cmd_ticks(a):
    rows = meter_readings()
    done = set()
    try:
        done = set(json.loads(l)["end"] for l in open(TICKS) if l.strip())
    except OSError:
        pass
    new, prev_tick = 0, None
    for i in range(1, len(rows)):
        r0, r1 = rows[i - 1], rows[i]
        same_window = reset_key(r0.get("five_hour_resets_at")) == reset_key(r1.get("five_hour_resets_at"))
        if not same_window or r1["five_hour"] < r0["five_hour"]:
            prev_tick = None  # a reset: the next move is a new starting gun
            continue
        if int(r1["five_hour"]) <= int(r0["five_hour"]):
            continue
        # r1 is the first reading at a new whole percent: a tick.
        if prev_tick is not None and r1["t"] not in done:
            pts = int(r1["five_hour"]) - int(prev_tick["five_hour"])
            sess = window_costs(prev_tick["t"], r1["t"])
            usd, toks = {}, {}
            for s in sess:
                for mk, bm in s["by_model"].items():
                    usd[mk] = round(usd.get(mk, 0) + bm["usd"], 4)
                for mk, tt in (s.get("tokens") or {}).items():
                    acc = toks.setdefault(mk, dict((c, 0) for c in PCATS))
                    for c in PCATS:
                        acc[c] += tt[c]
            rec = {"start": prev_tick["t"], "end": r1["t"], "points": pts, "usd_by_model": usd,
                   "usd": round(sum(usd.values()), 4), "sessions": len([s for s in sess if s["usd"] > 0.01]),
                   "unpriced": sum(s["unpriced"] for s in sess),
                   # The log only learns of a move at the next refresh, so a tick's time can be late
                   # by the gap between readings; note it.
                   "lag_seconds": int((parse_t(r1["t"]) - parse_t(r0["t"])).total_seconds()),
                   "tokens_by_model": toks,
                   # No Claude Code spend on this machine: the move came from chat, voice, the phone
                   # or another computer.
                   "no_code": sum(usd.values()) < 0.05,
                   "surfaces": surfaces_between(prev_tick["t"], r1["t"]),
                   "sessions_open": r1.get("sessions_open")}
            with open(TICKS, "a") as f:
                f.write(json.dumps(rec) + "\n")
            new += 1
        prev_tick = r1
    print("%d new tick intervals (%d readings in the log)." % (new, len(rows)))
    return 0


def nnls(rows, ys, iters=4000):
    """Non-negative least squares by projected coordinate descent (small problems, plain Python)."""
    n = len(rows[0])
    x = [0.0] * n
    col = [[r[j] for r in rows] for j in range(n)]
    nn = [sum(v * v for v in c) or 1e-12 for c in col]
    res = list(ys)
    for _ in range(iters):
        for j in range(n):
            g = sum(c * e for c, e in zip(col[j], res))
            new = max(0.0, x[j] + g / nn[j])
            d = new - x[j]
            if d:
                res = [e - d * c for e, c in zip(res, col[j])]
                x[j] = new
    return x


def cmd_fitreal(a):
    try:
        ticks = [json.loads(l) for l in open(TICKS) if l.strip()]
    except OSError:
        ticks = []
    away = [t for t in ticks if t.get("no_code")]
    if away:
        by_s = {}
        for t in away:
            keys = sorted((t.get("surfaces") or {}).keys()) or ["nothing recorded"]
            by_s[", ".join(keys)] = by_s.get(", ".join(keys), 0) + t["points"]
        print("Meter moves with no Claude Code spend on this Mac (chat, voice, phone, other computers): "
              "%d points; by claude.ai activity in the window: %s." % (
                  sum(t["points"] for t in away), "; ".join("%s %d" % kv for kv in sorted(by_s.items()))))
    ticks = [t for t in ticks if t["usd"] > 0 and not t.get("no_code") and t["lag_seconds"] <= a.max_lag
             and not t.get("unpriced") and not t.get("surfaces")]
    # Join single ticks into blocks of about a.block points: one whole-percent tick is noisy.
    blocks, cur = [], None
    for t in ticks:
        if cur is None:
            cur = {"points": 0, "usd_by_model": {}, "tokens": {}}
        cur["points"] += t["points"]
        for mk, v in t["usd_by_model"].items():
            cur["usd_by_model"][mk] = cur["usd_by_model"].get(mk, 0) + v
        for mk, tt in (t.get("tokens_by_model") or {}).items():
            for c, v in tt.items():
                cur["tokens"][(mk, c)] = cur["tokens"].get((mk, c), 0) + v / 1e6
        if cur["points"] >= a.block:
            blocks.append(cur)
            cur = None
    models = sorted(set(m for b in blocks for m, v in b["usd_by_model"].items() if v > 0))
    print("%d tick intervals usable, %d blocks of about %d points, models: %s" % (
        len(ticks), len(blocks), a.block, ", ".join(models) or "none"))
    if len(blocks) < max(3, 2 * len(models)):
        print("Not enough yet: need at least %d blocks (two per model, three at the least)." % max(3, 2 * len(models)))
        return 0
    X = [[b["usd_by_model"].get(m, 0) for m in models] for b in blocks]
    y = [b["points"] for b in blocks]
    k = nnls(X, y)
    pred = [sum(a_ * b_ for a_, b_ in zip(r, k)) for r in X]
    errs = sorted(abs(p - t) / t for p, t in zip(pred, y))
    total_pts, total_usd = sum(y), sum(sum(r) for r in X)
    out = {"date": now()[:10], "blocks": len(blocks), "ticks": len(ticks), "points": total_pts,
           "usd": round(total_usd, 2), "mixed_points_per_usd": round(total_pts / total_usd, 4),
           "median_block_error": round(errs[len(errs) // 2], 3),
           "by_model": dict((m, {"points_per_usd": round(v, 4), "usd_seen": round(sum(r[i] for r in X), 2)})
                            for i, (m, v) in enumerate(zip(models, k)))}
    # Direct fit: meter points per million tokens of each kind, per model, with no price list in between.
    # Many unknowns, so it waits for three blocks per unknown; then whichever fit predicts better is used.
    feats = sorted(set(k for b in blocks for k, v in b["tokens"].items() if v > 0.01))
    if feats and len(blocks) >= 3 * len(feats):
        Xt = [[b["tokens"].get(f, 0) for f in feats] for b in blocks]
        kt = nnls(Xt, y)
        pt = [sum(a_ * b_ for a_, b_ in zip(r, kt)) for r in Xt]
        et = sorted(abs(p - t_) / t_ for p, t_ in zip(pt, y))
        out["token_fit"] = {"median_block_error": round(et[len(et) // 2], 3),
                            "points_per_mtok": dict(("%s %s" % f, round(v, 4)) for f, v in zip(feats, kt))}
        out["preferred"] = "tokens" if out["token_fit"]["median_block_error"] < out["median_block_error"] else "dollars"
        print("Direct token fit: median block error %.0f%% (dollar fit %.0f%%); using the %s fit." % (
            100 * out["token_fit"]["median_block_error"], 100 * out["median_block_error"], out["preferred"]))
    else:
        out["preferred"] = "dollars"
        print("Direct token fit waits for %d blocks (%d unknowns, three blocks each); %d so far." % (
            3 * len(feats), len(feats), len(blocks)))
    json.dump(out, open(REAL_CAL, "w"), indent=1)
    print("All models mixed: %.3f points per dollar over %d points. Median block error %.0f%%." % (
        out["mixed_points_per_usd"], total_pts, 100 * out["median_block_error"]))
    for m, v in out["by_model"].items():
        print("  %-20s %.3f points per dollar ($%.2f seen)" % (m, v["points_per_usd"], v["usd_seen"]))
    print("Saved to runs/calibration_real.json. A model with little money seen is poorly pinned down.")
    return 0


# ── kpi: the release's success measures, one report ──────────────────────────────────────────
#
# Seven KPIs and one cost limit, each with its target. Prints a table and appends one line to
# runs/kpi.jsonl so the trend can be read later. Everything is local; no tokens.

import re  # noqa: E402  (also imported below, for the quiet section)

KPI_LOG = os.path.join(RUNS, "kpi.jsonl")
GUESS_TEXT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent)(?:\s*(?:to|-|–)\s*\d+(?:\.\d+)?\s*(?:%|percent))?\s+of\s+"
                        r"(?:a|the|one|your)\s+(?:single\s+)?5-hour", re.I)


def _rows(path):
    try:
        return [json.loads(l) for l in open(path) if l.strip()]
    except (OSError, ValueError):
        return []


def _median(v):
    v = sorted(v)
    return v[len(v) // 2] if v else None


def _real_factor(model):
    """Real-work points per dollar divided by the headless figure for this model (1.0 if unknown)."""
    try:
        real = json.load(open(REAL_CAL))
    except (OSError, ValueError):
        return None
    c = load_calibration().get(model_key(model or "")) or {}
    r = (real.get("by_model") or {}).get(model_key(model or "")) or {}
    k = r["points_per_usd"] if r.get("usd_seen", 0) >= 20 else real.get("mixed_points_per_usd")
    return k / c["points_per_usd"] if (k and c.get("points_per_usd")) else None


def _reply_times(since_ts):
    """Times of every Claude Code reply on this machine since since_ts, plus Claude's text replies."""
    times, texts = [], []
    for fp in glob.glob(os.path.expanduser("~/.claude/projects/**/*.jsonl"), recursive=True):
        try:
            if os.path.getmtime(fp) < since_ts:
                continue
            f = open(fp)
        except OSError:
            continue
        with f:
            for line in f:
                if '"assistant"' not in line:
                    continue
                try:
                    d = json.loads(line)
                    if d.get("type") != "assistant":
                        continue
                    t = parse_t(d["timestamp"]).timestamp()
                except (ValueError, KeyError, TypeError):
                    continue
                if t < since_ts:
                    continue
                times.append(t)
                for c in (d.get("message") or {}).get("content") or []:
                    if isinstance(c, dict) and c.get("type") == "text" and "5-hour" in c.get("text", ""):
                        texts.append((t, c["text"]))
    return times, texts


def cmd_kpi(a):
    t_now = time.time()
    week, month, day = t_now - 7 * 86400, t_now - 30 * 86400, t_now - 86400
    res = []

    def add(name, value, target, ok, detail):
        res.append({"kpi": name, "value": value, "target": target, "met": ok, "detail": detail})

    checks = _rows(CHECKS)
    # 1. Estimate accuracy: logged guesses against what was measured. Small jobs (under 3 points, where
    # the whole-percent meter is mostly rounding) are scored against the session's own transcript,
    # converted with the real-work figure.
    errs = []
    for r in checks:
        if r.get("guess_points") is None or parse_t(r["checked"]).timestamp() < month:
            continue
        if not r.get("small") and r.get("session_attributed"):
            truth = r["session_attributed"]
        else:
            g = find_guess(r["label"]) or {}
            f = _real_factor(g.get("model")) or 1.0
            truth = (r.get("session_points") or 0) * f
        if truth and truth > 0:
            errs.append((r["guess_points"] - truth) / truth)
    med = _median([abs(e) for e in errs])
    add("Estimate accuracy", None if med is None else "%d%% median error (%d scored, %s)" % (
        round(100 * med), len(errs), "running high" if _median(errs) and _median(errs) > 0 else "running low"),
        "within 25%, 10 a month", bool(med is not None and med <= 0.25 and len(errs) >= 10),
        "guesses scored in the last 30 days")
    # 2. Conversion accuracy: transcript cost turned into points against the meter.
    conv = [abs(r["conversion_error"]) for r in checks
            if r.get("conversion_error") is not None and not r.get("small") and not r.get("reset_crossed")]
    try:
        real = json.load(open(REAL_CAL))
    except (OSError, ValueError):
        real = {}
    blk = real.get("median_block_error")
    best = min([x for x in (_median(conv), blk) if x is not None], default=None)
    add("Conversion accuracy", None if best is None else "%d%% (back-checks %s over %d runs; blocks %s)" % (
        round(100 * best), "%d%%" % round(100 * _median(conv)) if conv else "none", len(conv),
        "%d%%" % round(100 * blk) if blk is not None else "not fitted yet"),
        "within 15%", bool(best is not None and best <= 0.15),
        "the better of the back-checks and the real-work fit")
    # 3. Coverage: of the points the meter moved in Code-only windows, the share the transcripts and
    # headless logs explain with the figure estimate now uses.
    ticks = [t for t in _rows(TICKS) if parse_t(t["end"]).timestamp() >= week]
    code = [t for t in ticks if not t.get("no_code") and not t.get("surfaces")]
    moved = sum(t["points"] for t in code)
    expl = 0.0
    for t in code:
        for mk, usd in t["usd_by_model"].items():
            c = load_calibration().get(mk.replace(" fast", "")) or {}
            f = _real_factor(mk.replace(" fast", "")) or 1.0
            expl += usd * c.get("points_per_usd", 0) * f
    cov = expl / moved if moved else None
    add("Coverage", None if cov is None else "%d%% of %d points" % (round(100 * cov), moved),
        "90% to 110% over a week", bool(cov is not None and 0.9 <= cov <= 1.1),
        "Code-only meter moves in the last 7 days")
    away = sum(t["points"] for t in ticks if t.get("no_code"))
    # 4. Data volume: usable meter-move intervals in the last week.
    usable = [t for t in code if t["usd"] > 0 and t["lag_seconds"] <= 900 and not t.get("unpriced")]
    add("Data volume", "%d intervals" % len(usable), "50 a week", len(usable) >= 50,
        "%d points moved with no Claude Code spend (chat, voice, phone)" % away)
    # 5. Reading uptime: active 5-minute periods with a meter reading in the same or next period.
    times, texts = _reply_times(week)
    readings = set(int(parse_t(r["t"]).timestamp() // 300) for r in meter_readings()
                   if parse_t(r["t"]).timestamp() >= week)
    log_start = min((parse_t(r["t"]).timestamp() for r in meter_readings()), default=t_now)
    active = set(int(t // 300) for t in times if t >= log_start)
    covered = [b for b in active if b in readings or b + 1 in readings]
    up = len(covered) / len(active) if active else None
    add("Reading uptime", None if up is None else "%d%% of %d active periods" % (round(100 * up), len(active)),
        "95%", bool(up is not None and up >= 0.95), "since the meter log began, last 7 days at most")
    # 6. Freshness: age of each model's newest calibration.
    ages = {}
    for m, c in load_calibration().items():
        try:
            ages[m] = int((t_now - datetime.fromisoformat(c["date"]).replace(tzinfo=timezone.utc).timestamp()) // 86400)
        except (KeyError, ValueError):
            pass
    oldest = max(ages.values()) if ages else None
    add("Freshness", None if oldest is None else "oldest %d days (%s)" % (
        oldest, ", ".join("%s %d" % (m.replace("claude-", ""), d) for m, d in sorted(ages.items()))),
        "28 days at most", bool(oldest is not None and oldest <= 28), "per model")
    # 7. Guess logging rate: session-percent figures Claude gave in the last 30 days, against guesses logged.
    _, texts30 = _reply_times(month)
    said = set()
    for t, txt in texts30:
        if GUESS_TEXT.search(txt):
            said.add(int(t // 600))  # one estimate per 10 minutes, so a repeated figure counts once
    logged = [g for g in _rows(PREDICTIONS) if parse_t(g["t"]).timestamp() >= month]
    rate = min(1.0, len(logged) / len(said)) if said else None
    add("Guess logging rate", None if rate is None else "%d%% (%d logged, %d given)" % (
        round(100 * rate), len(logged), len(said)), "80%", bool(rate is not None and rate >= 0.8),
        "rough: finds figures like \"6% of a 5-hour session\" in Claude's replies")
    # Cost limit: what the poller spent in the last day.
    hk = (load_calibration().get("claude-haiku-5-5") or {}).get("points_per_usd", 2.52)
    spent = sum((r.get("poll_cost_usd") or 0) for r in meter_readings() if parse_t(r["t"]).timestamp() >= day)
    add("Cost of measuring", "%.2f points a day" % (spent * hk), "0.5 at most", spent * hk <= 0.5,
        "poller only; the weekly drift run is extra")

    met = sum(1 for r in res if r["met"])
    print("Session meter KPIs, %s: %d of %d met\n" % (now()[:16].replace("T", " "), met, len(res)))
    for r in res:
        print("%-20s %-4s %-48s target %s" % (r["kpi"], "met" if r["met"] else "no", r["value"] or "no data yet",
                                              r["target"]))
    with open(KPI_LOG, "a") as f:
        f.write(json.dumps({"t": now(), "met": met, "of": len(res), "kpis": res}) + "\n")
    return 0


KPI_TARGETS = {  # name: (unit, low, high); a None end is open
    "Estimate accuracy": ("% error", None, 25), "Conversion accuracy": ("% error", None, 15),
    "Coverage": ("%", 90, 110), "Data volume": (" intervals", 50, None),
    "Reading uptime": ("%", 95, None), "Freshness": (" days", None, 28),
    "Guess logging rate": ("%", 80, None), "Cost of measuring": (" points a day", None, 0.5),
}


def _kpi_number(k):
    v = k.get("value") or ""
    m = re.search(r"oldest (\d+(?:\.\d+)?)", v) if k.get("kpi") == "Freshness" else None
    m = m or re.search(r"(\d+(?:\.\d+)?)", v)
    return float(m.group(1)) if m else None


def cmd_page(a):
    """Write a self-contained KPI page: one small chart per KPI, its daily readings against the target."""
    import html as H
    path = os.path.join(RUNS, "kpi.jsonl")
    recs = []
    for line in open(path) if os.path.exists(path) else []:
        try:
            recs.append(json.loads(line))
        except ValueError:
            pass
    if not recs:
        print("No KPI readings yet: run `session_meter.py kpi` first.")
        return 1
    byday = {}
    for r in recs:  # last reading of each day
        byday[r["t"][:10]] = r
    days = sorted(byday)[-60:]
    last = byday[days[-1]]
    cards = []
    for k in last["kpis"]:
        name = k["kpi"]
        unit, lo, hi = KPI_TARGETS.get(name, ("", None, None))
        pts = []
        for d in days:
            for kk in byday[d]["kpis"]:
                if kk["kpi"] == name and _kpi_number(kk) is not None:
                    pts.append((d, _kpi_number(kk), kk.get("met")))
        W, Hh, P = 260, 90, 8
        vals = [p[1] for p in pts] + [x for x in (lo, hi) if x is not None]
        top = max(vals + [1]) * 1.15
        def y(v):
            return Hh - P - (Hh - 2 * P) * (v / top)
        def x(i):
            return P + (W - 2 * P) * (i / max(1, len(pts) - 1)) if len(pts) > 1 else W / 2
        band = ""
        if lo is not None or hi is not None:
            y1, y2 = y(hi if hi is not None else top), y(lo if lo is not None else 0)
            band = '<rect x="%d" y="%.1f" width="%d" height="%.1f" class="band"/>' % (P, y1, W - 2 * P, y2 - y1)
        line = ""
        if len(pts) > 1:
            line = '<polyline class="line" points="%s"/>' % " ".join("%.1f,%.1f" % (x(i), y(p[1])) for i, p in enumerate(pts))
        dots = "".join('<circle cx="%.1f" cy="%.1f" r="3" class="%s"><title>%s: %s</title></circle>'
                       % (x(i), y(p[1]), "met" if p[2] else "miss", p[0], p[1]) for i, p in enumerate(pts))
        cards.append("""<section class="card %s">
  <h2>%s</h2><div class="now">%s</div>
  <div class="target">Target: %s</div>
  <svg viewBox="0 0 %d %d" role="img" aria-label="%s over time">%s%s%s</svg>
  <p class="detail">%s</p>
</section>""" % ("met" if k.get("met") else "miss", H.escape(name), H.escape(k.get("value", "")),
                 H.escape(k.get("target", "")), W, Hh, H.escape(name), band, line, dots, H.escape(k.get("detail", ""))))
    page = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Session meter KPIs</title>
<style>
:root{--bg:#fafaf7;--fg:#1f2328;--mute:#6b7075;--card:#fff;--edge:#e3e3dd;--met:#2f7d4f;--miss:#b07a1a;--band:#2f7d4f1f;--line:#8a8f94}
@media (prefers-color-scheme:dark){:root{--bg:#16181a;--fg:#e8e8e4;--mute:#9aa0a6;--card:#1f2225;--edge:#2e3236;--band:#4fb07a26;--met:#5cc28a;--miss:#e0a948;--line:#6f757b}}
body{margin:0;padding:28px;background:var(--bg);color:var(--fg);font:15px/1.45 -apple-system,system-ui,sans-serif}
header{max-width:1100px;margin:0 auto 20px}h1{font-size:22px;margin:0 0 4px}.sub{color:var(--mute)}
.grid{max-width:1100px;margin:0 auto;display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:14px}
.card{background:var(--card);border:1px solid var(--edge);border-radius:10px;padding:14px 16px;border-top:4px solid var(--miss)}
.card.met{border-top-color:var(--met)}h2{font-size:14px;margin:0;color:var(--mute);font-weight:600}
.now{font-size:17px;font-weight:600;margin:4px 0 2px}.target{font-size:13px;color:var(--mute)}
svg{width:100%%;height:auto;margin-top:8px}.band{fill:var(--band)}.line{fill:none;stroke:var(--line);stroke-width:1.5}
circle.met{fill:var(--met)}circle.miss{fill:var(--miss)}.detail{font-size:12px;color:var(--mute);margin:6px 0 0}
footer{max-width:1100px;margin:20px auto 0;color:var(--mute);font-size:12px}
</style></head><body>
<header><h1>Session meter KPIs</h1>
<div class="sub">%d of %d met on %s. Shaded band: the target. Green: met; amber: not yet.</div></header>
<div class="grid">
%s
</div>
<footer>Written by <code>session_meter.py page</code> from runs/kpi.jsonl, %d daily reading%s. Updated each night.</footer>
</body></html>
""" % (last.get("met", 0), last.get("of", 0), days[-1], "\n".join(cards), len(days), "" if len(days) == 1 else "s")
    out = a.out or os.path.join(RUNS, "kpi.html")
    with open(out, "w") as f:
        f.write(page)
    print("KPI page written: %s (%d of %d met)" % (out, last.get("met", 0), last.get("of", 0)))
    return 0


def cmd_nightly(a):
    """Everything the nightly pass does, in order: score meter moves, back-check configured run logs,
    refit, report the KPIs and write the KPI page. Local only, no tokens."""
    steps = [("ticks", lambda: cmd_ticks(a))]
    for b in config().get("backcheck_logs") or []:
        if b.get("path"):
            ns = argparse.Namespace(log=b["path"], prefix=b.get("prefix", "log"), session=None, redo=False)
            steps.append(("backcheck " + b.get("prefix", "log"), lambda ns=ns: cmd_backcheck(ns)))
    steps.append(("autocheck", lambda: cmd_autocheck(argparse.Namespace(dry_run=False, min_age=3600))))
    steps += [("fitreal", lambda: cmd_fitreal(argparse.Namespace(block=5, max_lag=900))),
              ("kpi", lambda: cmd_kpi(a)), ("page", lambda: cmd_page(argparse.Namespace(out=None)))]
    for name, f in steps:
        print("── %s" % name)
        try:
            f()
        except Exception as e:  # noqa: BLE001  one failing step must not stop the rest
            print("%s failed: %r" % (name, e))
    return 0


# ── quiet: pause other Claude Code sessions for the measurement ─────────────────────────────

import re
import signal

sys.path.insert(0, HERE)
import always_on  # noqa: E402  the always-on list: sessions never paused or held

FROZEN = os.path.join(RUNS, "frozen.json")
# Shared with scripts/meter_guard.py (a prompt hook): CHECK exists while a check is in progress,
# LAST_CHECK records the latest one so a resumed session can be told it was paused.
CHECK = os.path.expanduser("~/.claude/session-meter-check.json")
LAST_CHECK = os.path.expanduser("~/.claude/session-meter-last-check.json")


def write_check(**fields):
    d = {}
    if os.path.exists(CHECK):
        try:
            d = json.load(open(CHECK))
        except ValueError:
            pass
    d.update(fields)
    json.dump(d, open(CHECK, "w"))
PATTERN = re.compile(r"claude-code/|/claude(\s|$)|^claude(\s|$)")


def notify(text):
    """Best-effort desktop notification (macOS only); never fails the run."""
    if sys.platform == "darwin":
        try:
            subprocess.run(["osascript", "-e", 'display notification %s with title "session-meter"' % json.dumps(text)],
                           capture_output=True, timeout=10)
        except Exception:
            pass


def ps_rows():
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,time=,command="], capture_output=True, text=True).stdout
    rows = []
    for line in out.splitlines():
        bits = line.split(None, 3)
        if len(bits) == 4 and bits[0].isdigit() and bits[1].isdigit():
            try:
                rows.append({"pid": int(bits[0]), "ppid": int(bits[1]), "cpu": cpu_seconds(bits[2]), "cmd": bits[3]})
            except ValueError:
                pass
    return rows


def cpu_seconds(t):
    # ps "time" is [DD-][HH:]MM:SS[.hh]
    days = 0
    if "-" in t:
        d, t = t.split("-", 1)
        days = int(d)
    secs = 0.0
    for x in t.split(":"):
        secs = secs * 60 + float(x)
    return days * 86400 + secs


def other_sessions(busy_only=True):
    rows = ps_rows()
    parent = dict((r["pid"], r["ppid"]) for r in rows)
    mine, pid = set(), os.getpid()
    while pid and pid not in mine:
        mine.add(pid)
        pid = parent.get(pid)
    found = [r for r in rows if PATTERN.search(r["cmd"]) and r["pid"] not in mine
             and "disclaimer" not in r["cmd"] and "session_meter" not in r["cmd"]
             and "Claude.app/Contents/MacOS" not in r["cmd"]]
    if not busy_only:
        return found
    # An idle session spends nothing, so only the ones using the processor now are worth pausing.
    time.sleep(4)
    after = dict((r["pid"], r["cpu"]) for r in ps_rows())
    return [r for r in found if after.get(r["pid"], r["cpu"]) - r["cpu"] >= 0.2]


def folder_of(pid):
    out = subprocess.run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if line.startswith("n"):
            return line[1:]
    return "folder unknown"


def cmd_quiet(a):
    if os.name == "nt":
        print("Pausing is not available on Windows. Close other Claude sessions yourself.")
        return 1
    if a.action == "resume":
        return do_resume()
    if a.action == "watchdog":
        return watchdog()
    found = other_sessions(busy_only=not a.all)
    keep = always_on.running()
    if keep:
        found = [r for r in found if r["pid"] not in keep]
        print("Left running (always-on): %s" % ", ".join(
            "%s (process %d)" % (v.get("title") or v.get("session_id") or "?", p) for p, v in sorted(keep.items())))
    if not found:
        print("No other Claude Code sessions are busy right now." if not a.all else "No other Claude Code sessions are running.")
        return 0
    if not a.yes:
        print("%d other Claude Code session(s) %s." % (len(found), "are running" if a.all else "are busy right now"))
        if input("Pause them while we measure? They pick up where they left off afterwards. [y/n] ").strip().lower() not in ("y", "yes"):
            print("Left running. Readings may include their usage.")
            return 0
    paused = []
    for r in found:
        try:
            os.kill(r["pid"], signal.SIGSTOP)
            paused.append({"pid": r["pid"], "folder": folder_of(r["pid"])})
        except OSError:
            pass
    os.makedirs(RUNS, exist_ok=True)
    json.dump({"t": now(), "paused": paused}, open(FROZEN, "w"))
    write_check(started=now(), paused_pids=[x["pid"] for x in paused])
    if paused:
        # Backstop: a detached watchdog restarts them as soon as the check is over, the run that owns
        # it has died, or 90 minutes have passed, even if nobody runs 'quiet resume'.
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "quiet", "watchdog"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    notify("Paused %d Claude Code session(s) for a meter check. They resume by themselves when it ends "
           "when the meter check ends. Anything you type in them waits until then." % len(paused))
    print("Paused %d session(s):" % len(paused))
    for x in paused:
        print("  %s  (process %d)" % (x["folder"], x["pid"]))
    print("To restart them now: session_meter.py quiet resume")
    return 0


def finish_check(paused=None, discarded=False):
    """Clear the in-progress marker and record the check for meter_guard.py."""
    d = {}
    if os.path.exists(CHECK):
        try:
            d = json.load(open(CHECK))
        except ValueError:
            pass
        os.remove(CHECK)
    if os.path.exists(LAST_CHECK) and not d and not paused:
        return  # nothing new to record (a second resume after a discard)
    rec = {"started": d.get("started"), "ended": now(), "run": d.get("run"),
           "paused_pids": paused if paused is not None else d.get("paused_pids", []),
           "discarded": discarded or d.get("discarded", False), "told": []}
    json.dump(rec, open(LAST_CHECK, "w"))


WATCH_EVERY = 15        # seconds between watchdog checks
PAUSE_MAX = 90 * 60     # paused sessions never stay paused longer than this
NO_RUN_MAX = 20 * 60    # a pause with no run attached is over after this (same rule as meter_guard.py)


def watchdog():
    """Detached from 'quiet pause': resume the paused sessions when the check is over, when the run that
    owns it has died (crash or kill), when it has had no run for NO_RUN_MAX, or after PAUSE_MAX."""
    t0 = time.time()
    while os.path.exists(FROZEN):
        try:
            d = json.load(open(CHECK)) if os.path.exists(CHECK) else None
        except ValueError:
            d = {}
        pid = (d or {}).get("run_pid")
        over = (d is None or (pid and not always_on.alive(pid))
                or (not pid and time.time() - t0 > NO_RUN_MAX) or time.time() - t0 > PAUSE_MAX)
        if over:
            return do_resume()
        time.sleep(WATCH_EVERY)
    return 0


def do_resume():
    if not os.path.exists(FROZEN):
        print("No sessions are paused.")
        return 0
    try:
        paused = json.load(open(FROZEN))["paused"]
        os.remove(FROZEN)  # whoever removes it does the resume; a second caller finds nothing to do
    except (OSError, ValueError, KeyError):
        print("No sessions are paused.")
        return 0
    for x in paused:
        try:
            os.kill(x["pid"], signal.SIGCONT)
        except OSError:
            pass
    finish_check(paused=[x["pid"] for x in paused])
    notify("Meter check over. %d paused Claude Code session(s) are running again." % len(paused))
    print("Restarted %d session(s):" % len(paused))
    for x in paused:
        print("  " + x["folder"])
    return 0



def model_key(m):
    """One name per model: drop a context-window suffix such as '[1m]'."""
    return re.sub(r"\[[^\]]*\]$", "", m or "").strip() or "unknown"


def load_calibration():
    """Calibration figures by model, from runs/calibration.json ({} if none)."""
    path = os.path.join(RUNS, "calibration.json")
    try:
        c = json.load(open(path))
    except (OSError, ValueError):
        return {}
    return dict(c.get("by_model") or {c.get("model", "unknown"): c})


def cmd_estimate(a):
    by_model = load_calibration()
    if not by_model:
        print("No calibration yet. Run a measurement first.")
        return 1
    if a.model:
        c = by_model.get(model_key(a.model))
        if not c:
            print("Not measured for %s (measured: %s). Run: session_meter.py run --model %s ..." % (
                a.model, ", ".join(sorted(by_model)), a.model))
            return 1
    elif len(by_model) == 1:
        c = list(by_model.values())[0]
    else:
        print("Several models measured (%s); pass --model." % ", ".join(sorted(by_model)))
        return 1
    pts = a.cost_usd * c["points_per_usd"]
    print("About %.1f%% of the 5-hour session on %s (rough; measured %s on %s%s)." % (
        pts, c.get("model", "an unrecorded model"), c["date"], c.get("plan") or "unknown plan",
        "; that measurement was approximate: " + c["approximate_why"] if c.get("approximate") else ""))
    try:
        real = json.load(open(os.path.join(RUNS, "calibration_real.json")))
    except (OSError, ValueError):
        real = None
    if real:
        r = (real.get("by_model") or {}).get(c.get("model"))
        k = r["points_per_usd"] if r and r.get("usd_seen", 0) >= 20 else real["mixed_points_per_usd"]
        print("On real work (%s, %d points of meter moves): about %.1f%%%s." % (
            real["date"], real["points"], a.cost_usd * k, "" if r and r.get("usd_seen", 0) >= 20 else
            ", all models mixed, since this model is not pinned down yet"))
    return 0



# ── run: the automatic measurement ───────────────────────────────────────────────────────────

import threading

# The live meter. Every reply from the model carries the account's current 5-hour utilization in the
# response header anthropic-ratelimit-unified-5h-utilization (for example "0.69"). With ANTHROPIC_LOG=debug,
# Claude Code prints the headers, so every job doubles as a fresh meter reading. Do not read the meter
# with 'claude /usage' during a run: Claude Code saves that figure and refreshes it at most every
# 5 minutes (checked in version 2.1.236), which turns a meter that moves one point at a time into
# 5-minute jumps of several points.

def live_reading(text):
    """Highest 5-hour utilization in a job's debug output, in percent (float), or None."""
    vals = [float(v) for v in re.findall(r'unified-5h-utilization"?\s*:\s*"([0-9.]+)"', text)]
    return round(max(vals) * 100, 2) if vals else None


def one_job(a):
    """Run one headless job and return its record (same shape as the 'job' command), with the live
    meter reading from its own reply in 'meter'."""
    prompt = open(a.prompt_file).read() if a.prompt_file else a.prompt
    if a.filler_words:
        prompt = filler(a.filler_words) + "\n\n" + prompt
    cmd = ["claude", "-p", "--safe-mode", "--strict-mcp-config", "--tools", "", "--setting-sources", "",
           "--no-session-persistence", "--no-chrome", "--disable-slash-commands", "--output-format", "json"]
    if a.model:  # no --model: Claude Code's own default, i.e. whatever model is active
        cmd += ["--model", a.model]
    env = dict(os.environ, ANTHROPIC_LOG="debug")
    t0 = now()
    p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, cwd=tempfile.gettempdir(),
                       timeout=600, env=env)
    rec = {"type": "job", "t_start": t0, "t_end": now(), "mix": a.mix, "model": a.model, "error": None}
    out = p.stdout + "\n" + p.stderr  # the debug log and the result share stdout
    rec["meter"] = live_reading(out)
    d = None
    for line in reversed(out.splitlines()):
        if line.startswith("{"):
            try:
                d = json.loads(line)
                break
            except ValueError:
                pass
    if d is None:
        rec["error"] = (p.stderr or p.stdout)[-200:] or "no output"
        return rec
    u = d.get("usage") or {}
    mu = d.get("modelUsage") or {}
    rec.update({"input": u.get("input_tokens", 0), "cache_write": u.get("cache_creation_input_tokens", 0),
                "cache_read": u.get("cache_read_input_tokens", 0), "output": u.get("output_tokens", 0),
                "cost_usd": d.get("total_cost_usd"), "models": mu, "is_error": d.get("is_error")})
    if a.model and a.model not in mu:
        rec["error"] = "asked for %s, answered by %s" % (a.model, sorted(mu))
    if mu:  # record the model that actually answered; the figure is saved under it
        rec["model"] = model_key(max(mu, key=lambda m: (mu[m] or {}).get("outputTokens", 0)))
    return rec


def cmd_run(a):
    """Starting gun, then the measurement: run jobs until the live meter changes (that change is the
    starting gun; the work before it is thrown away), then keep going until it has moved --points more
    points. The work between the starting gun and the end is exactly that many points. A spending cap
    (--max-points, counted from the start reading) stops the run wherever it is."""
    lock = threading.Lock()
    stop = threading.Event()
    append(a.run, {"type": "run", "t": now(), "run": a.run, "plan": a.plan, "mode": "auto", "reader": "reply-headers",
                   "workers": a.workers, "note": a.note,
                   "claude_version": subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip(),
                   "local_time": datetime.now().astimezone().isoformat(timespec="seconds")})
    if not a.no_guard:
        # Attach this run to the check from the start, so that if it dies during the pilot job the guard
        # releases held prompts and the watchdog restarts paused sessions within seconds, not 20 minutes.
        cur = {}
        if os.path.exists(CHECK):
            try:
                cur = json.load(open(CHECK))
            except ValueError:
                pass
        write_check(run_pid=os.getpid(), run=a.run, started=cur.get("started") or now())

    def end_early(msg):
        # The run stops before measuring: end the check now, release held prompts, restart paused sessions.
        print(msg, flush=True)
        append(a.run, {"type": "discarded", "t": now(), "note": "stopped before measuring: " + msg})
        if os.path.exists(FROZEN):
            write_check(discarded=True)
            do_resume()
        elif os.path.exists(CHECK):
            finish_check(paused=[], discarded=True)
        return 1

    print("Measuring. First a pilot job to read the meter and estimate the time.", flush=True)
    tp = time.time()
    pj = one_job(a)
    append(a.run, pj)
    jsecs = max(1.0, time.time() - tp)
    jcost = pj.get("cost_usd") or 0.0
    if pj.get("error") or not jcost:
        return end_early("Pilot job failed: %s" % pj.get("error"))
    if pj.get("meter") is None:
        return end_early("The reply carried no usage figure (this happens off a Claude subscription). "
                         "Use the manual 'read' and 'job' commands instead.")
    start = pj["meter"]
    append(a.run, {"type": "meter", "t": pj["t_end"], "five_hour": start, "note": "start (reply)"})
    if start + a.max_points > 100:
        return end_early("The session is at %g%%, too close to its limit for a run that may spend up to %d points. "
                         "Try after the reset." % (start, a.max_points))
    rate = a.workers * jcost / jsecs  # dollars of reported cost per second, all workers together
    # Cost of one point for the estimate: the last measured figure if there is one, else the guess.
    per_pt, basis = a.expect_usd_per_point, "a guess; nothing measured yet"
    model = pj.get("model") or a.model
    print("Model: %s%s." % (model, "" if a.model else " (the active model; pass --model to measure another)"), flush=True)
    cal = load_calibration().get(model_key(model))
    if cal and cal.get("cost_usd_per_point"):
        per_pt, basis = cal["cost_usd_per_point"], "the last figure for this model, %s" % cal.get("date", "?")
    # Reaching the starting gun takes half a point on average and a whole point at most.
    typ_min = (0.5 + a.points) * per_pt / rate / 60.0
    max_min = (1 + a.points) * per_pt / rate / 60.0
    print("Pilot: one job takes %.0fs and reports $%.3f. Meter at %g%%." % (jsecs, jcost, start), flush=True)
    print("Plan: %d workers. Run until the meter changes (the starting gun; up to one point, not measured), "
          "then measure %d point(s). Spending cap: %d points; at the cap it starts no new jobs."
          % (a.workers, a.points, a.max_points), flush=True)
    print("Estimated time: about %d minute(s), at most about %d, at $%.2f per point (%s)." % (
        max(1, round(typ_min)), max(1, round(max_min)), per_pt, basis), flush=True)
    t_start = time.time()
    if not a.no_guard:  # meter_guard.py answers new prompts with a choice while this marker exists
        # The guard shows the same estimate the run prints: a typical end and a latest end.
        write_check(run_pid=os.getpid(), run=a.run, started=now(),
                    eta=datetime.fromtimestamp(time.time() + typ_min * 60, timezone.utc).isoformat(timespec="seconds"),
                    eta_latest=datetime.fromtimestamp(time.time() + max_min * 60, timezone.utc).isoformat(timespec="seconds"))
    discarded = {"yes": False}
    run_t0 = datetime.now(timezone.utc)

    def on_term(signum, frame):
        discarded["yes"] = True
        raise SystemExit(3)
    signal.signal(signal.SIGTERM, on_term)

    st = {"max": start, "gun": None, "errors": 0, "done": None}

    def worker(delay):
        time.sleep(delay)
        while not stop.is_set():
            rec = one_job(a)
            with lock:
                append(a.run, rec)
                if rec.get("error"):
                    st["errors"] += 1
                v = rec.get("meter")
                if v is None:
                    continue
                # Replies finish out of order, so an older figure can arrive after a newer one: keep the highest.
                if v > st["max"]:
                    st["max"] = v
                    if st["gun"] is None:
                        st["gun"] = v
                        print("  starting gun: meter now %g%% (measuring from here)" % v, flush=True)
                        if not a.no_guard:  # the rest is now known: the points still to measure
                            left = a.points * per_pt / rate
                            end = datetime.fromtimestamp(time.time() + left, timezone.utc).isoformat(timespec="seconds")
                            write_check(eta=end, eta_latest=end)
                            print("  about %d minute(s) left" % max(1, round(left / 60.0)), flush=True)
                    else:
                        print("  meter now %g%%, %g of %d point(s) measured" % (v, v - st["gun"], a.points), flush=True)
                append(a.run, {"type": "meter", "t": rec["t_end"], "five_hour": st["max"], "note": "reply"})
                if st["gun"] is not None and st["max"] - st["gun"] >= a.points:
                    st["done"] = "measured"
                    stop.set()
                elif st["max"] - start >= a.max_points:
                    st["done"] = "cap"
                    stop.set()

    threads = [threading.Thread(target=worker, args=(i * 3,), daemon=True) for i in range(a.workers)]
    for t in threads:
        t.start()
    try:
        while not stop.is_set():
            time.sleep(1)
            if time.time() - t_start > a.max_minutes * 60:
                st["done"] = "time"
                print("Time limit reached; stopping.", flush=True)
                break
        if st["done"] == "cap":
            print("Spending cap reached: %g points used (cap %d). Stopping with what was measured."
                  % (st["max"] - start, a.max_points), flush=True)
    finally:
        stop.set()
        print("Stopping jobs (letting in-flight ones finish)...", flush=True)
        for t in threads:
            t.join(timeout=120)
        if discarded["yes"]:
            append(a.run, {"type": "discarded", "t": now(), "note": "discarded from the prompt guard (chose to work instead)"})
            print("Check discarded from the prompt guard. Do not use this run.", flush=True)
        note_always_on(a.run, run_t0)
        if os.path.exists(FROZEN):  # the check is over: restart the sessions it paused, now
            if discarded["yes"]:
                write_check(discarded=True)
            do_resume()
        else:
            finish_check(paused=[], discarded=discarded["yes"])
    print("Points used in all: %g (start %g%%, end %g%%)%s." % (
        st["max"] - start, start, st["max"], ("; %d job error(s)" % st["errors"]) if st["errors"] else ""), flush=True)
    print("\nFitting.", flush=True)
    class F: pass
    f = F(); f.run = a.run
    cmd_fit(f)
    return 0


def note_always_on(run, t0):
    """Record whether always-on sessions (never paused) took turns during the run. Their usage lands on the
    same meter, so a run where they did is marked approximate; one where they sat idle is not."""
    try:
        live = always_on.running()
    except Exception as ex:  # noqa: BLE001
        live, err = {}, str(ex)
    else:
        err = None
    if not live and not err:
        return
    t1 = datetime.now(timezone.utc)
    sessions, turns, unknown = [], 0, False
    for pid, v in sorted(live.items()):
        n = always_on.turns_between(v.get("transcript_path"), t0, t1)
        if n is None:
            unknown = True
        else:
            turns += n
        sessions.append({"pid": pid, "session_id": v.get("session_id"), "title": v.get("title"), "turns": n})
    approx = bool(err) or unknown or turns > 0
    append(run, {"type": "always_on", "t": now(), "sessions": sessions, "turns": turns, "approximate": approx,
                 "note": err or ("turn count unknown for at least one session" if unknown else None)})
    if approx:
        print("Approximate: always-on session(s) %s were running and %s during the run, on the same meter." % (
            ", ".join(x["title"] or x["session_id"] or "?" for x in sessions),
            "took %d turn(s)" % turns if not unknown else "may have taken turns"), flush=True)
    else:
        print("Always-on session(s) %s were running but took no turns during the run; reading not affected." %
              ", ".join(x["title"] or x["session_id"] or "?" for x in sessions), flush=True)


# ── fit ──────────────────────────────────────────────────────────────────────────────────────

def metrics(job):
    m = dict((c, job.get(c, 0) or 0) for c in CATS)
    m["cost"] = job.get("cost_usd") or 0.0
    return m


def add(x, y):
    return dict((k, x.get(k, 0) + y.get(k, 0)) for k in set(x) | set(y))


def solve(rows, ys):
    # Least squares by the normal equations, plain Python, tiny ridge so it never divides by zero.
    n = len(rows[0])
    A = [[sum(r[i] * r[j] for r in rows) + (1e-9 if i == j else 0) for j in range(n)] for i in range(n)]
    b = [sum(r[i] * y for r, y in zip(rows, ys)) for i in range(n)]
    for i in range(n):
        piv = max(range(i, n), key=lambda k: abs(A[k][i]))
        A[i], A[piv], b[i], b[piv] = A[piv], A[i], b[piv], b[i]
        for k in range(i + 1, n):
            f = A[k][i] / A[i][i]
            for j in range(i, n):
                A[k][j] -= f * A[i][j]
            b[k] -= f * b[i]
    x = [0.0] * n
    for i in reversed(range(n)):
        x[i] = (b[i] - sum(A[i][j] * x[j] for j in range(i + 1, n))) / A[i][i]
    return x


def cmd_fit(a):
    recs = load(a.run)
    jobs = [r for r in recs if r["type"] == "job"]
    meters = sorted([r for r in recs if r["type"] == "meter" and r.get("five_hour") is not None],
                    key=lambda r: r["t"])
    # Drop a reading only if it is a one-off blip (differs from both neighbours, which agree).
    steady = []
    for i, r in enumerate(meters):
        if 0 < i < len(meters) - 1 and r["five_hour"] != meters[i - 1]["five_hour"] \
                and meters[i - 1]["five_hour"] == meters[i + 1]["five_hour"]:
            continue
        steady.append(r)
    problems = []
    for j in jobs:
        if j.get("error"):
            problems.append("job at %s had an error (%s); intervals containing it are unreliable" %
                            (j["t_end"], j["error"][:80]))
    for i in range(1, len(steady)):
        if steady[i]["five_hour"] < steady[i - 1]["five_hour"]:
            problems.append("the percent dropped at %s; a reset or an aging-out happened, do not span it" % steady[i]["t"])
    # Work done before each reading (jobs that ended before it).
    def work_before(t):
        tot = {}
        for j in jobs:
            if parse_t(j["t_end"]) <= parse_t(t):
                tot = add(tot, metrics(j))
        return tot
    def mixes_between(t1, t2):
        return sorted(set(j["mix"] for j in jobs
                          if parse_t(t1) < parse_t(j["t_end"]) <= parse_t(t2)))
    # Tick k is located between reading i-1 and reading i. Its position is the midpoint of the
    # work done between those two readings, and its uncertainty is half of that work.
    ticks = []
    for i in range(1, len(steady)):
        if steady[i]["five_hour"] > steady[i - 1]["five_hour"]:
            w0, w1 = work_before(steady[i - 1]["t"]), work_before(steady[i]["t"])
            keys = set(w0) | set(w1)
            ticks.append({"to": steady[i]["five_hour"],
                          "pos": dict((k, (w0.get(k, 0) + w1.get(k, 0)) / 2.0) for k in keys),
                          "half": dict((k, (w1.get(k, 0) - w0.get(k, 0)) / 2.0) for k in keys),
                          "t0": steady[i - 1]["t"], "t1": steady[i]["t"]})
    intervals = []
    for i in range(1, len(ticks)):
        pts = ticks[i]["to"] - ticks[i - 1]["to"]
        keys = set(ticks[i]["pos"]) | set(ticks[i - 1]["pos"])
        d = dict((k, ticks[i]["pos"].get(k, 0) - ticks[i - 1]["pos"].get(k, 0)) for k in keys)
        unc = dict((k, ticks[i]["half"].get(k, 0) + ticks[i - 1]["half"].get(k, 0)) for k in keys)
        mixes = mixes_between(ticks[i - 1]["t1"], ticks[i]["t0"])
        intervals.append({"from": ticks[i - 1]["to"], "to": ticks[i]["to"], "points": pts,
                          "per_point": dict((k, v / pts) for k, v in d.items()),
                          "unc_per_point": dict((k, v / pts) for k, v in unc.items()),
                          "mix": "+".join(mixes) if mixes else "?"})
    print("Run %s: %d jobs, %d meter readings, %d ticks, %d full intervals" %
          (a.run, len(jobs), len(meters), len(ticks), len(intervals)))
    # The display can move more than one point at a time. If every step is the same size, that is
    # the meter's step, and dividing each step evenly is sound. Mixed sizes may mean a missed reading.
    sizes = sorted(set(iv["points"] for iv in intervals))
    if len(sizes) == 1 and sizes[0] > 1:
        print("The meter moved %d points at a time throughout; each step is divided evenly into points." % sizes[0])
    elif len(sizes) > 1:
        problems.append("the meter moved by different amounts (%s points); a reading may have been missed, "
                        "treat the larger steps with care" % ", ".join(str(x) for x in sizes))
    if not intervals:
        print("Need at least two ticks (two full points of work) to measure one interval.")
        for p in problems:
            print("WARNING:", p)
        return
    print("\nPer interval (cost of one meter point):")
    for iv in intervals:
        pp = iv["per_point"]
        print("  %d to %d  mix %-14s cost $%.3f (+/- %.3f)  in %d, cache-write %d, cache-read %d, out %d" % (
            iv["from"], iv["to"], iv["mix"], pp["cost"], iv["unc_per_point"]["cost"], pp["input"],
            pp["cache_write"], pp["cache_read"], pp["output"]))
    by_mix = {}
    for iv in intervals:
        by_mix.setdefault(iv["mix"], []).append(iv)
    print("\nPer mix (mean of its intervals), with steadiness check:")
    means = {}
    for mix, ivs in sorted(by_mix.items()):
        costs = [iv["per_point"]["cost"] for iv in ivs]
        mean = sum(costs) / len(costs)
        spread = (max(costs) - min(costs)) / mean if mean and len(costs) > 1 else None
        means[mix] = mean
        status = "single interval, no steadiness check yet" if spread is None else (
            "steady (spread %.0f%%)" % (spread * 100) if spread <= 0.25 else
            "NOT steady (spread %.0f%%): something else is using the account, or the meter is not linear" % (spread * 100))
        print("  %-14s %d interval(s), $%.3f per point, %s" % (mix, len(ivs), mean, status))
    overall = sum(iv["per_point"]["cost"] for iv in intervals) / len(intervals)
    if overall > 0:
        plan = next((r.get("plan") for r in recs if r["type"] == "run" and r.get("plan")), None)
        models = [model_key(j.get("model")) for j in jobs if j.get("model")]
        model = max(set(models), key=models.count) if models else "unknown"
        cal = {"date": datetime.now().astimezone().strftime("%Y-%m-%d"), "plan": plan, "run": a.run, "model": model,
               "intervals": len(intervals),
               "cost_usd_per_point": round(overall, 4), "points_per_usd": round(1.0 / overall, 3),
               "by_mix": dict((m, round(v, 4)) for m, v in means.items()),
               "note": "Cost is the dollar figure the headless run reports. Not corrected for the measuring session's own turns."}
        ao = [r for r in recs if r["type"] == "always_on" and r.get("approximate")]
        if ao:
            cal["approximate"] = True
            cal["approximate_why"] = "always-on session(s) %s took %s turn(s) during the run (not paused, not subtracted)" % (
                ", ".join(x.get("title") or x.get("session_id") or "?" for x in ao[-1]["sessions"]),
                ao[-1]["turns"] if ao[-1].get("note") is None else "an unknown number of")
            problems.append("APPROXIMATE: " + cal["approximate_why"])
        # A figure is only good for the model it was measured on, so keep one per model.
        by_model = load_calibration()
        by_model[model] = cal
        json.dump(dict(cal, by_model=by_model), open(os.path.join(RUNS, "calibration.json"), "w"), indent=1)
        print("\nSaved runs/calibration.json for %s: about %.1f%% of the 5-hour session per dollar of reported cost." % (
            model, 1.0 / overall))
        print("This figure is for %s only. Measured so far: %s." % (model, ", ".join(sorted(by_model))))
    real = [m for m in means if m != "?"]
    if len(real) >= 2:
        vals = [means[m] for m in real]
        spread = (max(vals) - min(vals)) / (sum(vals) / len(vals))
        print("\nDollar-cost test: cost per point differs by %.0f%% across mixes." % (spread * 100))
        print("  " + ("Points track the reported dollar cost closely. One number per plan may be enough."
                      if spread <= 0.15 else
                      "Points do NOT track the dollar cost. Weights differ by kind of work; use the solve below."))
    if len(intervals) >= 4 and len(by_mix) >= 2:
        rows = [[iv["per_point"][c] for c in CATS] for iv in intervals]
        try:
            w = solve(rows, [1.0] * len(intervals))
            print("\nWeights (points per million tokens) from a least squares solve over %d intervals:" % len(intervals))
            for c, x in zip(CATS, w):
                print("  %-12s %.4f" % (c, x * 1e6))
            print("  Fragile if the mixes were similar. Check it by predicting a held-back job.")
        except ZeroDivisionError:
            print("\nCould not solve the weights: the mixes were too alike.")
    for p in problems:
        print("WARNING:", p)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init"); s.add_argument("--run", required=True)
    s.add_argument("--plan", default=None); s.add_argument("--tier", default=None)
    s.add_argument("--mode", choices=["clean", "passive"], default="clean")
    s.add_argument("--paused", action="store_true", help="scheduled tasks and other sessions are paused")
    s.add_argument("--note", default=None); s.set_defaults(f=cmd_init)
    s = sub.add_parser("read"); s.add_argument("--run", required=True)
    s.add_argument("--five-hour", type=int); s.add_argument("--weekly-all", type=int)
    s.add_argument("--weekly-model", type=int); s.add_argument("--reset"); s.add_argument("--note")
    s.set_defaults(f=cmd_read)
    s = sub.add_parser("job"); s.add_argument("--run", required=True)
    s.add_argument("--mix", required=True, help="label for the kind of work, e.g. output-heavy")
    s.add_argument("--model", required=True, help="full model id, e.g. claude-sonnet-5-5")
    s.add_argument("--prompt"); s.add_argument("--prompt-file")
    s.add_argument("--filler-words", type=int, default=0, help="prepend this many words of filler (reread-heavy work)")
    s.add_argument("--timeout", type=int, default=600); s.set_defaults(f=cmd_job)
    s = sub.add_parser("transcripts"); s.add_argument("--since", required=True)
    s.add_argument("--until", required=True); s.set_defaults(f=cmd_transcripts)
    s = sub.add_parser("quiet", help="pause other Claude Code sessions, or restart them")
    s.add_argument("action", choices=["pause", "resume", "watchdog"])
    s.add_argument("--yes", action="store_true", help="skip the question (ask the user in chat first)")
    s.add_argument("--all", action="store_true", help="also pause idle sessions (not normally needed)")
    s.set_defaults(f=cmd_quiet)
    s = sub.add_parser("run", help="measure automatically: jobs in parallel, meter polled, progress and time estimate")
    s.add_argument("--run", required=True); s.add_argument("--mix", required=True)
    s.add_argument("--model", default=None, help="full model id; default: the active model. Each model gets its own figure")
    s.add_argument("--prompt"); s.add_argument("--prompt-file"); s.add_argument("--filler-words", type=int, default=0)
    s.add_argument("--points", type=int, default=1, help="points to measure after the starting gun (default 1)")
    s.add_argument("--max-points", type=int, default=3, help="spending cap in points of the 5-hour session (default 3)")
    s.add_argument("--no-guard", action="store_true", help="let other sessions work during the run (for tests that do not need a quiet account)")
    s.add_argument("--workers", type=int, default=4, help="jobs at once")
    s.add_argument("--expect-usd-per-point", type=float, default=1.3, help="guess for the time estimate when no run has been measured yet")
    s.add_argument("--max-minutes", type=int, default=60); s.add_argument("--plan"); s.add_argument("--note")
    s.set_defaults(f=cmd_run)
    s = sub.add_parser("estimate", help="turn a dollar figure from a job report into percent of the 5-hour session")
    s.add_argument("--cost-usd", type=float, required=True)
    s.add_argument("--model", help="full model id; each model has its own figure"); s.set_defaults(f=cmd_estimate)
    s = sub.add_parser("fit"); s.add_argument("--run", required=True); s.set_defaults(f=cmd_fit)
    s = sub.add_parser("prices", help="fit dollars per million tokens per model from the recorded jobs")
    s.set_defaults(f=cmd_prices)
    s = sub.add_parser("window", help="cost and points per session between two times, from transcripts")
    s.add_argument("--since", required=True); s.add_argument("--until", required=True)
    s.add_argument("--session", help="mark this session (id or words from its first prompt)")
    s.add_argument("--json", action="store_true"); s.set_defaults(f=cmd_window)
    s = sub.add_parser("guess", help="log a guess before the work, to check afterwards")
    s.add_argument("--label", required=True); s.add_argument("--points", type=float, required=True)
    s.add_argument("--five-hour", type=float, help="the meter now, if known")
    s.add_argument("--session", help="session doing the work (id or words from its first prompt)")
    s.add_argument("--model"); s.add_argument("--note"); s.set_defaults(f=cmd_guess)
    s = sub.add_parser("autocheck", help="score every logged guess not yet checked (the nightly pass runs this)")
    s.add_argument("--dry-run", action="store_true", help="show the scores without saving them")
    s.add_argument("--min-age", type=int, default=3600, help="skip work that ended less than this many seconds ago")
    s.set_defaults(f=cmd_autocheck)
    s = sub.add_parser("check", help="after the work: meter move vs what each session used, and the guess's error")
    s.add_argument("--label"); s.add_argument("--since"); s.add_argument("--until")
    s.add_argument("--five-hour-start", type=float); s.add_argument("--five-hour-end", type=float, required=True)
    s.add_argument("--session"); s.set_defaults(f=cmd_check)
    s = sub.add_parser("backcheck", help="check every run in a log that has start, end, meter_start, meter_end")
    s.add_argument("--log", required=True); s.add_argument("--prefix", default="log")
    s.add_argument("--session", help="the session whose share to report (id or words from its first prompt)")
    s.add_argument("--redo", action="store_true"); s.set_defaults(f=cmd_backcheck)
    s = sub.add_parser("ticks", help="score every meter move in runs/meter_log.jsonl against the transcripts")
    s.set_defaults(f=cmd_ticks)
    s = sub.add_parser("fitreal", help="fit points per dollar per model from the tick intervals (real work)")
    s.add_argument("--block", type=int, default=5, help="points per block (single ticks are noisy)")
    s.add_argument("--max-lag", type=int, default=900, help="drop ticks whose readings were further apart (seconds)")
    s.set_defaults(f=cmd_fitreal)
    s = sub.add_parser("kpi", help="the release KPIs against their targets, one report")
    s.set_defaults(f=cmd_kpi)
    s = sub.add_parser("nightly", help="ticks, back-checks, guess scoring, fitreal, kpi and the KPI page, in one go")
    s.set_defaults(f=cmd_nightly)
    s = sub.add_parser("page", help="write the KPI page (runs/kpi.html)")
    s.add_argument("--out", help="where to write it (default runs/kpi.html)")
    s.set_defaults(f=cmd_page)
    s = sub.add_parser("accuracy", help="summary of all checks")
    s.add_argument("--last", type=int, default=10); s.set_defaults(f=cmd_accuracy)
    a = ap.parse_args()
    sys.exit(a.f(a) or 0)


if __name__ == "__main__":
    main()
