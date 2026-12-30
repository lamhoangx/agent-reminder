# agent-reminder

**English** · [Tiếng Việt](README.vi.md)

Reminders for AI agents in [Claude Code](https://claude.com/claude-code). Work an agent promised to check later does not get forgotten, and a conversation waiting for your answer does not go unnoticed.

![How agent-reminder works](docs/images/how-it-works.svg)

## What it does

- **Follow-up tasks.** When a result that matters does not exist yet (live numbers, a production rollout, someone else's answer), the agent records a task with its full context. Work whose tests pass is done and gets no re-check. When the task is due, the next session asks you **Run in a new tab / Snooze / Drop**, once its own work is done. Nothing runs without your approval.
- **Conversations waiting for you.** A conversation stopped on a question, a choice box or a permission prompt, and you have not answered. The next session tells you in a short list, one line per conversation, at the end of its own work, never in the middle of it.
- **One code per item**, always shown with its conversation name: `AR7 (Fix login crash)`. Say "AR7 done" in any session to close it.
- **Your phone (optional).** Telegram reminders while no session is open, and answers to prompts from your phone (away mode).

## Install

```bash
git clone https://github.com/lamhoangx/agent-reminder.git
cd agent-reminder
./install.sh setup
```

Then restart any Claude Code session that is already open.

- **Requirements:** Claude Code and `/usr/bin/python3` 3.9+ (standard library only). Tested on macOS only; phone push needs macOS (launchd).
- **Status / uninstall:** `./install.sh status`, `./install.sh uninstall` (your tasks are kept).
- **Update:** `./install.sh update --check` lists new commits, `./install.sh update` pulls them (fast-forward only) and runs setup again.
- **Codex:** `./install.sh setup --codex` (add `--codex` to `status` and `uninstall` too). It shares the task store with Claude, but has no hooks, no conversation tracking and no notifications.

<details>
<summary>What <code>setup</code> changes</summary>

In `$CLAUDE_CONFIG_DIR` (default `~/.claude`). You can run it again at any time.

- Symlinks `skills/agent-reminder` and `agents/agent-reminder-manager.md` to this repository.
- Adds 8 hooks to `settings.json` (backup: `settings.json.bak-agent-reminder`): `SessionStart`, `Stop`, `UserPromptSubmit`, `SessionEnd`, `PreToolUse` and `PostToolUse` for `AskUserQuestion`, `Notification`, `PermissionRequest`.
- Adds a marked block of 4 rules to `CLAUDE.md`:
  - record a task only when a result that matters does not exist yet, not to re-check work whose tests pass;
  - use this skill instead of cloud agents for "check back this afternoon";
  - act on the `[agent-reminder]` line at session start;
  - end a turn that waits for you with a clear question.
- Creates the task store `~/.claude-agent-reminder/` on first use.

</details>

## Use it

Talk to Claude normally. There are no commands to learn.

| You say | What happens |
|---|---|
| "check this again this afternoon" | a follow-up task due this afternoon |
| "remind me tomorrow at 9" | a follow-up task due tomorrow 9:00 |
| "AR7 done" | AR7 is closed, your words become its result |
| nothing, and what AR7 asks for is already done | Claude checks it (the commit is on the remote, CI passed), closes AR7 and tells you in one line. It asks when you still have something to choose |
| "snooze AR7 until 17:00", "drop AR7" | postpone it, drop it |
| "what is still waiting for me" | tasks and conversations still open |

Vietnamese works too: "mai nhắc tôi", "AR7 xong".

When a task is due, the next session you open (or `/clear`) looks like this:

![A due task at the start of a session](docs/images/session.svg)

- A read-only agent prechecks the task first (is the data there yet?).
- **Run in a new tab:** a new Claude Code tab opens for the task (in VS Code, press Enter there; in tmux, iTerm2, Terminal or WezTerm it starts on its own). That tab claims the task, does it and closes it; the conversation you are in keeps going.
- A resumed session is not told. Open a new one.

<details>
<summary>The CLI behind it</summary>

The skill calls one script. A task carries its whole context, because the session that runs it remembers nothing:

```bash
python3 ~/.claude/skills/agent-reminder/scripts/reminder.py add \
  --title "Re-check crashes of release 3.2.0 after 24 h" \
  --due "tomorrow 9h" \
  --context "Released 3.2.0 on 11/12 (repo /abs/app, commit abc1234). Fixed an NPE at ChatScreen.kt:120." \
  --precheck "Crashlytics has a full 24 h of data for 3.2.0." \
  --run "Count NPE crashes in ChatScreen on 3.2.0. Pass: 0 crashes. Fail: report the count and add a new task."
```

- `--context`: what was done and where (repo, branch, commit, `file:line`, environment).
- `--run`: what to do after approval, and what counts as pass or fail.
- `--precheck` (optional): a quick read-only check of whether it is ready.
- `--due`: `+30m`, `+2h`, `+1d`, `15:30` (a past time means tomorrow), `tomorrow 9h`, `morning`, `noon`, `afternoon`, `evening`, `2026-12-12 09:00`, `12/12 9:00` (day/month), `now`, or `mai 9h`. The CLI prints the time it understood.

| Command | Purpose |
|---|---|
| `add`, `edit` | record or change a task |
| `list`, `due`, `show [AR7]` | open tasks, due tasks, details |
| `open AR7 [--dry-run]` | open a new tab that runs the task |
| `claim`, `release`, `done`, `snooze`, `cancel`, `note` | run, give back, close, postpone, drop, record a precheck |
| `waiting` | conversations waiting for you; `waiting --clear AR12` stops reminding one |
| `notify [--dry-run]` | send (or preview) the push message |
| `hook`, `track`, `where` | called by the hooks; `where` prints the store directory |

More: [SKILL.md](skills/agent-reminder/SKILL.md) (how the skill behaves in a session), [operations.md](skills/agent-reminder/references/operations.md) (hooks, store, timing, troubleshooting).

</details>

<details>
<summary>When does a conversation count as waiting?</summary>

- **Waiting:** its last message ends with a question (a `?` outside code and URLs, or "want me to…"), an `AskUserQuestion` box is open, or a permission prompt is showing.
- **Not waiting any more:** you type, answer the box, or end the session. After 48 hours it is forgotten.
- Hooks skip unattended runs (`claude -p`) and never block a session. Errors go to `~/.claude-agent-reminder/hook.log`.

</details>

## Telegram (optional)

Without Telegram (the default) **nothing leaves your machine**: reminders show up only inside Claude Code. With Telegram you also get:

- **Reminders while no session is open:** a waiting conversation after 5, 15 and 45 min; a due task once. Everything goes in one merged message.
- **A reminder does not go stale:** once you answer at the computer, the message on your phone changes to "No longer waiting … answered at the computer at 14:35".
- **Reply to go on:** reply to any message about an AR and its conversation goes on with your words.
- **Approve a due task on your phone:** Run / Snooze / Drop buttons, and Run opens a new conversation that reports back.
- **Away mode:** answer permission prompts, choice boxes and Claude's questions from your phone.

![A reminder and an away-mode prompt on Telegram](docs/images/telegram.svg)

**Set up (about 5 minutes):**

1. Create a bot with [@BotFather](https://t.me/BotFather) and send it any message. Get your user id from [@userinfobot](https://t.me/userinfobot).
2. Create `~/.claude-agent-reminder/telegram.env`, then `chmod 600` it:
   ```
   TELEGRAM_BOT_TOKEN=123456:ABC...
   TELEGRAM_CHAT_ID=123456789
   ```
3. Run `./install.sh setup --telegram`.

- This starts two launchd jobs: one checks every 5 minutes and sends reminders, one reads your taps and replies (only from `TELEGRAM_CHAT_ID`).
- Use a bot that no other program reads (Telegram gives a bot's messages to one reader only).
- Tap `/done_AR7` in a message to close that item.
- Turn it off: `./install.sh setup --no-telegram`.
- Messages in Vietnamese: add `"lang": "vi"` to `~/.claude-agent-reminder/config.json`.
- The "About" line of a waiting conversation sums up what you typed there: one short Haiku call on that conversation's own account. `"summary_model": ""` in the same file turns it off; your latest words stand there instead.

### Reply to go on

Reply to a message about an AR, or write its code yourself (`AR7 push it`). Away mode is not needed, and the question may be old or already answered. A message that only asks what the code is (`which project is AR7`, `AR7 là của project nào`) is answered at once with its conversation, repo and folder; it is not passed to the conversation.

1. The conversation behind the code gets your words and runs one more turn, in a `claude` process of its own. If it is working, your message waits until it finishes.
2. The result comes back under the same code. Reply to it to go on.
3. If the conversation can no longer be opened, or a follow-up task has none, a new one starts in the same folder.

- **Results and replies come as a list:** the result in the first line, then one idea per bullet, what belongs under an idea one level in, and no idea longer than two lines on a phone (80 characters). A paragraph goes back to Claude to be written again before you see it.
- **Permission requests go to your phone in words, without code:** what the step is for and what it changes, in Claude's own sentence; the kind of step (a command, a file edit, another machine); and ⚠️ when it deletes, pushes, sends, discards changes or stops processes. **Details** sends the command or the change as a separate message and decides nothing. A request Claude did not explain goes back to it for that sentence before you see it. These turns always use the `default` permission mode, even if the tab skips permission prompts.
- **A request left unanswered ends the turn**: after 4 hours, or when you stop reminding its code. Claude does not try another way under a new code; the result says what it asked, when, and that the step did not run.
- **Fewer requests:** with `"auto_allow": true` in `config.json`, such a turn does not ask for what only reads, or writes data: read commands, downloads into a temporary folder, new files and notes in the project, `ssh host` with a read command, Python scripts that do no more than that. Deleting, moving, changing code or settings, git changes, sending, pushing, secrets, and anything it does not recognise still ask, with the reason after ⚠️. It opens the scripts a command runs and judges what is in them. It guards against mistakes, it is not a sandbox.
  - Your own `ssh` wrapper: `"remote_shells": [["~/bin/box", "sh"]]` makes `box sh '<command>'` count as `ssh host '<command>'`.
- **Allow all, this turn** stops the asking until Claude has replied: everything then runs, deleting, pushing and sending included. The result lists what ran that way. Your `deny` rules still apply.
- A tab that already has the conversation open does not show the turn. Claude is told what it missed at your next message there. To see it: ⌘R in the Claude desktop app, elsewhere close the conversation and open it again.
- `claude` is taken from `claude_cmd` in `config.json`, then `PATH`, then the VS Code extension.
- **Which model:** a conversation keeps the model it was last on. A due task starts a new one, on the default model: `"model": "claude-sonnet-5-6"` in `config.json`, without it Claude Code's own default. Better to set it: `/model <name>` typed in any one conversation changes Claude Code's default for all of them.
- **Which account:** a due task runs on the Claude Code config dir it was recorded in. To run every due task on one account instead: `"task_account": "~/.claude"` in `config.json`. What the task record says goes to that account. A reply of yours to a conversation that exists stays on that conversation's account.
- **The account may not use that model right now** ("Fable 5.2 requires usage credits…", "You've hit your Opus limit…", no access): the turn goes on in the same conversation on the default model, and the result says so. The conversation stays on it. Refused as well: `opus`, then `sonnet`. Another list: `"fallback_models": ["sonnet"]`; `[]` turns it off.
- **The account is at its 5-hour or weekly limit:** that stops every model, so the turn waits. Telegram says until when (💤), and after the reset it goes on by itself in the same conversation, without repeating what was done. Other due tasks of that account wait too; another account's tasks still run. Stopped a fourth time in a row, it is reported as failed. To go on earlier, reply `run`.
- **A second account to go on with meanwhile:** `"fallback_accounts": ["~/.claude"]` in `config.json`, config dirs tried in order. A due task refused by a usage limit starts again at once, in a new conversation, on the first of them that is not at its own limit, and the result message says so. The reset time of the first account is kept: until then its turns start on the fallback, after it they are on their own account again. A conversation that exists is never moved there (Claude Code refuses it: its history would go to the other account), so a reply of yours waits for the reset. What the task record says does go to the fallback account: list only accounts that may see your tasks.

### Approve a due task on your phone

By default a due task is offered in the next conversation you open, which can interrupt what you are doing there. With `"task_approval": "phone"` in `config.json` (`setup --telegram` sets it) that never happens:

1. When the task is due you get one message for it: what it will do, and the buttons **Run**, **Done**, **Drop**, **1 hour**, **3 hours**, **Tomorrow 9h**. No conversation at your computer mentions it.
2. **Run** starts a new conversation in the folder where the task was recorded. It claims the task, does it and closes it. Permission requests go to your phone as in the section above, so approving the task does not approve a push or a deploy inside it.
3. The result comes back under the task's code, with whether the task is done. Reply to it to go on in that conversation.

- Instead of tapping, reply to the message with `run`, `drop` or `snooze 17h`.
- If the buttons cannot be shown, or you decide nothing for 4 hours, a conversation offers the task again as before.
- A run that fails leaves the task open: reply `run` to try again. If a conversation at the computer closes it instead, the failure message itself changes to say so (✅ done with its result, or 🗑 dropped), so the failure is not the last word on your phone. A notify command of your own that cannot change a message gets a second message instead (`references/operations.md`, section 1: `message_id=` and `--edit`).
- **No tap at all:** `"task_approval": "auto"` starts a due task by itself, one at a time, and sends only its result and what it must ask. Use it with `"auto_allow": true`. A run that fails is not started again by itself.
- **Linked tasks:** `add --after AR7` waits until AR7 is closed, then starts with its result; a task recorded while running AR7 is linked to it by itself. The last one reports the whole chain. If AR7 failed, you are asked first. Runs that start by themselves or from your phone take turns changing a folder: the second waits, reading stays free.
- **Run or not, once:** `"turn_approval": "once"` (use it with `"auto_allow": true`). A turn you started, by a message or by Run, then goes on to the end by itself: code edits, tests, builds and local commits run without a request, a choice box takes the recommended option, and a question at the end of a reply is answered with "do what you recommend" (3 times a turn at most). Deleting, `git push` and other git commands that discard or publish, sending, other machines, databases, secrets and settings, and connectors that act on a service still ask, each time. A task that started by itself asks **Run / Deny** once, at its first request that is not a read or a data write. The result lists what ran without asking and what was decided for you. A script it cannot read runs too: it guards against mistakes, it is not a sandbox.

### Away mode

- **On:** `/away` in the bot, or `reminder.py away on`.
- **Off:** `/back`, `reminder.py away off`, or type in any conversation.

While it is on, every Claude Code conversation on this machine sends its asks to your phone and waits:

| Ask | On your phone |
|---|---|
| Permission prompt | what it is for, in words, with **Allow** / **Deny** and **Details** (the command or the change), plus **Always allow** when Claude Code offers "don't ask again". Replying with text denies and passes your words to Claude. |
| `AskUserQuestion` box | one button per option, or reply with text or numbers like `1,3` |
| Reply ending in a question | **Yes** / **No**, or reply in your own words |

- No answer after 4 hours, away mode off, or the message could not be sent: the terminal asks as usual.
- **Nothing is ever allowed by default**, and the permission mode is never changed.
- For an irreversible step (push, deploy), Claude asks again with a choice box, because a text reply reaches Claude as hook feedback, not as your message.

<details>
<summary>Use your own channel instead of Telegram</summary>

- `./install.sh setup --notify-cmd /path/to/script`: the script is called as `<script> --html "<Telegram-flavoured HTML>"` and exits 0 once sent.
- **Buttons (away mode, approving a due task):** it also gets `--buttons '<inline_keyboard JSON>'`, with `callback_data` = `ar:<code>:<pick>`. A script that cannot show buttons must exit non-zero; the terminal then asks at once.
- **Your bot**, after checking that the tap or reply comes from you, runs:
  ```bash
  reminder.py answer AR12 --pick allow            # allow | always | deny | code | yes | no | an option number
  reminder.py answer AR7 --pick run               # a due task: run | drop | z1h | z3h | zmai (snooze 1 h / 3 h / tomorrow 9h)
  reminder.py answer AR12.2 --text "your words"   # a reply: the first AR code in the message is the target
  reminder.py done AR7 --result "…"               # for /done_AR7
  ```
  Exit 3 means the code takes no answer any more: treat the reply as an ordinary message. Exit 5 (`code`, the Details button) means the command or the change was sent as its own message and nothing is decided yet: keep the buttons. The path of `reminder.py` is the `script` key in `~/.claude-agent-reminder/config.json`.
- **Per repository:** `~/.claude-agent-reminder/routes.json` sends one repo's reminders to its own channel; with `"phone": true` that repo's own bot gets everything about it, buttons included (section 7 of [operations.md](skills/agent-reminder/references/operations.md)).

</details>

## Privacy

- Everything stays in `~/.claude-agent-reminder/` on your machine.
- Only the push message leaves it, and only if you set one up. It holds conversation titles, repository names and question text; in away mode, and in a turn you started from your phone, also what each permission request is for, and the command or the change itself when you tap **Details** (its first 100 characters when Claude gave no words for it).
- The skill tells agents never to write secrets into a task.

<details>
<summary>Files, environment variables, repository layout, tests</summary>

**Files** in `~/.claude-agent-reminder/`: `tasks.json`, `waiting.json` (session id, working directory, repository, conversation title, last question), `archive.jsonl`, `hook.log`, `notify.log`, `config.json`, `routes.json`, `away.json` (while away mode is on), `telegram.env`, `telegram-serve.log`.

| Variable | Effect |
|---|---|
| `CLAUDE_CONFIG_DIR` | Claude Code config directory used by `setup` (default `~/.claude`) |
| `AGENT_REMINDER_HOME` | task store location (default `~/.claude-agent-reminder`) |
| `AGENT_REMINDER_OFF=1` | hooks off for one session |
| `AGENT_REMINDER_FORCE=1` | run the hooks in `claude -p` too (for testing) |
| `AGENT_REMINDER_NOTIFY_CMD` | use this notify command instead of the one in `config.json` (for testing) |

```
install.sh                         setup, uninstall, status, log, update
skills/agent-reminder/             SKILL.md, references/operations.md, scripts/reminder.py, scripts/install.py
agents/agent-reminder-manager.md   read-only agent that prechecks due tasks
examples/telegram.py               Telegram: sends reminders, reads your answers (serve)
tests/test_agent_reminder.py       unit tests
```

Tests: `python3 -m unittest tests.test_agent_reminder`. They use temporary directories and replace every launchd call. Do not run `setup` against a scratch `CLAUDE_CONFIG_DIR`: the launchd label is global.

</details>

## License

MIT, see [LICENSE](LICENSE).
