#!/usr/bin/env python3
"""Telegram for agent-reminder: send the reminders, and (serve) receive your answers. Standard library only.

  telegram.py --html "<message>" [--buttons '<inline_keyboard JSON>']
        The notify command: sends one message to TELEGRAM_CHAT_ID, exit 0 = sent. --buttons (away mode) is refused
        with exit 2 unless `serve` is running to receive the taps, so the conversation asks in the terminal instead
        of waiting for an answer that cannot come. Prints `message_id=<id>` for the message it sent.
  telegram.py --edit <id> --html "<message>"
        Changes that message to this text (its buttons go), exit 0 = changed. reminder.py uses it to correct a
        failure message once the task is closed, in place of a second message.
  telegram.py serve
        Receives your taps and replies and passes them to reminder.py: away-mode answers, /away, /back, /done AR7.
        Only from TELEGRAM_CHAT_ID, which must be your own user id (a private chat with the bot). Telegram gives a
        bot's updates to one reader only: do not run it for a token another program already reads.

Needs $AGENT_REMINDER_HOME/telegram.env (default ~/.claude-agent-reminder/telegram.env, chmod 600):
  TELEGRAM_BOT_TOKEN=123456:ABC...
  TELEGRAM_CHAT_ID=123456789
Install both at once: ./install.sh setup --telegram (notify command + a launchd job that keeps `serve` running).
"""
import html
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

HOME = os.path.expanduser(os.environ.get("AGENT_REMINDER_HOME", "~/.claude-agent-reminder"))
ALIVE = os.path.join(HOME, "telegram-serve.alive")   # serve touches it after every read of updates
ALIVE_S = 120                                         # reads come at least every ~50 s
API = os.environ.get("TELEGRAM_API", "https://api.telegram.org")   # tests point it at a local server
TARGET = re.compile(r"\bAR\d+(?:\.\d+)?\b", re.I)    # a message or a reply showing one goes to `reminder.py say`
NOT_ABOUT_AN_AR = 4                                    # its exit status when the words are for no code
# the pick is not checked here: `reminder.py answer` knows allow, all, always, deny, yes, no, a number, and for a due task run, done, drop, z1h, z3h, zmai
BUTTON = re.compile(r"ar:(AR\d+(?:\.\d+)?):([a-z0-9]+)", re.I)
COMMANDS = [("away", "Send questions from Claude Code here, with buttons to answer"),
            ("back", "Ask in the terminal again"),
            ("done", "/done AR7 [result]: close a follow-up task or stop reminding a conversation")]
HELP = ("agent-reminder. Tap a button under a question, or reply to any message about an AR: its conversation goes on "
        "with your words. Or write the code yourself: AR7 push it.\n"
        "/away: questions from Claude Code come here\n/back: they are asked in the terminal again\n"
        "/done AR7 [result]: close a follow-up task, or stop reminding a conversation")


class BotError(Exception):
    def __init__(self, code, description):
        super().__init__("%s %s" % (code, description))
        self.code = code


def log(msg):
    print("%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg), file=sys.stderr, flush=True)


def read_env():
    vals = {}
    with open(os.path.join(HOME, "telegram.env"), encoding="utf-8") as f:
        for line in f:
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                vals[key.strip()] = value.strip().strip("\"'")
    return vals["TELEGRAM_BOT_TOKEN"], int(vals["TELEGRAM_CHAT_ID"])


class Bot:
    def __init__(self, token, chat):
        self.token, self.chat = token, chat

    def call(self, method, params, timeout=30):
        req = urllib.request.Request("%s/bot%s/%s" % (API, self.token, method), data=json.dumps(params).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = json.load(r)
        except urllib.error.HTTPError as e:
            try:
                body = json.load(e)
            except ValueError:
                body = {"error_code": e.code, "description": "HTTP %d" % e.code}
        if not body.get("ok"):
            raise BotError(body.get("error_code"), body.get("description", ""))
        return body.get("result")

    def send(self, text, buttons=None):
        params = {"chat_id": self.chat, "text": text[:4000], "parse_mode": "HTML",
                  "link_preview_options": {"is_disabled": True}}
        if buttons:
            params["reply_markup"] = {"inline_keyboard": buttons}
        try:
            return self.call("sendMessage", params)
        except BotError as e:
            if e.code != 400:
                raise
            del params["parse_mode"]   # HTML Telegram refuses (or cut at 4000): the same words, plain
            params["text"] = html.unescape(re.sub(r"<[^>]+>", "", text))[:4000]
            return self.call("sendMessage", params)

    def edit(self, message_id, text):
        """The message becomes this text, without buttons. A message that is gone raises: the caller sends a new one."""
        params = {"chat_id": self.chat, "message_id": message_id, "text": text[:4000], "parse_mode": "HTML",
                  "link_preview_options": {"is_disabled": True}}
        try:
            self.call("editMessageText", params)
        except BotError as e:
            said = str(e).lower()
            if e.code != 400:
                raise
            if "not modified" in said:   # it says so already
                return
            if "parse" not in said and "entit" not in said:   # gone, or not this bot's
                raise
            del params["parse_mode"]
            params["text"] = html.unescape(re.sub(r"<[^>]+>", "", text))[:4000]
            self.call("editMessageText", params)


def serving():
    return os.path.exists(ALIVE) and time.time() - os.path.getmtime(ALIVE) < ALIVE_S


def reminder_script():
    """The installed reminder.py (config.json, written by setup), else the one in this repository."""
    try:
        with open(os.path.join(HOME, "config.json"), encoding="utf-8") as f:
            script = json.load(f).get("script")
        if script and os.path.exists(script):
            return script
    except (OSError, ValueError, AttributeError):
        pass
    repo = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    return os.path.join(repo, "skills", "agent-reminder", "scripts", "reminder.py")


def run_reminder(*args):
    try:
        r = subprocess.run([sys.executable, reminder_script()] + list(args), capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, repr(e)
    out = r.stdout if r.returncode == 0 else (r.stderr or r.stdout)
    return r.returncode, out.strip().replace("agent-reminder: ", "", 1)


def handle(bot, update, run=run_reminder):
    """One update. Only you count: the sender and the chat must both be TELEGRAM_CHAT_ID."""
    cb = update.get("callback_query")
    msg = (cb or {}).get("message") or update.get("message") or {}
    sender = ((cb or msg).get("from") or {}).get("id")
    if sender != bot.chat or (msg.get("chat") or {}).get("id") != bot.chat:
        return log("ignored an update from %s in chat %s" % (sender, (msg.get("chat") or {}).get("id")))
    if cb:
        data = cb.get("data") or ""
        m = BUTTON.fullmatch(data)
        if not m:   # ar:done, the button left after an answer
            return bot.call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Already answered"})
        rc, out = run("answer", m.group(1), "--pick", m.group(2))
        log("tap %s → %s" % (data, rc))
        bot.call("answerCallbackQuery", {"callback_query_id": cb["id"], "text": out[:190]})
        if rc in (0, 3) and msg.get("message_id"):   # answered: keep only the pick; no longer waiting: no buttons
            rows = (msg.get("reply_markup") or {}).get("inline_keyboard") or []
            label = next((b.get("text") for row in rows for b in row if b.get("callback_data") == data), m.group(2))
            bot.call("editMessageReplyMarkup", {"chat_id": bot.chat, "message_id": msg["message_id"], "reply_markup":
                                                {"inline_keyboard": [[{"text": "✔ " + label, "callback_data": "ar:done"}]] if rc == 0 else []}})
        return
    text = (msg.get("text") or "").strip()
    replied = msg.get("reply_to_message") or {}
    shown = (replied.get("text") or "") if (replied.get("from") or {}).get("is_bot") else ""
    if text and not text.startswith("/") and (TARGET.search(text) or TARGET.search(shown)):
        rc, out = run("say", "--text=" + text, "--replied=" + shown)
        log("message about an AR → %s" % rc)
        if rc != NOT_ABOUT_AN_AR:
            return bot.send(html.escape(("✅ " if rc == 0 else "") + out))
    head, _, arg = text.partition(" ")
    name = head[1:].split("@")[0].lower() if head.startswith("/") else ""
    tap = re.fullmatch(r"done_(ar\d+)", name)   # /done_AR7, tappable in a reminder
    if tap:
        name, arg = "done", "%s %s" % (tap.group(1), arg)
    code, _, note = arg.strip().partition(" ")
    if name in ("away", "back"):
        rc, out = run("away", "on" if name == "away" else "off")
    elif name == "done" and code:
        rc, out = run("done", code.upper(), "--result",
                      "OK (Telegram): " + note.strip() if note.strip() else "OK: reported done from Telegram")
    else:
        rc, out = 0, HELP
    bot.send(html.escape(out))


def cmd_serve():
    bot = Bot(*read_env())
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))   # launchd stops it this way: still remove ALIVE
    try:
        bot.call("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in COMMANDS]})
    except (BotError, OSError) as e:
        log("setMyCommands: %s" % e)
    offset, wait = None, 0   # the first read returns at once, so ALIVE exists right away
    log("serving chat %s" % bot.chat)
    try:
        while True:
            params = {"timeout": wait, "allowed_updates": ["message", "callback_query"]}
            if offset is not None:
                params["offset"] = offset
            try:
                updates = bot.call("getUpdates", params, timeout=wait + 15)
            except BotError as e:   # 409: another program reads this bot's updates; taps cannot reach us
                log("getUpdates: %s" % e)
                time.sleep(30 if e.code == 409 else 5)
                continue
            except (OSError, ValueError) as e:   # network down, Mac waking from sleep
                log("getUpdates: %r" % e)
                time.sleep(10)
                continue
            with open(ALIVE, "w"):
                pass
            wait = 50
            for u in updates:
                offset = u["update_id"] + 1
                try:
                    handle(bot, u)
                except Exception as e:  # one bad update must not stop the bot
                    log("update %s: %r" % (u.get("update_id"), e))
    finally:
        if os.path.exists(ALIVE):
            os.remove(ALIVE)


def cmd_send(argv):
    edit = None
    if len(argv) == 4 and argv[0] == "--edit" and argv[1].isdigit():
        edit, argv = int(argv[1]), argv[2:]
    if not (len(argv) in (2, 4) and argv[0] == "--html" and argv[1] and (len(argv) == 2 or argv[2] == "--buttons")):
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    buttons = json.loads(argv[3]) if len(argv) == 4 else None
    if buttons and not serving():
        print("not sent: answer buttons need `telegram.py serve` running to receive the taps", file=sys.stderr)
        return 2
    try:
        bot = Bot(*read_env())
        if edit:
            bot.edit(edit, argv[1])
        else:
            sent = bot.send(argv[1], buttons)
            if isinstance(sent, dict) and sent.get("message_id"):
                print("message_id=%s" % sent["message_id"])   # reminder.py keeps it for --edit
    except (BotError, OSError, KeyError, ValueError) as e:
        print("not %s: %r" % ("changed" if edit else "sent", e), file=sys.stderr)
        return 1
    return 0


def main(argv):
    if argv == ["serve"]:
        cmd_serve()
        return 0
    return cmd_send(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
