#!/usr/bin/env python3
"""Claude Code UserPromptSubmit hook for session-meter.

While a meter check is in progress, a prompt is held before it reaches the model (so it costs nothing):
the hook waits, and when the check ends (finishes, crashes or times out) the prompt goes through on its
own, with nothing to answer. A desktop notification says a prompt is being held.
  Sending exactly "1" instead ends the check, marks it discarded and resumes paused sessions (press Esc
  first to stop a prompt that is already being held).
Always-on sessions (listed in ~/.claude/session-meter-config.json, see always_on.py) are never held.
After a check, the first prompt in a session that was paused gets a one-line note saying so.
Never holds anything when no check is running, never holds longer than HOLD_MAX, and never fails a
prompt on its own error. In settings.json give this hook a timeout above HOLD_MAX (README, Install).
"""
import json
import os
import signal
import sys
import time
from datetime import datetime, timezone

CHECK = os.path.expanduser("~/.claude/session-meter-check.json")
LAST_CHECK = os.path.expanduser("~/.claude/session-meter-last-check.json")
STALE_WITHOUT_RUN = 20 * 60  # a pause with no run attached is treated as over after 20 minutes
HOLD_MAX = 90 * 60  # never hold a prompt longer than this, whatever the check says (same as the pause backstop)
PAST_LATEST = 15 * 60  # a check still marked live this long after its latest expected end is treated as over
POLL = 5

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (OSError, TypeError):
        return False


def age_seconds(iso):
    try:
        return time.time() - datetime.fromisoformat(iso).timestamp()
    except (TypeError, ValueError):
        return 1e9


def clock(iso):
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%-I:%M%p").lower()
    except (TypeError, ValueError):
        return "?"


def ancestors():
    import subprocess
    out = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True).stdout
    parent = {}
    for line in out.split("\n"):
        bits = line.split()
        if len(bits) == 2:
            parent[int(bits[0])] = int(bits[1])
    seen, pid = set(), os.getpid()
    while pid and pid not in seen:
        seen.add(pid)
        pid = parent.get(pid)
    return seen


def block(reason):
    print(json.dumps({"decision": "block", "reason": reason}))
    sys.exit(0)


def live_check():
    if not os.path.exists(CHECK):
        return None
    try:
        d = json.load(open(CHECK))
    except ValueError:
        return None
    pid = d.get("run_pid")
    if (pid and not alive(pid)) or (not pid and age_seconds(d.get("started")) > STALE_WITHOUT_RUN):
        try:
            os.remove(CHECK)  # left behind by a run that died; not in progress
        except OSError:
            pass
        return None
    return d


def notify(text):
    if sys.platform == "darwin":
        try:
            import subprocess
            subprocess.run(["osascript", "-e", 'display notification %s with title "session-meter"' % json.dumps(text)],
                           capture_output=True, timeout=10)
        except Exception:
            pass


def over_time(d):
    """True when a check is still marked live well past its own latest expected end."""
    latest = d.get("eta_latest") or d.get("eta")
    return bool(latest) and -age_seconds(latest) < -PAST_LATEST


def time_left(d):
    # Time left comes from the run itself: it writes its expected end ("eta") when it starts and
    # updates it at the starting gun. Same rounding as the run's own estimate line.
    def mins(key):
        return max(1, round(-age_seconds(d[key]) / 60.0)) if d.get(key) and -age_seconds(d[key]) > 0 else None
    typ, latest = mins("eta"), mins("eta_latest")
    if d.get("eta") is None:
        return "estimate not known yet"
    if typ is None and latest is None:
        return "finishing now"
    if latest and latest != typ:
        return "about %d more minute(s), at most about %d" % (typ or 1, latest)
    return "about %d more minute(s)" % (typ or latest)


def discard(d):
    d["discarded"] = True
    json.dump(d, open(CHECK, "w"))
    for p in d.get("paused_pids", []):
        try:
            os.kill(p, signal.SIGCONT)
        except OSError:
            pass
    if d.get("run_pid"):
        try:
            os.kill(d["run_pid"], signal.SIGTERM)
        except OSError:
            pass
    block("Meter check stopped and marked discarded. Paused sessions are running again. "
          "Send your message again.")


def hold(d, who):
    """Wait until the check is over (or HOLD_MAX passes), then let the prompt through."""
    t0 = time.time()
    started = d.get("started")
    notify("A prompt in %s is held until the meter check ends (%s). It goes through by itself. "
           "To work now instead: Esc in that session, then send 1." % (who, time_left(d)))
    why = "the check ended"
    while True:
        cur = live_check()
        if not cur:
            break
        if over_time(cur):
            why = "the check ran past its latest expected end, so it was treated as over"
            break
        if time.time() - t0 > HOLD_MAX:
            why = "the hold reached its %d-minute limit" % (HOLD_MAX // 60)
            break
        time.sleep(POLL)
    held = max(0, round((time.time() - t0) / 60.0))
    msg = "Held for a meter check (started %s) for about %d minute(s); sent now because %s." % (clock(started), held, why)
    print(json.dumps({"systemMessage": msg,
                      "hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                             "additionalContext": "This prompt was held about %d minute(s) by a "
                                             "session-meter check before reaching you; time has passed since it was sent." % held}}))
    sys.exit(0)


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = {}
    prompt = (payload.get("prompt") or "").strip()
    sid, tpath = payload.get("session_id"), payload.get("transcript_path")
    exempt, title = False, payload.get("session_title")
    try:
        import always_on
        listed = always_on.names()
        if listed:
            title = title or always_on.title_from_transcript(tpath)
            exempt = always_on.matches(sid, title, listed)
            if exempt:
                always_on.register(sid, title, tpath)  # so 'quiet pause' can leave its process alone
    except Exception:
        pass
    d = live_check()
    if d and over_time(d):
        d = None
    if d and not exempt:
        if prompt == "1":
            discard(d)
        hold(d, title or os.path.basename(payload.get("cwd") or "") or "a session")
    if d:
        return  # always-on: never held
    # No check running: tell a session that was paused, once, on its first prompt after the check.
    if os.path.exists(LAST_CHECK):
        try:
            last = json.load(open(LAST_CHECK))
        except ValueError:
            return
        if age_seconds(last.get("ended")) > 6 * 3600:
            return
        mine = ancestors() & set(last.get("paused_pids", []))
        if mine and not mine & set(last.get("told", [])):
            last["told"] = sorted(set(last.get("told", [])) | mine)
            json.dump(last, open(LAST_CHECK, "w"))
            print(json.dumps({"systemMessage": "This session was paused for a meter check from %s to %s%s. "
                              "Anything you typed during it is being handled now." % (
                                  clock(last.get("started")), clock(last.get("ended")),
                                  " (the check was discarded)" if last.get("discarded") else "")}))


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)  # never get in the way of a prompt because of a bug here
