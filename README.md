# agent-reminder

**English** · [Tiếng Việt](README.vi.md)

Reminders for AI agents in [Claude Code](https://claude.com/claude-code): follow-up tasks an agent promised to check later, and conversations that stopped to ask you something and are still waiting for your answer.

## What it does

Two things get reminded:

1. **Follow-up tasks.** When an agent finishes something whose result can only be checked later (tomorrow's logs, a CI run, a rollout taking effect, you trying it on a device), it records a task with enough context for a *different* session to pick it up. When the task is due, the next Claude Code session you open tells Claude about it, and Claude asks you **Run now / Snooze / Drop**. Nothing runs without your approval.
2. **Conversations waiting for you.** Hooks notice when a conversation stopped to ask you a question, show a choice box or request a permission, and you have not answered. The next session you open mentions it in one line. With push notifications turned on, you also get one combined message on your phone after 10 minutes, 1 hour and 4 hours; for a choice box it lists the options.

Every task, and every waiting conversation once it is shown to you, gets a code such as `AR7`, always shown with the name of its conversation: `AR7 (Fix login crash)`. You can close it from anywhere: tell Claude "AR7 done" in any session, run the CLI, or tap `/done_AR7` in a Telegram message if your bot handles it.

```
session A: finished, result checkable later   → reminder.py add …                  (AR7, due 15:00)
15:00, no session open                        → launchd sends one push message (only if you set it up)
15:00+, session B opens                       → SessionStart hook tells Claude that AR7 is due
session B: agent-reminder-manager agent       → quick read-only precheck → digest
           AskUserQuestion                    → Run now / Snooze / Drop
           Run                                → claim → do the work → done
```

## Requirements

- Claude Code.
- `/usr/bin/python3` 3.9 or newer. Standard library only, no packages to install.
- macOS for push notifications (they use launchd). Everything else is plain Python and Claude Code hooks, but it has only been tested on macOS.

## Install

### Codex / GPT

Run `./install.sh setup --codex` and start a new Codex session. Use `$agent-reminder` or ask to manage a local AR task. `./install.sh status --codex` checks the link; `./install.sh uninstall --codex` removes only that link. `CODEX_HOME` changes the installation directory. The Codex skill shares the existing task store with Claude, but does not install Codex hooks, track Codex conversations, start background notifications, or relay answers. Existing Claude notification settings are untouched. A local task is not a guaranteed scheduled notification; use the available scheduling tool for that.

### Claude Code

```bash
git clone https://github.com/lamhoangx/agent-reminder.git
cd agent-reminder
./install.sh setup
```

Then restart any Claude Code session that is already open, so it picks up the hooks.

`setup` is idempotent (run it again any time). It changes four things in your Claude Code config directory (`$CLAUDE_CONFIG_DIR`, default `~/.claude`):

- symlinks `skills/agent-reminder` and `agents/agent-reminder-manager.md` to this repository;
- adds 8 hooks to `settings.json` (`SessionStart`, `Stop`, `UserPromptSubmit`, `SessionEnd`, `PreToolUse` and `PostToolUse` for `AskUserQuestion`, `Notification`, `PermissionRequest`), saving the previous file as `settings.json.bak-agent-reminder`;
- adds a marked block of four rules to `CLAUDE.md`: record a follow-up task when a result can only be checked later; use this skill instead of cloud scheduled agents when you say "check back this afternoon"; act on the `[agent-reminder]` line at the start of a session; end a turn that waits for your decision with a clear question, so the hook can see it;
- creates the task store `~/.claude-agent-reminder/` on first use.

`./install.sh status` shows what is installed. `./install.sh uninstall` removes exactly the above and keeps the task store.

## Update

```bash
./install.sh update --check    # list new commits on GitHub, change nothing
./install.sh update            # pull them (fast-forward only), then run setup again
```

`update` refuses to touch a clone with local changes or local commits, and tells you what to do instead. Restart open Claude Code sessions afterwards.

## Using it

You do not type commands. The skill triggers on things like "check this again this afternoon", "remind me tomorrow", "AR7 done" or "what is still waiting for me". Behind it is one CLI:

```bash
python3 ~/.claude/skills/agent-reminder/scripts/reminder.py add \
  --title "Re-check crashes of release 3.2.0 after 24 h" \
  --due "tomorrow 9h" \
  --context "Released 3.2.0 on 11/12 (repo /abs/app, commit abc1234). Fixed an NPE at ChatScreen.kt:120." \
  --precheck "Crashlytics has a full 24 h of data for 3.2.0." \
  --run "Count NPE crashes in ChatScreen on 3.2.0. Pass: 0 crashes. Fail: report the count and add a new task."
```

A task has to carry its whole context: the session that wrote it remembers nothing when it is due. `--context` says what was done and where (repo, branch, commit, `file:line`, environment), `--run` says what to do after approval and what counts as pass or fail, and `--precheck` is an optional quick read-only check of whether it is ready.

`--due` accepts `+30m`, `+2h`, `+1d` (or `+2 hours`), `15:30` (a time that has passed means tomorrow), `tomorrow 9h`, `morning`, `noon`, `afternoon`, `evening`, `2026-12-12 09:00`, `12/12 9:00` (day/month) and `now`. Vietnamese forms such as `mai 9h` work too. The CLI prints the due time it understood, so you can check it.

| Command | Purpose |
|---|---|
| `add`, `edit` | record or change a task |
| `list`, `due`, `show [AR7]` | open tasks, tasks that are due, details |
| `claim`, `release`, `done`, `snooze`, `cancel`, `note` | run a task, give it back, close it, postpone it, drop it, record a precheck result |
| `waiting` | conversations waiting for you; `waiting --clear AR12` stops reminding one |
| `notify [--dry-run]` | send (or preview) the push message |
| `hook`, `track`, `where` | `hook` and `track` are called by Claude Code hooks; `where` prints the store directory |

How the skill behaves in a session (the digest, the Run / Snooze / Drop question, claiming a task, closing it with a result) is in [skills/agent-reminder/SKILL.md](skills/agent-reminder/SKILL.md). Hook events, the store, timing rules and troubleshooting are in [skills/agent-reminder/references/operations.md](skills/agent-reminder/references/operations.md).

### When a conversation counts as waiting

A conversation is waiting when its last message ends with a question (a `?` outside code and URLs, or a request such as "want me to…"), when an `AskUserQuestion` box is open, or when a permission prompt is showing. It stops waiting when you type, answer the box, or end the session. Waiting for more than 48 hours is forgotten. Hooks skip unattended runs (`claude -p`), tell scheduled tasks to ignore the start-of-session block, and never block a session: errors go to `~/.claude-agent-reminder/hook.log`.

## Without Telegram (the default)

`./install.sh setup` on its own sends nothing anywhere: no bot, no background job, nothing leaves your machine. Reminders show up inside Claude Code instead:

- **Due tasks.** When you start a new session (or run `/clear`) after a task is due, Claude is told about it and asks you **Run now / Snooze / Drop**. A resumed session is not told.
- **Waiting conversations.** The first reply of the next new session starts with one line naming the other conversations still waiting for you: their AR codes and what each one asks.
- **Any time.** Ask Claude "what is still waiting for me" or "any follow-up tasks left", or run `reminder.py list` and `reminder.py waiting` yourself.
- **Closing.** Tell Claude "AR7 done" in any session, or run `reminder.py done AR7 --result "…"`. `reminder.py waiting --clear AR12` stops reminding a conversation.

What you miss without Telegram: a reminder while no session is open, and answering prompts from your phone (away mode). Add it later with `./install.sh setup --telegram`; `./install.sh setup --no-telegram` goes back to this.

## Telegram: reminders on your phone, answers from it (optional)

To get reminders on your phone and answer from it:

1. Create a bot with [@BotFather](https://t.me/BotFather) and send it any message, so it may write to you. Find your own user id (for example with [@userinfobot](https://t.me/userinfobot)).
2. Create `~/.claude-agent-reminder/telegram.env` and `chmod 600` it:
   ```
   TELEGRAM_BOT_TOKEN=123456:ABC...
   TELEGRAM_CHAT_ID=123456789
   ```
3. Run `./install.sh setup --telegram`.

That starts two launchd jobs. One checks every 5 minutes and sends reminders through [examples/telegram.py](examples/telegram.py). The other keeps `telegram.py serve` running: it receives your taps and replies (only from `TELEGRAM_CHAT_ID`) and handles `/away`, `/back` and `/done AR7`. Telegram gives a bot's messages to one reader only, so use a bot that no other program reads. `./install.sh setup --no-telegram` stops both jobs.

Timing: a waiting conversation is reminded after 10 minutes, then 1 hour, then 4 hours (at most three times, at least 30 minutes apart), merged into one message. A due task is reminded once. `reminder.py notify --dry-run` prints the message without sending it. Each message has a tappable `/done_AR7` line that closes the item.

**Your own channel instead.** `./install.sh setup --notify-cmd /path/to/script` sends reminders through any script called as `<script> --html "<Telegram-flavoured HTML message>"` that exits 0 when the message was sent. To make `/done_AR7` work there, your bot runs `reminder.py done AR7 --result "…"`; the path of `reminder.py` is under the `script` key of `~/.claude-agent-reminder/config.json`. Without such a bot, close items by telling Claude "AR7 done".

You can also give one repository its own channel with `~/.claude-agent-reminder/routes.json` (see section 7 of `references/operations.md`).

## Answer from your phone (away mode)

Away mode lets you answer a permission prompt, an `AskUserQuestion` box, or a question Claude ends its reply with, from Telegram instead of the terminal. It works out of the box with `setup --telegram`. With your own notify command, your bot has to receive the taps (see "Bot side" below). When nothing reads the taps, the message is not sent and the terminal asks at once.

```bash
~/.claude/skills/agent-reminder/scripts/reminder.py away on     # or /away in your bot
~/.claude/skills/agent-reminder/scripts/reminder.py away off    # or /back; typing in any conversation also turns it off
```

While it is on, in every Claude Code conversation on this machine:

- a permission prompt is sent with **Allow** / **Deny** buttons. Replying to the message with text denies the request and passes your words to Claude ("push to a branch instead");
- when Claude Code offers a "don't ask again" choice for the request, a third button **Always allow** applies it: the rule or folder Claude Code suggests (the message names it, and whether it lasts for this session or is saved in the project). It never changes the permission mode;
- an `AskUserQuestion` box is sent as one message per question, one button per option. A reply with your own text, or with option numbers such as `1,3`, also works;
- a reply that ends with a question (the same rule as "waiting", above) is sent with the end of the reply and **Yes** / **No** buttons. Reply to the message in your own words to say anything else: Claude gets your answer and goes on. Claude Code delivers it as hook feedback, not as your message, so for an irreversible step (push, deploy) the skill tells Claude to ask again with a choice box, whose answer counts as yours;
- the conversation waits for your answer. After 4 hours without one, after `away off`, or if the message could not be sent, the terminal asks as usual. Nothing is ever allowed by default.

Each ask gets its own code (`AR12`, or `AR12.2` for question 2), so a button on an older message never answers a newer one.

**Bot side.** Buttons carry `callback_data` of the form `ar:<code>:<pick>`, and the notify command gets them as an extra argument: `<script> --html "<message>" --buttons '<inline_keyboard JSON>'`. A script that cannot show them must exit non-zero. Your bot, after checking that the tap or reply comes from you:

```bash
reminder.py answer AR12 --pick allow            # a button: allow | always | deny | yes | no | an option number
reminder.py answer AR12.2 --text "your words"   # a reply to the message: the first AR code in it is the target
```

Exit 0 prints a one-line confirmation, exit 3 means the code no longer takes an answer (answered, timed out, or not an away-mode ask: treat the reply as an ordinary message).

## Privacy

Everything stays on your machine, in `~/.claude-agent-reminder/`: `tasks.json`, `waiting.json` (session id, working directory, repository name, conversation title and the last question), `archive.jsonl`, `hook.log`, `notify.log`, `config.json`, `routes.json`, `away.json` (present while away mode is on), `telegram.env`, `telegram-serve.log`. Tasks hold whatever the agent writes in `--context`; the skill tells it never to write secrets.

The only thing that leaves the machine is the push message, and only if you configured a notify command. It contains conversation titles, repository names and the text of the questions; in away mode also the command, file path or other input of each permission request. With `setup --telegram` that goes to Telegram's servers, and `telegram.py serve` reads the messages you send to your bot.

## Environment variables

| Variable | Effect |
|---|---|
| `CLAUDE_CONFIG_DIR` | Claude Code config directory used by `setup` (default `~/.claude`) |
| `AGENT_REMINDER_HOME` | task store location (default `~/.claude-agent-reminder`) |
| `AGENT_REMINDER_OFF=1` | switch the hooks off for one session |
| `AGENT_REMINDER_FORCE=1` | run the hooks in `claude -p` too (for testing) |
| `AGENT_REMINDER_NOTIFY_CMD` | use this notify command instead of the one in `config.json` (for testing) |

## Repository layout

```
install.sh                         setup, uninstall, status, log, update
skills/agent-reminder/             SKILL.md, references/operations.md, scripts/reminder.py (hooks, CLI, notify), scripts/install.py
agents/agent-reminder-manager.md   read-only agent that prechecks due tasks before you approve them
examples/telegram.py               Telegram: the notify command (send) and the reader of your answers (serve)
tests/test_agent_reminder.py       unit tests
```

## Development

```bash
python3 -m unittest tests.test_agent_reminder
```

The tests use temporary directories and replace every launchd call, so they never touch your real install. Do not run `setup` against a scratch `CLAUDE_CONFIG_DIR`: the launchd label is global and the job would be re-pointed at it.

## License

MIT, see [LICENSE](LICENSE).
