"""Which permission requests of an unattended turn run without asking: reading, and writing data.

User 22/12/2026: "due tasks run by themselves, allowed by themselves when they are only scripts that read and write data;
dangerous actions such as deleting or changing things are what needs my permission."

`reasons(tool, input, cwd)` returns why a request must be asked, as (English, Vietnamese) pairs; [] means it may run.
It names what is known to be harmless and asks about everything else: a list of dangerous words lets through whatever
it forgot. Shell text is split into its commands (loops, pipes, substitutions, heredocs, ssh, sh -c), Python is read
as a syntax tree, and a script file is opened and read the same way, local modules it imports included. Anything not
understood asks. It guards against an agent's mistake; it is not a sandbox against code written to deceive it.
Standard library only, Python 3.9. Nothing here runs or changes anything.
"""
import ast
import json
import os
import re
import subprocess
import tempfile

DELETE = ("deletes", "xoá")
CHANGE = ("changes an existing file", "sửa file có sẵn")
MOVE = ("moves / renames", "di chuyển / đổi tên")
OUTSIDE = ("writes outside the project", "ghi ra ngoài dự án")
SECRET = ("touches secrets or settings", "đụng khoá / cấu hình")
WHERE = ("cannot tell where it writes", "không rõ ghi vào đâu")
SENDS = ("sends out", "gửi ra ngoài")
GIT = ("changes git", "thay đổi git")
DATABASE = ("changes a database", "sửa DB")
SYSTEM = ("touches the system / processes", "đụng hệ thống / tiến trình")
REMOTE = ("runs on another machine", "chạy trên máy khác")
UNREAD = ("runs code it cannot read", "chạy mã không đọc được")


def unknown(what):
    what = " ".join(str(what).split())[:40]
    return ("not on the safe list: %s" % what, "chưa có trong danh sách an toàn: %s" % what)


class Unsure(Exception):
    """The text cannot be followed: ask."""


READ_TOOLS = {"Read", "Grep", "Glob", "LS", "WebFetch", "WebSearch", "ToolSearch", "TodoWrite", "Skill", "Task", "Agent"}
READ_MCP = re.compile(r"mcp__plugin_context-mode_context-mode__ctx_(search|stats|resume|index|doctor)")
RUN_MCP = re.compile(r"mcp__plugin_context-mode_context-mode__ctx_execute")
EDIT_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
DATA_EXT = {".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".ndjson", ".log", ".html", ".xml", ".png", ".jpg", ".jpeg", ".webp"}
# Files that steer an agent, a build or a deploy, whatever their extension.
STEERING = re.compile(r"(^|/)(CLAUDE|AGENTS|GEMINI|SKILL)(\.local)?\.md$|(^|/)(package(-lock)?|tsconfig[^/]*|firebase|google-services|"
                      r"settings(\.local)?|config|manifest|composer|vercel|\.mcp)\.json$|(^|/)\.(git|github|claude[^/]*|codex|ssh|aws|"
                      r"vscode|idea)/|(^|/)(hooks|LaunchAgents)/|(^|/)requirements[^/]*\.txt$|(^|/)CMakeLists\.txt$", re.I)
SECRETS = re.compile(r"(^|[\s/'\"=:@])\.env\b|\.ssh/|\.aws/|\.gnupg|\bid_(rsa|ed25519|ecdsa)\b|\.netrc|\.pem\b|\.p12\b|\.jks\b|keystore|"
                     r"keychain|credentials?\b|secrets?\b|passw(or)?d|private[-_ ]?key|service[-_]?account|\btokens?\.(json|txt)\b|"
                     r"/proc/self/environ", re.I)
SEND_URL = re.compile(r"api\.telegram\.org|\bsend(Message|Photo|Document|MediaGroup)\b|hooks\.slack\.com|/webhooks?/", re.I)   # a GET that sends
FILE_MAX = 400_000


def remote_shells():
    """config.json "remote_shells": commands that run their last argument on another machine, as `ssh host` does, e.g.
    [["~/bin/s21", "sh"], ["bash", "/abs/repo/tx.sh", "*"]]; "*" stands for any one plain word (a host name)."""
    try:
        with open(os.path.join(os.path.expanduser(os.environ.get("AGENT_REMINDER_HOME", "~/.claude-agent-reminder")), "config.json"),
                  encoding="utf-8") as f:
            found = json.load(f).get("remote_shells") or []
        return [[os.path.expanduser(x) for x in r] for r in found if isinstance(r, list) and r and all(isinstance(x, str) for x in r)]
    except (OSError, ValueError, AttributeError):
        return []


def elsewhere(text):
    """The command line starts ssh or a wrapper of remote_shells(): what the user reads must not say "on this computer". Stricter
    than `stops`, which asks as soon as one is mentioned."""
    shells = ("bash", "sh", "zsh")
    names = ["ssh"] + [os.path.basename(next((x for x in r if x not in shells), "ssh")) for r in remote_shells()]
    return bool(re.search(r"(?m)(?:^|[;&|(]|\b(?:sudo|exec|time|then|do|else)\s)\s*(?:\w+=\S*\s+)*(?:(?:ba|z)?sh\s+)?[\"']?(?:[^\s;&|]*/)?"
                          r"(?:%s)[\"']?\s" % "|".join(map(re.escape, names)), text))


def temp_dirs():
    return tuple({os.path.realpath(d) for d in ("/tmp", "/private/tmp", tempfile.gettempdir())})


def inside(path, base):
    return path == base or path.startswith(base.rstrip(os.sep) + os.sep)


def scratch(path, project):
    """In a temporary folder, and not in a project that lives in one."""
    real = os.path.realpath(path)
    return any(inside(real, d) for d in temp_dirs()) and not (project and inside(real, project))


def project_of(cwd):
    root = os.environ.get("CLAUDE_PROJECT_DIR") or cwd
    if not root:
        return None
    root = os.path.realpath(root)
    return None if inside(os.path.realpath(os.path.expanduser("~")), root) else root   # the home folder is no project


# ---------- where something is written ----------

def write_reason(path, project, edit=False):
    """None when this absolute path is a fine place for data."""
    if re.fullmatch(r"/dev/(null|stdout|stderr|tty|fd/\d+)", path):
        return None
    real = os.path.realpath(path)
    if SECRETS.search(real):
        return SECRET
    if scratch(real, project):
        return None
    if not project or not inside(real, project):
        return OUTSIDE
    if STEERING.search("/" + os.path.relpath(real, project)):
        return SECRET
    if (edit or os.path.exists(real)) and os.path.splitext(real)[1].lower() not in DATA_EXT:
        return CHANGE
    return None


# ---------- shell ----------

class Word(str):
    """A shell word without its quotes. dyn: holds something only the shell knows ($x, $(…), `…`)."""
    dyn = False


class Command:
    def __init__(self):
        self.words, self.out, self.stdin, self.piped = [], [], None, False


def closing(s, i, open_, close):
    """Index of the bracket that closes the one before s[i]."""
    depth = 1
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 1
        elif c == "'":
            i = s.find("'", i + 1)
            if i < 0:
                raise Unsure
        elif c == '"':
            i += 1
            while i < len(s) and s[i] != '"':
                i += 2 if s[i] == "\\" else 1
        elif c == open_:
            depth += 1
        elif c == close:
            depth -= 1
            if not depth:
                return i
        i += 1
    raise Unsure


def split(s):
    """Shell text → (commands, texts of its substitutions). No text is dropped without being looked at, comments aside."""
    cmds, subs, pending = [], [], []
    cmd, word, expect, i, n = Command(), None, None, 0, len(s)

    def add(text, dyn=False):
        nonlocal word
        d = dyn or (word is not None and word.dyn)
        word = Word((word or "") + text)
        word.dyn = d

    def end_word():
        nonlocal word, expect
        if word is None:
            return
        if expect == "out":
            cmd.out.append(word)
        elif expect in ("doc", "doc-"):
            pending.append((cmd, str(word), expect == "doc-", quoted))
        elif expect is None:
            cmd.words.append(word)
        word = expect = None

    def end_command(piped=False):
        nonlocal cmd
        end_word()
        if expect:
            raise Unsure
        if cmd.words or cmd.out:
            cmds.append(cmd)
        cmd = Command()
        cmd.piped = piped

    def dollar(i):
        """At a `$`: adds what it stands for, returns the index after it."""
        if s.startswith("$(", i):
            j = closing(s, i + 2, "(", ")")
            body = s[i + 2:j]
            if body.startswith("("):
                if "$(" in body or "`" in body:
                    raise Unsure
            elif "<<" in body:
                raise Unsure
            else:
                subs.append(body)
            add("$()", True)
            return j + 1
        if s.startswith("${", i):
            j = closing(s, i + 2, "{", "}")
            if "$(" in s[i:j] or "`" in s[i:j] or "(" in s[i:j]:
                raise Unsure
            add(s[i:j + 1], True)
            return j + 1
        if s.startswith("$'", i):
            raise Unsure
        add("$", True)
        return i + 1

    def backtick(i):
        j = s.find("`", i + 1)
        if j < 0 or "\\" in s[i:j]:
            raise Unsure
        subs.append(s[i + 1:j])
        add("$()", True)
        return j + 1

    quoted = False
    while i < n:
        c = s[i]
        if c == "\\":
            if i + 1 < n and s[i + 1] != "\n":
                add(s[i + 1])
                quoted = True
            i += 2
        elif c == "'":
            j = s.find("'", i + 1)
            if j < 0:
                raise Unsure
            add(s[i + 1:j])
            quoted, i = True, j + 1
        elif c == '"':
            add("")
            quoted, i = True, i + 1
            while i < n and s[i] != '"':
                if s[i] == "\\" and i + 1 < n:
                    add(s[i + 1] if s[i + 1] in '$`"\\' else "" if s[i + 1] == "\n" else s[i:i + 2])
                    i += 2
                elif s[i] == "$":
                    i = dollar(i)
                elif s[i] == "`":
                    i = backtick(i)
                else:
                    add(s[i])
                    i += 1
            if i >= n:
                raise Unsure
            i += 1
        elif c == "$":
            i = dollar(i)
        elif c == "`":
            i = backtick(i)
        elif c == "#" and word is None:
            j = s.find("\n", i)
            i = n if j < 0 else j
        elif c == "\n":
            end_command()
            i += 1
            for target, delim, tabs, raw in pending:
                body = []
                while True:
                    if i >= n:
                        raise Unsure
                    j = s.find("\n", i)
                    ln, i = (s[i:], n) if j < 0 else (s[i:j], j + 1)
                    if (ln.lstrip("\t") if tabs else ln) == delim:
                        break
                    body.append(ln)
                target.stdin = "\n".join(body)
                if not raw and re.search(r"\$\(|`|\$\{", target.stdin):
                    raise Unsure
            pending = []
        elif c in " \t\r":
            end_word()
            i += 1
        elif c in "<>" and s[i:i + 2] in ("<(", ">("):
            j = closing(s, i + 2, "(", ")")
            if "<<" in s[i + 2:j]:
                raise Unsure
            subs.append(s[i + 2:j])
            add("$()", True)
            i = j + 1
        elif c == "<":
            end_word()
            m = re.compile(r"<<<|<<-|<<|<&|<>|<").match(s, i)
            if m.group() == "<>":
                raise Unsure
            expect, quoted = {"<<": "doc", "<<-": "doc-"}.get(m.group(), "in"), False
            i = m.end()
        elif c == ">" or s.startswith("&>", i):
            if word is not None and word.isdigit() and not word.dyn:
                word = None   # 2>file: a file descriptor
            end_word()
            m = re.compile(r"&>>|&>|>&|>>|>\||>").match(s, i)
            i = m.end()
            fd = re.compile(r"\s*(\d+|-)(?=[\s;|&)]|$)").match(s, i) if m.group() == ">&" else None
            if fd:
                i = fd.end()
            else:
                expect = "out"
        elif c in ";&|()":
            end_command(piped=c == "|" and s[i:i + 2] != "||" and s[i - 1:i] != "|")
            i += 1
        else:
            if word is None:
                quoted = False if expect not in ("doc", "doc-") else quoted
            add(c)
            i += 1
    end_command()
    if pending:
        raise Unsure
    return cmds, subs


# Read-only whatever their arguments (output flags of a few are checked below).
READERS = set("""ls cat head tail wc grep egrep fgrep rg jq cut tr uniq nl tac rev column paste fold strings xxd hexdump od stat file
du df diff cmp comm basename dirname realpath readlink which type whereis seq pwd echo printf print date true false : test [ [[ sleep ps pgrep lsof
uname sw_vers whoami id hostname uptime shasum sha256sum md5 md5sum cksum tree bc expr dig host nslookup ping read exit break continue
wait return shift jobs less more vm_stat sysctl arch locale cal mdls""".split())
KEYWORDS = {"{", "}", "!", "then", "do", "done", "else", "elif", "if", "fi", "while", "until", "time", "nohup", "command", "builtin", "noglob"}
RISKY_VARS = re.compile(r"PATH|(LD|DYLD|GIT|PYTHON|NODE|PERL|RUBY|BASH|ZSH|SSH)_?.*|.*PAGER|EDITOR|VISUAL|IFS|ENV|SHELL|HOME|CLAUDE.*|AGENT_REMINDER.*"
                        r"|TMPDIR|JQ_.*|RIPGREP_.*|CURL_HOME")
ASSIGN = re.compile(r"([A-Za-z_]\w*)\+?=(.*)", re.S)
GIT_READ = set("""status log diff show rev-parse ls-files ls-tree blame grep shortlog describe cat-file merge-base rev-list name-rev ls-remote
fetch count-objects for-each-ref check-ignore diff-tree show-ref whatchanged cherry""".split())
OWN = ("claim", "done", "snooze", "note", "show", "list", "due", "add", "where")   # reminder.py: a task's own bookkeeping


class Shell:
    def __init__(self, cwd, project, remote=False, depth=0, seen=None):
        self.cwd, self.project, self.remote, self.depth = cwd, project, remote, depth
        self.vars, self.made, self.seen = {}, {}, seen if seen is not None else set()

    def run(self, text):
        if self.depth > 6:
            raise Unsure
        cmds, subs = split(text)
        out = []
        for x in subs:   # what a substitution runs
            out += self.child().run(x)
        for c in cmds:
            out += self.command(c)
        return out

    def child(self, **kw):
        s = Shell(kw.get("cwd", self.cwd), kw.get("project", self.project), kw.get("remote", self.remote), self.depth + 1, self.seen)
        s.vars, s.made = dict(self.vars), self.made
        return s

    def expand(self, w):
        """(text, whether all of it is known)."""
        if not w.dyn:
            return str(w), True
        text = re.sub(r"\$(?:(\w+)|\{(\w+)\})", lambda m: self.vars.get(m.group(1) or m.group(2)) or m.group(), w)
        return text, "$" not in text

    def target(self, w):
        """Why writing to this word must be asked, or None."""
        path, known = self.expand(w)
        if path.startswith("~"):
            path = os.path.expanduser(path)
        if self.remote:
            return None if known and path in ("/dev/null", "/dev/stdout", "/dev/stderr") else OUTSIDE
        if not known:   # $x: only when what comes before it, or the folder it is relative to, is a temporary one
            fixed = path.split("$")[0]
            base = os.path.dirname(fixed) if fixed.startswith("/") else self.cwd
            return None if base and base != "/" and scratch(base, self.project) and ".." not in path else WHERE
        if not path.startswith("/"):
            if not self.cwd:
                return WHERE
            path = os.path.join(self.cwd, path)
        return write_reason(path, self.project)

    def command(self, c):
        out = [r for r in map(self.target, c.out) if r]
        words = list(c.words)
        while words:
            m = ASSIGN.fullmatch(words[0])
            if m:
                out += self.assign(words.pop(0))
            elif words[0] in KEYWORDS and not words[0].dyn:
                words.pop(0)
            else:
                break
        if not words:
            return out
        if words[0].dyn:   # S21=~/bin/s21; $S21 …
            text, known = self.expand(words[0])
            if known and re.fullmatch(r"[\w./~+-]+", text):
                words[0] = Word(text)
        head = words[0]
        if head == "for":
            if len(words) > 1:
                self.vars.pop(str(words[1]), None)
            return out
        if head.dyn:
            return out + [UNREAD]
        for w in c.out:
            self.wrote(w, c.stdin if head == "cat" and len(words) == 1 else None)
        far = self.far(words)
        if far is not None:
            text = " ".join(far) or c.stdin
            return out + (self.child(cwd=None, project=None, remote=True).run(text) if text else [UNREAD])
        name = str(head)
        if "/" in name:
            real = os.path.basename(name)
            if not re.match(r"(/usr|/usr/local|/opt/homebrew)?/s?bin/[^/]+$", name) and not re.fullmatch(r".*/bin/(python[\d.]*|pip3?)", name):
                return out + self.script(head, words[1:])
            name = real
        return out + self.known(name, words[1:], c)

    def far(self, words):
        """The words a command of remote_shells() runs on the other machine, else None."""
        def same(w, want):
            if w.dyn:
                return False
            if want == "*":
                return re.fullmatch(r"[\w.@-]+", w) and not w.startswith("-")
            return w == want or "/" in want and "/" in w and (self.cwd or w.startswith(("/", "~"))) and \
                os.path.realpath(os.path.join(self.cwd or "/", os.path.expanduser(w))) == os.path.realpath(want)
        for r in () if self.remote else remote_shells():
            if len(words) >= len(r) and all(same(w, x) for w, x in zip(words, r)):
                return words[len(r):]
        return None

    def assign(self, w):
        m = ASSIGN.fullmatch(w)
        value = Word(m.group(2))
        value.dyn = w.dyn
        text, known = self.expand(value)
        if known:
            self.vars[m.group(1)] = text
        else:
            self.vars.pop(m.group(1), None)
        return [SYSTEM] if RISKY_VARS.fullmatch(m.group(1)) else []

    def wrote(self, w, body=None):
        path, known = self.expand(w)
        if known and self.cwd or path.startswith("/"):
            self.made[os.path.realpath(os.path.join(self.cwd or "/", os.path.expanduser(path)))] = body

    def known(self, name, args, c):
        flags = [a for a in args if a.startswith("-")]
        plain = [a for a in args if not a.startswith("-")]
        has = lambda *names: any(a == x or x.startswith("--") and a.startswith(x + "=") for a in args for x in names)
        if len(args) == 1 and args[0] in ("--version", "--help") or name == "-v":   # -v: what is left of `command -v x`
            return []
        if name in READERS:
            if name == "rg" and has("--pre") or name == "sysctl" and (has("-w") or any("=" in a for a in args)) or name == "date" and has("-s"):
                return [SYSTEM]
            if name == "tree" and has("-o") or name in ("uniq", "xxd") and len(plain) > 1:
                return [WHERE]
            return []
        if name in ("export", "local", "declare", "typeset", "readonly", "set", "unset", "setopt", "shopt"):
            return [r for a in args if ASSIGN.fullmatch(a) for r in self.assign(a)]
        if name == "cd":
            path, ok = self.expand(plain[0]) if plain else ("~", True)
            if not ok or path == "-":
                self.cwd = None
            elif not self.remote:
                path = os.path.expanduser(path)
                self.cwd = os.path.join(self.cwd, path) if self.cwd else path if path.startswith("/") else None
            return []
        if name == "sort":
            return [WHERE] if any(re.match(r"-[a-zA-Z]*o|--output|--compress", a) for a in flags) else []
        if name in ("tee", "touch", "mkdir"):
            for a in plain:
                self.wrote(a)
            return [r for r in map(self.target, plain) if r]
        if name == "cp":
            if has("-t") or len(plain) < 2:
                return [WHERE]
            dst = plain[-1]
            path = os.path.join(self.cwd or "/", os.path.expanduser(self.expand(dst)[0]))
            joined = []
            for a in plain[:-1] if os.path.isdir(path) or len(plain) > 2 else []:
                w = Word(os.path.join(dst, os.path.basename(a.rstrip("/"))))
                w.dyn = dst.dyn or a.dyn
                joined.append(w)
            for a in joined or [dst]:
                self.wrote(a)
            return [r for r in map(self.target, joined or [dst]) if r]
        if name == "find":
            return [DELETE] if has("-delete") else [unknown("find -exec")] if any(re.match(r"-(exec|ok|fprint|fls)", a) for a in args) else []
        if name == "sed":
            if any(re.match(r"-[a-zA-Z]*i|--in-place", a) for a in flags):
                return [CHANGE]
            return [WHERE] if any(re.search(r"(^|[;}/0-9$gp])\s*w\s+\S", a) for a in plain) or has("-f") else []
        if name in ("awk", "gawk", "mawk"):
            code = " ".join(args)
            return [UNREAD] if re.search(r"system\s*\(|getline|print[^;}\n]*(>|\|)\s*[\"A-Za-z$(]", code) or \
                plain and plain[0].dyn or \
                any(re.match(r"-(f|i|-file|-include)", a) for a in flags) else []
        if name == "curl":
            return self.curl(args)
        if name == "git":
            return self.git(args)
        if name == "gh":
            return [] if len(plain) > 1 and plain[0] in ("run", "pr", "issue", "release", "repo", "workflow") and \
                plain[1] in ("list", "view", "status", "checks", "diff") else [unknown("gh " + " ".join(plain[:2]))]
        if name in ("python", "python3") or re.fullmatch(r"python3\.\d+", name):
            return self.python(args, c)
        if name in ("sh", "bash", "zsh"):
            if args and re.fullmatch(r"-[a-z]*c", args[0]) and len(args) > 1:
                return [UNREAD] if args[1].dyn else self.child().run(str(args[1]))
            if args == ["-n"] or len(args) == 2 and args[0] == "-n":
                return []
            if not plain:
                return self.child().run(c.stdin) if c.stdin is not None else [UNREAD]
            return [UNREAD] if flags and args[0].startswith("-") else self.script(plain[0], args[1:], shell=True)
        if name == "ssh":
            return self.ssh(args, c)
        if name in ("xargs", "timeout", "gtimeout", "nice", "caffeinate", "env"):
            return self.wrapped(name, args, c)
        if name == "sqlite3":
            sql = [str(a) for a in plain[1:]] + ([c.stdin] if c.stdin else [])
            return [] if sql and not any(a.dyn for a in plain[1:]) and all(map(reads_sql, sql)) and not has("-cmd", "-init") else [DATABASE]
        if name in ("pip", "pip3"):
            return [] if args and args[0] in ("show", "list", "freeze") else [unknown("pip")]
        if name == "adb":
            return self.adb(list(args), c)
        if name == "launchctl":
            return [] if args and args[0] in ("list", "print", "blame", "print-disabled") else [SYSTEM]
        if name == "plutil":
            return [] if args and args[0] in ("-p", "-lint") else [unknown("plutil")]
        if name == "defaults":
            return [] if args and args[0] in ("read", "find", "domains") else [SYSTEM]
        if name == "unzip":
            return [] if args and re.fullmatch(r"-[lpvtZ1]+", args[0]) else [unknown(name)]
        if name == "tar":
            return [] if args and re.fullmatch(r"-?[zjJv]*t[zjJvf]*", args[0]) and not any(a.startswith("--") for a in args) else [unknown(name)]
        if name in ("rm", "rmdir", "unlink", "shred", "trash"):
            return [DELETE]
        if name == "mv":
            return [MOVE]
        if name in ("sudo", "kill", "killall", "pkill", "reboot", "shutdown", "chmod", "chown", "ln", "crontab", "systemctl", "osascript", "open"):
            return [SYSTEM]
        return [unknown(name)]

    def curl(self, args):
        out, i = [], 0
        while i < len(args):
            a = args[i]
            nxt = args[i + 1] if i + 1 < len(args) else Word("")
            short = re.fullmatch(r"-([a-zA-Z0-9#]+)(.*)", a, re.S) if not a.startswith("--") else None
            if a.startswith("--"):
                name, eq, val = a.partition("=")
                if name == "--request":
                    if (val or nxt).upper() not in ("GET", "HEAD"):
                        out.append(SENDS)
                    i += 0 if eq else 1
                elif re.match(r"--(data|form|json|upload|url-query|mail|quote|config|variable|proxy|unix)", name):
                    out.append(SENDS)
                elif name == "--output":
                    w = Word(val) if eq else nxt
                    w.dyn = a.dyn if eq else nxt.dyn
                    out.append(self.target(w))
                    i += 0 if eq else 1
                elif re.match(r"--(output-dir|remote-name|remote-header|dump-header|cookie-jar|trace|stderr|libcurl|etag-save|hsts|alt-svc)", name):
                    out.append(WHERE)
                elif re.fullmatch(r"--(max-time|connect-timeout|retry(-delay|-max-time)?|header|user-agent|write-out|range|referer|url|resolve|"
                                  r"max-redirs|cacert|limit-rate|max-filesize|time-cond|etag-compare)", name):
                    i += 0 if eq else 1
            elif short:
                letters = short.group(1)
                for k, x in enumerate(letters):
                    rest = a[k + 2:]
                    if x in "dFTKQx":
                        out.append(SENDS)
                        break
                    if x == "X":
                        if (rest or nxt).upper() not in ("GET", "HEAD"):
                            out.append(SENDS)
                        i += 0 if rest else 1
                        break
                    if x == "o":
                        w = Word(rest) if rest else nxt
                        w.dyn = a.dyn if rest else nxt.dyn
                        out.append(self.target(w))
                        i += 0 if rest else 1
                        break
                    if x in "cDJO":
                        if x == "O":
                            out.append(self.target(Word("curl-output")))
                            continue
                        if x == "D" and (rest or nxt) == "-":
                            i += 0 if rest else 1
                            break
                        out.append(WHERE)
                        break
                    if x in "mHAwreubzYytCPE":   # takes a value
                        i += 0 if rest else 1
                        break
            elif a.lower().startswith("file:"):
                out.append(SECRET)
            if SEND_URL.search(a):
                out.append(SENDS)
            i += 1
        return [r for r in out if r]

    def git(self, args):
        i = 0
        while i < len(args) and args[i].startswith("-"):
            if args[i] == "-C":
                i += 2
            elif args[i] in ("--no-pager", "-P", "--no-optional-locks"):
                i += 1
            else:
                return [unknown("git " + args[i])]
        if i >= len(args) or args[i].dyn:
            return [GIT]
        sub, rest = str(args[i]), args[i + 1:]
        plain = [a for a in rest if not a.startswith("-")]
        flags = [a for a in rest if a.startswith("-")]
        if any(re.match(r"--(output|upload-pack|open-files-in-pager|ext-diff|exec)|-O", a) for a in flags):
            return [unknown("git " + sub)]
        if sub == "fetch":
            return [GIT] if any(":" in a and "://" not in a and "@" not in a for a in plain) or \
                any(re.match(r"--(force|prune|recurse)|-[a-z]*[fpP]", a) for a in flags) else []
        if sub in GIT_READ:
            return []
        if sub == "branch":
            ok = all(re.match(r"-(a|r|v|vv|l)$|--(list|show-current|contains|merged|no-merged|format|sort|all|remotes|verbose)", a) for a in flags)
            return [] if ok and (not plain or flags) else [GIT]
        if sub == "tag":
            return [] if all(re.match(r"-(l|n\d*)$|--(list|contains|sort|points-at|format)", a) for a in flags) and (not plain or flags) else [GIT]
        if sub == "remote":
            return [] if not plain or plain[0] in ("get-url", "show") else [GIT]
        if sub in ("stash", "worktree", "reflog"):
            return [] if plain[:1] in (["list"], ["show"]) or sub == "reflog" and not plain else [GIT]
        if sub == "config":
            return [] if any(a in ("--get", "--get-all", "--list", "-l") for a in flags) else [GIT]
        return [GIT]

    def ssh(self, args, c):
        i = 0
        while i < len(args) and args[i].startswith("-"):
            a = args[i]
            if a == "-o":
                if i + 1 >= len(args) or not re.match(r"(ConnectTimeout|BatchMode|ServerAlive\w+|StrictHostKeyChecking|LogLevel)=", args[i + 1]):
                    return [unknown("ssh -o")]
                i += 2
            elif a in ("-p", "-l", "-i"):
                i += 2
            elif re.match(r"-o(ConnectTimeout|BatchMode)=|-[qTnt46Cv]+$", a):
                i += 1
            else:
                return [unknown("ssh " + a)]
        if i >= len(args):
            return [UNREAD]
        text = " ".join(args[i + 1:]) or c.stdin
        return self.child(cwd=None, project=None, remote=True).run(text) if text else [UNREAD]

    def adb(self, args, c):
        while args and args[0] in ("-s", "-d", "-e", "-t"):
            del args[:2 if args[0] in ("-s", "-t") else 1]
        sub, rest = (str(args[0]), args[1:]) if args else ("", [])
        if sub in ("devices", "get-state", "get-serialno", "version") or sub == "logcat" and "-d" in rest and "-c" not in rest:
            return []
        if sub in ("shell", "exec-out") and rest:
            text = " ".join(rest)
            return [] if re.fullmatch(r"screencap -p|getprop( [\w.]+)?|logcat -d( [\w:*.= -]+)?", text) and " -c" not in text else \
                self.child(cwd=None, project=None, remote=True).run(text)
        return [unknown("adb " + sub)]

    def wrapped(self, name, args, c):
        args = list(args)
        takes = {"xargs": ("-n", "-I", "-P", "-L", "-s", "-E", "-d"), "nice": ("-n",), "timeout": ("-k", "-s"), "gtimeout": ("-k", "-s"),
                 "caffeinate": ("-t", "-w")}.get(name, ())
        while args and (args[0].startswith("-") or name == "env" and ASSIGN.fullmatch(args[0])):
            if name == "env":
                if args[0].startswith("-") or RISKY_VARS.fullmatch(ASSIGN.fullmatch(args[0]).group(1)):
                    return [SYSTEM]
                args.pop(0)
                continue
            if args[0] in takes:
                args.pop(0)
            if args:
                args.pop(0)
        if name.endswith("timeout") and args:
            args.pop(0)
        if not args:
            return []
        if name == "xargs":   # its input becomes arguments: of a command that writes, or runs what it is given, unknown ones
            if args[0] not in READERS and args[0] not in ("git", "sed"):
                return [unknown("xargs " + args[0])]
        inner = Command()
        inner.words, inner.stdin, inner.piped = args, c.stdin, c.piped
        return self.command(inner)

    def python(self, args, c):
        args = list(args)
        while args and args[0].startswith("-") and args[0] != "-":
            a = args.pop(0)
            if a in ("-V", "--version"):
                return []
            if a == "-c":
                return [UNREAD] if not args or args[0].dyn else self.code(str(args[0]), self.cwd)
            if a == "-m":
                mod = args[0] if args else ""
                return [] if mod == "py_compile" or mod == "json.tool" and len([x for x in args[1:] if not x.startswith("-")]) < 2 \
                    else [unknown("python -m " + mod)]
            if a in ("-W", "-X"):
                args and args.pop(0)
            elif not re.fullmatch(r"-[ISuBsEOq]+", a):
                return [unknown("python " + a)]
        if not args or args[0] == "-":
            return self.code(c.stdin, self.cwd) if c.stdin is not None else [UNREAD]
        return self.script(args[0], args[1:], python=True)

    def code(self, text, folder):
        return Python(self, folder).check(text)

    def script(self, w, args, python=False, shell=False):
        """A script file: judged by what is in it."""
        path, known = self.expand(w)
        if self.remote or not known or not (self.cwd or path.startswith(("/", "~"))):
            return [UNREAD]
        path = os.path.realpath(os.path.join(self.cwd or "/", os.path.expanduser(path)))
        if path == os.path.join(os.path.dirname(os.path.realpath(__file__)), "reminder.py"):
            return [] if args and (args[0] in OWN or args[0] == "waiting" and "--clear" not in " ".join(args)) else [unknown("reminder.py " + (args[0] if args else ""))]
        if path in self.made:
            text = self.made[path]
        else:
            text = read_file(path)
        if text is None:
            return [UNREAD]
        if path in self.seen:
            return []
        self.seen.add(path)
        first = text.split("\n", 1)[0]
        if python or path.endswith(".py") or first.startswith("#!") and "python" in first:
            return Python(self, os.path.dirname(path)).check(text)
        if shell or path.endswith((".sh", ".bash", ".zsh")) or re.match(r"#!.*\b(sh|bash|zsh)\b", first):
            return self.child().run(text)
        return [UNREAD]


def read_file(path):
    try:
        if os.path.getsize(path) > FILE_MAX:
            return None
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, ValueError):
        return None


def reads_sql(sql):
    parts = [p.strip() for p in sql.split(";") if p.strip()]
    return bool(parts) and all(
        re.match(r"(select|explain|with)\b|pragma\s+\w+\s*(\(\s*['\"\w]+\s*\))?$|\.(tables|schema|headers|mode|indexes|databases)\b", p, re.I)
        and not re.search(r"\b(insert|update|delete|replace\s+into|drop|alter|create|attach|load_extension|writefile|edit)\b", p, re.I)
        for p in parts)


# ---------- Python ----------

MODULES = set("""__future__ abc argparse ast base64 bisect calendar collections concurrent contextlib copy csv dataclasses datetime decimal difflib
email enum errno fcntl fractions functools getpass glob gzip hashlib heapq hmac html http inspect io ipaddress itertools json keyword locale logging math
mimetypes numbers operator os pathlib platform pprint queue random re shlex shutil sqlite3 ssl statistics string struct subprocess sys tempfile
textwrap threading time timeit tokenize traceback types typing unicodedata urllib uuid warnings xml zipfile zlib zoneinfo
bs4 lxml matplotlib numpy openpyxl pandas PIL requests scipy sklearn yaml""".split())
OS_BAD = {"remove": DELETE, "unlink": DELETE, "rmdir": DELETE, "removedirs": DELETE, "rename": MOVE, "renames": MOVE,
          "truncate": CHANGE, "system": UNREAD, "popen": UNREAD}
OS_BAD.update({k: SYSTEM for k in """kill killpg chmod lchmod fchmod chown lchown symlink link fork forkpty abort putenv setuid setgid startfile
mkfifo mknod chflags execv execve execl execle execlp execvp execvpe execlpe spawnl spawnle spawnv spawnve spawnlp spawnvp posix_spawn
posix_spawnp environb""".split()})
SHUTIL_BAD = {"rmtree": DELETE, "move": MOVE, "chown": SYSTEM, "unpack_archive": WHERE, "make_archive": WHERE}
# A method with one of these names, on anything.
METHODS = {"unlink": DELETE, "rmdir": DELETE, "rmtree": DELETE, "rename": MOVE, "symlink_to": SYSTEM, "hardlink_to": SYSTEM, "chmod": SYSTEM,
           "kill": SYSTEM, "terminate": SYSTEM, "send_signal": SYSTEM, "extractall": WHERE, "extract": WHERE, "post": SENDS, "put": SENDS,
           "patch": SENDS, "delete": SENDS, "send": SENDS, "sendall": SENDS, "sendmail": SENDS, "send_message": SENDS, "executescript": DATABASE,
           "eval": UNREAD, "exec": UNREAD, "load_module": UNREAD, "exec_module": UNREAD, "import_module": UNREAD, "putrequest": SENDS,
           "load_extension": UNREAD, "backup": DATABASE}
WRITERS = {"savefig", "save", "savez", "tofile", "to_csv", "to_json", "to_excel", "to_html", "to_pickle", "to_parquet", "urlretrieve"}
RUNNERS = {"run", "call", "check_call", "check_output", "Popen"}
BUILTINS = {"exec", "eval", "compile", "__import__", "breakpoint", "globals", "vars", "__builtins__"}
DUNDERS = {"__name__", "__file__", "__doc__", "__init__", "__class__", "__version__", "__enter__", "__exit__", "__str__", "__repr__", "__len__"}


class Python(ast.NodeVisitor):
    def __init__(self, shell, folder, here=None):
        """folder: where imports are looked up; here: the folder of this very file, for `from . import x`."""
        self.shell, self.folder, self.here, self.out = shell, folder, here or folder, []
        self.mods, self.consts, self.judged = {}, {}, set()

    def check(self, text):
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError):
            return [UNREAD]
        found, bound, self.grown = {}, {}, {}
        for n in ast.walk(tree):   # names given a value once in the whole file: what they stand for is known
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                found[n.targets[0].id] = n.value
            name = n.id if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) else n.arg if isinstance(n, ast.arg) else None
            if name:
                bound[name] = bound.get(name, 0) + 1
            if isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name):
                self.grown.setdefault(n.target.id, []).append(n.value)
        self.consts = {k: v for k, v in found.items() if bound.get(k) == 1}
        self.grown = {k: [found[k]] + v for k, v in self.grown.items() if k in found and bound[k] == 1 + len(v)}
        if SEND_URL.search(text):
            self.bad(SENDS)
        self.visit(tree)
        return self.out

    def bad(self, reason):
        self.out.append(reason)

    # -- imports
    def read(self, p):
        if p not in self.shell.seen:
            self.shell.seen.add(p)
            text = read_file(p)
            self.out += [UNREAD] if text is None else Python(self.shell, self.folder, os.path.dirname(p)).check(text)

    def local(self, base, name, names=()):
        """Judges the files an import of a local module runs, submodules named in `from x import y` included.
        False: there is no such module here."""
        path = base
        for part in name.split(".") if name else ():
            path = os.path.join(path, part)
            if os.path.isfile(path + ".py"):
                self.read(path + ".py")
                return True
            if not os.path.isdir(path):
                return False
            if os.path.isfile(os.path.join(path, "__init__.py")):
                self.read(os.path.join(path, "__init__.py"))
        for x in names:
            if x == "*":
                self.bad(UNREAD)
            self.local(path, x)
        return True

    def module(self, name, names=()):
        top = name.split(".")[0]
        here = self.folder and not self.shell.remote and os.path.join(self.folder, top)
        if here and (os.path.isfile(here + ".py") or os.path.isfile(os.path.join(here, "__init__.py")) or
                     top not in MODULES and os.path.isdir(here)):
            if not self.local(self.folder, name, names):
                self.bad(unknown("import " + name))
        elif top not in MODULES:
            self.bad(unknown("import " + name))

    def visit_Import(self, n):
        for a in n.names:
            self.module(a.name)
            self.mods[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]

    def visit_ImportFrom(self, n):
        names = [a.name for a in n.names]
        if n.level:
            base = self.here
            for _ in range(n.level - 1):
                base = base and os.path.dirname(base)
            if not base or self.shell.remote or not self.local(base, n.module, names):
                self.bad(UNREAD)
            return
        self.module(n.module, names)
        for a in n.names:
            if n.module in ("os", "posix", "shutil", "subprocess") and a.name == "*":
                self.bad(UNREAD)
            self.mods[a.asname or a.name] = "%s.%s" % (n.module, a.name)
            self.attribute(n.module, a.name)

    # -- what is used
    def attribute(self, mod, name):
        mod = (mod or "").split(".")[-1]   # shutil.os is os
        if mod == "os" and name in OS_BAD:
            self.bad(OS_BAD[name])
        elif mod == "shutil" and name in SHUTIL_BAD:
            self.bad(SHUTIL_BAD[name])
        elif mod == "subprocess" and name in ("getoutput", "getstatusoutput"):
            self.bad(UNREAD)

    def dotted(self, n):
        """os.path, or what `import x as y` / `from x import y` made of a name."""
        if isinstance(n, ast.Name):
            return self.mods.get(n.id)
        if isinstance(n, ast.Attribute):
            base = self.dotted(n.value)
            return base and "%s.%s" % (base, n.attr)
        return None

    def visit_Name(self, n):
        made = self.mods.get(n.id) or ""
        if n.id in BUILTINS and n.id not in self.consts or id(n) not in self.judged and isinstance(n.ctx, ast.Load) and (
                made in ("os", "shutil", "subprocess", "sys") or made.startswith("subprocess.") and made.split(".")[1] in RUNNERS):
            self.bad(UNREAD)   # a module or subprocess.run handed on under another name: what is done with it is lost

    def visit_Attribute(self, n):
        base = self.dotted(n.value)
        if n.attr.startswith("__") and n.attr not in DUNDERS or base == "sys" and n.attr == "modules":
            self.bad(UNREAD)
        self.attribute(base, n.attr)
        if id(n) not in self.judged and (base == "subprocess" and n.attr in RUNNERS or n.attr == "methodcaller"):
            self.bad(UNREAD)
        if n.attr in ("unlink", "rmdir", "rmtree") and base != "os":
            self.bad(DELETE)
        if not isinstance(n.value, ast.Name):
            self.generic_visit(n)

    def text(self, n, depth=0):
        """(text, whether all of it is known) of an expression that makes a path; what is not known becomes $."""
        if depth > 8 or n is None:
            return "$", False
        go = lambda x: self.text(x, depth + 1)
        if isinstance(n, ast.Constant):
            return str(n.value), isinstance(n.value, str)
        if isinstance(n, ast.Name) and n.id in self.consts:
            return go(self.consts[n.id])
        if isinstance(n, ast.JoinedStr):
            parts = [go(v.value if isinstance(v, ast.FormattedValue) else v) for v in n.values]
            return "".join(p for p, _ in parts), all(k for _, k in parts)
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Div)):
            (a, x), (b, y) = go(n.left), go(n.right)
            return (os.path.join(a, b) if isinstance(n.op, ast.Div) else a + b), x and y
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod):
            a, _ = go(n.left)
            return a.split("%")[0] + "$", False
        if isinstance(n, ast.Call):
            f = self.dotted(n.func) or ""
            if f == "os.path.join" and n.args:
                parts = [go(a) for a in n.args]
                return os.path.join(*[p for p, _ in parts]), all(k for _, k in parts)
            if f in ("os.path.expanduser", "pathlib.Path", "os.path.abspath", "os.path.realpath", "str") and len(n.args) == 1:
                a, k = go(n.args[0])
                return os.path.expanduser(a), k
            if isinstance(n.func, ast.Name) and n.func.id == "str" and len(n.args) == 1:
                return go(n.args[0])
            if isinstance(n.func, ast.Attribute) and n.func.attr in ("expanduser", "resolve") and not n.args:
                a, k = go(n.func.value)
                return os.path.expanduser(a), k
        return "$", False

    def writes(self, n):
        path, known = self.text(n)
        w = Word(path)
        w.dyn = not known
        r = self.shell.target(w)
        if r:
            self.bad(r)

    def arg(self, n, i, *names):
        for k in n.keywords:
            if k.arg in names:
                return k.value
        return n.args[i] if len(n.args) > i else None

    def visit_Call(self, n):
        f, name = self.dotted(n.func) or "", n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
        value = n.func.value if isinstance(n.func, ast.Attribute) else None
        if f.startswith("subprocess."):
            self.judged.add(id(n.func))
        if any(isinstance(a, ast.Starred) for a in n.args) and (name in ("open", "copy", "copyfile") or name in RUNNERS and "subprocess" in f) or \
                any(k.arg is None for k in n.keywords) and (name in ("open", "Request", "urlopen", "request") or f.startswith(("subprocess.", "requests."))):
            self.bad(UNREAD)
        if isinstance(n.func, ast.Name) and name == "open" and not f or f in ("io.open", "os.fdopen", "gzip.open"):
            self.open(n, self.arg(n, 1, "mode"), self.arg(n, 0, "file", "filename"))
        elif f == "os.open":
            self.bad(WHERE)
        elif name == "open" and value is not None and not f:   # Path(…).open("w"), ZipFile.open(…)
            self.open(n, self.arg(n, 0, "mode"), value)
        elif name in ("ZipFile", "TarFile"):
            self.open(n, self.arg(n, 1, "mode"), self.arg(n, 0, "file", "name"))
        elif name in ("write_text", "write_bytes", "touch") and value is not None:
            self.writes(value)
        elif f in ("os.mkdir", "os.makedirs", "os.utime"):
            self.writes(self.arg(n, 0, "path", "name"))
        elif name == "mkdir" and value is not None:
            self.writes(value)
        elif f.startswith("shutil.copy"):
            self.writes(self.arg(n, 1, "dst"))
        elif name in WRITERS and (value is not None or f):
            target = self.arg(n, 1 if name == "urlretrieve" else 0, "filename", "fname", "path", "path_or_buf", "buf", "excel_writer", "fp", "file")
            if target is not None:
                self.writes(target)
        elif name in RUNNERS and f.startswith("subprocess."):
            self.runs(n)
        elif name in ("urlopen", "Request") or name == "request" and value is not None:
            method = self.arg(n, 0 if name == "request" else 5, "method")
            if self.arg(n, 1, "data") is not None and name != "request" or \
                    method is not None and self.text(method)[0].upper() not in ("GET", "HEAD"):
                self.bad(SENDS)
        elif f == "os.replace":   # how a script writes a file in one step: judged by the file it ends up as
            self.writes(self.arg(n, 1, "dst"))
        elif name in ("execute", "executemany") and value is not None:
            sql, known = self.text(self.arg(n, 0, "sql"))
            if not reads_sql(sql.replace("$", "x")) or not known and not re.match(r"\s*(select|pragma)\b", sql, re.I):
                self.bad(DATABASE)
        elif name == "replace" and value is not None and len(n.args) == 1 and not n.keywords:   # Path.replace; str.replace takes two
            self.bad(MOVE)
        elif name == "getattr" and n.args and self.dotted(n.args[0]) and not (len(n.args) > 1 and isinstance(n.args[1], ast.Constant)):
            self.bad(UNREAD)
        elif name in METHODS and value is not None and \
                not (name == "put" and "requests" not in self.mods.values()) and \
                not (name == "extract" and not f) and not (name == "rename" and (len(n.args) != 1 or n.keywords)):
            self.bad(METHODS[name])
        self.generic_visit(n)

    def open(self, n, mode, path):
        if mode is None:
            return
        text, known = self.text(mode)
        if not known:
            self.bad(WHERE)
        elif re.search(r"[wax+]", text):
            self.writes(path)

    def items(self, n, depth=0):
        """The elements of a list written out in the code: [a] + [b], a name for one, one that grew with +=. None: unknown."""
        if depth > 8 or n is None:
            return None
        if isinstance(n, ast.Name):
            parts = [self.consts[n.id]] if n.id in self.consts else self.grown.get(n.id)
        elif isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
            parts = [n.left, n.right]
        elif isinstance(n, (ast.List, ast.Tuple)) and not any(isinstance(e, ast.Starred) for e in n.elts):
            return list(n.elts)
        else:
            return None
        found = [self.items(p, depth + 1) for p in parts or [None]]
        return None if None in found else [e for part in found for e in part]

    def runs(self, n):
        cmd = self.arg(n, 0, "args")
        shell = self.arg(n, 99, "shell")
        cwd = self.arg(n, 99, "cwd")
        folder, known = self.text(cwd) if cwd is not None else (self.shell.cwd, True)
        s = self.shell.child(cwd=folder if known else None)
        if shell is not None and not (isinstance(shell, ast.Constant) and shell.value is False):
            text, known = self.text(cmd)
            return self.out.extend(s.run(text) if known else [UNREAD])
        elts = self.items(cmd)
        if elts is None:
            return self.bad(UNREAD)
        c = Command()
        for e in elts:
            text, known = self.text(e)
            w = Word(text)
            w.dyn = not known
            c.words.append(w)
        stdin = self.arg(n, 99, "input")
        if stdin is not None:
            text, known = self.text(stdin)
            c.stdin = text if known else None
        self.out.extend(s.command(c))


# ---------- a permission request ----------

def reasons(tool, inp, cwd=None):
    """[] when this request only reads, or writes data where data belongs; else why it must be asked."""
    try:
        out = _reasons(tool, inp or {}, cwd)
    except Unsure:
        out = [UNREAD]
    except Exception:   # a bug here must ask, never allow
        out = [UNREAD]
    return list(dict.fromkeys(out))


# ---------- work the user approved as a whole ----------

# config.json "turn_approval": "once" (user 22/12/2026: "I only want to choose run or not; what I let run goes on by itself").
# What cannot be undone or leaves this machine still asks. `reasons` asks about all it does not know; here the unknown
# runs (tests, builds, scripts), so what is known to do harm is named.
STOPS = (DELETE, OUTSIDE, SECRET, SENDS, DATABASE, SYSTEM, REMOTE)
STOP_TEXT = (
    (GIT, re.compile(r"\bgit\s+(?:-\S+\s+(?:[^\s-]\S*\s+)?)*(?:(?:push|reset|clean|restore|rebase|merge|"
                     r"filter-\w+|update-ref|reflog|gc)(?![\w-])|config\b(?!\s+--(?:get|list))|checkout\b(?!\s+-b\b)|"
                     r"remote\s+(?:add|remove|rm|rename|set-))")),
    (REMOTE, re.compile(r"\bssh\s")),
    (SENDS, re.compile(r"\b(scp|sftp|rsync|kubectl|terraform|helm|aws|gcloud|gsutil|firebase|vercel|netlify|heroku|twine)\s|"
                       r"\bdocker\s+(push|login)\b|\bgh\s+\S+\s+(create|comment|edit|close|reopen|merge|delete|review|upload|run|enable|"
                       r"disable|fork|rename|archive)\b|\bgh\s+api\b.*\s(-X|-f|-F|--field|--raw-field|--input|--method)\b", re.S)),
    # answering its own request, or changing who is asked
    (SYSTEM, re.compile(r"\breminder\.py['\"]?\s+(answer|away|say|carry|open)\b")),
)


def repo_of(path):
    """The git working tree a file is in, or None. The home folder is none."""
    home, d = os.path.realpath(os.path.expanduser("~")), os.path.dirname(path)
    while d not in ("/", home, ""):
        if os.path.exists(os.path.join(d, ".git")):
            return d
        d = os.path.dirname(d)
    return None


def stops(tool, inp, cwd=None):
    """Why a request asks even in work the user approved as a whole; [] when it may run."""
    found = reasons(tool, inp, cwd)
    try:
        if tool in EDIT_TOOLS:
            path = str(inp.get("file_path") or inp.get("notebook_path") or "")
            if not path:
                return found
            real = os.path.realpath(os.path.join(cwd or "/", os.path.expanduser(path)))
            if inside(real, os.path.dirname(os.path.realpath(__file__))):
                return [SECRET]   # the rules of what asks
            if not found:
                return []
            if found == [OUTSIDE]:   # another repo, where git shows the change: judged as if the turn ran there
                r = write_reason(real, repo_of(real), edit=tool != "Write")
                found = [r] if r else []
            return [r for r in found if r != CHANGE]
        if not found:
            return []
        if tool != "Bash" and not RUN_MCP.fullmatch(tool):
            return found   # a connector: acts on someone's service
        text = str(inp.get("command") or inp.get("code") or "")
        out = [r for r in found if r in STOPS] + [r for r, p in STOP_TEXT if p.search(text)]
        if any(os.path.basename(r[0]) not in ("bash", "sh", "zsh") and os.path.basename(r[0]) in text or
               len(r) > 1 and os.sep in r[1] and r[1] in text for r in remote_shells()):
            out.append(REMOTE)
        return list(dict.fromkeys(out))
    except Exception:   # a bug here must ask, never allow
        return found


def _reasons(tool, inp, cwd):
    project = project_of(cwd)
    if tool in EDIT_TOOLS:
        path = str(inp.get("file_path") or inp.get("notebook_path") or "")
        r = write_reason(os.path.join(cwd or "/", os.path.expanduser(path)), project, edit=tool != "Write") if path else WHERE
        return [r] if r else []
    if tool in READ_TOOLS or READ_MCP.fullmatch(tool):
        return [SECRET] if SECRETS.search(str(inp.get("file_path") or inp.get("path") or inp.get("url") or "")) else []
    if tool == "Bash" or RUN_MCP.fullmatch(tool):
        text = str(inp.get("command") or inp.get("code") or "")
        language = "shell" if tool == "Bash" else inp.get("language")
        if inp.get("run_in_background") or inp.get("background") or inp.get("dangerouslyDisableSandbox"):
            return [SYSTEM]
        if not text.strip() or language not in ("shell", "python"):
            return [UNREAD]
        out = [SECRET] if SECRETS.search(text) else []
        s = Shell(cwd, project)
        return out + (s.run(text) if language == "shell" else s.code(text, cwd))
    return [unknown(tool)]
