"""agent-reminder skill (.claude/skills/agent-reminder): hook merge into settings.json, CLAUDE.md rule block,
default push command, AR codes, per-repo routes. Test data mixes Vietnamese and English: hooks detect both."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "skills" / "agent-reminder" / "scripts"


def load(name):
    spec = importlib.util.spec_from_file_location("agent_reminder_" + name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


install = load("install")

FOREIGN = {"type": "command", "command": "/usr/bin/python3 /x/other.py", "timeout": 3}


class Hooks(unittest.TestCase):
    def settings(self):
        return {"model": "x", "hooks": {"Stop": [{"hooks": [dict(FOREIGN)]}],
                                        "PreToolUse": [{"matcher": "AskUserQuestion", "hooks": [dict(FOREIGN)]}]}}

    def test_add_twice_same_result(self):
        once = install.add_hooks(self.settings(), "/cfg/skills/agent-reminder/scripts/reminder.py")
        twice = install.add_hooks(install.add_hooks(self.settings(), "/old/skills/agent-reminder/scripts/reminder.py"),
                                  "/cfg/skills/agent-reminder/scripts/reminder.py")
        self.assertEqual(once, twice)
        self.assertEqual(install.count_hooks(once), len(install.HOOKS))
        self.assertEqual(once["model"], "x")

    def test_commands(self):
        s = install.add_hooks({}, "/c f g/skills/agent-reminder/scripts/reminder.py")
        start = s["hooks"]["SessionStart"][0]
        self.assertEqual(start["matcher"], "startup|clear")
        self.assertEqual(start["hooks"][0]["command"],
                         "/usr/bin/python3 '/c f g/skills/agent-reminder/scripts/reminder.py' hook")
        self.assertNotIn("matcher", s["hooks"]["Stop"][0])
        self.assertTrue(s["hooks"]["Stop"][0]["hooks"][0]["command"].endswith(" track"))

    def test_remove_keeps_foreign(self):
        s = install.add_hooks(self.settings(), "/cfg/skills/agent-reminder/scripts/reminder.py")
        s["hooks"]["Stop"][0]["hooks"].append(dict(s["hooks"]["Stop"][1]["hooks"][0]))  # shares a matcher group with a foreign hook
        self.assertEqual(install.remove_hooks(s), self.settings())

    def test_remove_all_drops_key(self):
        self.assertEqual(install.remove_hooks(install.add_hooks({"a": 1}, "/c/skills/agent-reminder/scripts/reminder.py")),
                         {"a": 1})


class ClaudeMd(unittest.TestCase):
    def test_add_replace_remove(self):
        mine = "# Của tôi\n- luật A\n"
        once = install.add_block(mine)
        self.assertTrue(once.startswith(mine))
        self.assertEqual(once.count(install.BLOCK_START), 1)
        old = once.replace("Agent reminders", "old text")
        self.assertEqual(install.add_block(old), once)
        self.assertEqual(install.strip_block(once), mine)
        self.assertEqual(install.add_block(""), install.BLOCK + "\n")

    def test_block_in_middle(self):
        text = "đầu\n\n" + install.BLOCK + "\n\ncuối\n"
        self.assertEqual(install.strip_block(text), "đầu\n\ncuối\n")

    def test_block_from_older_version_is_replaced(self):
        old = "# Của tôi\n\n<!-- agent-reminder:start (scripts/agent-reminder.sh cai ghi, go gỡ) -->\nbản cũ\n" \
              + install.BLOCK_END + "\n"
        self.assertTrue(install.has_block(old))
        new = install.add_block(old)
        self.assertEqual(new, "# Của tôi\n\n" + install.BLOCK + "\n")
        self.assertEqual(install.strip_block(new), "# Của tôi\n")
        self.assertEqual(install.strip_block(install.BLOCK + "\n"), "")


class Cli(unittest.TestCase):
    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = install.main(list(argv))
        return code, out.getvalue()

    def test_unknown_or_old_commands_print_usage(self):
        for argv in ([], ["cai"], ["go"], ["trangthai"], ["log", "x"]):
            code, out = self.run_main(*argv)
            self.assertEqual(code, 2, argv)
            self.assertIn("setup", out)
            self.assertIn("uninstall", out)

    def test_setup_rejects_bad_arguments(self):
        for argv in (["setup", "--telegram"], ["setup", "--no-telegram", "x"], ["setup", "--notify-cmd"], ["--no-telegram"],
                     ["update", "--force"]):
            code, out = self.run_main(*argv)
            self.assertEqual(code, 2, argv)
            self.assertIn("--notify-cmd", out)

    def test_notify_cmd_must_be_an_executable_file(self):
        code, out = self.run_main("setup", "--notify-cmd", "/nonexistent/send.sh")
        self.assertEqual(code, 2)
        self.assertIn("is not an executable file", out)

    def test_setup_notify_cmd_lifecycle(self):
        """Never touches the real launchd job: launchd_* are replaced, config dir and store are temp."""
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            cfg, store = Path(tmp) / "cfg", Path(tmp) / "store"
            send = Path(tmp) / "send.sh"
            send.write_text("#!/bin/sh\n")
            send.chmod(0o755)
            calls = []
            with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(cfg)}), \
                    mock.patch.object(install, "STORE", str(store)), \
                    mock.patch.object(install, "CONFIG", str(store / "config.json")), \
                    mock.patch.object(install, "launchd_start", lambda script: calls.append("start") or True), \
                    mock.patch.object(install, "launchd_stop", lambda: calls.append("stop")), \
                    mock.patch.object(install, "launchd_loaded", lambda: False):
                saved = lambda: json.loads((store / "config.json").read_text())

                code, out = self.run_main("setup")                 # nothing to push through: no launchd job
                self.assertEqual((code, calls), (0, ["stop"]))
                self.assertIn("no notify command", out)
                self.assertEqual(install.count_hooks(install.read_json(str(cfg / "settings.json"))), len(install.HOOKS))
                self.assertTrue(install.has_block(install.read_text(str(cfg / "CLAUDE.md"))))
                self.assertEqual(saved(), {"script": str(cfg / "skills" / "agent-reminder" / "scripts" / "reminder.py")})
                self.assertIn("not configured", self.run_main("status")[1])

                calls.clear()
                code, out = self.run_main("setup", "--notify-cmd", str(send))
                self.assertEqual((code, calls), (0, ["start"]))
                self.assertEqual(saved()["notify_cmd"], str(send))
                self.assertIn(str(send), self.run_main("status")[1])

                calls.clear()                                      # a plain setup keeps the push command
                self.assertEqual(self.run_main("setup")[0], 0)
                self.assertEqual((calls, saved()["notify_cmd"]), (["start"], str(send)))

                calls.clear()
                self.assertEqual(self.run_main("setup", "--no-telegram")[0], 0)
                self.assertEqual(calls, ["stop"])
                self.assertNotIn("notify_cmd", saved())

    def test_example_telegram_script_builds_the_bot_api_call(self):
        """A fake curl stands in for the network: only the call it receives is checked."""
        with tempfile.TemporaryDirectory() as tmp:
            home, fake = Path(tmp) / "home", Path(tmp) / "bin"
            home.mkdir()
            fake.mkdir()
            (home / "telegram.env").write_text("TELEGRAM_BOT_TOKEN=111:abc\nTELEGRAM_CHAT_ID=42\n")
            (fake / "curl").write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$AGENT_REMINDER_HOME/curl.args"\n')
            (fake / "curl").chmod(0o755)
            script = str(REPO / "examples" / "notify-telegram.sh")
            env = dict(os.environ, AGENT_REMINDER_HOME=str(home), PATH=f"{fake}:{os.environ['PATH']}")
            r = subprocess.run([script, "--html", "<b>AR1</b> xong"], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            args = (home / "curl.args").read_text().splitlines()
            self.assertIn("https://api.telegram.org/bot111:abc/sendMessage", args)
            self.assertIn("chat_id=42", args)
            self.assertIn("parse_mode=HTML", args)
            self.assertIn("text=<b>AR1</b> xong", args)
            self.assertEqual(subprocess.run([script, "--html"], capture_output=True, text=True, env=env).returncode, 2)
            # away mode adds --buttons: this script cannot read the taps, so it refuses and the terminal asks
            r = subprocess.run([script, "--html", "x", "--buttons", "[]"], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 2)


class Update(unittest.TestCase):
    """install.py update: fast-forward from the upstream branch, refuse anything else.
    Temporary git repos (origin, a developer clone, the user's clone); setup is replaced, nothing real is touched."""

    def setUp(self):
        from unittest import mock
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"})
        self.env.start()
        self.origin, self.dev, self.user = base / "origin.git", base / "dev", base / "user"
        self.g(base, "init", "--quiet", "--bare", "-b", "main", str(self.origin))
        self.g(base, "clone", "--quiet", str(self.origin), str(self.dev))
        self.commit(self.dev, "1", "first")
        self.g(self.dev, "push", "--quiet", "origin", "HEAD:main")
        self.g(base, "clone", "--quiet", str(self.origin), str(self.user))
        self.calls = []
        self.patches = [mock.patch.object(install, "REPO", str(self.user)),
                        mock.patch.object(install, "rerun_setup", lambda: self.calls.append("setup") or 0),
                        mock.patch.object(install, "linked", lambda src, dst: True)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.env.stop()
        self.tmp.cleanup()

    def g(self, cwd, *args):
        return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, repo, text, msg):
        Path(repo, "a.txt").write_text(text)
        self.g(repo, "add", "a.txt")
        self.g(repo, "commit", "--quiet", "-m", msg)

    def upstream_moves(self):
        self.commit(self.dev, "2", "second")
        self.g(self.dev, "push", "--quiet", "origin", "HEAD:main")

    def update(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = install.main(["update", *args])
        return code, out.getvalue()

    def head(self):
        return self.g(self.user, "rev-parse", "HEAD")

    def test_up_to_date(self):
        code, out = self.update()
        self.assertEqual((code, self.calls), (0, []))
        self.assertIn("Already up to date", out)

    def test_check_lists_new_commits_and_changes_nothing(self):
        self.upstream_moves()
        before = self.head()
        code, out = self.update("--check")
        self.assertEqual((code, self.calls, self.head()), (0, [], before))
        self.assertIn("1 new commit(s)", out)
        self.assertIn("second", out)

    def test_fast_forwards_then_runs_setup_again(self):
        self.upstream_moves()
        code, out = self.update()
        self.assertEqual((code, self.calls), (0, ["setup"]))
        self.assertEqual(self.head(), self.g(self.dev, "rev-parse", "HEAD"))
        self.assertIn("Updated", out)

    def test_not_installed_from_this_folder_skips_setup(self):
        from unittest import mock
        self.upstream_moves()
        with mock.patch.object(install, "linked", lambda src, dst: False):
            code, out = self.update()
        self.assertEqual((code, self.calls), (0, []))
        self.assertEqual(self.head(), self.g(self.dev, "rev-parse", "HEAD"))
        self.assertIn("run ./install.sh setup", out)

    def test_refuses_local_changes(self):
        self.upstream_moves()
        before = self.head()
        Path(self.user, "a.txt").write_text("edited by the user")
        code, out = self.update()
        self.assertEqual((code, self.calls, self.head()), (1, [], before))
        self.assertIn("local changes", out)

    def test_refuses_local_commits(self):
        self.upstream_moves()
        self.commit(self.user, "mine", "local work")
        before = self.head()
        code, out = self.update()
        self.assertEqual((code, self.calls, self.head()), (1, [], before))
        self.assertIn("local commit(s)", out)

    def test_not_a_git_clone(self):
        from unittest import mock
        with mock.patch.object(install, "REPO", self.tmp.name):
            code, out = self.update()
        self.assertEqual(code, 2)
        self.assertIn("is not a git clone", out)


class Reminder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        old = os.environ.get("AGENT_REMINDER_HOME")
        os.environ["AGENT_REMINDER_HOME"] = cls.tmp.name
        try:
            cls.r = load("reminder")
        finally:
            if old is None:
                del os.environ["AGENT_REMINDER_HOME"]
            else:
                os.environ["AGENT_REMINDER_HOME"] = old

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_notify_cmd_comes_from_env_then_config_then_nothing(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"AGENT_REMINDER_HOME": d}):
            os.environ.pop("AGENT_REMINDER_NOTIFY_CMD", None)
            self.assertEqual(load("reminder").NOTIFY_CMD, "")
            Path(d, "config.json").write_text('{"notify_cmd": "/x/send.sh"}')
            self.assertEqual(load("reminder").NOTIFY_CMD, "/x/send.sh")
            os.environ["AGENT_REMINDER_NOTIFY_CMD"] = "/y/other.sh"
            self.assertEqual(load("reminder").NOTIFY_CMD, "/y/other.sh")
            os.environ.pop("AGENT_REMINDER_NOTIFY_CMD")
            Path(d, "config.json").write_text("not json")
            self.assertEqual(load("reminder").NOTIFY_CMD, "")

    def test_store_from_env(self):
        self.assertEqual(self.r.HOME, self.tmp.name)

    def test_paths_in_docs_exist(self):
        self.assertTrue((REPO / "agents" / install.AGENT_FILE).exists())
        self.assertEqual(Path(install.SKILL_SRC), SCRIPTS.parent)
        self.assertEqual(Path(install.REPO), REPO)


class Codes(unittest.TestCase):
    """AR codes: one sequence for tasks and waiting conversations, accepted by every command."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = dict(os.environ, AGENT_REMINDER_HOME=self.tmp.name, AGENT_REMINDER_FORCE="1",
                        AGENT_REMINDER_NOTIFY_CMD="/bin/echo")

    def tearDown(self):
        self.tmp.cleanup()

    def run_r(self, *args, stdin=None, ok=True):
        r = subprocess.run([sys.executable, str(SCRIPTS / "reminder.py"), *args], input=stdin,
                           capture_output=True, text=True, env=self.env, timeout=30)
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def ask(self, sid, text):
        self.run_r("track", stdin=json.dumps({"hook_event_name": "Stop", "session_id": sid, "cwd": self.tmp.name,
                                              "last_assistant_message": text}))

    def test_task_code_everywhere(self):
        self.assertIn("AR1", self.run_r("add", "--title", "một", "--due", "+1h", "--run", "x").stdout)
        for form in ("AR1", "ar1", "#AR1", "#1", "1"):
            self.assertTrue(self.run_r("show", form).stdout.startswith("AR1 một"), form)
        self.assertEqual(json.loads(self.run_r("show", "1", "--json").stdout)[0]["code"], "AR1")
        self.assertIn("AR1 → done: một", self.run_r("done", "ar1", "--result", "OK").stdout)
        self.assertIn("AR1 is already done", self.run_r("done", "AR1", "--result", "OK", ok=False).stderr)
        self.assertIn("invalid task code", self.run_r("done", "X1", "--result", "OK", ok=False).stderr)

    def test_english_due_words_and_output(self):
        for due in ("tomorrow morning", "+2 hours", "+30 minutes", "+1 day", "tomorrow evening"):
            self.assertIn("Recorded follow-up task", self.run_r("add", "--title", "t", "--due", due, "--run", "x").stdout, due)
        listing = self.run_r("list").stdout
        self.assertRegex(listing, r"AR1 t \(due \d\d:\d\d \w+, (in|late) \w+; ")
        self.assertIn("status: pending", self.run_r("show", "AR1").stdout)

    def test_impossible_date_is_a_clean_error(self):
        r = self.run_r("add", "--title", "x", "--due", "31/02 9:00", "--run", "x", ok=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("invalid date/time", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_new_store_never_reuses_archived_code(self):
        Path(self.tmp.name, "archive.jsonl").write_text('{"id": 5, "title": "cũ", "status": "done"}\n')
        self.assertIn("AR6", self.run_r("add", "--title", "mới", "--due", "+1h", "--run", "x").stdout)

    def test_conversation_code_shared_sequence_and_done_stops_reminding(self):
        self.run_r("add", "--title", "việc", "--due", "+1h", "--run", "x")            # AR1
        self.ask("aaaa1111", "Bạn muốn push không?")
        self.ask("bbbb2222", "Xong rồi.")                                             # no question: not waiting
        w = json.loads(Path(self.tmp.name, "waiting.json").read_text())
        self.assertNotIn("code_id", w["sessions"]["aaaa1111"])                       # not shown yet: no code
        self.assertIn("AR2 · ", self.run_r("waiting").stdout)                        # shown: gets AR2
        self.ask("aaaa1111", "Hay để mai push?")                                      # still waiting: keeps its code
        self.assertIn("AR2 · ", self.run_r("waiting").stdout)
        self.assertIn("AR3", self.run_r("add", "--title", "sau", "--due", "+1h", "--run", "x").stdout)
        self.assertIn("conversation waiting for you", self.run_r("snooze", "AR2", "--due", "+1h", ok=False).stderr)
        self.assertIn("stopped reminding conversation", self.run_r("done", "AR2", "--result", "đã trả lời").stdout)
        self.assertIn("no conversation is waiting", self.run_r("waiting").stdout)

    def test_relayed_wait_is_not_this_sessions_question(self):
        """The digest line about another conversation must not become a wait of its own (it looped: AR22 quoted AR21)."""
        relay = ("Còn một conversation khác đang chờ bạn trả lời là AR21 (MR !11). "
                 "Nó hỏi: soạn sẵn nội dung comment, hay chạy local-dev.sh?")
        self.ask("dddd4444", "Đã commit và push.\n" + relay)                          # only the relay line asks: not waiting
        self.assertIn("no conversation is waiting", self.run_r("waiting").stdout)
        self.ask("dddd4444", "Chọn A hay B?\n" + relay)                               # own question above the relay: kept
        self.assertIn("Chọn A hay B?", self.run_r("waiting").stdout)
        self.ask("eeee5555", 'AR22 · my-blog · "Bài đăng" · hỏi 18p trước: Commit không?')   # wait_line copied as is
        self.assertNotIn("eeee5555", self.run_r("waiting", "--json").stdout)
        self.ask("ffff6666", "Việc AR7 đến hạn rồi, chạy ngay không?")               # a real question about a task: kept
        self.assertIn("ffff6666", self.run_r("waiting", "--json").stdout)
        relay_en = ("Another conversation is also waiting for you: AR23 (MR !12). "
                    "It asks: draft the comment text, or run local-dev.sh?")
        self.ask("gggg7777", "Committed and pushed.\n" + relay_en)
        self.assertNotIn("gggg7777", self.run_r("waiting", "--json").stdout)
        self.ask("hhhh8888", 'AR24 · app · "Post" · asked 18m ago: Commit?')         # English wait_line copied as is
        self.assertNotIn("hhhh8888", self.run_r("waiting", "--json").stdout)
        self.ask("iiii9999", "Task AR7 is due, run it now?")                          # a real question about a task: kept
        self.assertIn("iiii9999", self.run_r("waiting", "--json").stdout)

    def test_relay_naming_a_waiting_code_is_not_a_question(self):
        """12/12 a scheduled run ended with 'AR34 (conversation …): vẫn chờ bạn quyết …' and became a wait itself."""
        self.ask("aaaa1111", "Commit không?")
        self.run_r("waiting")                                                         # shown: AR1
        self.ask("bbbb2222", "AR1 vẫn chờ bạn quyết: hoãn, đóng một phần hay bỏ AR9?")   # no 'khác' / 'đang'
        self.ask("cccc3333", 'Còn AR1 (conversation "Task AR29 là gì"): hoãn hay bỏ?')
        out = self.run_r("waiting", "--json").stdout
        self.assertNotIn("bbbb2222", out)
        self.assertNotIn("cccc3333", out)
        self.ask("dddd4444", "AR9 đến hạn rồi, chạy ngay không?")                     # AR9 is not a waiting conversation
        self.assertIn("dddd4444", self.run_r("waiting", "--json").stdout)

    def test_done_takes_note_cancel_takes_result(self):
        """Agents wrote 'done AR20 --note …' (cancel / snooze take --note) and hit a usage error."""
        self.run_r("add", "--title", "một", "--due", "+1h", "--run", "x")
        self.run_r("add", "--title", "hai", "--due", "+1h", "--run", "x")
        self.assertIn("AR1 → done", self.run_r("done", "AR1", "--note", "OK: đạt").stdout)
        self.assertIn("AR2 → cancelled", self.run_r("cancel", "AR2", "--result", "thừa").stdout)
        tasks = json.loads(Path(self.tmp.name, "tasks.json").read_text())["tasks"]
        self.assertEqual(tasks[0]["result"], "OK: đạt")

    def test_scheduled_run_gives_back_its_offers(self):
        """A Claude Desktop scheduled task gets the session-start block before its prompt exists. Its offer hid
        the task from real sessions and cancelled the Telegram reminder (AR18 12/12): the prompt takes it back."""
        self.run_r("add", "--title", "đến hạn", "--due", "now", "--run", "x")
        start = lambda sid: self.run_r("hook", stdin=json.dumps({"session_id": sid, "source": "startup",
                                                                  "cwd": self.tmp.name})).stdout
        self.assertIn("Follow-up tasks due", start("sched111"))
        prompt = lambda sid, text: self.run_r("track", stdin=json.dumps({
            "hook_event_name": "UserPromptSubmit", "session_id": sid, "cwd": self.tmp.name, "prompt": text})).stdout
        out = prompt("sched111", '<scheduled-task name="nightly-backup" file="/x/SKILL.md">\nChạy lượt.')
        self.assertIn("scheduled-task run", json.loads(out)["hookSpecificOutput"]["additionalContext"])
        (t,) = json.loads(Path(self.tmp.name, "tasks.json").read_text())["tasks"]
        self.assertNotIn("sched111", t.get("offers") or {})
        self.assertIn("/done_AR1", self.run_r("notify", "--dry-run").stdout)          # Telegram reminder is back
        real = start("real2222")
        self.assertIn("Follow-up tasks due", real)                                    # offered again at once
        self.assertNotIn("Already being asked about in another session", real)
        self.assertEqual(prompt("real2222", "làm AR1"), "")                           # a typed prompt: nothing printed

    def test_wait_about_a_task_reuses_its_code(self):
        """User 13/12: a conversation asking about AR35 must not get a new code (AR36 duplicated AR35)."""
        self.run_r("add", "--title", "sửa ngay_bang", "--due", "+1h", "--run", "x")    # AR1
        self.ask("aaaa1111", "Sửa luôn hay đợi AR1?")
        self.assertIn("AR1 (task) · ", self.run_r("waiting").stdout)
        entry = json.loads(Path(self.tmp.name, "waiting.json").read_text())["sessions"]["aaaa1111"]
        self.assertEqual((entry.get("about_task"), entry.get("code_id")), (1, None))
        self.assertIn("AR2", self.run_r("add", "--title", "khác", "--due", "+1h", "--run", "x").stdout)   # no code used up
        self.run_r("track", stdin=json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "aaaa1111",
                                              "prompt": "đợi"}))                     # answered: wait ends, task stays
        self.assertIn("no conversation is waiting", self.run_r("waiting").stdout)
        self.assertIn("status: pending", self.run_r("show", "AR1").stdout)

    def test_code_mentioned_in_passing_is_a_new_question(self):
        """Only the asking sentence (or a leading 'AR7 …' subject) ties a question to a task."""
        self.run_r("add", "--title", "việc", "--due", "+1h", "--run", "x")             # AR1
        cases = {"a1": ("Commit file X không? AR1 sẽ kiểm sau.", None),
                 "a2": ("Đã ghi AR1. Push không?", None),
                 "a3": ("AR1 Kiểm lại crash (trễ 1h20): sẵn sàng. Làm gì?", 1),
                 "a4": ("Có sửa lỗi này không (sửa luôn / đợi AR1)?", 1),
                 "a5": ("Bạn muốn tôi chạy AR1 luôn", 1)}                              # ASK_WORDS, no '?'
        for sid, (text, _) in cases.items():
            self.ask(sid, text)
        w = json.loads(Path(self.tmp.name, "waiting.json").read_text())["sessions"]
        for sid, (text, about) in cases.items():
            self.assertEqual(w[sid].get("about_task"), about, text)

    def test_stop_reminding_a_task_code_keeps_the_task_done_closes_both(self):
        self.run_r("add", "--title", "việc", "--due", "+1h", "--run", "x")             # AR1
        self.ask("aaaa1111", "AR1: hoãn hay bỏ?")
        out = self.run_r("waiting", "--clear", "AR1").stdout                          # "thôi nhắc AR1"
        self.assertIn("Stopped reminding 1 conversation(s)", out)
        self.assertIn("stays open", out)
        self.assertIn("status: pending", self.run_r("show", "AR1").stdout)
        self.ask("bbbb2222", "AR1: hoãn hay bỏ?")
        out = self.run_r("done", "AR1", "--result", "xong").stdout                    # "AR1 xong"
        self.assertIn("AR1 → done", out)
        self.assertIn("Stopped reminding the conversations asking about this task", out)
        self.assertIn("no conversation is waiting", self.run_r("waiting").stdout)

    def test_task_asked_elsewhere_is_one_line_not_offered(self):
        """Session start and Telegram: one line per task, under its code; the task is not offered again."""
        self.run_r("add", "--title", "đến hạn", "--due", "now", "--run", "x")          # AR1, due
        Routes.wait_old(self, "aaaa1111", "Có sửa lỗi này không (sửa luôn / đợi AR1)?")
        Routes.wait_old(self, "bbbb2222", "AR1 hoãn tới mai được không?")             # second conversation, same task
        start = self.run_r("hook", stdin=json.dumps({"session_id": "cccc3333", "source": "startup",
                                                      "cwd": self.tmp.name})).stdout
        ctx = json.loads(start)["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(ctx.count("AR1 (task)"), 1, ctx)
        self.assertNotIn("Follow-up tasks due", ctx)
        (t,) = json.loads(Path(self.tmp.name, "tasks.json").read_text())["tasks"]
        self.assertFalse(t.get("offers"))
        tg_out = self.run_r("notify", "--dry-run").stdout
        self.assertEqual(tg_out.count("<b>AR1 · "), 1, tg_out)
        self.assertIn("Task AR1 finished: tap /done_AR1", tg_out)
        self.assertNotIn("Follow-up tasks due", tg_out)

    def test_message_going_out_takes_waits_close_to_due(self):
        """13/12: 4 waiting conversations made 8 messages in 75 minutes. A message going out anyway takes the
        waits whose reminder is near (first reminder: from 12 minutes; later ones: up to 15 minutes early)."""
        def wait_min(sid, mins, reminded_min=()):
            self.ask(sid, "Chọn A hay B?")
            p = Path(self.tmp.name, "waiting.json")
            w = json.loads(p.read_text())
            ago = lambda m: (datetime.now().astimezone() - timedelta(minutes=m)).isoformat(timespec="seconds")
            w["sessions"][sid].update(since=ago(mins), reminded=[ago(m) for m in reminded_min])
            p.write_text(json.dumps(w))
        wait_min("near1111", 13)                                                      # first reminder due at 15
        self.assertEqual(self.run_r("notify").stdout, "")                             # nothing else going out: waits
        wait_min("due22222", 20)                                                      # due now
        wait_min("young333", 5)                                                       # too young to pull
        wait_min("second44", 50, reminded_min=(35,))                                  # 2nd reminder due at 60: pulled
        wait_min("recent55", 55, reminded_min=(20,))                                  # last reminder 20 min ago: not
        out = self.run_r("notify").stdout
        for sid in ("near1111", "due22222", "second44"):
            self.assertIn(sid, out)
        for sid in ("young333", "recent55"):
            self.assertNotIn(sid, out)
        (line,) = Path(self.tmp.name, "notify.log").read_text().splitlines()           # one message
        self.assertIn("near1111", line)

    def test_clear_waiting_by_code(self):
        self.ask("cccc3333", "Chọn A hay B?")
        self.run_r("waiting")
        self.assertIn("Stopped reminding 1 conversation(s)", self.run_r("waiting", "--clear", "ar1").stdout)

    def test_telegram_message_has_tappable_done(self):
        self.run_r("add", "--title", "đến hạn", "--due", "now", "--run", "x")
        out = self.run_r("notify", "--dry-run").stdout
        self.assertIn("<b>AR1 · đến hạn</b>", out)
        self.assertIn("/done_AR1", out)


class Routes(unittest.TestCase):
    """routes.json: a waiting conversation in a repo with its own bot is reminded there, only with "waits": true."""

    setUp, tearDown, run_r, ask = Codes.setUp, Codes.tearDown, Codes.run_r, Codes.ask

    def route(self, waits):
        home = Path(self.tmp.name)
        (home / "route.py").write_text("import sys\nopen(sys.argv[1], 'a').write(sys.stdin.read() + '\\n')\nprint('sent')\n")
        r = {"name": "repo-x", "cwd": self.tmp.name, "cmd": [sys.executable, str(home / "route.py"), str(home / "got.jsonl")]}
        (home / "routes.json").write_text(json.dumps([dict(r, waits=True) if waits else r]))

    def wait_old(self, sid, text):
        self.ask(sid, text)
        p = Path(self.tmp.name, "waiting.json")
        w = json.loads(p.read_text())
        w["sessions"][sid]["since"] = (datetime.now().astimezone() - timedelta(minutes=20)).isoformat(timespec="seconds")
        p.write_text(json.dumps(w))

    def got(self):
        p = Path(self.tmp.name, "got.jsonl")
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def test_waiting_goes_to_route_bot_with_code(self):
        self.route(waits=True)
        self.wait_old("aaaa1111", "Bạn muốn push không?")
        self.assertIn("session aaaa1111", self.run_r("notify").stdout)
        (sent,) = self.got()
        self.assertEqual(sent["tasks"], [])
        (w,) = sent["waits"]
        self.assertEqual((w["code"], w["question"], w["nth"], w["of"]), ("AR1", "Bạn muốn push không?", 1, 3))
        lines = [x for x in Path(self.tmp.name, "notify.log").read_text().splitlines() if "aaaa1111" in x]
        self.assertTrue(lines and all("via=repo-x" in x for x in lines), lines)       # not through the default channel
        entry = json.loads(Path(self.tmp.name, "waiting.json").read_text())["sessions"]["aaaa1111"]
        self.assertEqual(len(entry["reminded"]), 1)
        self.assertEqual(self.run_r("notify").stdout, "")                            # second run: not due again yet
        self.assertEqual(len(self.got()), 1)

    def test_route_without_waits_flag_keeps_default_channel(self):
        self.route(waits=False)
        self.wait_old("bbbb2222", "Chọn A hay B?")
        self.run_r("notify")
        self.assertEqual(self.got(), [])
        lines = Path(self.tmp.name, "notify.log").read_text().splitlines()
        self.assertTrue(any("bbbb2222" in x and "via=" not in x for x in lines), lines)

    def test_no_default_channel_sends_nothing_and_keeps_the_conversation_unreminded(self):
        self.env["AGENT_REMINDER_NOTIFY_CMD"] = ""
        self.wait_old("cccc3333", "Chọn A hay B?")
        self.assertEqual(self.run_r("notify").stdout, "")
        self.assertFalse(Path(self.tmp.name, "notify.log").exists())           # nothing was attempted
        entry = json.loads(Path(self.tmp.name, "waiting.json").read_text())["sessions"]["cccc3333"]
        self.assertFalse(entry.get("reminded"))                                 # still due once a channel exists
        self.assertIn("cccc3333", self.run_r("notify", "--dry-run").stdout)     # the message can still be previewed


class Away(unittest.TestCase):
    """Away mode: the hook sends the ask with buttons through the notify command, `answer` (run by the bot)
    writes the user's pick, the hook prints it as its decision. Anything else: no output, the terminal asks."""

    QUESTION = {"questions": [
        {"question": "Which database?", "header": "DB", "multiSelect": False,
         "options": [{"label": "Postgres", "description": "relational"}, {"label": "SQLite"}]},
        {"question": "Which extras?", "header": "Extras", "multiSelect": True,
         "options": [{"label": "Auth"}, {"label": "Cache"}, {"label": "Search"}]}]}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        send = self.home / "send.sh"   # records each call as one JSON line
        send.write_text('#!/bin/sh\n/usr/bin/python3 -c \'import json,sys; print(json.dumps(sys.argv[1:]))\' "$@" '
                        '>> "$AGENT_REMINDER_HOME/sent.jsonl"\n')
        send.chmod(0o755)
        self.env = dict(os.environ, AGENT_REMINDER_HOME=str(self.home), AGENT_REMINDER_FORCE="1",
                        AGENT_REMINDER_NOTIFY_CMD=str(send))
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            p.kill()
            p.wait()
            p.stdout.close()
            p.stderr.close()
        self.tmp.cleanup()

    def run_r(self, *args, stdin=None, status=0):
        r = subprocess.run([sys.executable, str(SCRIPTS / "reminder.py"), *args], input=stdin,
                           capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(r.returncode, status, r.stderr)
        return r

    def start(self, event, sid="aaaa1111", **extra):
        p = subprocess.Popen([sys.executable, str(SCRIPTS / "reminder.py"), "track"], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.env)
        self.procs.append(p)
        p.stdin.write(json.dumps(dict({"hook_event_name": event, "session_id": sid, "cwd": self.tmp.name}, **extra)))
        p.stdin.close()
        return p

    def wait_sent(self, n):
        end = datetime.now() + timedelta(seconds=10)
        while datetime.now() < end:
            sent = self.home / "sent.jsonl"
            if sent.exists() and len(sent.read_text().splitlines()) >= n:
                return [json.loads(x) for x in sent.read_text().splitlines()]
            time.sleep(0.05)
        self.fail("the hook sent nothing")

    def finish(self, p):
        out = p.stdout.read()
        p.wait(timeout=10)
        return json.loads(out) if out.strip() else None

    def permission(self):
        return self.start("PermissionRequest", tool_name="Bash",
                          tool_input={"command": "git push origin main", "description": "Push the branch"})

    def test_permission_allow(self):
        self.run_r("away", "on")
        p = self.permission()
        (argv,) = self.wait_sent(1)
        self.assertEqual(argv[0], "--html")
        self.assertIn("git push origin main", argv[1])
        self.assertIn("AR1", argv[1])
        self.assertEqual([b["callback_data"] for b in json.loads(argv[3])[0]], ["ar:AR1:allow", "ar:AR1:deny"])
        self.assertIn("AR1: allowed", self.run_r("answer", "AR1", "--pick", "allow").stdout)
        self.assertEqual(self.finish(p), {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                                                 "decision": {"behavior": "allow"}}})
        self.assertEqual(json.loads((self.home / "waiting.json").read_text())["sessions"], {})
        self.run_r("answer", "AR1", "--pick", "allow", status=3)        # used up: a second tap does nothing

    def test_always_allow_applies_claude_codes_suggestions_but_never_a_mode_change(self):
        self.run_r("away", "on")
        rule = {"type": "addRules", "rules": [{"toolName": "Bash", "ruleContent": "git push:*"}],
                "behavior": "allow", "destination": "localSettings"}
        folder = {"type": "addDirectories", "directories": ["/srv/x"], "destination": "session"}
        mode = {"type": "setMode", "mode": "acceptEdits", "destination": "session"}
        p = self.start("PermissionRequest", tool_name="Bash", tool_input={"command": "git push"},
                       permission_suggestions=[rule, mode, folder])
        (argv,) = self.wait_sent(1)
        self.assertIn("Bash(git push:*), for this project (local); folder /srv/x, for this session", argv[1])
        self.assertEqual(json.loads(argv[3])[1], [{"text": "♾ Always allow", "callback_data": "ar:AR1:always"}])
        self.assertIn("allowed, and from now on", self.run_r("answer", "AR1", "--pick", "always").stdout)
        self.assertEqual(self.finish(p)["hookSpecificOutput"]["decision"],
                         {"behavior": "allow", "updatedPermissions": [rule, folder]})

    def test_no_suggestion_no_always_button(self):
        self.run_r("away", "on")
        p = self.permission()
        (argv,) = self.wait_sent(1)
        self.assertEqual(len(json.loads(argv[3])), 1)
        self.assertNotIn("Always", argv[1])
        self.assertIn("allow or deny", self.run_r("answer", "AR1", "--pick", "always", status=2).stderr)
        self.run_r("answer", "AR1", "--pick", "deny")
        self.assertEqual(self.finish(p)["hookSpecificOutput"]["decision"]["behavior"], "deny")

    def test_permission_text_reply_denies_and_passes_it_on(self):
        self.run_r("away", "on")
        p = self.permission()
        self.wait_sent(1)
        self.run_r("answer", "ar1", "--text", "push to a branch instead")
        decision = self.finish(p)["hookSpecificOutput"]["decision"]
        self.assertEqual(decision["behavior"], "deny")
        self.assertIn("push to a branch instead", decision["message"])

    def test_questions_answered_one_by_one(self):
        self.run_r("away", "on")
        p = self.start("PreToolUse", tool_name="AskUserQuestion", tool_input=self.QUESTION)
        first, second = self.wait_sent(2)
        self.assertIn("AR1.1", first[1])
        self.assertEqual(json.loads(second[3])[2][0]["callback_data"], "ar:AR1.2:3")
        self.run_r("answer", "AR1.1", "--pick", "3", status=2)          # only 2 options
        self.run_r("answer", "AR1.2", "--text", "1, 3")                  # multiSelect: several numbers
        self.assertIsNone(p.poll())                                       # still waits for question 1
        self.run_r("answer", "AR1.1", "--text", "1,2", status=2)          # single choice: one number only
        self.assertIn("AR1.1: Postgres", self.run_r("answer", "AR1.1", "--pick", "1").stdout)
        out = self.finish(p)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "allow")
        self.assertEqual(out["updatedInput"]["questions"], self.QUESTION["questions"])
        self.assertEqual(out["updatedInput"]["answers"], {"Which database?": "Postgres", "Which extras?": "Auth, Search"})

    def test_question_at_the_end_of_a_reply_answered_in_words(self):
        self.run_r("away", "on")
        msg = "Đã build xong bản 3.2.0, test xanh.\n\nPush lên main luôn không?"
        p = self.start("Stop", last_assistant_message=msg)
        (argv,) = self.wait_sent(1)
        self.assertIn("<blockquote expandable>Đã build xong", argv[1])
        self.assertIn("❓ <b>Push lên main luôn không?</b>", argv[1])
        self.assertEqual([b["callback_data"] for b in json.loads(argv[3])[0]], ["ar:AR1:yes", "ar:AR1:no"])
        self.run_r("answer", "AR1", "--pick", "allow", status=2)        # not a permission
        self.assertIn("AR1: push lên nhánh release", self.run_r("answer", "AR1", "--text", "push lên nhánh release").stdout)
        out = self.finish(p)
        self.assertEqual(out["decision"], "block")
        self.assertTrue(out["reason"].endswith("from their phone: push lên nhánh release"))
        self.assertEqual(json.loads((self.home / "waiting.json").read_text())["sessions"], {})

    def test_yes_button_and_no_question_no_wait(self):
        self.run_r("away", "on")
        self.assertIsNone(self.finish(self.start("Stop", last_assistant_message="Done, all tests pass.")))
        self.assertFalse((self.home / "sent.jsonl").exists())
        p = self.start("Stop", last_assistant_message="Want me to push?")
        self.wait_sent(1)
        self.run_r("answer", "AR1", "--pick", "yes")
        self.assertTrue(self.finish(p)["reason"].endswith(": Yes."))

    def test_away_off_leaves_it_to_the_terminal(self):
        self.run_r("away", "on")
        p = self.permission()
        self.wait_sent(1)
        self.run_r("away", "off")
        self.assertIsNone(self.finish(p))
        entry = json.loads((self.home / "waiting.json").read_text())["sessions"]["aaaa1111"]
        self.assertNotIn("remote", entry)                                 # an ordinary wait now, reminded as usual
        self.assertIn("not waiting for an answer from Telegram", self.run_r("answer", "AR1", "--pick", "allow", status=3).stderr)

    def test_not_away_or_send_failed_returns_at_once(self):
        self.assertIsNone(self.finish(self.permission()))
        self.assertFalse((self.home / "waiting.json").exists())
        self.run_r("away", "on")
        self.env["AGENT_REMINDER_NOTIFY_CMD"] = "/usr/bin/false"
        self.assertIsNone(self.finish(self.permission()))

    def test_typing_in_a_conversation_ends_away_mode(self):
        self.run_r("away", "on")
        self.assertIn("is on", self.run_r("away").stdout)
        self.run_r("track", stdin=json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "bbbb2222", "prompt": "hi"}))
        self.assertIn("is off", self.run_r("away").stdout)

    def test_needs_a_notify_command(self):
        self.env["AGENT_REMINDER_NOTIFY_CMD"] = ""
        self.assertIn("notify command", self.run_r("away", "on", status=2).stderr)


if __name__ == "__main__":
    unittest.main()
