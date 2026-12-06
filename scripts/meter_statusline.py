#!/usr/bin/env python3
"""Claude Code status line that also keeps a free running log of the usage meter.

Claude Code passes the status line a JSON object on every refresh, including the account's live
rate-limit readings (rate_limits.five_hour.used_percentage, rate_limits.seven_day.used_percentage).
Reading them costs nothing. This script prints a short status line and appends a record to
runs/meter_log.jsonl whenever a reading changes, so any span of time can later be checked against
the transcripts (session_meter.py ticks). Never fails the status line on its own error.

Install (settings.json):  "statusLine": {"type": "command", "command": "python3 <this file>"}
"""
import json
import os
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.join(os.path.dirname(HERE), "runs")
LOG = os.path.join(RUNS, "meter_log.jsonl")
LAST = os.path.join(RUNS, "meter_log_last.json")
SAMPLE = os.path.join(RUNS, "statusline_sample.json")


def pick(rl, name):
    w = rl.get(name) or {}
    v = w.get("used_percentage")
    if v is None:
        v = w.get("utilization")
    return (float(v) if v is not None else None), w.get("resets_at")


def main():
    raw = sys.stdin.read()
    try:
        d = json.loads(raw)
    except ValueError:
        d = {}
    rl = d.get("rate_limits") or {}
    five, five_reset = pick(rl, "five_hour")
    week, week_reset = pick(rl, "seven_day")
    out = []
    if five is not None:
        out.append("5h %.0f%%" % five)
    if week is not None:
        out.append("7d %.0f%%" % week)
    try:
        os.makedirs(RUNS, exist_ok=True)
        if not os.path.exists(SAMPLE):  # one raw sample, to check the field names against
            with open(SAMPLE, "w") as f:
                json.dump({"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           "rate_limits": rl, "keys": sorted(d)}, f, indent=1)
        if five is not None:
            key = [five, week, five_reset]
            try:
                last = json.load(open(LAST))
            except (OSError, ValueError):
                last = None
            if last != key:
                rec = {"t": datetime.now(timezone.utc).isoformat(timespec="seconds"), "five_hour": five,
                       "five_hour_resets_at": five_reset, "seven_day": week, "seven_day_resets_at": week_reset,
                       "session": d.get("session_id"), "model": (d.get("model") or {}).get("id")}
                with open(LOG, "a") as f:
                    f.write(json.dumps(rec) + "\n")
                tmp = LAST + ".%d" % os.getpid()
                with open(tmp, "w") as f:
                    json.dump(key, f)
                os.replace(tmp, LAST)
    except Exception:
        pass
    # Chain onto a status line the user already had (saved by install.py as "statusline_chain").
    chained = ""
    try:
        cmd = json.load(open(os.path.expanduser("~/.claude/session-meter-config.json"))).get("statusline_chain")
        if cmd:
            import subprocess
            chained = subprocess.run(cmd, shell=True, input=raw, capture_output=True, text=True,
                                     timeout=5).stdout.rstrip("\n")
    except Exception:
        chained = ""
    print("  ".join([x for x in [chained] if x] + out))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("")
