#!/usr/bin/env python3
"""Background meter reader for sessions that run no status line (the Claude desktop app).

Run every 5 minutes by launchd (com.mtumi.session-meter-poll). If no Claude Code transcript on this
machine changed in the last ACTIVE_WINDOW seconds, it does nothing: the meter cannot move from this
machine's work when nothing is working. Otherwise it makes one tiny Haiku call (about $0.0005, no
transcript kept) and reads the live 5-hour and 7-day readings from the reply headers, then appends a
record to runs/meter_log.jsonl in the same shape meter_statusline.py writes.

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
MODEL = "claude-haiku-5-5"
CLAUDE = "/opt/homebrew/bin/claude"


def active():
    cutoff = time.time() - ACTIVE_WINDOW
    for fp in glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl")):
        try:
            if os.path.getmtime(fp) >= cutoff:
                return True
        except OSError:
            pass
    return False


def header(text, name):
    m = re.findall(r'unified-%s"?\s*:\s*"([^"]+)"' % re.escape(name), text)
    return m[-1] if m else None


def iso(epoch):
    try:
        return datetime.fromtimestamp(int(epoch), timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def main():
    if "--force" not in sys.argv and not active():
        return 0
    claude = CLAUDE if os.path.exists(CLAUDE) else "claude"
    cmd = [claude, "-p", "--safe-mode", "--strict-mcp-config", "--tools", "", "--setting-sources", "",
           "--no-session-persistence", "--no-chrome", "--disable-slash-commands", "--output-format", "json",
           "--model", MODEL]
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
           "seven_day_resets_at": iso(header(out, "7d-reset")), "session": None, "model": MODEL,
           "source": "poll", "poll_cost_usd": float(cost[-1]) if cost else None}
    with open(LOG, "a") as f:
        f.write(json.dumps(rec) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
