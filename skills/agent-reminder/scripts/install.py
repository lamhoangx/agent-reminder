#!/usr/bin/env python3
"""Install / remove the agent-reminder skill in Claude Code on this Mac. Run it through install.sh at the repo root.

  setup        symlink skill + agent, add 8 hooks to settings.json, add the rule block to CLAUDE.md
  setup --telegram
               push reminders to Telegram and take answers from it: examples/telegram.py is the notify command and a
               second launchd job keeps `telegram.py serve` running. Needs ~/.claude-agent-reminder/telegram.env.
  setup --notify-cmd SCRIPT
               push reminders through your own SCRIPT instead: a launchd job (every 5 min) calls it as
               `SCRIPT --html "<message>"`, exit 0 = sent. Kept in the store: a later plain `setup` keeps it.
  setup --no-telegram
               stop pushing: forget the notify command, stop both launchd jobs (reminders then show at session start only)
  uninstall    remove exactly the above; keep the task store (~/.claude-agent-reminder)
  status       show what is installed
  log [N]      last N lines of the push reminder logs (default 20)
  update       pull the latest version from GitHub (fast-forward only), then run setup again if installed
  update --check
               only show whether new commits are waiting, change nothing

Claude Code config dir: $CLAUDE_CONFIG_DIR, else ~/.claude. `setup` is idempotent: run it again any time.
Standard library only, runs on /usr/bin/python3 (3.9). Messages for the user are in English.
"""
import json
import os
import plistlib
import shlex
import subprocess
import sys
import time

NAME = "agent-reminder"
SKILL_SRC = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))  # <repo>/skills/agent-reminder
REPO = os.path.dirname(os.path.dirname(SKILL_SRC))
AGENT_FILE = NAME + "-manager.md"
AGENT_SRC = os.path.join(REPO, "agents", AGENT_FILE)
CODEX_SKILL_SRC = os.path.join(REPO, "codex", "agent-reminder")
PY = "/usr/bin/python3"
MARK = "/skills/%s/scripts/reminder.py" % NAME  # a hook whose command contains this belongs to this skill
LABEL = "local.%s-notify" % NAME
PLIST = os.path.expanduser("~/Library/LaunchAgents/%s.plist" % LABEL)
SERVE_LABEL = "local.%s-telegram" % NAME   # keeps examples/telegram.py serve running (setup --telegram)
SERVE_PLIST = os.path.expanduser("~/Library/LaunchAgents/%s.plist" % SERVE_LABEL)
TELEGRAM = os.path.join(REPO, "examples", "telegram.py")
STORE = os.path.expanduser(os.environ.get("AGENT_REMINDER_HOME", "~/.claude-agent-reminder"))
CONFIG = os.path.join(STORE, "config.json")  # {"notify_cmd": push script, "script": installed reminder.py, "task_approval": "phone"}
BACKUP_SUFFIX = ".bak-" + NAME

AWAY_TIMEOUT = 240 * 60 + 120   # away mode waits up to reminder.py AWAY_WAIT_MIN for the Telegram answer;
                                # these hooks return at once when away mode is off

HOOKS = [  # (event, matcher, reminder.py subcommand, timeout in seconds)
    ("SessionStart", "startup|clear", "hook", 10),
    ("Stop", None, "track", AWAY_TIMEOUT),   # in away mode a question at the end of a reply waits for the answer
    ("UserPromptSubmit", None, "track", 5),
    ("SessionEnd", None, "track", 5),
    ("PreToolUse", "AskUserQuestion", "track", AWAY_TIMEOUT),
    ("PostToolUse", "AskUserQuestion", "track", 5),
    ("Notification", "permission_prompt|elicitation_dialog", "track", 5),
    ("PermissionRequest", None, "track", AWAY_TIMEOUT),   # returns at once unless away mode is on
]

# The start marker is matched by prefix, so blocks written by older versions (other marker text) are still found.
BLOCK_START_PREFIX = "<!-- agent-reminder:start"
BLOCK_START = BLOCK_START_PREFIX + " (written by install.sh setup, removed by uninstall) -->"
BLOCK_END = "<!-- agent-reminder:end -->"
BLOCK = BLOCK_START + """
# Agent reminders (skill agent-reminder)
- Work whose tests pass, or that you checked in another way just now, is done: do not record a task to check it again later. What can be checked now, check now. Record a follow-up task with the `agent-reminder` skill only when the user asks for one, or when the result does not exist yet and matters: live numbers the user decides on, a production rollout or published content no test covers, a step that waits for someone else. Then tell the user in one line with the task code and its conversation name as the CLI prints it, `AR7 (name)`, and the due time. Never write a bare AR code to the user.
- When the user says "check back this afternoon", "remind me tomorrow", "remember to verify": use `agent-reminder`, not `schedule` (cloud agent), unless the user explicitly wants a cloud agent to run it.
- When the session-start context has an `[agent-reminder]` line: follow it, but only after this conversation's own work is done; until then do not mention other AR codes at all (the `agent-reminder-manager` agent reviews, the user approves, only then run).
- When what an open AR asks for has already been done in full and a read-only check you just ran proves it (it asks to push a commit, and that commit is on the remote): once this conversation's own work is done, close it yourself with `reminder.py done AR… --result "<the proof>"`, without asking, and tell the user in one line. It stays open when the user still has to choose or approve something, or when only a part is done.
- When you stop to wait for the user's decision (choose an approach, approve a push / rollout, answer a question): end with one clear question that has a `?`, so the hook recognizes it and can remind the user (on their phone, if push is set up) if they forget.
""" + BLOCK_END


def config_dir():
    return os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude")


# ---------- settings.json ----------

def is_ours(hook):
    return MARK in (hook.get("command") or "")


def remove_hooks(settings):
    """Drop every hook of this skill; keep all other hooks, including ones sharing a matcher group with ours."""
    hooks = settings.get("hooks") or {}
    for event in list(hooks):
        groups = []
        for g in hooks[event]:
            kept = [h for h in g.get("hooks", []) if not is_ours(h)]
            if kept:
                groups.append(dict(g, hooks=kept))
            elif not g.get("hooks"):
                groups.append(g)
        if groups:
            hooks[event] = groups
        else:
            del hooks[event]
    if "hooks" in settings and not hooks:
        del settings["hooks"]
    return settings


def add_hooks(settings, script):
    remove_hooks(settings)
    hooks = settings.setdefault("hooks", {})
    for event, matcher, sub, timeout in HOOKS:
        g = {"hooks": [{"type": "command", "command": "%s %s %s" % (PY, shlex.quote(script), sub), "timeout": timeout}]}
        if matcher:
            g = dict(matcher=matcher, **g)
        hooks.setdefault(event, []).append(g)
    return settings


def count_hooks(settings):
    return sum(is_ours(h) for gs in (settings.get("hooks") or {}).values() for g in gs for h in g.get("hooks", []))


def read_json(path):
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def read_text(path):
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8") as f:
        return f.read()


def write_text(path, text, backup=False):
    """Write through to the real file: settings.json or CLAUDE.md may be a symlink, which must stay one."""
    real = os.path.realpath(path)
    if backup and os.path.exists(real):
        with open(real, encoding="utf-8") as f, open(real + BACKUP_SUFFIX, "w", encoding="utf-8") as b:
            b.write(f.read())
    tmp = real + ".tmp-" + NAME
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, real)


def write_settings(path, settings):
    write_text(path, json.dumps(settings, ensure_ascii=False, indent=2) + "\n", backup=True)


# ---------- CLAUDE.md ----------

def has_block(text):
    return BLOCK_START_PREFIX in text


def strip_block(text):
    i = text.find(BLOCK_START_PREFIX)
    j = text.find(BLOCK_END, i) if i >= 0 else -1
    if j < 0:
        return text
    rest = (text[:i].rstrip("\n") + "\n\n" + text[j + len(BLOCK_END):].lstrip("\n")).strip("\n")
    return rest + "\n" if rest else ""


def add_block(text):
    base = strip_block(text).rstrip("\n")
    return (base + "\n\n" if base else "") + BLOCK + "\n"


# ---------- symlinks ----------

def link(src, dst):
    if os.path.islink(dst):
        if os.path.realpath(dst) == os.path.realpath(src):
            return "already linked"
        os.unlink(dst)
    elif os.path.exists(dst):
        raise SystemExit("%s already exists and is not a symlink: rename or remove it, then run again." % dst)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.symlink(src, dst)
    return "created"


def unlink(src, dst):
    """Remove dst only when it is our symlink."""
    if os.path.islink(dst) and os.path.realpath(dst) == os.path.realpath(src):
        os.unlink(dst)


def linked(src, dst):
    return os.path.islink(dst) and os.path.realpath(dst) == os.path.realpath(src)


# ---------- launchd ----------

def launchctl(*args):
    try:
        return subprocess.run(["launchctl"] + list(args), capture_output=True).returncode == 0
    except OSError:   # no launchctl (not macOS): there is no job to manage
        return False


def service(label):
    return "gui/%d/%s" % (os.getuid(), label)


def job_start(label, plist, args, log, **when):
    """(Re)load a launchd job; `when`: StartInterval=300, or KeepAlive=True."""
    os.makedirs(STORE, exist_ok=True)
    os.makedirs(os.path.dirname(plist), exist_ok=True)
    env = {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "LANG": "en_US.UTF-8"}
    if "AGENT_REMINDER_HOME" in os.environ:
        env["AGENT_REMINDER_HOME"] = STORE
    log = os.path.join(STORE, log)
    with open(plist, "wb") as f:
        plistlib.dump(dict({"Label": label, "ProgramArguments": args, "RunAtLoad": True, "StandardOutPath": log,
                            "StandardErrorPath": log, "EnvironmentVariables": env}, **when), f)
    launchctl("bootout", service(label))
    for _ in range(5):  # bootstrap right after bootout can fail while the old job is still going away
        if launchctl("bootstrap", "gui/%d" % os.getuid(), plist):
            break
        time.sleep(2)
    return launchctl("print", service(label))


def job_stop(label, plist):
    launchctl("bootout", service(label))
    if os.path.exists(plist):
        os.remove(plist)


def launchd_loaded():
    return launchctl("print", service(LABEL))


def launchd_start(script):
    return job_start(LABEL, PLIST, [PY, script, "notify"], "notify-launchd.log", StartInterval=300)


def launchd_stop():
    job_stop(LABEL, PLIST)


def serve_loaded():
    return launchctl("print", service(SERVE_LABEL))


def serve_start():
    return job_start(SERVE_LABEL, SERVE_PLIST, [PY, TELEGRAM, "serve"], "telegram-serve.log", KeepAlive=True,
                     ThrottleInterval=30)


def serve_stop():
    job_stop(SERVE_LABEL, SERVE_PLIST)


# ---------- commands ----------

def paths():
    cfg = config_dir()
    skill = os.path.join(cfg, "skills", NAME)
    return {"cfg": cfg, "skill": skill, "agent": os.path.join(cfg, "agents", AGENT_FILE),
            "settings": os.path.join(cfg, "settings.json"), "claude_md": os.path.join(cfg, "CLAUDE.md"),
            "script": os.path.join(skill, "scripts", "reminder.py")}


def read_config():
    cfg = read_json(CONFIG)
    return cfg if isinstance(cfg, dict) else {}


def write_config(cfg):
    os.makedirs(STORE, exist_ok=True)
    write_text(CONFIG, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")


def cmd_setup(notify_cmd=None, no_notify=False, telegram=False):
    p = paths()
    print("Claude Code config: %s" % p["cfg"])
    print("Skill:  %s (%s)" % (p["skill"], link(SKILL_SRC, p["skill"])))
    print("Agent:  %s (%s)" % (p["agent"], link(AGENT_SRC, p["agent"])))
    settings = add_hooks(read_json(p["settings"]), p["script"])
    write_settings(p["settings"], settings)
    print("Hooks:  %d hooks in %s (previous file: settings.json%s)" % (count_hooks(settings), p["settings"], BACKUP_SUFFIX))
    write_text(p["claude_md"], add_block(read_text(p["claude_md"])))
    print("Rules:  agent-reminder block in %s" % p["claude_md"])
    cfg = read_config()
    if no_notify or notify_cmd:
        cfg.pop("notify_cmd", None)
        cfg.pop("telegram_serve", None)
    if no_notify:
        cfg.pop("task_approval", None)   # no push, nothing to approve on a phone (your own command: set it in config.json)
    if notify_cmd:
        cfg["notify_cmd"] = notify_cmd
    if telegram:
        cfg.update(notify_cmd=TELEGRAM, telegram_serve=True,   # its serve answers Run / Snooze / Drop
                   task_approval="auto" if cfg.get("task_approval") == "auto" else "phone")
    cfg["script"] = p["script"]   # lets a bot find reminder.py (for /done AR7) without knowing the config dir
    write_config(cfg)
    cmd = cfg.get("notify_cmd")
    if cmd:
        print("Push:   launchd %s %s" % (LABEL, "running, every 5 minutes" if launchd_start(p["script"]) else "✗ COULD NOT START"))
        print("Notify: %s%s" % (cmd, "" if os.access(cmd, os.X_OK) else "  ✗ not executable (chmod +x?)"))
    else:
        launchd_stop()
        print("Push:   no notify command: reminders show only at the start of a new session (turn push on: setup --telegram)")
    if cfg.get("telegram_serve"):
        print("Answers: launchd %s %s" % (SERVE_LABEL, "keeps telegram.py serve running" if serve_start() else "✗ COULD NOT START"))
    else:
        serve_stop()
    print("Done. Restart Claude Code sessions that are already open to pick up the hooks.")


def cmd_uninstall():
    p = paths()
    settings = read_json(p["settings"])
    if count_hooks(settings):
        write_settings(p["settings"], remove_hooks(settings))
    md = read_text(p["claude_md"])
    if has_block(md):
        write_text(p["claude_md"], strip_block(md))
    unlink(SKILL_SRC, p["skill"])
    unlink(AGENT_SRC, p["agent"])
    launchd_stop()
    serve_stop()
    print("Removed hooks, rule block, symlinks and launchd jobs. The task store is kept at %s (delete it by hand if you do not need it)." % STORE)


def cmd_status():
    p = paths()
    mark = lambda ok: "✓" if ok else "✗"
    n = count_hooks(read_json(p["settings"]))
    print("%s skill   %s" % (mark(linked(SKILL_SRC, p["skill"])), p["skill"]))
    print("%s agent   %s" % (mark(linked(AGENT_SRC, p["agent"])), p["agent"]))
    print("%s hooks   %d / %d in %s" % (mark(n == len(HOOKS)), n, len(HOOKS), p["settings"]))
    print("%s rules   %s" % (mark(has_block(read_text(p["claude_md"]))), p["claude_md"]))
    cmd = read_config().get("notify_cmd")
    if cmd:
        print("%s push    %s (launchd %s)" % (mark(os.access(cmd, os.X_OK) and launchd_loaded()), cmd, LABEL))
    else:
        print("- push     not configured (setup --notify-cmd <script>): reminders show only at the start of a new session%s"
              % ("; ✗ launchd job is still running, remove it with setup --no-telegram" if launchd_loaded() else ""))
    if read_config().get("telegram_serve"):
        print("%s answers telegram.py serve (launchd %s)" % (mark(serve_loaded()), SERVE_LABEL))
    print("  store   %s" % STORE)


def cmd_log(n):
    for name in ("notify.log", "notify-launchd.log", "telegram-serve.log"):
        f = os.path.join(STORE, name)
        if os.path.exists(f):
            print("== %s" % f)
            with open(f, encoding="utf-8", errors="replace") as fh:
                print("".join(fh.readlines()[-n:]), end="")


# ---------- update from GitHub ----------

def git(*args):
    """git in this repository: (ok, stdout stripped). A missing git counts as a failure."""
    try:
        r = subprocess.run(["git", "-C", REPO] + list(args), capture_output=True, text=True)
    except OSError as e:
        return False, str(e)
    return r.returncode == 0, (r.stdout if r.returncode == 0 else r.stderr).strip()


def rerun_setup():
    """The pulled install.py may differ from the one running: run it in a new process."""
    return subprocess.run([PY, os.path.join(SKILL_SRC, "scripts", "install.py"), "setup"]).returncode


def cmd_update(check_only=False):
    if not os.path.exists(os.path.join(REPO, ".git")):
        print("%s is not a git clone: install with `git clone`, then run ./install.sh setup." % REPO)
        return 2
    ok, upstream = git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if not ok:
        print("No upstream branch to update from (%s). Set one: git branch --set-upstream-to=origin/main" % upstream)
        return 2
    ok, out = git("fetch", "--quiet")
    if not ok:
        print("git fetch failed: %s" % out)
        return 1
    behind = int(git("rev-list", "--count", "HEAD..@{u}")[1] or 0)
    ahead = int(git("rev-list", "--count", "@{u}..HEAD")[1] or 0)
    old = git("rev-parse", "--short", "HEAD")[1]
    if not behind:
        print("Already up to date (%s, %s)." % (old, upstream))
        return 0
    print("%d new commit(s) on %s:" % (behind, upstream))
    print(git("log", "--oneline", "--max-count=20", "HEAD..@{u}")[1])
    if check_only:
        print("Run ./install.sh update to install them.")
        return 0
    dirty = git("status", "--porcelain", "--untracked-files=no")[1]
    if dirty:
        print("Not updated: local changes in tracked files. Commit or stash them first:\n%s" % dirty)
        return 1
    if ahead:
        print("Not updated: %d local commit(s) are not on %s, a fast-forward is impossible. Merge or rebase by hand."
              % (ahead, upstream))
        return 1
    ok, out = git("merge", "--ff-only", "--quiet", "@{u}")
    if not ok:
        print("git merge --ff-only failed: %s" % out)
        return 1
    print("Updated %s → %s." % (old, git("rev-parse", "--short", "HEAD")[1]))
    if not linked(SKILL_SRC, paths()["skill"]):
        print("The skill is not installed from this folder: run ./install.sh setup to install it.")
        return 0
    print("Running setup again with the new version:")
    return rerun_setup()


def main(argv):
    cmd = argv[0] if argv else ""
    args = argv[1:]
    if args == ["--codex"] and cmd in ("setup", "uninstall", "status"):
        dst = os.path.join(os.path.expanduser(os.environ.get("CODEX_HOME") or "~/.codex"), "skills", NAME)
        if cmd == "setup":
            print("Codex skill: %s (%s)" % (dst, link(CODEX_SKILL_SRC, dst)))
            print("Start a new Codex session to discover the skill. No Codex hooks were installed.")
        elif cmd == "uninstall":
            unlink(CODEX_SKILL_SRC, dst)
            print("Codex skill unlinked if installed from this checkout; task store preserved.")
        else:
            print("%s Codex skill %s" % ("✓" if linked(CODEX_SKILL_SRC, dst) else "✗", dst))
        return 0
    if cmd == "setup" and (args in ([], ["--no-telegram"], ["--telegram"]) or (len(args) == 2 and args[0] == "--notify-cmd")):
        notify_cmd = os.path.abspath(os.path.expanduser(args[1])) if args and args[0] == "--notify-cmd" else None
        if notify_cmd and not (os.path.isfile(notify_cmd) and os.access(notify_cmd, os.X_OK)):
            print("--notify-cmd: %s is not an executable file (chmod +x?)" % notify_cmd)
            return 2
        env = os.path.join(STORE, "telegram.env")
        if args == ["--telegram"] and not os.path.isfile(env):
            print("--telegram: create %s first (chmod 600), with two lines:\n"
                  "  TELEGRAM_BOT_TOKEN=<token from @BotFather>\n  TELEGRAM_CHAT_ID=<your own user id>" % env)
            return 2
        cmd_setup(notify_cmd, no_notify=args == ["--no-telegram"], telegram=args == ["--telegram"])
    elif cmd == "uninstall":
        cmd_uninstall()
    elif cmd == "status":
        cmd_status()
    elif cmd == "update" and args in ([], ["--check"]):
        return cmd_update(check_only=args == ["--check"])
    elif cmd == "log" and (len(argv) < 2 or argv[1].isdigit()):
        cmd_log(int(argv[1]) if len(argv) > 1 else 20)
    else:
        print(__doc__.split("\n\n")[1])
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
