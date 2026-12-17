#!/usr/bin/env python3
"""agent-reminder: reminders for AI agent work, shared by every Claude Code session on this machine.

Two things are reminded: follow-up tasks (work an agent promised to do or re-check later) and
conversations stopped waiting for the user's decision. Reminders appear at the start of a new
session and, when a notify command is configured, pushed to the phone (Telegram).

A task must carry its whole context: the session that wrote it remembers nothing when it is due.

Store: $AGENT_REMINDER_HOME (default ~/.claude-agent-reminder)/tasks.json, guarded by flock because
many sessions read and write it at once. Standard library only; runs on /usr/bin/python3 (3.9).
User-facing output is in English; what the user and the agent write (due times, questions) is read in
English and Vietnamese.

Commands: add | list | due | show | open | claim | done | snooze | cancel | release |
          note | edit | hook | where | notify | waiting | track | away | answer
Install into Claude Code: install.sh setup at the repo root (install.py next to this file).
"""
import argparse
import contextlib
import datetime as dt
import fcntl
import glob
import html
import json
import os
import re
import shlex
import subprocess
import sys
import time
import unicodedata
import urllib.parse

HOME = os.path.expanduser(os.environ.get("AGENT_REMINDER_HOME", "~/.claude-agent-reminder"))
STORE = os.path.join(HOME, "tasks.json")
LOCK = os.path.join(HOME, "tasks.lock")
ARCHIVE = os.path.join(HOME, "archive.jsonl")
HOOK_LOG = os.path.join(HOME, "hook.log")
SCRIPT = os.path.abspath(__file__)

OFFER_QUIET_MIN = 20     # a task offered in another session within N minutes is not offered again
STALE_RUNNING_H = 6      # a task 'running' for more than N hours is stuck: offer it again
ARCHIVE_AFTER_D = 14     # done / cancelled for more than N days: move to archive.jsonl
HISTORY_MAX = 30
HOOK_LOG_MAX = 200_000

WORD_TIMES = {"morning": (9, 0), "noon": (12, 0), "afternoon": (14, 0), "evening": (19, 0),
              "sang": (9, 0), "trua": (12, 0), "chieu": (14, 0), "toi": (19, 0)}   # sang/trua/chieu/toi: Vietnamese
OPEN = ("pending", "running")

# Task code: AR + number, never reused. The AR prefix keeps it apart from plain numbers (a bot's own notebook,
# issue #12), so Telegram (/done_AR7), any conversation and the terminal share one code.
CODE_PREFIX = "AR"
CODE_RE = re.compile(r"#?(?:%s)?(\d+)" % CODE_PREFIX, re.I)


def code(tid):
    return "%s%d" % (CODE_PREFIX, tid)


def parse_code(s):
    """AR7, ar7, #AR7, #7, 7 → 7."""
    m = CODE_RE.fullmatch(str(s).strip())
    if not m:
        die("invalid task code: %r (use a form like %s)" % (s, code(7)))
    return int(m.group(1))


# ---------- time ----------

def now():
    return dt.datetime.now().astimezone().replace(microsecond=0)


def parse_ts(s):
    return dt.datetime.fromisoformat(s)


def plain(s):
    s = unicodedata.normalize("NFD", s.replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower().strip()


class DueError(ValueError):
    pass


def parse_due(text, ref=None):
    """'+30m' '+2h' '+1d' | '15:30' '15h' '9h30' | 'tomorrow 9h' | 'afternoon' 'tomorrow morning'
    | '2026-12-12 09:00' | '12/12 9:00' (day/month) | 'now'. Words: morning 9:00, noon 12:00, afternoon 14:00,
    evening 19:00. Vietnamese is accepted too ('mai' = tomorrow, 'sang/trua/chieu/toi', '+2g', '+3ngay'). A time of
    day already past: HH:MM moves to tomorrow, a word raises so the caller writes an exact time."""
    ref = ref or now()
    s = plain(text)
    s = re.sub(r"\s+", " ", s)
    if s in ("now", "ngay", "bay gio"):
        return ref
    m = re.fullmatch(r"\+\s*(\d+)\s*(m|mins?|minutes?|p|phut|h|hrs?|hours?|g|gio|d|days?|ngay)", s)
    if m:
        n, u = int(m.group(1)), m.group(2)
        if u in ("m", "min", "mins", "minute", "minutes", "p", "phut"):
            return ref + dt.timedelta(minutes=n)
        if u in ("h", "hr", "hrs", "hour", "hours", "g", "gio"):
            return ref + dt.timedelta(hours=n)
        return ref + dt.timedelta(days=n)
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%d/%m/%Y %H:%M"):
        with contextlib.suppress(ValueError):
            return dt.datetime.strptime(s.upper() if "T" in fmt else s, fmt).astimezone()
    with contextlib.suppress(ValueError):
        t = dt.datetime.fromisoformat(text.strip())
        return t if t.tzinfo else t.astimezone()
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2}) (\d{1,2})(?::|h)(\d{2})?", s)
    if m:
        d, mo, h, mi = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4) or 0)
        try:
            return ref.replace(month=mo, day=d, hour=h, minute=mi, second=0)
        except ValueError:
            raise DueError("invalid date/time: %r" % text) from None

    tomorrow = False
    for pre in ("ngay mai ", "mai ", "tomorrow "):
        if s.startswith(pre):
            tomorrow, s = True, s[len(pre):].strip()
            break
    is_word = s in WORD_TIMES
    if is_word:
        h, mi = WORD_TIMES[s]
    else:
        m = re.fullmatch(r"(\d{1,2})\s*(?::|h|g)\s*(\d{2})?", s)
        if not m:
            raise DueError("cannot read due time %r; use +2h, 15:30, 15h, tomorrow 9h, afternoon, 2026-12-12 09:00" % text)
        h, mi = int(m.group(1)), int(m.group(2) or 0)
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        raise DueError("invalid time: %r" % text)
    t = ref.replace(hour=h, minute=mi, second=0)
    if tomorrow:
        return t + dt.timedelta(days=1)
    if t <= ref:
        if is_word:
            raise DueError("%r (%02d:%02d) has already passed today; give an exact time (e.g. 16:30) or 'tomorrow %s'"
                           % (text, h, mi, text))
        t += dt.timedelta(days=1)
    return t


def when(ts, ref=None):
    ref = ref or now()
    t = parse_ts(ts) if isinstance(ts, str) else ts
    days = (t.date() - ref.date()).days
    day = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(days, t.strftime("%d/%m"))
    return "%s %s" % (t.strftime("%H:%M"), day)


def span(delta):
    mins = int(abs(delta.total_seconds()) // 60)
    d, rem = divmod(mins, 1440)
    h, m = divmod(rem, 60)
    if d:
        return "%dd%dh" % (d, h) if h else "%dd" % d
    if h:
        return "%dh%02d" % (h, m) if m else "%dh" % h
    return "%dm" % m


def lateness(task, ref=None):
    ref = ref or now()
    delta = ref - parse_ts(task["due"])
    return ("late " if delta.total_seconds() >= 0 else "in ") + span(delta)


# ---------- store ----------

@contextlib.contextmanager
def locked_json(path, default, write=False, before_save=None):
    os.makedirs(HOME, exist_ok=True)
    with open(LOCK, "a+") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        data = load_json(path, default)
        yield data
        if write:
            if before_save:
                before_save(data)
            save_json(path, data)


# The two functions below do not lock: call them only while holding LOCK (inside locked_json).
# tasks.json and waiting.json share LOCK, so inside `with store(write=True)` read / write waiting.json
# with these two; never nest wait_store() there (a second flock on the same file deadlocks).

def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, path)


def store(write=False):
    return locked_json(STORE, {"version": 1, "next_id": 1, "tasks": []}, write, archive_old)


def archive_old(data):
    cutoff = now() - dt.timedelta(days=ARCHIVE_AFTER_D)
    keep, old = [], []
    for t in data["tasks"]:
        closed = t.get("closed_at")
        (old if t["status"] not in OPEN and closed and parse_ts(closed) < cutoff else keep).append(t)
    if old:
        with open(ARCHIVE, "a", encoding="utf-8") as f:
            for t in old:
                f.write(json.dumps(t, ensure_ascii=False) + "\n")
        data["tasks"] = keep


def session_id():
    return os.environ.get("CLAUDE_CODE_SESSION_ID") or ""


def log_event(task, ev, note=None, session=None):
    item = {"at": now().isoformat(), "ev": ev, "session": session if session is not None else session_id()}
    if note:
        item["note"] = note
    task.setdefault("history", []).append(item)
    del task["history"][:-HISTORY_MAX]


def find(data, tid):
    tid = parse_code(tid)
    for t in data["tasks"]:
        if t["id"] == tid:
            return t
    if waiting_by_code(load_json(WAITING, {"sessions": {}}), tid):
        die("%s is a conversation waiting for you: only done / cancel (stop reminding) apply" % code(tid))
    if any(r.get("id") == tid for r in archived()):
        die("%s was closed more than %d days ago, see %s" % (code(tid), ARCHIVE_AFTER_D, ARCHIVE))
    die("no task %s (the code of a conversation ends once it is answered)" % code(tid))


def take_id(data):
    """Next number of the AR sequence, shared by tasks and waiting conversations."""
    if not data["tasks"]:   # new / wiped tasks.json: never reissue a code from the archive (old messages still hold /done_AR…)
        data["next_id"] = max([data["next_id"]] + [r.get("id", 0) + 1 for r in archived()])
    tid = data["next_id"]
    data["next_id"] += 1
    return tid


def waiting_by_code(w, tid):
    return next((s for s, e in w["sessions"].items() if tid in (e.get("code_id"), e.get("about_code"))), None)


def archived():
    with contextlib.suppress(OSError):
        with open(ARCHIVE, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]
    return []


def die(msg, status=2):
    print("agent-reminder: " + msg, file=sys.stderr)
    sys.exit(status)


def git_origin(cwd):
    def run(*a):
        with contextlib.suppress(Exception):
            r = subprocess.run(("git", "-C", cwd) + a, capture_output=True, text=True, timeout=3)
            if r.returncode == 0:
                return r.stdout.strip()
        return None
    top = run("rev-parse", "--show-toplevel")
    return {"repo": os.path.basename(top) if top else None,
            "branch": run("rev-parse", "--abbrev-ref", "HEAD") if top else None}


def is_stale(task, ref=None):
    ref = ref or now()
    c = task.get("claimed") or {}
    return task["status"] == "running" and c.get("at") and \
        ref - parse_ts(c["at"]) > dt.timedelta(hours=STALE_RUNNING_H)


def due_list(data, ref=None):
    ref = ref or now()
    out = [t for t in data["tasks"]
           if (t["status"] == "pending" and parse_ts(t["due"]) <= ref) or is_stale(t, ref)]
    return sorted(out, key=lambda t: t["due"])


def open_list(data):
    return sorted((t for t in data["tasks"] if t["status"] in OPEN), key=lambda t: t["due"])


# ---------- display ----------

def line(t, ref=None):
    ref = ref or now()
    tag = ""
    if t["status"] == "running":
        tag = " [running%s]" % (", stuck?" if is_stale(t, ref) else "")
    elif t["status"] != "pending":
        tag = " [%s]" % t["status"]
    where = (t.get("origin") or {}).get("repo") or os.path.basename((t.get("origin") or {}).get("cwd") or "") or "?"
    timing = "due %s, %s" % (when(t["due"], ref), lateness(t, ref)) if t["status"] in OPEN \
        else "closed %s" % when(t.get("closed_at") or t["due"], ref)
    return "%s %s (%s; %s)%s" % (task_label(t, titled=True), t["title"], timing, where, tag)


def detail(t):
    o = t.get("origin") or {}
    rows = [line(t),
            "  status: %s" % t["status"],
            "  recorded: %s, session %s" % (when(t["created"]), o.get("session") or "?"),
            "  where: %s%s" % (o.get("cwd") or "?", " (branch %s)" % o["branch"] if o.get("branch") else "")]
    for key, label in (("context", "context"), ("precheck", "precheck"), ("run", "run"),
                       ("skill", "skill"), ("result", "result")):
        if t.get(key):
            rows.append("  %s: %s" % (label, t[key]))
    if t.get("last_check"):
        rows.append("  last check (%s): %s" % (when(t["last_check"]["at"]), t["last_check"]["text"]))
    if t.get("claimed"):
        rows.append("  claimed: session %s at %s" % (t["claimed"].get("session"), when(t["claimed"]["at"])))
    return "\n".join(rows)


def emit(tasks, as_json, fmt=line, empty="(no follow-up tasks)"):
    if as_json:
        print(json.dumps([dict(t, code=code(t["id"]), conversation=task_conv(t)) for t in tasks], ensure_ascii=False, indent=1))
    elif not tasks:
        print(empty)
    else:
        print("\n".join(fmt(t) for t in tasks))


# ---------- commands ----------

def cmd_add(a):
    try:
        due = parse_due(a.due)
    except DueError as e:
        die(str(e))
    cwd = os.path.abspath(a.cwd or os.getcwd())
    origin = {"session": session_id(), "cwd": cwd}
    tr = transcript_of(origin["session"])
    if tr:
        origin.update(transcript=tr, title=session_title(tr))
    origin.update(git_origin(cwd))
    with store(write=True) as data:
        t = {"id": take_id(data), "title": a.title.strip(), "due": due.isoformat(),
             "created": now().isoformat(), "status": "pending", "origin": origin,
             "context": a.context, "precheck": a.precheck, "run": a.run, "skill": a.skill}
        t = {k: v for k, v in t.items() if v not in (None, "")}
        log_event(t, "created")
        data["tasks"].append(t)
    print("Recorded follow-up task %s, due %s (%s)." % (task_label(t), when(due), due.strftime("%Y-%m-%d %H:%M")))


def cmd_list(a):
    with store() as data:
        if a.done:
            closed = [t for t in data["tasks"] if t["status"] not in OPEN]
            tasks = sorted(closed, key=lambda t: t.get("closed_at", ""), reverse=True)[:a.limit]
        elif a.all:
            tasks = sorted(data["tasks"], key=lambda t: t["due"])
        else:
            tasks = open_list(data)
    emit(tasks, a.json)
    if not (a.json or a.done or a.all):
        ref = now()
        waits = waiting_list(ref)
        assign_wait_codes(waits)
        if waits:
            print("\nConversations waiting for your decision:")
            print("\n".join("- %s  [%s]" % (wait_line(e, ref), e["session"][:8]) for e in waits))


def cmd_due(a):
    with store() as data:
        emit(due_list(data), a.json, empty="(no tasks due)")


def cmd_show(a):
    with store() as data:
        tasks = [find(data, i) for i in a.ids] if a.ids else due_list(data)
    emit(tasks, a.json, fmt=detail, empty="(no tasks due)")


def cmd_claim(a):
    sid = session_id()
    with store(write=True) as data:
        t = find(data, a.id)
        if t["status"] == "running" and not is_stale(t) and (not sid or (t.get("claimed") or {}).get("session") != sid):
            c = t["claimed"]
            die("%s is running in session %s since %s" % (task_label(t), c.get("session"), when(c["at"])))
        if t["status"] not in OPEN:
            die("%s is already %s" % (task_label(t), t["status"]))
        t["status"] = "running"
        t["claimed"] = {"session": sid, "at": now().isoformat()}
        log_event(t, "claimed")
    print("Claimed %s: %s" % (task_label(t, titled=True), t["title"]))


# ---------- run in a new tab ----------
# User 15/12/2026: "Run" ran the task inside the conversation the user was chatting in. Now that conversation runs
# `open`, which starts a new Claude Code tab whose first message is run_prompt(); the new tab claims and runs it.

RUN_PROMPT = re.compile(r"\s*/agent-reminder\s+run\s+#?(?:%s)?(\d+)\b" % CODE_PREFIX, re.I)
# macOS app of the VS Code window (__CFBundleIdentifier) → the link scheme its extensions answer on.
EDITOR_SCHEMES = {"com.microsoft.VSCode": "vscode", "com.microsoft.VSCodeInsiders": "vscode-insiders"}
VIA = ("auto", "vscode", "tmux", "iterm", "terminal", "wezterm")


def command_safe(text, limit=80):
    """The characters a VS Code link keeps in a slash command: letters, digits, spaces, . , : / _ and a - or ? right
    after a letter or digit (Claude Code extension 2.1.347). One more character and the extension turns the leading /
    into a full-width one, so the skill would not load: every other character becomes a space."""
    out = []
    for ch in text:
        keep = unicodedata.category(ch)[0] in "LMN" or ch in " .,:/_" or \
            (ch in "-?" and out and unicodedata.category(out[-1])[0] in "LMN")
        out.append(ch if keep else " ")
    return re.sub(r"\s+", " ", "".join(out)).strip()[:limit].rstrip()


def run_prompt(t):
    title = command_safe(t["title"])
    return "/agent-reminder run %s%s" % (code(t["id"]), ": " + title if title else "")


def applescript(s):
    return '"%s"' % s.replace("\\", "\\\\").replace('"', '\\"')


def tab_launcher(via, cwd, prompt, name):
    """(what opens, argv) for a new tab whose first message is prompt, or (None, why not)."""
    env = os.environ
    if via == "auto":
        term = env.get("TERM_PROGRAM", "")
        if env.get("CLAUDE_CODE_ENTRYPOINT") == "claude-vscode":
            via = "vscode"
        elif env.get("TMUX"):
            via = "tmux"
        else:
            via = {"iTerm.app": "iterm", "Apple_Terminal": "terminal", "WezTerm": "wezterm"}.get(term)
        if not via:
            return None, "no known editor or terminal here (entrypoint %s, TERM_PROGRAM %s)" % (
                env.get("CLAUDE_CODE_ENTRYPOINT") or "-", term or "-")
    shell = "cd %s && claude %s" % (shlex.quote(cwd), shlex.quote(prompt))
    if via == "vscode":
        # The extension's /open link opens a new tab with the prompt in its box; it never sends it on its own.
        bundle = env.get("__CFBundleIdentifier")
        scheme = EDITOR_SCHEMES.get(bundle) if bundle else "vscode"
        if not scheme:
            return None, "the editor %s has no known link for Claude Code" % bundle
        url = "%s://anthropic.claude-code/open?prompt=%s" % (scheme, urllib.parse.quote(prompt, safe=""))
        return "a new Claude Code tab", ["open" if sys.platform == "darwin" else "xdg-open", url]
    if via == "tmux":
        return "a new tmux window", ["tmux", "new-window", "-c", cwd, "-n", name, shlex.join(["claude", prompt])]
    if via == "iterm":
        return "a new iTerm2 tab", ["osascript", "-e", 'tell application "iTerm2"', "-e", "activate",
                                   "-e", "if (count of windows) = 0 then", "-e", "create window with default profile",
                                   "-e", "else", "-e", "tell current window to create tab with default profile",
                                   "-e", "end if", "-e", "tell current session of current window to write text "
                                   + applescript(shell), "-e", "end tell"]
    if via == "terminal":   # a tab would need System Events keystrokes (Accessibility): a window instead
        return "a new Terminal window", ["osascript", "-e", 'tell application "Terminal"', "-e", "activate",
                                        "-e", "do script " + applescript(shell), "-e", "end tell"]
    if via == "wezterm":
        return "a new WezTerm tab", ["wezterm", "cli", "spawn", "--cwd", cwd, "--", "claude", prompt]
    return None, "unknown --via %s" % via


def cmd_open(a):
    sid = session_id()
    with store(write=True) as data:
        t = find(data, a.id)
        c = t.get("claimed") or {}
        if t["status"] == "running" and not is_stale(t) and (not sid or c.get("session") != sid):
            die("%s is running in session %s since %s" % (task_label(t), c.get("session"), when(c["at"])))
        if t["status"] not in OPEN:
            die("%s is already %s" % (task_label(t), t["status"]))
        if sid and not a.dry_run:   # before the new tab starts: its session-start block must not offer it again
            t.setdefault("offers", {})[sid] = now().isoformat()
    cwd = (t.get("origin") or {}).get("cwd") or ""
    cwd = cwd if os.path.isdir(cwd) else os.getcwd()
    prompt = run_prompt(t)
    how, argv = tab_launcher(a.via, cwd, prompt, code(t["id"]))
    if a.dry_run:
        print("%s\n%s\n%s" % (how or "-", shlex.join(argv) if how else argv, prompt))
        return
    why = argv
    if how:
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=20)
            why = None if r.returncode == 0 else ((r.stderr or r.stdout).strip()[:200] or "exit %d" % r.returncode)
        except (OSError, subprocess.TimeoutExpired) as e:
            why = str(e)
    if why:
        hook_log("open %s failed (%s): %s" % (code(t["id"]), a.via, why))
        print("Could not open a new tab: %s.\nOpen a new Claude Code tab (or `claude` in a terminal) in %s and send:\n%s"
              % (why, cwd, prompt))
        sys.exit(3)
    with store(write=True) as data:
        t = find(data, a.id)
        log_event(t, "opened", how)
    hook_log("open %s → %s" % (code(t["id"]), how))
    print("Opened %s for %s: %s" % (how, task_label(t, titled=True), t["title"]))
    if argv[0] in ("open", "xdg-open"):
        print("Its message box holds `%s`: press Enter there to start (a link never sends a message on its own)." % prompt)
    print("That tab runs it: do not run it in this conversation.")


def drop_task_waits(tid, ev, text):
    """Stop reminding the conversations asking about task tid (about_task). Call while holding LOCK.
    Returns their names."""
    w = load_json(WAITING, {"sessions": {}})
    gone = [s for s, e in w["sessions"].items() if tid in (e.get("about_task"), e.get("about_code"))]
    names = ["\"%s\"" % conv_name(w["sessions"][s]) for s in gone]
    for s in gone:
        del w["sessions"][s]
        hook_log("%s session=%s %s stop reminding (asked about this task): %s" % (ev, s[:8], code(tid), (text or "")[:80]))
    if gone:
        save_json(WAITING, w)
    return names


def close(a, status, ev):
    tid = parse_code(a.id)
    text = getattr(a, "result", None) or getattr(a, "note", None)
    with store(write=True) as data:
        if not any(t["id"] == tid for t in data["tasks"]):
            w = load_json(WAITING, {"sessions": {}})
            sid = waiting_by_code(w, tid)
            if sid:   # code of a waiting conversation: done / cancel = stop reminding
                e = w["sessions"].pop(sid)
                save_json(WAITING, w)
                hook_log("%s session=%s %s %s: %s" % (ev, sid[:8], code(tid), "stop reminding", (text or "")[:80]))
                print("%s → stopped reminding this conversation (%s)." % (wait_label(e), e.get("repo") or "?"))
                return
        t = find(data, a.id)
        asking = drop_task_waits(tid, ev, text)   # the task is settled: its question is moot
        if t["status"] not in OPEN:
            if asking:
                print("%s is already %s → stopped reminding the conversations asking about it: %s." % (task_label(t), t["status"], ", ".join(asking)))
                return
            die("%s is already %s" % (task_label(t), t["status"]))
        t["status"] = status
        t["closed_at"] = now().isoformat()
        if status == "done":
            t["result"] = text
        log_event(t, ev, text)
    print("%s → %s: %s" % (task_label(t, titled=True), status, t["title"]))
    if asking:
        print("Stopped reminding the conversations asking about this task: %s." % ", ".join(asking))


def cmd_done(a):
    close(a, "done", "done")


def cmd_cancel(a):
    close(a, "cancelled", "cancelled")


def cmd_snooze(a):
    try:
        due = parse_due(a.due)
    except DueError as e:
        die(str(e))
    with store(write=True) as data:
        t = find(data, a.id)
        if t["status"] not in OPEN:
            die("%s is already %s" % (task_label(t), t["status"]))
        t.update(status="pending", due=due.isoformat())
        for key in ("claimed", "offers", "notified_at"):
            t.pop(key, None)
        log_event(t, "snoozed", a.note)
    print("%s snoozed until %s." % (task_label(t), when(due)))


def cmd_release(a):
    with store(write=True) as data:
        t = find(data, a.id)
        if t["status"] != "running":
            die("%s is not running" % task_label(t))
        t["status"] = "pending"
        t.pop("claimed", None)
        log_event(t, "released", a.note)
    print("%s released back to pending (due %s)." % (task_label(t), when(t["due"])))


def cmd_note(a):
    text = " ".join(a.text).strip()
    with store(write=True) as data:
        t = find(data, a.id)
        t["last_check"] = {"at": now().isoformat(), "text": text}
        log_event(t, "note", text)
    print("%s: noted." % task_label(t))


def cmd_edit(a):
    with store(write=True) as data:
        t = find(data, a.id)
        changed = []
        for key in ("title", "context", "precheck", "run", "skill"):
            val = getattr(a, key)
            if val is not None:
                t[key] = val
                changed.append(key)
        if a.due:
            try:
                t["due"] = parse_due(a.due).isoformat()
            except DueError as e:
                die(str(e))
            t.pop("notified_at", None)
            changed.append("due")
        if not changed:
            die("nothing to edit")
        log_event(t, "edited", ",".join(changed))
    print("%s: edited %s." % (task_label(t), ", ".join(changed)))


def cmd_where(a):
    print(STORE)


# ---------- conversations waiting for the user ----------
# Hooks record which session stopped to wait for the user: a Stop ending with a question, an open
# AskUserQuestion, a permission prompt. The user typing / answering / closing the session clears it.
# notify reminds on Telegram per REMIND_AFTER_MIN; SessionStart of a new session lists them.

WAITING = os.path.join(HOME, "waiting.json")
REMIND_AFTER_MIN = (5, 15, 45)   # reminders 1, 2, 3, in minutes since the session started waiting (user 15/12/2026; was 10, 60, 240)
# Two reminders of one wait at least this far apart, so a Mac waking from sleep does not send all three at once:
# the shortest step of REMIND_AFTER_MIN (it was 30 for 60 and 240, which would push 15 and 45 to 35 and 65).
REMIND_GAP_MIN = 10
# A message already going out to a channel also takes the waits of that channel whose next reminder is at most
# PULL_AHEAD_MIN away, never one younger than PULL_FLOOR_MIN: the floor equals the first reminder, so a first
# reminder never comes early; later ones at most 10 minutes (15 with reminders at 60 and 240; with 45 that would
# bring the third to minute 30). 13/12/2026 four conversations waiting made 8 messages in 75 minutes, one
# conversation each; hook.log replayed with pulling: 5 messages, the same 11 reminders. A floor of 10 (first
# reminder 15) merged more but reminded 2 waits the user answered a minute later; the floor stays at the first
# reminder (it was 12 for 15, 7 for 10) instead of 2, which would remind questions 2 minutes old.
PULL_AHEAD_MIN = 10
PULL_FLOOR_MIN = 5
WAITING_DROP_H = 48
ASK_WORDS = re.compile(  # phrases asking the user to decide, without a "?" (Vietnamese and English)
    r"(có muốn|muốn tôi|bạn (hãy |cứ )?(chọn|duyệt|xác nhận|đồng ý|quyết)|cần bạn (chọn|duyệt|xác nhận|quyết|trả lời)|"
    r"chờ bạn (chọn|duyệt|xác nhận|quyết|trả lời)|chọn (một|phương án|cách)|đồng ý không|làm tiếp không|"
    r"want me to|should i\b|shall i\b|do you want|which (one|option)|please confirm|let me know (if|which))", re.I)
# The same words after a negation report a state, they ask nothing: 16/12/2026 "Hiện không còn cuộc nào chờ bạn trả
# lời." (no conversation is waiting for you any more) became a wait of its own (AR120).
NEGATED_ASK = re.compile(r"(không|chẳng|chả)\s+(còn|có)\b|\bhết\s+(cuộc|việc|câu|gì)|"
                         r"\bno\s+(more|other|one|conversations?|questions?)\b|\b(nothing|none|nobody)\b", re.I)


def asks_by_words(text):
    """ASK_WORDS in a sentence with no negation before them (in the same sentence)."""
    for m in ASK_WORDS.finditer(text):
        before = re.split(r"[.!;:\n]", text[:m.start()])[-1]
        if not NEGATED_ASK.search(before):
            return True
    return False


# A sentence quoted from somewhere else ("…luôn không?") is not this message's question: 15/12/2026 a reply that
# only quoted an older conversation's "commit và push … không?" became a wait of its own and took a new code (AR88)
# for a matter that already had one (AR84).
QUOTED = re.compile(r'"[^"\n]*"|“[^”\n]*”|«[^»\n]*»')


def drop_old_waiting(w):
    cutoff = now() - dt.timedelta(hours=WAITING_DROP_H)
    w["sessions"] = {s: e for s, e in w["sessions"].items() if parse_ts(e["since"]) >= cutoff}
    if "relays" in w:
        w["relays"] = {s: e for s, e in w["relays"].items() if parse_ts(e["since"]) >= cutoff}


# waiting.json "relays": sessions whose start listed other waiting conversations. "told" at session start;
# "used" once a reply ended without a question (the reply that finishes the work, where the list goes) or relayed
# the list; the next prompt of that session then says not to list them again. 16/12/2026 a session repeated the
# start-of-session line "Cuộc khác đang chờ bạn: AR137 …" at the end of 5 replies over 5 hours, 4 of them after
# AR137 was answered, although the text said "once only" (AR122): an instruction read once at session start is
# re-applied to every finished reply; a note at the right prompt is not.
RELAY_USED = ("[agent-reminder] This conversation already had its one turn to tell the user about the other "
              "conversations waiting (the line at the end of the reply that finished the work). Do not write that line "
              "again: the session-start list is old now. Only if the user asks what is waiting: run "
              "`/usr/bin/python3 %s waiting`." % SCRIPT)


def relays_wait(msg, other_codes=()):
    """True when the last 3 lines of a message (outside code) relay another conversation's wait (is_relay_line)."""
    body = re.sub(r"```.*?```", "", msg or "", flags=re.S)
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    return any(is_relay_line(re.sub(r"`[^`]*`|https?://\S+", "", ln), other_codes) for ln in lines[-3:])


def wait_store(write=False):
    return locked_json(WAITING, {"sessions": {}}, write, drop_old_waiting)


def attended():
    """A session with a person at it. claude -p sets ATTENDED=0 (even when nested and inheriting the
    parent's claude-vscode entrypoint); older versions without the variable fall back to the entrypoint."""
    if os.environ.get("AGENT_REMINDER_FORCE") == "1":
        return True
    att = os.environ.get("CLAUDE_CODE_SESSION_ATTENDED", "")
    return att == "1" or (att != "0" and not os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk"))


# The session-start digest makes a session tell the user about ANOTHER conversation that is waiting
# ("Another conversation is also waiting for you: AR21 … It asks: …?"). That line carries a "?" and the
# other conversation's question, but it is not this session's question. Tracked as one, it became a new wait
# whose text the next session's digest quoted again: the chain never ended.
RELAY_CODE = re.compile(r"\b%s(\d+)\b" % CODE_PREFIX, re.I)
RELAY_WORDS = re.compile(r"(another|other)\s+(conversation|session)|(asked|asking|waiting)\s+(permission\s+)?\d+\w*\s+ago|"
                         r"(is|are)\s+(still\s+)?waiting\s+for\s+(you|your)|"   # English
                         r"(conversation|phiên|cuộc(\s+trò\s+chuyện)?)\s+khác|đang\s+(chờ|hỏi|dừng)|hỏi\s+\d+\w*\s+trước|"   # Vietnamese
                         r"\(\s*conversation\b|conversation\s+[\"“]", re.I)


def is_relay_line(line, other_codes=()):
    """other_codes: AR numbers of conversations (not this one) waiting now. A line naming one of them relays
    that wait whatever its wording ("AR34 (conversation …): still waiting for your decision …?" slipped past RELAY_WORDS)."""
    codes = {int(n) for n in RELAY_CODE.findall(line)}
    return bool(codes & set(other_codes)) or bool(codes and RELAY_WORDS.search(line))


def ask_text(msg, other_codes=()):
    """The question the user must answer at the end of a message (last 3 lines, outside code), or None.
    A line that only relays another conversation's wait (is_relay_line) is not a question of this session."""
    body = re.sub(r"```.*?```", "", msg or "", flags=re.S)
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    for ln in reversed(lines[-3:]):
        bare = re.sub(r"`[^`]*`|https?://\S+", "", ln)
        if is_relay_line(bare, other_codes):
            continue
        own = QUOTED.sub("", bare)   # only the words this message wrote itself can ask
        if "?" in own or asks_by_words(own):
            ln = re.sub(r"[*_]{2}|^[-*>#\s]+", "", ln).strip()
            return ln if len(ln) <= 160 else ln[:157] + "…"
    return None


def prompt_name(text, limit=60):
    """A typed prompt as a fallback name: drop <tag>…</tag> blocks (ide_opened_file, system-reminder…), squeeze spaces."""
    text = re.sub(r"<([\w-]+)[^>]*>.*?</\1>", " ", text or "", flags=re.S)
    text = " ".join(re.sub(r"<[^>]+>", " ", text).split())
    return (text if len(text) <= limit else text[:limit - 1].rstrip() + "…") or None


def _user_text(d):
    c = (d.get("message") or {}).get("content")
    if isinstance(c, list):
        c = " ".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
    return c if isinstance(c, str) else ""


def session_title(transcript):
    """Conversation name as the session list shows it: custom title > ai-title > latest prompt >
    first prompt. Reads the tail (and head) of the transcript, never the whole file."""
    if not transcript:
        return None
    try:
        with open(transcript, "rb") as f:
            head = f.read(200_000).decode("utf-8", "ignore")
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 512_000))
            tail = f.read().decode("utf-8", "ignore")
    except OSError:
        return None
    custom = ai = last = None
    for ln in tail.splitlines():
        if '"custom-title"' in ln or '"ai-title"' in ln or '"last-prompt"' in ln:
            with contextlib.suppress(ValueError):
                d = json.loads(ln)
                custom = d.get("customTitle") or custom
                ai = d.get("aiTitle") or ai
                last = prompt_name(d.get("lastPrompt")) or last
    if custom or ai or last:
        return custom or ai or last
    for ln in head.splitlines():
        if '"type":"user"' in ln:
            with contextlib.suppress(ValueError):
                name = prompt_name(_user_text(json.loads(ln)))
                if name:
                    return name
    return None


def conv_name(e):
    return e.get("title") or "Conversation %s" % e["session"][:8]


# Every AR code the user sees carries a name, "AR7 (conversation name)": a bare AR7 does not say which work it is
# (user 14/12/2026). A waiting conversation: its own name. A task: the conversation that recorded it, else its title.

def config_dirs():
    """Claude Code config dirs that may hold transcripts: this session's, the one the skill is installed in
    (config.json `script` = <dir>/skills/agent-reminder/scripts/reminder.py; launchd runs notify without
    CLAUDE_CONFIG_DIR), and the default ~/.claude."""
    script = load_config().get("script") or ""
    out = []
    for d in (os.environ.get("CLAUDE_CONFIG_DIR"), script and os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.dirname(script)))), os.path.expanduser("~/.claude")):
        if d and d not in out:
            out.append(d)
    return out


def transcript_of(sid):
    """The Claude Code transcript of session sid (<config dir>/projects/<project>/<sid>.jsonl), or None."""
    for base in config_dirs() if sid else ():
        hits = glob.glob(os.path.join(glob.escape(base), "projects", "*", glob.escape(sid) + ".jsonl"))
        if hits:
            return hits[0]
    return None


def task_conv(t):
    """Name of the conversation that recorded task t, read again (it changes: late ai-title, user rename).
    Tasks recorded before 14/12/2026 have no transcript: found again from their session id."""
    o = t.get("origin") or {}
    return session_title(o.get("transcript") or transcript_of(o.get("session"))) or o.get("title")


def task_label(t, titled=False):
    """AR7 (conversation name); without one, AR7 (title), or bare AR7 where the title follows anyway (titled)."""
    name = task_conv(t) or (None if titled else t.get("title"))
    return "%s (%s)" % (code(t["id"]), name) if name else code(t["id"])


def wait_label(e):
    return "%s (%s)" % (wait_code(e) or "AR?", conv_name(e))


def still_waiting(e, ref):
    """No hook reports an answered permission prompt: a transcript written after it counts as answered."""
    if e.get("kind") != "permission" or not e.get("transcript"):
        return True
    with contextlib.suppress(OSError):
        mtime = dt.datetime.fromtimestamp(os.path.getmtime(e["transcript"])).astimezone()
        return mtime <= parse_ts(e["since"]) + dt.timedelta(seconds=20)
    return True


def waiting_list(ref, exclude=None):
    with wait_store() as w:
        items = [e for s, e in w["sessions"].items() if s != exclude and still_waiting(e, ref)]
    for e in items:  # the name can change after waiting started (late ai-title, user rename)
        e["title"] = session_title(e.get("transcript")) or e.get("title")
    return sorted(items, key=lambda e: e["since"])


LEAD_CODE = re.compile(r"[\s\W]*(?:(?:việc|task)\s+)?%s\d+\b" % CODE_PREFIX, re.I)


def asking_part(text):
    """What a question asks about: its sentences ending in '?' plus a leading 'AR7 …' subject (the digest's
    'AR7 Re-check crashes (late 1h20): ready. What now?'). A code only mentioned in passing ('Commit X?
    AR35 will check later', 'Recorded AR35. Push?') is left out, so a new question is not folded into AR35."""
    if "?" not in text:
        return text   # an ASK_WORDS request without '?': all of it asks
    asks = [s for s in re.split(r"(?<=[.!?…])\s+", text[:text.rfind("?") + 1]) if "?" in s]
    lead = LEAD_CODE.match(text)
    return " ".join(([lead.group(0)] if lead else []) + asks)


def task_of(text):
    """The open task (pending / running) a question names by its AR code, or None. Such a wait is shown and
    reminded under that task's code instead of a new one (decision 13/12/2026: no new task for a message
    about an old task, duplicate tasks step on each other)."""
    nums = [int(n) for n in RELAY_CODE.findall(asking_part(text or ""))]
    if not nums:
        return None
    status = {t["id"]: t["status"] for t in load_json(STORE, {"tasks": []}).get("tasks", [])}
    return next((n for n in nums if status.get(n) in OPEN), None)


def old_code_of(text):
    """An AR code the question names (same rule as task_of: the asking sentence or a leading subject) that was
    issued once but is not an open task: a finished / dropped task, or the code of a conversation that was
    already answered. The wait is shown and reminded under that code instead of taking a new one (decision
    15/12/2026, same reasoning as task_of: a question about an old matter must not start a second code for it)."""
    nums = [int(n) for n in RELAY_CODE.findall(asking_part(text or ""))]
    next_id = load_json(STORE, {"tasks": []}).get("next_id", 1)
    return next((n for n in nums if n < next_id), None)


def fold_task_waits(waits, shown=()):
    """One line per task (or old code): a wait about a task (about_task) or an old code (about_code) is left
    out when that task is in `shown` or an earlier wait already stands for it. Returns (kept, left out)."""
    seen, kept, out = set(shown), [], []
    for e in waits:
        t = e.get("about_task") or e.get("about_code")
        (out if t and t in seen else kept).append(e)
        if t:
            seen.add(t)
    return kept, out


def assign_wait_codes(items):
    """Give waiting conversations an AR code when they are shown to the user (session start hook,
    notify, list), from the same sequence as tasks. Not when waiting starts: most questions are
    answered at once and early codes would leave gaps. A wait about a task or an old code keeps that code
    (about_task / about_code) and takes none. Also sets code_id on the given items."""
    if not items:
        return
    with store(write=True) as data:   # holds LOCK: read / write waiting.json directly
        w = load_json(WAITING, {"sessions": {}})
        changed = False
        for e in items:
            cur = w["sessions"].get(e["session"])
            if cur is None or cur.get("since") != e.get("since"):
                continue   # stopped waiting / started a new wait
            if cur.get("about_task") or cur.get("about_code"):
                continue
            if not cur.get("code_id"):
                cur["code_id"] = take_id(data)
                changed = True
            e["code_id"] = cur["code_id"]
        if changed:
            save_json(WAITING, w)


def wait_code(e):
    n = e.get("about_task") or e.get("about_code") or e.get("code_id")
    return code(n) if n else None


def wait_line(e, ref):
    kind = {"permission": "asked permission", "question": "asked"}.get(e.get("kind"), "waiting")
    tag = " (task)" if e.get("about_task") else " (old code)" if e.get("about_code") else ""
    return "%s%s · %s · %s %s ago: %s" % (wait_label(e) if wait_code(e) else "\"%s\"" % conv_name(e), tag,
                                       e.get("repo") or "?", kind, span(ref - parse_ts(e["since"])), e.get("text") or "")


# A Claude Desktop scheduled task starts like a session someone is at (same entrypoint, ATTENDED=1, and
# SessionStart fires before its prompt exists), so the session-start block offered due tasks to a run nobody
# watches. The offer hid those tasks from real sessions for OFFER_QUIET_MIN and cancelled their Telegram
# reminder (needs_notify: AR18 12/12 never got one), and the run spent a subagent and report lines on them.
# Its first prompt gives it away: take the offers back and tell the run to ignore the block.
SCHEDULED_PROMPT = re.compile(r"\s*<scheduled-task\b")


def withdraw_offers(sid, why):
    withdrawn = []
    with store(write=True) as data:
        for t in data["tasks"]:
            if (t.get("offers") or {}).pop(sid, None):
                withdrawn.append(code(t["id"]))
                log_event(t, "unoffered", why, session=sid)
    return withdrawn


def scheduled_run(sid, ref):
    withdrawn = withdraw_offers(sid, "scheduled run")
    waits = waiting_list(ref, exclude=sid)
    hook_log("track session=%s UserPromptSubmit scheduled-task withdrew=%s waiting=%d"
             % (sid[:8], ",".join(withdrawn) or "-", len(waits)))
    if withdrawn or waits:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext":
            "[agent-reminder] This is an unattended scheduled-task run, nobody is watching this session: ignore the "
            "start-of-session [agent-reminder] block. Do not call agent-reminder-manager, do not ask to approve "
            "follow-up tasks, do not mention other conversations in the report; follow-up tasks will be offered "
            "in a session with a person."}}, ensure_ascii=False))


def run_tab(sid, tid):
    """The first message of a tab `open` started (RUN_PROMPT). Its session-start block may have offered other due
    tasks: take those offers back so they are asked about in another session, not in the middle of this run."""
    withdrawn = withdraw_offers(sid, "run tab of %s" % code(tid))
    with store() as data:   # no find(): it exits, and a hook must never exit 2 (that blocks the prompt)
        t = next((x for x in data["tasks"] if x["id"] == tid), None)
    hook_log("track session=%s UserPromptSubmit run-tab %s withdrew=%s" % (sid[:8], code(tid), ",".join(withdrawn) or "-"))
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext":
        "[agent-reminder] This conversation was opened to run follow-up task %s, which the user approved in another "
        "conversation: run it now (skill agent-reminder, section 3, \"Running it\"). Ignore the start-of-session "
        "[agent-reminder] block: other due tasks will be offered in another session, and the conversations waiting "
        "for the user are not this conversation's business." % (task_label(t) if t else code(tid))}},
        ensure_ascii=False))


def cmd_track(a):
    """Hook for Stop / UserPromptSubmit / SessionEnd / Pre+PostToolUse(AskUserQuestion) / Notification /
    PermissionRequest. Prints nothing (Stop and UserPromptSubmit read stdout), except the scheduled-task notice
    and, in away mode, the answer the user gave on Telegram (ask_remote)."""
    try:
        d = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return
    if not attended():
        return
    ev, sid = d.get("hook_event_name"), d.get("session_id") or session_id()
    entry = remote = None
    relay = None   # Stop: "used" when this reply used up the session-start list; UserPromptSubmit: "drop" / "tell"
    prompt = (d.get("prompt") or "") if ev == "UserPromptSubmit" else ""
    if ev == "UserPromptSubmit":
        relay = "tell"
    if ev == "UserPromptSubmit" and sid and SCHEDULED_PROMPT.match(prompt):
        scheduled_run(sid, now())
        relay = "drop"   # it already says to ignore the session-start block (and prints the one stdout)
    elif ev == "UserPromptSubmit" and is_away():   # someone typed at a terminal: they are back
        with contextlib.suppress(FileNotFoundError):
            os.remove(AWAY)
        hook_log("away off: the user typed in session %s" % sid[:8])
    if ev == "UserPromptSubmit" and sid and (m := RUN_PROMPT.match(prompt)):
        run_tab(sid, int(m.group(1)))
        relay = "drop"
    if ev == "Stop":
        # Only conversation codes: a question naming a task code is this session's own wait about that task
        # (task_of), folded into one line per task where it is shown, so it cannot start a chain of new codes.
        others = [e.get("code_id") for s, e in load_json(WAITING, {"sessions": {}})["sessions"].items()
                  if s != sid and e.get("code_id") and not e.get("about_task")]
        q = ask_text(d.get("last_assistant_message"), others)
        entry = q and {"kind": "question", "text": q}
        if not q or relays_wait(d.get("last_assistant_message"), others):
            relay = "used"
        if q and is_away():   # the reply on Telegram goes back to Claude as the Stop hook's block reason
            remote = {"reply": True, "message": (d.get("last_assistant_message") or "")[-REPLY_TAIL:]}
    elif ev == "PreToolUse" and d.get("tool_name") == "AskUserQuestion":
        inp = d.get("tool_input") or {}
        qs = [x for x in inp.get("questions") or [] if isinstance(x, dict)]
        entry = {"kind": "question", "text": " | ".join(x.get("question") or "" for x in qs if x.get("question"))[:300]
                 or "choice question"}
        if qs:   # the reminder lists the options, so the phone shows what is to be picked
            entry["choices"] = [{"q": str(x.get("question") or "")[:200], "multi": bool(x.get("multiSelect")),
                                 "options": [str(o.get("label") or "")[:80] for o in x.get("options") or []
                                             if isinstance(o, dict)]} for x in qs[:4]]
        if is_away() and inp.get("questions"):
            remote = {"input": inp, "answers": {}}
    elif ev == "PermissionRequest":   # fires before the permission dialog; only away mode answers it
        if d.get("tool_name") == "AskUserQuestion" or not is_away():
            return
        inp = d.get("tool_input") or {}
        entry = {"kind": "permission", "text": ("%s: %s" % (d.get("tool_name"), tool_brief(inp)))[:200]}
        remote = {"tool": d.get("tool_name") or "?", "input": inp, "always": always_options(d.get("permission_suggestions"))}
    elif ev == "Notification" and d.get("notification_type") in ("permission_prompt", "elicitation_dialog"):
        # A choice box also sends "Claude needs your permission to use AskUserQuestion" a few seconds after it
        # opens (seen 14/12/2026): keep the wait PreToolUse recorded, with its question and options.
        if (load_json(WAITING, {"sessions": {}})["sessions"].get(sid) or {}).get("choices"):
            return
        entry = {"kind": "permission", "text": (d.get("message") or "permission request")[:200]}
    elif ev not in ("UserPromptSubmit", "SessionEnd", "PostToolUse"):
        return
    if not sid:
        return
    if entry:
        cwd = d.get("cwd") or os.getcwd()
        entry.update(session=sid, cwd=cwd, repo=git_origin(cwd)["repo"] or os.path.basename(cwd),
                     transcript=d.get("transcript_path"), title=session_title(d.get("transcript_path")),
                     since=now().isoformat(), reminded=[])
        about = not remote and task_of(entry["text"])
        if about:
            entry["about_task"] = about
        elif not remote and (old := old_code_of(entry["text"])):
            entry["about_code"] = old   # an old matter asked about again: its code, not a new one
        if remote:
            # A new code below: a button on an older message must not answer it. pid: see remote_live.
            entry["remote"] = dict(remote, pid=os.getpid())
    with wait_store(write=True) as w:
        if entry:
            old = w["sessions"].get(sid) or {}
            about_old = entry.get("about_task") or entry.get("about_code")
            if old.get("code_id") and not about_old and not remote:   # still waiting, only the
                entry["code_id"] = old["code_id"]                    # question changed: keep the code the user saw
            w["sessions"][sid] = entry
            hook_log("track session=%s %s wait %s: %s" % (sid[:8], ev, entry["kind"], entry["text"][:80]))
        elif w["sessions"].pop(sid, None):
            hook_log("track session=%s %s clear" % (sid[:8], ev))
        state = (w.get("relays") or {}).get(sid, {}).get("state")
        notice = relay == "tell" and state == "used"
        if relay == "used" and state == "told":
            w["relays"][sid]["state"] = "used"
            hook_log("track session=%s Stop relay used" % sid[:8])
        elif notice or (relay == "drop" and state):
            del w["relays"][sid]
    if notice:   # nothing else printed on this UserPromptSubmit (scheduled run / run tab are "drop")
        hook_log("track session=%s UserPromptSubmit relay notice" % sid[:8])
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": RELAY_USED}},
                         ensure_ascii=False))
    if remote:
        ask_remote(sid, entry)


def cmd_waiting(a):
    ref = now()
    if a.clear is not None:
        if not a.clear.strip():   # an empty prefix would match every session
            die("--clear needs an AR code, a session id prefix, or all")
        by_code = re.fullmatch(r"#?%s(\d+)" % CODE_PREFIX, a.clear.strip(), re.I)
        with wait_store(write=True) as w:
            gone = [s for s, e in w["sessions"].items()
                    if (int(by_code.group(1)) in (e.get("code_id"), e.get("about_task"), e.get("about_code")) if by_code
                        else a.clear == "all" or s.startswith(a.clear))]
            for s in gone:
                del w["sessions"][s]
        print("Stopped reminding %d conversation(s)." % len(gone))
        n = int(by_code.group(1)) if by_code else None
        if n and task_of(code(n)):   # a task code: the task itself stays open
            print("%s is a follow-up task and stays open; to drop it use `cancel %s`, to finish it `done %s`." % ((code(n),) * 3))
        return
    items = waiting_list(ref)
    assign_wait_codes(items)
    if a.json:
        print(json.dumps([dict(e, code=wait_code(e)) for e in items], ensure_ascii=False, indent=1))
    else:
        print("\n".join("%s  [%s]" % (wait_line(e, ref), e["session"][:8]) for e in items)
              or "(no conversation is waiting for you)")


# ---------- Telegram reminders (launchd runs notify every 5 minutes) ----------

NOTIFY_LOG = os.path.join(HOME, "notify.log")
# Default channel: a script called as `<cmd> --html "<Telegram HTML message>"`, exit 0 = sent. It comes from
# `install.sh setup --notify-cmd <script>` (kept in $AGENT_REMINDER_HOME/config.json) or, to try one, from
# $AGENT_REMINDER_NOTIFY_CMD. Without it nothing is pushed: reminders appear only at the start of a new session.
# Away mode adds `--buttons '<Telegram inline_keyboard JSON>'`; a script that cannot show them must exit non-zero.
CONFIG = os.path.join(HOME, "config.json")
def load_config():
    with contextlib.suppress(Exception):
        with open(CONFIG, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    return {}
NOTIFY_CMD = os.path.expanduser(os.environ.get("AGENT_REMINDER_NOTIFY_CMD") or load_config().get("notify_cmd") or "")
# Per-repo channel (e.g. the repo's own bot):
# [{"name": "repo-x", "cwd": "/abs/repo", "cmd": ["/usr/bin/python3", "/abs/repo/bin/remind.py"], "waits": true}].
# A task whose origin.cwd is inside `cwd` goes to `cmd`, JSON {"tasks": [{id, code, title, due, late}]} on stdin.
# With `"waits": true`, waiting conversations whose cwd is inside `cwd` also go to `cmd`, in a separate call:
# {"tasks": [], "waits": [{session, code, title, repo, kind, question, waited, nth, of}]}. Without the flag they
# stay on NOTIFY_CMD: a script that reads only "tasks" would exit 0 without sending. Exit 0 means sent;
# `--dry-run` is appended for notify --dry-run. Everything else goes to NOTIFY_CMD.
ROUTES = os.path.join(HOME, "routes.json")


def load_routes():
    with contextlib.suppress(Exception):
        with open(ROUTES, encoding="utf-8") as f:
            return [r for r in json.load(f) if r.get("cwd") and r.get("cmd")]
    return []


def route_of(cwd, routes, waits=False):
    """First route whose `cwd` contains this directory; with `waits`, only routes that take waiting conversations."""
    if not cwd:
        return None
    cwd = os.path.realpath(cwd)
    for r in routes:
        if waits and not r.get("waits"):
            continue
        base = os.path.realpath(os.path.expanduser(r["cwd"]))
        if cwd == base or cwd.startswith(base + os.sep):
            return r
    return None


def late_words(t, ref):
    late = ref - parse_ts(t["due"])
    return "Late " + span_words(late) if late >= dt.timedelta(minutes=1) else "Just due"


def needs_notify(t, ref):
    """Due and not reminded yet. An offer at session start does not count as seen: a session brings due tasks up
    only once its own work is done, which can be much later or never (user 16/12/2026), so the push still goes."""
    return t["status"] == "pending" and not t.get("notified_at") and parse_ts(t["due"]) <= ref


def tg(s):
    """Plain text inside Telegram HTML."""
    return html.escape(str(s or ""), quote=False)


def span_words(delta):
    mins = int(abs(delta.total_seconds()) // 60)
    d, rem = divmod(mins, 1440)
    h, m = divmod(rem, 60)
    plural = lambda n, unit: "%d %s%s" % (n, unit, "" if n == 1 else "s")
    parts = ([plural(d, "day")] if d else []) + ([plural(h, "hour")] if h else []) + ([plural(m, "minute")] if m and not d else [])
    return " ".join(parts) or "under 1 minute"


def tg_message(waits, tasks, ref):
    """Telegram message (HTML): bold header with a count, one block per item
    (bold name, • info lines, question in a blockquote), a blank line between blocks,
    a 👉 action line at the end of each part."""
    out = []
    if waits:
        out.append("⏳ <b>Conversations waiting for your answer</b> (%d)" % len(waits))
        for e in waits[:8]:
            kind = "asking permission to run a command" if e.get("kind") == "permission" else "asking you a question"
            c = wait_code(e) or "AR?"   # AR? only in notify --dry-run (no codes issued)
            out += ["",
                    "💬 <b>%s (%s)</b>" % (c, tg(conv_name(e))),
                    "• <code>%s</code> · %s" % (tg(e.get("repo") or "?"), kind),
                    "• Waiting %s · reminder %d/%d" % (span_words(ref - parse_ts(e["since"])),
                                                       len(e.get("reminded") or []) + 1, len(REMIND_AFTER_MIN)),
                    wait_quote(e),
                    "• Task %s finished: tap /done_%s" % (c, c) if e.get("about_task") else "• Stop reminding: tap /done_%s" % c]
        if len(waits) > 8:
            out += ["", "<i>… and %d more conversation(s).</i>" % (len(waits) - 8)]
        out += ["", "👉 Answering in that conversation stops the reminders."]
    if tasks:
        if out:
            out += ["", ""]
        out.append("⏰ <b>Follow-up tasks due</b> (%d)" % len(tasks))
        for t in tasks[:8]:
            o = t.get("origin") or {}
            out += ["",
                    "<b>%s · %s</b>" % (tg(task_label(t, titled=True)), tg(t["title"])),
                    "• <code>%s</code> · due %s" % (tg(o.get("repo") or os.path.basename(o.get("cwd") or "") or "?"),
                                                    when(t["due"], ref)),
                    "• %s" % late_words(t, ref),
                    "• Finished: tap /done_%s" % code(t["id"])]
        if len(tasks) > 8:
            out += ["", "<i>… and %d more task(s).</i>" % (len(tasks) - 8)]
        out += ["", "👉 Open a Claude Code conversation to approve <b>Run / Snooze / Drop</b>, "
                    "or report it done from anywhere by code: <code>/done AR…</code> here, "
                    "or \"AR… done\" in any conversation."]
    return "\n".join(out)


def wait_quote(e):
    """The question in a blockquote; a choice box gets one per question, its options numbered below it."""
    if not e.get("choices"):
        return "<blockquote>%s</blockquote>" % tg(e.get("text") or "(question unknown)")
    return "\n".join("<blockquote>%s</blockquote>" % "\n".join(
        [tg(c.get("q") or "(question)") + (" <i>(pick one or more)</i>" if c.get("multi") else "")]
        + ["%d. %s" % (i, tg(o)) for i, o in enumerate(c.get("options") or [], 1)]) for c in e["choices"])


def remind_waiting(e, ref, ahead=0):
    """Reminder n once the wait reaches REMIND_AFTER_MIN[n] minutes (`ahead` minutes early when a message goes
    out anyway, never before PULL_FLOOR_MIN), at least REMIND_GAP_MIN minutes after the previous one (a Mac
    waking from sleep must not fire 3 messages at once)."""
    sent = e.get("reminded") or []
    n = len(sent)
    return not remote_live(e) and n < len(REMIND_AFTER_MIN) and \
        ref - parse_ts(e["since"]) >= dt.timedelta(minutes=max(REMIND_AFTER_MIN[n] - ahead, PULL_FLOOR_MIN)) and \
        (not sent or ref - parse_ts(sent[-1]) >= dt.timedelta(minutes=REMIND_GAP_MIN))


def send(argv, stdin=None):
    try:
        r = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=90)
        return r.returncode == 0, (r.stdout + r.stderr).strip()
    except Exception as e:
        return False, repr(e)


def notify_log(ref, ids, sids, ok, out, via=None):
    if os.path.exists(NOTIFY_LOG) and os.path.getsize(NOTIFY_LOG) > HOOK_LOG_MAX:
        os.replace(NOTIFY_LOG, NOTIFY_LOG + ".1")
    with open(NOTIFY_LOG, "a", encoding="utf-8") as f:
        f.write("%s%s ids=%s sessions=%s ok=%s %s\n" % (
            ref.isoformat(), " via=%s" % via if via else "", ids, [s[:8] for s in sids], ok,
            out[-300:].replace("\n", " | ")))


def wait_payload(e, ref):
    return {"session": e["session"][:8], "code": wait_code(e), "title": conv_name(e), "repo": e.get("repo"), "kind": e.get("kind"),
            "question": e.get("text"), "choices": e.get("choices"), "waited": span_words(ref - parse_ts(e["since"])),
            "nth": len(e.get("reminded") or []) + 1, "of": len(REMIND_AFTER_MIN)}


def notify_routed(tasks, waits, ref, dry_run):
    """Send tasks and waiting conversations that have their own channel (ROUTES), one call per route and kind.
    Returns (tasks left, conversations left for NOTIFY_CMD, ids sent, {session: since} sent, errors)."""
    routes, rest_t, rest_w, jobs = load_routes(), [], [], []

    def put(r, kind, item):
        for job in jobs:
            if job[0] is r and job[1] == kind:
                job[2].append(item)
                return
        jobs.append((r, kind, [item]))

    for t in tasks:
        r = route_of((t.get("origin") or {}).get("cwd"), routes)
        put(r, "tasks", t) if r else rest_t.append(t)
    for e in waits:
        r = route_of(e.get("cwd"), routes, waits=True)
        put(r, "waits", e) if r else rest_w.append(e)
    sent_ids, sent_sids, errors = [], {}, []
    for r, kind, items in jobs:
        if kind == "tasks":
            payload = {"tasks": [{"id": t["id"], "code": code(t["id"]), "title": t["title"], "conversation": task_conv(t),
                                  "due": when(t["due"], ref),
                                  "late": late_words(t, ref)} for t in items]}
            ids, sids = [t["id"] for t in items], {}
        else:
            if not dry_run:
                assign_wait_codes(items[:8])   # the items the message will show
            payload = {"tasks": [], "waits": [wait_payload(e, ref) for e in items]}
            ids, sids = [], {e["session"]: e["since"] for e in items}
        argv = [os.path.expanduser(x) for x in r["cmd"]] + (["--dry-run"] if dry_run else [])
        ok, out = send(argv, json.dumps(payload, ensure_ascii=False))
        if dry_run:
            print("[%s] %s" % (r.get("name") or r["cwd"], out))
            continue
        notify_log(ref, ids, sids, ok, out, via=r.get("name") or r["cwd"])
        if ok:
            sent_ids += ids
            sent_sids.update(sids)
        else:
            errors.append(out[-300:])
    return rest_t, rest_w, sent_ids, sent_sids, errors


def cmd_notify(a):
    ref = now()
    waits, _ = fold_task_waits(waiting_list(ref))   # one conversation stands for each task it asks about
    asked = {e["about_task"] for e in waits if e.get("about_task")}
    with store() as data:   # a task a conversation is asking about is reminded through that conversation
        tasks = [t for t in sorted(data["tasks"], key=lambda t: t["due"]) if needs_notify(t, ref) and t["id"] not in asked]
    routes = load_routes()
    chan = lambda r: r and (r.get("name") or r["cwd"])   # None: the default channel (NOTIFY_CMD)
    going = {chan(route_of((t.get("origin") or {}).get("cwd"), routes)) for t in tasks} | \
            {chan(route_of(e.get("cwd"), routes, waits=True)) for e in waits if remind_waiting(e, ref)}
    if not going:
        return
    waits = [e for e in waits if remind_waiting(e, ref) or
             (chan(route_of(e.get("cwd"), routes, waits=True)) in going and remind_waiting(e, ref, PULL_AHEAD_MIN))]
    tasks, waits, routed_ids, routed_sids, errors = notify_routed(tasks, waits, ref, a.dry_run)
    if not NOTIFY_CMD and not a.dry_run:
        tasks, waits = [], []   # no default channel: what has no route waits for the next session start
    ids = [t["id"] for t in tasks]
    sids = {e["session"]: e["since"] for e in waits}
    ok, out = True, ""
    if tasks or waits:
        if not a.dry_run:
            assign_wait_codes(waits[:8])   # the items the message will show
        msg = tg_message(waits, tasks, ref)
        if a.dry_run:
            print(msg)
            return
        ok, out = send([NOTIFY_CMD, "--html", msg])
        notify_log(ref, ids, sids, ok, out)
    if a.dry_run:
        return
    if not ok:
        ids, sids = [], {}
        errors.append(out[-300:])
    ids += routed_ids
    sids.update(routed_sids)
    if ids:
        with store(write=True) as data:
            for t in data["tasks"]:
                if t["id"] in ids and t["status"] == "pending":
                    t["notified_at"] = ref.isoformat()
                    log_event(t, "notified", session="")
    if sids:
        with wait_store(write=True) as w:
            for s, since in sids.items():
                e = w["sessions"].get(s)
                if e and e["since"] == since:   # not a new wait since
                    e.setdefault("reminded", []).append(ref.isoformat())
    if ids or sids:
        print("Reminded: %s" % " ".join([code(i) for i in ids] + ["session " + s[:8] for s in sids]))
    if errors:
        die("could not send: %s" % " | ".join(errors), status=1)


# ---------- Away mode: answer from Telegram ----------
# `away on` (or /away in the bot): a permission dialog, an AskUserQuestion, or a reply that ends with a question, of any
# conversation on this machine, goes to Telegram with answer buttons, and the hook (PermissionRequest / PreToolUse /
# Stop) waits for the answer. A Stop hook answers by blocking the stop with the user's words as the reason, so
# Claude goes on as if they had typed them. The
# bot that receives the tap or reply runs `answer`, which writes it into the wait; the hook prints it as its
# decision. No answer within AWAY_WAIT_MIN, away mode turned off, or the send failed: the hook prints nothing and
# the terminal asks as usual. Nothing is ever allowed by default. Typing in any conversation turns away mode off.

AWAY = os.path.join(HOME, "away.json")
AWAY_WAIT_MIN = 240   # install.py gives these hooks a timeout a little longer: keep them in step
AWAY_POLL_S = 1
REPLY_TAIL = 1500   # how much of the reply ending in a question the Telegram message shows
TARGET = re.compile(r"#?%s(\d+)(?:\.(\d+))?" % CODE_PREFIX, re.I)   # AR12, or AR12.2: question 2 of AR12


def is_away():
    return os.path.exists(AWAY)


def remote_live(e):
    """An away-mode ask whose hook is still waiting. Esc in the session kills the hook before it can clean up
    (seen 14/12/2026), so the wait keeps its `remote` part: without this check a tap afterwards was taken as an
    answer nobody reads, and the conversation got no reminders until the user typed."""
    r = e.get("remote")
    if not r:
        return False
    try:
        if r.get("pid"):
            os.kill(r["pid"], 0)
    except ProcessLookupError:
        return False
    except OSError:   # alive, owned by someone else
        pass
    return True


def tool_brief(inp):
    for k in ("command", "file_path", "url", "path", "pattern", "plan", "prompt", "query"):
        if inp.get(k):
            return str(inp[k])
    return json.dumps(inp, ensure_ascii=False)


def always_options(suggestions):
    """What the Always allow button applies: Claude Code's own suggestions for this request (the terminal dialog's
    "don't ask again" choices), only the ones that add allow rules or folders. setMode (e.g. accept every edit for
    the session) is left out: far more than the one request the user is looking at."""
    return [x for x in suggestions or [] if isinstance(x, dict) and
            (x.get("type") == "addRules" and x.get("behavior") == "allow" or x.get("type") == "addDirectories")]


def always_words(options):
    where = {"session": "this session", "localSettings": "this project (local)", "projectSettings": "this project",
             "userSettings": "every project"}
    out = []
    for x in options:
        what = ", ".join("%s(%s)" % (r.get("toolName"), r["ruleContent"]) if r.get("ruleContent") else str(r.get("toolName"))
                         for r in x.get("rules") or []) if x["type"] == "addRules" else \
            "folder " + ", ".join(x.get("directories") or [])
        out.append("%s, for %s" % (what, where.get(x.get("destination"), x.get("destination"))))
    return "; ".join(out)


def remote_messages(e):
    """Telegram messages (HTML, inline buttons) of an away-mode ask: one for a permission, one per question.
    Button data is ar:<target>:<pick>; a reply to the message answers with text (the bot finds the target
    as the first AR code of the message)."""
    c, r = code(e["code_id"]), e["remote"]
    head = lambda tag, icon: "%s <b>%s (%s)</b>\n• <code>%s</code>" % (icon, tag, tg(conv_name(e)), tg(e.get("repo") or "?"))
    if r.get("reply"):
        tail = r.get("message") or ""
        text = "\n".join([head(c, "💬") + " · asks you",
                          "<blockquote expandable>%s%s</blockquote>" % ("… " if len(tail) >= REPLY_TAIL else "", tg(tail)),
                          "❓ <b>%s</b>" % tg(e.get("text")),
                          "👉 Reply to this message with your answer: Claude gets it as if you typed it. Or tap Yes / No."])
        return [(text, [[{"text": "✅ Yes", "callback_data": "ar:%s:yes" % c},
                         {"text": "⛔ No", "callback_data": "ar:%s:no" % c}]])]
    if e["kind"] == "permission":
        inp = r["input"]
        text = "\n".join([head(c, "🔐") + " · wants to use <b>%s</b>" % tg(r["tool"])] +
                         (["• %s" % tg(inp["description"])] if inp.get("description") else []) +
                         ["<pre>%s</pre>" % tg(tool_brief(inp)[:1500])] +
                         (["• ♾ Always allow also allows from now on: %s" % tg(always_words(r["always"]))] if r.get("always") else []) +
                         ["👉 Allow or Deny, or reply to this message with what to do instead "
                          "(that denies it and passes your words on)."])
        buttons = [[{"text": "✅ Allow", "callback_data": "ar:%s:allow" % c},
                    {"text": "⛔ Deny", "callback_data": "ar:%s:deny" % c}]]
        if r.get("always"):
            buttons.append([{"text": "♾ Always allow", "callback_data": "ar:%s:always" % c}])
        return [(text, buttons)]
    qs, out = r["input"]["questions"], []
    for i, q in enumerate(qs):
        tag = c if len(qs) == 1 else "%s.%d" % (c, i + 1)
        opts = q.get("options") or []
        lines = [head(tag, "❓") + " · asks you" + (" (question %d of %d)" % (i + 1, len(qs)) if len(qs) > 1 else ""),
                 "", "<b>%s</b>" % tg(q.get("question"))]
        lines += ["%d. <b>%s</b>%s" % (j + 1, tg(o.get("label")), " — " + tg(o["description"]) if o.get("description") else "")
                  for j, o in enumerate(opts)]
        lines += ["", "👉 Tap an answer, or reply to this message with your own%s." % (
            " (several: their numbers, e.g. 1,3)" if q.get("multiSelect") else "")]
        out.append(("\n".join(lines), [[{"text": ("%d. %s" % (j + 1, o.get("label")))[:60],
                                          "callback_data": "ar:%s:%d" % (tag, j + 1)}] for j, o in enumerate(opts)]))
    return out


def remote_decision(e):
    """The hook output once the user has answered everything on Telegram, else None."""
    r = e.get("remote") or {}
    if r.get("reply"):
        return r.get("answer") and {"decision": "block", "reason": "The user is away and answered your question from "
                                                                     "their phone: " + r["answer"]}
    if e.get("kind") == "permission":
        return r.get("answer") and {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": r["answer"]}}
    qs, got = r["input"]["questions"], r.get("answers") or {}
    if all(str(i) in got for i in range(len(qs))):
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                       "updatedInput": dict(r["input"], answers={q["question"]: got[str(i)]
                                                                                 for i, q in enumerate(qs)})}}
    return None


def wait_answer(sid, n):
    end = time.monotonic() + AWAY_WAIT_MIN * 60
    while time.monotonic() < end and is_away():
        with wait_store() as w:
            e = w["sessions"].get(sid)
        if not e or e.get("code_id") != n or not e.get("remote"):
            return None   # a newer ask of this session took over, or the wait was cleared
        decision = remote_decision(e)
        if decision:
            return decision
        time.sleep(AWAY_POLL_S)
    return None


def ask_remote(sid, entry):
    assign_wait_codes([entry])   # a new code: never answered by a button on an older message
    n = entry.get("code_id")
    sent = bool(n and NOTIFY_CMD)
    for text, buttons in remote_messages(entry) if sent else []:
        ok, out = send([NOTIFY_CMD, "--html", text, "--buttons", json.dumps(buttons, ensure_ascii=False)])
        notify_log(now(), [n], [sid], ok, out, via="away")
        if not ok:
            sent = False
            break
    decision = sent and wait_answer(sid, n)
    with wait_store(write=True) as w:
        e = w["sessions"].get(sid)
        if e and e.get("code_id") == n:
            if decision:
                del w["sessions"][sid]   # answered: the conversation goes on
            else:
                e.pop("remote", None)    # the terminal asks now: an ordinary wait from here on
    hook_log("away session=%s %s %s" % (sid[:8], code(n) if n else "-", "answered on Telegram" if decision else "left to the terminal"))
    if decision:
        print(json.dumps(decision, ensure_ascii=False))


def cmd_answer(a):
    """The user's answer to an away-mode ask; the Telegram bot runs it for a button or a reply.
    Exit 3: this code takes no answer (already answered, timed out, closed, or not an away-mode ask)."""
    m = TARGET.fullmatch(a.target.strip()) or die("invalid code %r: AR12, or AR12.2 for question 2" % a.target)
    n, qi = int(m.group(1)), int(m.group(2) or 1) - 1
    text = (a.text or "").strip()
    with wait_store(write=True) as w:
        sid = waiting_by_code(w, n)
        e = w["sessions"][sid] if sid else {}
        r = remote_live(e) and e["remote"]
        here = wait_label(dict(e, code_id=n)) if e else code(n)
        if not r:
            die("%s is not waiting for an answer from Telegram (already answered, timed out or closed): "
                "answer it in its terminal" % here, status=3)
        if r.get("reply"):
            said = text or {"yes": "Yes.", "no": "No."}.get(a.pick or "")
            if not said:
                die("%s takes a text reply, or yes / no" % here)
            r["answer"] = said
        elif e["kind"] == "permission":
            if text:
                r["answer"], said = {"behavior": "deny", "message": "The user answered from Telegram instead of "
                                                                    "allowing this: " + text}, "denied, your reply passed on"
            elif a.pick in ("allow", "deny"):
                r["answer"] = {"behavior": "allow"} if a.pick == "allow" else \
                    {"behavior": "deny", "message": "The user denied this from Telegram."}
                said = {"allow": "allowed", "deny": "denied"}[a.pick]
            elif a.pick == "always" and r.get("always"):
                r["answer"] = {"behavior": "allow", "updatedPermissions": r["always"]}
                said = "allowed, and from now on: " + always_words(r["always"])
            else:
                die("%s asks for permission: allow%s or deny, or a text reply" % (here, ", always" if r.get("always") else ""))
        else:
            qs = r["input"]["questions"]
            if not 0 <= qi < len(qs):
                die("%s has %d question(s)" % (here, len(qs)))
            q, labels = qs[qi], [o.get("label", "") for o in qs[qi].get("options") or []]
            picks = a.pick or (text if re.fullmatch(r"\d+(\s*,\s*\d+)*", text) else None)
            if picks:
                nums = [int(x) for x in re.findall(r"\d+", picks)]
                if not nums or not all(1 <= k <= len(labels) for k in nums) or (len(nums) > 1 and not q.get("multiSelect")):
                    die("pick %s from 1 to %d" % ("numbers" if q.get("multiSelect") else "one number", len(labels)))
                said = ", ".join(labels[k - 1] for k in nums)
            elif text:
                said = text
            else:
                die("empty answer")
            r.setdefault("answers", {})[str(qi)] = said
            left = sum(str(i) not in r["answers"] for i in range(len(qs)))
            said += " · %d more question(s) to answer" % left if left else ""
        hook_log("answer %s session=%s: %s" % (a.target.upper(), sid[:8], said[:80]))
    print("%s (%s): %s" % (a.target.strip().upper().lstrip("#"), conv_name(e), said))


def cmd_away(a):
    if a.state == "on":
        if not NOTIFY_CMD:
            die("away mode sends questions through the notify command: set one first (install.sh setup --notify-cmd <script>)")
        os.makedirs(HOME, exist_ok=True)
        save_json(AWAY, {"since": now().isoformat()})
        print("Away mode on: permission prompts and multiple-choice questions of every conversation on this machine "
              "go to Telegram with answer buttons. Unanswered after %dh, the terminal asks as usual. Typing in any "
              "conversation turns it off." % (AWAY_WAIT_MIN // 60))
    elif a.state == "off":
        was = is_away()
        with contextlib.suppress(FileNotFoundError):
            os.remove(AWAY)
        print("Away mode off: questions are asked in the terminal again." if was else "Away mode was already off.")
    else:
        since = load_json(AWAY, {}).get("since") if is_away() else None
        print("Away mode is on (since %s)." % when(since) if since else "Away mode is off.")


# ---------- SessionStart hook ----------

def hook_log(msg):
    with contextlib.suppress(Exception):
        os.makedirs(HOME, exist_ok=True)
        if os.path.exists(HOOK_LOG) and os.path.getsize(HOOK_LOG) > HOOK_LOG_MAX:
            os.replace(HOOK_LOG, HOOK_LOG + ".1")
        with open(HOOK_LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (now().isoformat(), msg))


def offered_elsewhere(t, sid, ref):
    for s, at in (t.get("offers") or {}).items():
        if s != sid and ref - parse_ts(at) < dt.timedelta(minutes=OFFER_QUIET_MIN):
            return s, at
    return None


# User 16/12/2026: a conversation whose own work is not finished never mentions other ARs; the push message reminds
# the user meanwhile. The notice used to open the first reply ("At the START of your first reply"), in the middle of
# work the user had just asked for.
FOCUS_FIRST = ("[agent-reminder] Focus on this conversation's own work first: while the user's request is unfinished do not "
               "mention, check or ask about the items below, not at the start of a reply, not in the middle of the work "
               "(a push message reminds the user of them when push is set up). They come up only in a reply that finishes "
               "the user's request and does not stop to ask the user anything; a reply that ends with a question to the "
               "user is not finished. Exception: the user's own message is about them (asks what is waiting, says "
               "\"AR7 done\").")


def hook_text(fresh, recent, upcoming, waits, ref):
    rows = [FOCUS_FIRST] if waits or fresh else []
    if waits:
        rows.append("[agent-reminder] Other conversations stopped and are waiting for the user's decision (%d):" % len(waits))
        rows += ["- " + wait_line(e, ref) for e in waits[:5]]
        rows.append("At the END of the first reply that finishes the user's request, once only: run `/usr/bin/python3 {0} "
                    "waiting` (the list above may be old) and add one last line, `Other conversations waiting for you:` "
                    "(in the user's language, e.g. `Cuộc khác đang chờ bạn:`), then each conversation it still lists as "
                    "`AR12 (conversation name)` and what it asks, in a few words. None left: write nothing about them. "
                    "Do not copy the whole question and do not end the line with a question mark: it is a notice, not a "
                    "question of this session (the hook will not track that line as a waiting question). "
                    "User says \"AR… done\": `/usr/bin/python3 {0} done AR… --result \"<user's words>\"`; \"stop reminding AR…\": "
                    "`/usr/bin/python3 {0} waiting --clear AR…` (a code tagged \"(task)\" means the task stays open, only the "
                    "conversation's reminder stops).".format(SCRIPT))
    if not (fresh or recent):
        return "\n".join(rows)
    if fresh:
        rows.append("[agent-reminder] Follow-up tasks due (%d):" % len(fresh))
        rows += ["- " + line(t, ref) for t in fresh]
    if recent:
        rows.append("[agent-reminder] Already being asked about in another session (do not ask again here): %s."
                    % ", ".join(task_label(t) for t in recent))
    if upcoming:
        rows.append("Coming up: %s." % "; ".join("%s %s" % (task_label(t), when(t["due"], ref)) for t in upcoming[:3]))
    if fresh:
        ids = " ".join(code(t["id"]) for t in fresh)
        rows += [
            "Only once the user's request is finished (skill `agent-reminder`, section \"Session start\"), never before:",
            "1. Call the Agent with subagent_type \"agent-reminder-manager\", prompt: \"Review follow-up tasks: %s\"." % ids,
            "   If there is no such agent: run `/usr/bin/python3 %s show %s` yourself and check as the agent would." % (SCRIPT, ids),
            "   A task the digest reports as done or dropped meanwhile: leave it out.",
            "2. Ask for approval with AskUserQuestion, one question per task (at most 4): "
            "Run in a new tab / Snooze until <time> / Drop. Do not run any task before it is approved.",
            "Write each code to the user as listed above, `AR7 (conversation name)`, never a bare AR7.",
            "Run = `/usr/bin/python3 %s open AR7` right away: a new tab runs the task, never this conversation." % SCRIPT,
            "When the user reports a code as done (\"AR7 done\", even a task not listed above): "
            "`/usr/bin/python3 %s done AR7 --result \"<user's words>\"`." % SCRIPT,
        ]
    else:
        rows.append("No need to tell the user; if the user asks about follow-up tasks, use the skill `agent-reminder`.")
    return "\n".join(rows)


def cmd_hook(a):
    try:
        raw = sys.stdin.read() if not sys.stdin.isatty() else ""
        data_in = json.loads(raw) if raw.strip() else {}
    except Exception:
        data_in = {}
    sid = data_in.get("session_id") or session_id()
    source = data_in.get("source", "")
    info = "session=%s source=%s ep=%s attended=%s keys=%s" % (
        sid[:8], source, os.environ.get("CLAUDE_CODE_ENTRYPOINT", ""),
        os.environ.get("CLAUDE_CODE_SESSION_ATTENDED", ""), ",".join(sorted(data_in)))
    if os.environ.get("AGENT_REMINDER_OFF") == "1":
        return hook_log(info + " skip=off")
    if not attended():
        return hook_log(info + " skip=non-interactive")
    if source not in ("", "startup", "clear"):
        return hook_log(info + " skip=source")
    ref = now()
    waits, _ = fold_task_waits(waiting_list(ref, exclude=sid))
    asked = {e["about_task"] for e in waits if e.get("about_task")}   # another conversation is asking about it
    with store(write=True) as data:
        due = due_list(data, ref)
        fresh = [t for t in due if t["id"] not in asked and not offered_elsewhere(t, sid, ref)]
        recent = [t for t in due if t not in fresh and t["id"] not in asked]   # asked: its wait line says it
        upcoming = [t for t in open_list(data) if t["status"] == "pending" and parse_ts(t["due"]) > ref]
        for t in fresh:
            offers = t.setdefault("offers", {})
            offers[sid] = ref.isoformat()
            for s in sorted(offers, key=offers.get)[:-5]:
                del offers[s]
            log_event(t, "offered", session=sid)
    assign_wait_codes(waits[:5])   # the lines hook_text will show
    hook_log("%s due=%d fresh=%d recent=%d waiting=%d" % (info, len(due), len(fresh), len(recent), len(waits)))
    if waits:   # listed once: the reply that finishes the work uses it up (RELAY_USED)
        with wait_store(write=True) as w:
            w.setdefault("relays", {})[sid] = {"since": ref.isoformat(), "state": "told"}
    if not due and not waits:
        return
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                             "additionalContext": hook_text(fresh, recent, upcoming, waits, ref)}},
                     ensure_ascii=False))


# ---------- main ----------

def main(argv=None):
    p = argparse.ArgumentParser(prog="reminder.py", description="agent-reminder: follow-up tasks and conversations waiting for the user, for Claude Code sessions.")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("add", help="record a follow-up task", formatter_class=argparse.RawDescriptionHelpFormatter,
                       epilog="Another session runs it later and remembers nothing: --context says what was done and\n"
                              "where (absolute repo path, branch, commit, file:line, ids, env); --run says what to do and\n"
                              "what counts as pass / fail. No tokens, passwords or personal data. Check the due time it\n"
                              "prints against what the user said, then tell the user one line with the AR code and due.\n"
                              "Full guide: SKILL.md next to scripts/, section 1.")
    s.add_argument("--title", required=True)
    s.add_argument("--due", required=True, help="+2h | 15:30 | 15h | mai 9h | chieu | 2026-12-12 09:00")
    s.add_argument("--run", required=True, help="what to do once approved, and what counts as pass / fail")
    s.add_argument("--context", help="what was done and where (repo, branch, commit, file, object id, env)")
    s.add_argument("--precheck", help="quick read-only check that the task is ready to run")
    s.add_argument("--skill", help="skill to load when running")
    s.add_argument("--cwd", help="root directory of the task (default: current directory)")
    s.set_defaults(fn=cmd_add)

    s = sub.add_parser("list", help="open tasks (pending / running)")
    s.add_argument("--all", action="store_true")
    s.add_argument("--done", action="store_true", help="recently done / cancelled tasks")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_list)

    s = sub.add_parser("due", help="tasks that are due")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_due)

    s = sub.add_parser("show", help="details (no code: the due tasks)")
    s.add_argument("ids", nargs="*")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_show)

    s = sub.add_parser("open", help="open a new tab that runs the task (after the user approves)")
    s.add_argument("id")
    s.add_argument("--via", choices=VIA, default="auto",
                   help="auto: the Claude Code VS Code extension, else tmux, iTerm2, Terminal or WezTerm")
    s.add_argument("--dry-run", action="store_true", help="print what would open, open nothing")
    s.set_defaults(fn=cmd_open)

    s = sub.add_parser("claim", help="take a task to run (after the user approves)")
    s.add_argument("id")
    s.set_defaults(fn=cmd_claim)

    s = sub.add_parser("done", help="close as done with a result (a waiting conversation: stop reminding)")
    s.add_argument("id")
    s.add_argument("--result", "--note", dest="result", required=True)   # --note: what cancel / snooze take
    s.set_defaults(fn=cmd_done)

    s = sub.add_parser("snooze", help="postpone to a new due time")
    s.add_argument("id")
    s.add_argument("--due", required=True)
    s.add_argument("--note")
    s.set_defaults(fn=cmd_snooze)

    s = sub.add_parser("cancel", help="cancel a task (a waiting conversation: stop reminding)")
    s.add_argument("id")
    s.add_argument("--note", "--result", dest="note")
    s.set_defaults(fn=cmd_cancel)

    s = sub.add_parser("release", help="running → back to pending")
    s.add_argument("id")
    s.add_argument("--note")
    s.set_defaults(fn=cmd_release)

    s = sub.add_parser("note", help="record a precheck result")
    s.add_argument("id")
    s.add_argument("text", nargs="+")
    s.set_defaults(fn=cmd_note)

    s = sub.add_parser("edit", help="edit a task")
    s.add_argument("id")
    for key in ("title", "context", "precheck", "run", "skill", "due"):
        s.add_argument("--" + key)
    s.set_defaults(fn=cmd_edit)

    sub.add_parser("hook", help="SessionStart hook (reads JSON on stdin)").set_defaults(fn=cmd_hook)
    sub.add_parser("where", help="print the store path").set_defaults(fn=cmd_where)

    s = sub.add_parser("notify", help="Telegram reminders for due tasks and waiting conversations (run by launchd)")
    s.add_argument("--dry-run", action="store_true", help="print the messages, send nothing, mark nothing")
    s.set_defaults(fn=cmd_notify)

    s = sub.add_parser("waiting", help="conversations waiting for the user")
    s.add_argument("--clear", metavar="ARn|SESSION|all", help="stop reminding: AR code, session id prefix, or all")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_waiting)

    sub.add_parser("track", help="hook for Stop / UserPromptSubmit / SessionEnd / AskUserQuestion / Notification / "
                                 "PermissionRequest").set_defaults(fn=cmd_track)

    s = sub.add_parser("away", help="away mode: permission prompts and questions go to Telegram to be answered there")
    s.add_argument("state", nargs="?", choices=["on", "off", "status"], default="status")
    s.set_defaults(fn=cmd_away)

    s = sub.add_parser("answer", help="answer an away-mode ask (run by the Telegram bot)")
    s.add_argument("target", help="AR12, or AR12.2 for question 2")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--pick", help="allow | always | deny | option number | yes | no")
    g.add_argument("--text", help="a typed answer (permission: deny and pass the words on)")
    s.set_defaults(fn=cmd_answer)

    a = p.parse_args(argv)
    if a.fn in (cmd_hook, cmd_track):
        try:
            a.fn(a)
        except Exception as e:  # a hook never blocks the session
            hook_log("%s error %r" % (a.cmd, e))
        return
    a.fn(a)


if __name__ == "__main__":
    main()
