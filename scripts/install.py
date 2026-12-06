#!/usr/bin/env python3
"""install.py: set up session-meter's background parts. Each part is optional; nothing runs that you
did not ask for, and nothing is loaded for you: the script writes the files and prints the one command
that turns each part on.

  install.py statusline   Claude Code's status line logs the meter for free (terminal sessions only).
                          A status line you already have keeps running: its output is shown first.
  install.py poller       Every 5 minutes, one tiny Haiku call reads the meter when a Claude Code session
                          is active, and every 15 minutes otherwise. About $0.0002 a reading; see README.
  install.py nightly      Once a night at 4:30 AM: score the day's meter moves, refit, write the KPI page.
  install.py all          All three.

Mac uses launchd; Linux prints crontab lines. Windows is not supported for the poller or nightly job.
"""
import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable or "python3"
SETTINGS = os.path.expanduser("~/.claude/settings.json")
CONFIG = os.path.expanduser("~/.claude/session-meter-config.json")
AGENTS = os.path.expanduser("~/Library/LaunchAgents")


def load(path):
    try:
        return json.load(open(path))
    except (OSError, ValueError):
        return {}


def statusline():
    s = load(SETTINGS)
    ours = "%s %s" % (PY, os.path.join(HERE, "meter_statusline.py"))
    old = (s.get("statusLine") or {}).get("command")
    if old == ours:
        print("Status line already installed.")
        return
    if os.path.exists(SETTINGS):
        shutil.copy(SETTINGS, SETTINGS + ".bak-session-meter-%s" % time.strftime("%Y%m%d-%H%M%S"))
    if old:
        c = load(CONFIG)
        c["statusline_chain"] = old
        json.dump(c, open(CONFIG, "w"), indent=1)
        print("Your status line (%s) keeps running; its output is shown first." % old)
    s["statusLine"] = {"type": "command", "command": ours}
    json.dump(s, open(SETTINGS, "w"), indent=2)
    print("Status line installed in %s (backup saved beside it). It runs in terminal sessions only; "
          "the Claude desktop app shows no status line, so use the poller there." % SETTINGS)


def plist(label, args, interval=None, hour=None, minute=None):
    when = ("<key>StartInterval</key><integer>%d</integer>\n  <key>RunAtLoad</key><true/>" % interval
            if interval else
            "<key>StartCalendarInterval</key><dict><key>Hour</key><integer>%d</integer>"
            "<key>Minute</key><integer>%d</integer></dict>" % (hour, minute))
    log = os.path.join(os.path.dirname(HERE), "runs", label + ".err")
    return """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>%s</string>
  <key>ProgramArguments</key>
  <array>%s</array>
  %s
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>%s:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string></dict>
  <key>StandardErrorPath</key><string>%s</string>
</dict>
</plist>
""" % (label, "".join("<string>%s</string>" % a for a in args), when,
       os.path.expanduser("~/.local/bin"), log)


def schedule(label, args, cron, **when):
    os.makedirs(os.path.join(os.path.dirname(HERE), "runs"), exist_ok=True)
    if sys.platform == "darwin":
        os.makedirs(AGENTS, exist_ok=True)
        path = os.path.join(AGENTS, label + ".plist")
        open(path, "w").write(plist(label, args, **when))
        print("Wrote %s. Turn it on with:\n  launchctl bootstrap gui/$(id -u) %s" % (path, path))
    elif sys.platform.startswith("linux"):
        print("Add this line with `crontab -e`:\n  %s %s" % (cron, " ".join(args)))
    else:
        print("Not supported on %s." % sys.platform)


def poller():
    schedule("com.session-meter.poll", [PY, os.path.join(HERE, "meter_poll.py")], "*/5 * * * *", interval=300)


def nightly():
    schedule("com.session-meter.nightly", [PY, os.path.join(HERE, "session_meter.py"), "nightly"],
             "30 4 * * *", hour=4, minute=30)


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    parts = {"statusline": [statusline], "poller": [poller], "nightly": [nightly],
             "all": [statusline, poller, nightly]}.get(what)
    if not parts:
        print(__doc__)
        return 1
    for f in parts:
        f()
    return 0


if __name__ == "__main__":
    sys.exit(main())
