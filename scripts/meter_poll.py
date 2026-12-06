#!/usr/bin/env python3
"""Background meter reader for sessions that run no status line (the Claude desktop app).

Run every 5 minutes by launchd or cron (scripts/install.py poller). While any Claude Code transcript on
this machine changed in the last ACTIVE_WINDOW seconds it reads every time; otherwise only every
IDLE_EVERY seconds. Idle readings matter: a meter move with no Claude Code activity here must come
from claude.ai chat, voice, the phone or another computer. Each reading is one tiny Haiku call (about
$0.0002, no transcript kept); the live 5-hour, 7-day and extra-usage readings come from the reply
headers. Each record also notes how many Claude Code sessions are open, how many wrote to their
transcript since the last reading, and when the Mac last woke. Appends to runs/meter_log.jsonl.

  meter_poll.py            poll once (what launchd runs)
  meter_poll.py --force    poll even if nothing is active
"""
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.join(os.path.dirname(HERE), "runs")
LOG = os.path.join(RUNS, "meter_log.jsonl")
ERR = os.path.join(RUNS, "meter_poll_errors.log")
ACTIVE_WINDOW = 10 * 60
IDLE_EVERY = 15 * 60
MODEL = "claude-haiku-5-5"


def config():
    try:
        return json.load(open(os.path.expanduser("~/.claude/session-meter-config.json")))
    except (OSError, ValueError):
        return {}


def find_claude():
    """launchd and cron start with a bare PATH, so look in the usual places too."""
    import shutil
    for c in [shutil.which("claude"), os.path.expanduser("~/.local/bin/claude"), "/opt/homebrew/bin/claude",
              "/usr/local/bin/claude", os.path.expanduser("~/.claude/local/claude")]:
        if c and os.path.exists(c):
            return c
    return "claude"


def transcripts_changed_since(t):
    n = 0
    for fp in glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl")):
        try:
            if os.path.getmtime(fp) >= t:
                n += 1
        except OSError:
            pass
    return n


def last_poll():
    """Epoch seconds of the last poll record, or 0."""
    try:
        with open(LOG, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 20000))
            lines = f.read().decode("utf-8", "ignore").splitlines()
        for line in reversed(lines):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("source") == "poll":
                return datetime.fromisoformat(d["t"]).timestamp()
    except OSError:
        pass
    return 0


def open_sessions():
    """Claude Code processes running on this machine (desktop app sessions and terminals)."""
    try:
        sys.path.insert(0, HERE)
        import session_meter
        return len(session_meter.other_sessions(busy_only=False))
    except Exception:  # noqa: BLE001
        return None


def last_wake():
    try:
        out = subprocess.run(["sysctl", "-n", "kern.waketime"], capture_output=True, text=True).stdout
        m = re.search(r"sec = (\d+)", out)
        return iso(m.group(1)) if m else None
    except Exception:  # noqa: BLE001
        return None


def header(text, name):
    m = re.findall(r'unified-%s"?\s*:\s*"([^"]+)"' % re.escape(name), text)
    return m[-1] if m else None


def iso(epoch):
    try:
        return datetime.fromtimestamp(int(epoch), timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def main():
    prev = last_poll()
    active = transcripts_changed_since(time.time() - ACTIVE_WINDOW) > 0
    if "--force" not in sys.argv and not active and time.time() - prev < IDLE_EVERY - 30:
        return 0
    working = transcripts_changed_since(prev or time.time() - 300)
    claude = find_claude()
    model = config().get("poll_model") or MODEL
    cmd = [claude, "-p", "--safe-mode", "--strict-mcp-config", "--tools", "", "--setting-sources", "",
           "--no-session-persistence", "--no-chrome", "--disable-slash-commands", "--output-format", "json",
           "--model", model]
    env = dict(os.environ, ANTHROPIC_LOG="debug")
    t = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        p = subprocess.run(cmd, input="Reply with OK.", capture_output=True, text=True,
                           cwd=tempfile.gettempdir(), timeout=180, env=env)
        out = p.stdout + "\n" + p.stderr
    except Exception as e:  # noqa: BLE001
        out = ""
        err = repr(e)
    five, week = header(out, "5h-utilization"), header(out, "7d-utilization")
    os.makedirs(RUNS, exist_ok=True)
    if five is None:
        with open(ERR, "a") as f:
            f.write("%s no reading: %s\n" % (t, (out[-300:] if out else err).replace("\n", " ")))
        return 1
    cost = re.findall(r'"total_cost_usd":\s*([0-9.eE-]+)', out)
    rec = {"t": t, "five_hour": round(float(five) * 100, 2), "five_hour_resets_at": iso(header(out, "5h-reset")),
           "seven_day": round(float(week) * 100, 2) if week else None,
           "seven_day_resets_at": iso(header(out, "7d-reset")), "session": None, "model": model,
           "source": "poll", "poll_cost_usd": float(cost[-1]) if cost else None,
           "idle": not active, "sessions_open": open_sessions(), "sessions_writing": working,
           "mac_woke": last_wake(),
           "extra_usage": round(float(header(out, "overage-utilization")) * 100, 2)
                          if header(out, "overage-utilization") else None,
           "seven_day_status": header(out, "7d-status"), "binding": header(out, "representative-claim")}
    with open(LOG, "a") as f:
        f.write(json.dumps(rec) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
