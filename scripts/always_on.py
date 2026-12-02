"""Always-on sessions: Claude Code sessions a meter check never pauses or holds.

Shared by meter_guard.py (the prompt hook) and session_meter.py. Standard library only.

The list lives in ~/.claude/session-meter-config.json, outside the repository:
  {"always_on": ["Session relay", "25f0cc49-0911-4f11-b1a0-b8308a8c9b74"]}
Each entry is a session name (the name set with /rename, matched without regard to case) or a session id.

The prompt hook can see a session's id and name; pausing works on process ids. To join the two, the hook
records the Claude Code process of every always-on session each time it takes a prompt, in
~/.claude/session-meter-always-on.json. A session that has never taken a prompt since this was installed
is also found through ~/.claude/sessions/<process id>.json when Claude Code writes that file.
"""
import json
import os
import re
import subprocess
from datetime import datetime, timezone

CONFIG = os.path.expanduser(os.environ.get("SESSION_METER_CONFIG") or "~/.claude/session-meter-config.json")
REGISTRY = os.path.expanduser(os.environ.get("SESSION_METER_ALWAYS_ON") or "~/.claude/session-meter-always-on.json")
SESSIONS_DIR = os.path.expanduser("~/.claude/sessions")
CLAUDE_CMD = re.compile(r"claude-code/|/claude(\s|$)|^claude(\s|$)")
TAIL_BYTES = 400_000


def names():
    """The always-on list, lower-cased (names and ids)."""
    try:
        cfg = json.load(open(CONFIG))
    except (OSError, ValueError):
        return set()
    return set(str(x).strip().lower() for x in (cfg.get("always_on") or []) if str(x).strip())


def title_from_transcript(path):
    """The session's name from its transcript (the latest /rename), or None."""
    if not path:
        return None
    title = None
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - TAIL_BYTES))
            data = f.read()
    except OSError:
        return None
    for line in data.split(b"\n"):
        if b"custom-title" not in line and b"agent-name" not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "custom-title" and e.get("customTitle"):
            title = e["customTitle"]
        elif e.get("type") == "agent-name" and e.get("agentName") and not title:
            title = e["agentName"]
    return title


def matches(session_id, title, listed=None):
    listed = names() if listed is None else listed
    return bool(listed) and ((session_id or "").lower() in listed or (title or "").strip().lower() in listed)


def ps_table():
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True).stdout
    rows = {}
    for line in out.splitlines():
        bits = line.split(None, 2)
        if len(bits) >= 2 and bits[0].isdigit() and bits[1].isdigit():
            rows[int(bits[0])] = (int(bits[1]), bits[2] if len(bits) > 2 else "")
    return rows


def claude_pid_of_me():
    """The Claude Code process this hook runs under (nearest ancestor that looks like claude), or None."""
    rows = ps_table()
    pid, seen = os.getpid(), set()
    while pid and pid not in seen:
        seen.add(pid)
        ppid, cmd = rows.get(pid, (None, ""))
        if pid != os.getpid() and CLAUDE_CMD.search(cmd):
            return pid
        pid = ppid
    return None


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (OSError, TypeError):
        return False


def _load_registry():
    try:
        return json.load(open(REGISTRY))
    except (OSError, ValueError):
        return {}


def register(session_id, title, transcript_path):
    """Record this always-on session's Claude Code process (called by the prompt hook)."""
    pid = claude_pid_of_me()
    if not pid:
        return
    reg = dict((k, v) for k, v in _load_registry().items() if k.isdigit() and alive(int(k)))
    reg[str(pid)] = {"session_id": session_id, "title": title, "transcript_path": transcript_path,
                     "t": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    tmp = REGISTRY + ".tmp"
    json.dump(reg, open(tmp, "w"))
    os.replace(tmp, REGISTRY)


def running():
    """Always-on sessions whose process is alive now: {pid: {session_id, title, transcript_path}}."""
    listed = names()
    if not listed:
        return {}
    out = {}
    for k, v in _load_registry().items():
        if k.isdigit() and alive(int(k)) and matches(v.get("session_id"), v.get("title"), listed):
            out[int(k)] = v
    # Fallback for a session that has not taken a prompt since install: Claude Code's own pid files.
    try:
        files = os.listdir(SESSIONS_DIR)
    except OSError:
        files = []
    for fn in files:
        stem = fn.split(".")[0]
        if not stem.isdigit() or int(stem) in out or not alive(int(stem)):
            continue
        try:
            d = json.load(open(os.path.join(SESSIONS_DIR, fn)))
        except (OSError, ValueError):
            continue
        sid = d.get("sessionId") or d.get("session_id")
        tpath = None
        if sid:
            hits = _transcripts_for(sid)
            tpath = hits[0] if hits else None
        title = d.get("name") or d.get("title") or title_from_transcript(tpath)
        if matches(sid, title, listed):
            out[int(stem)] = {"session_id": sid, "title": title, "transcript_path": tpath}
    return out


def _transcripts_for(session_id):
    import glob
    return glob.glob(os.path.expanduser("~/.claude/projects/*/%s.jsonl" % session_id))


def turns_between(transcript_path, t0, t1):
    """Replies the session wrote between two times (datetimes, UTC-aware), from its transcript; None if unreadable."""
    if not transcript_path:
        return None
    try:
        if os.path.getmtime(transcript_path) < t0.timestamp():
            return 0
        with open(transcript_path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 4 * TAIL_BYTES))
            data = f.read()
    except OSError:
        return None
    n = 0
    for line in data.split(b"\n"):
        if b'"assistant"' not in line:
            continue
        try:
            e = json.loads(line)
            t = datetime.fromisoformat(e.get("timestamp", "").replace("Z", "+00:00"))
        except (ValueError, TypeError, AttributeError):
            continue
        if e.get("type") == "assistant" and t0 <= t <= t1:
            n += 1
    return n
