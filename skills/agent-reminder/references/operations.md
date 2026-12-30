# agent-reminder: install, operations, inside the hooks
Read this when installing on a new machine, changing `reminder.py` / the hooks / push messages / routes, or when messages do not arrive or hooks do not run.
Day-to-day use (recording tasks, approving, reporting done) only needs `SKILL.md`.
Contents: 1. Install · 2. Store and logs · 3. Hooks · 4. Tracking waiting conversations · 5. Scheduled runs ·
6. Push reminders · 7. Per-repo channels · 8. Environment variables · 9. Tests
## 1. Install
- At the root of the agent-reminder repo run `./install.sh setup` (remove: `uninstall`, view: `status`, reminder logs: `log`).
  It symlinks the skill and the agent into `$CLAUDE_CONFIG_DIR` (default `~/.claude`), adds 8 hooks to `settings.json`
  (the previous file is saved as `settings.json.bak-agent-reminder`), and adds a rule block between the markers
  `agent-reminder:start / end` to `CLAUDE.md`. Safe to run any number of times. Open sessions must be restarted to get the hooks.
- Telegram, optional: with `~/.claude-agent-reminder/telegram.env` (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` = the user's own
  id), `./install.sh setup --telegram` sets `notify_cmd` to `examples/telegram.py` and `telegram_serve: true` in config.json,
  and starts a second launchd job `local.agent-reminder-telegram` (KeepAlive) running `telegram.py serve` (section 6).
- Your own channel instead: `./install.sh setup --notify-cmd <script>` starts launchd (every 5 minutes), sends
  through `<script> --html "<message>"` (Telegram HTML, exit 0 = sent; optional: print `message_id=<id>` for the message
  and take `--edit <id> --html "<message>"`, exit 0 = that message now says this and has no buttons, so a failed run's
  message is changed in place when its task is closed at the computer, and a reminder when its conversation no longer
  waits; without it a second message says the first, and the reminder stays as it was) and remembers the command in
  `~/.claude-agent-reminder/config.json` (key `notify_cmd`) and drops `telegram_serve`. A plain `setup` keeps both;
  `setup --no-telegram` forgets them and stops both jobs. Without a notify command, follow-up tasks still show at the start of a new session, just no messages.
- Update from GitHub: `./install.sh update` (fast-forward only; refuses local changes or local commits; then runs `setup`
  again with the new `install.py` in a new process, only if the skill is installed from this clone). `update --check` only
  lists the new commits.
- In the same file, the key `script` is the path of the installed `reminder.py`. A bot that wants to report done from the
  phone (`/done AR7`) runs `<script> done AR7 --result "…"`.
## 2. Store and logs
`~/.claude-agent-reminder/`:
- `tasks.json`: follow-up tasks, guarded by flock (many sessions can write at once).
- `waiting.json`: conversations waiting for the user (`sessions`); which conversation each code stands for, kept 30 days
  (`codes`); turns running from the phone (`runs`), turns an open tab has not been told about (`phone`) and messages of the user
  that a usage limit stopped (`held`); the reminders that can still be changed, each with the conversations as it showed
  them (`reminders`, kept while one of them waits, 48 hours at most). A conversation answered at the computer: the hook
  marks it there (`wait_over`) and starts `reminder.py settle`, which changes the message to "No longer waiting … answered
  at the computer at 14:35" (`notify.log`: `via=over:edit`). Every other way a wait ends is seen by `notify`, within 5 minutes.
- `archive.jsonl`: tasks done / dropped more than 14 days ago.
- `hook.log`: one line for every SessionStart run, every session that starts / stops waiting, every scheduled run that withdraws offers.
- `notify.log`: every push message sent.
- `config.json`: `notify_cmd` and `script` (section 1), optional `claude_cmd` (the `claude` that runs turns from the phone),
  `model` (the default model: the conversations due tasks start, and where a refused turn goes; without it Claude Code's `model`
  setting, which `/model <name>` typed in any conversation overwrites for all), `fallback_models` (what follows when the turn's
  model is refused, see `MODEL_REFUSED`: default the default model, then `["opus", "sonnet"]`; `[]` turns it off),
  `task_account` (config dir every due task's new conversation starts on; default none: the dir the task was recorded in),
  `fallback_accounts` (config dirs a turn may run on while its own account is at its usage limit; default none, section 6) and
  `lang` (`vi`: Telegram messages in Vietnamese; default English). `routes.json`: per-repo channels (section 7).
- `away.json`: exists while away mode is on (section 4).
A task `running` for more than 6 hours counts as stuck and is offered again. A task offered in another session within the last
20 minutes is not offered again in a new session (`OFFER_QUIET_MIN`).
## 3. Hooks
- `SessionStart` matcher `startup|clear` → `reminder.py hook`. Only sessions with a person at them (`claude -p`, ATTENDED=0, is skipped).
- `Stop`, `UserPromptSubmit`, `SessionEnd`, `PreToolUse` / `PostToolUse` matcher `AskUserQuestion`, `Notification`
  matcher `permission_prompt|elicitation_dialog`, `PermissionRequest` (all tools) → `reminder.py track`.
- `Stop`, `PreToolUse` (AskUserQuestion) and `PermissionRequest` have a timeout of 4 h 2 min (`install.py AWAY_TIMEOUT`, one step
  above `reminder.py AWAY_WAIT_MIN`): in away mode they wait for the answer from Telegram. Otherwise they return at once.
- Hooks never block a session: errors only go to `hook.log`.
- A turn from the phone runs with `AGENT_REMINDER_PHONE=<its key in "runs">`: `track` then only relays its `PermissionRequest`, away mode
  or not, one at a time. "Allow all, this turn" sets `allow_all` in that entry; it goes away with the entry when the turn ends.
- `"turn_approval": "once"` in `config.json` (or `AGENT_REMINDER_TURN_APPROVAL=once`): in such a turn `track` also takes `Stop` and
  `PreToolUse` (AskUserQuestion), see `phone_decides`: the recommended option, or a Stop block (`GO_ON`, at most `GO_ON_MAX` a turn; a
  question line starting with ❓ goes to the user). Requests: `autoallow.stops` + `risks` say what still asks; the rest runs and is
  listed in the result (`allowed`, `chosen` in the "runs" entry). `unapproved` marks a task started by `task_approval: auto`: its
  first request that is no read or data write asks Run / Deny for all of it. Requests are numbered under the code the user wrote to.
## 4. Tracking waiting conversations
| Event | Recorded as |
|---|---|
| `Stop`: the last 3 lines of the reply hold a question (a `?` outside code / URLs, or a request: "want me to…", "do you want…", "please confirm…", or the Vietnamese "bạn muốn…", "cần bạn chọn…"; a request after a negation in the same sentence, "không còn cuộc nào chờ bạn trả lời", "nothing … to confirm", reports a state and does not count: AR120, 16/12/2026) | waiting: question |
| `PreToolUse` AskUserQuestion (a choice box is open) | waiting: question |
| `Notification` permission_prompt / elicitation_dialog | waiting: permission (a choice box also sends one about 6 s after it opens: the question wait recorded by `PreToolUse` stays) |
| The user types (`UserPromptSubmit`), answers the choice box (`PostToolUse`), closes the session (`SessionEnd`), a `Stop` with no question | no longer waiting |
- The notice relaying other conversations closes the reply that finishes the session's own work: the line `Other
  conversations waiting for you:`, then one `- ` list item per conversation, `AR12 (conversation name): what it asks`. It
  was one line until 25/12/2026 (the user could not take in four conversations run together in one line) and the first
  line of the first reply until 16/12/2026. It is not a question of the session writing it. If it
  counted, every relay line would become a new waiting conversation and the next session would relay it again, without end.
  `is_relay_line` skips a line holding the AR code of another waiting conversation, or an AR code together with "another
  conversation" / "asked … ago" / "is waiting for you" / "(conversation …" (and the Vietnamese "conversation khác" / "đang chờ" /
  "hỏi … trước").
- The list is skipped as a whole (`tail_rows`): its header (a line ending with `:` that holds those relay words, right
  above a line starting with an AR code) and the lines under it that start with an AR code, with or without a list
  mark. Line by line it would not hold: the header has no AR code ("Cuộc khác đang chờ bạn trả lời:" asks by its words),
  and an item can name a task's code (a wait tagged "(task)" is not among the conversation codes) with words that ask
  ("- AR403 (…): chờ bạn duyệt kế hoạch"). The whole list counts as one of the last 3 lines, so a question of the
  session's own right above it is still found.
- That notice is written once per conversation. `waiting.json` key `relays` keeps the sessions whose start listed waiting
  conversations: `told` at `SessionStart`, `used` at the first `Stop` with no question or with a relay line or list in its
  last 3 lines (`relays_wait`), then the next `UserPromptSubmit` of that session prints `RELAY_USED` (do not write the list again)
  and drops the entry; a scheduled run or a run tab drops it at once. 16/12/2026 a session read "once only" at its start and
  still repeated the line in 5 replies over 5 hours, 4 after the other conversation was answered (AR122). `hook.log`:
  `Stop relay used`, `UserPromptSubmit relay notice`.
- No hook reports that a permission prompt was answered: if the transcript grows more than 20 seconds after the prompt, it counts
  as answered. Waiting for more than 48 hours is dropped.
- A conversation gets its AR code only when it is shown to the user (session-start hook, push message, `list`, `waiting`), so a
  question answered right away does not use up a number. A conversation that keeps waiting but changes its question keeps its
  code; when it stops waiting, the code goes with it.
- A waiting question that holds the code of an open task (pending / running) in the question itself (the sentence ending in `?`)
  or at its start (`AR7 …`, `asking_part()`) is attached to that task (`about_task`, `task_of()`) and gets no code of its own:
  it is shown under the task's code, tagged "(task)". A code only mentioned in another sentence ("Commit X? AR35 will check
  later") still makes a new question with its own code. `fold_task_waits()` keeps one line per task at session start and in
  push messages (other conversations asking about the same task are not reminded while one stands for it). A task that a
  conversation is asking about is not offered again at session start (no `offers` recorded) and is not pushed on its own; once
  that conversation stops waiting while the task is still open, the task follows the normal rules again. `done` / `cancel` with
  a task code closes the task and removes the waits attached to it; `waiting --clear` with a task code only removes the waits.
  Decision of 13/12/2026 (AR36 duplicated AR35, AR34 duplicated AR9).
- The same rule for a code that is no longer an open task (`old_code_of()`: issued, i.e. below `next_id`, but a finished or dropped
  task or an answered conversation's code): the wait is stored with `about_code`, shown under that code tagged "(old code)",
  takes no new number (`assign_wait_codes` skips it) and is folded to one line per code. `done` / `cancel` / `waiting --clear`
  with the code remove it (`waiting_by_code`, `drop_task_waits` also look at `about_code`). A number never issued (≥ `next_id`)
  stays an ordinary new question. Decision of 15/12/2026: "AR84 là task nào" was answered with a question about AR84, which
  took AR88 for the same matter.
- `ask_text()` removes quoted text (`QUOTED`: `"…"`, `“…”`, `«…»`) before looking for `?` and `ASK_WORDS`: a reply that only
  quotes an older conversation's question is not a wait (15/12/2026, same incident). Relay detection still sees the quotes.
- A line mentioning a task code is not treated as a relay line (`is_relay_line` only looks at conversation codes): if a relay
  line slips through, it is only attached to the task and folded into one line, it does not create a new code.
- The conversation name is read again from the transcript at every reminder: custom title > ai-title > last typed prompt >
  first typed prompt (`<tag>…</tag>` blocks removed, at most 60 characters).
- **Away mode** (`reminder.py away on|off|status`, file `away.json`). `PermissionRequest` (fires before the permission dialog)
  and `PreToolUse` AskUserQuestion record the wait with a `remote` part and a NEW AR code (never inherited, so a button on an
  older message cannot answer it), send it through `notify_cmd` with `--buttons '<inline_keyboard JSON>'` (one message per
  question; `callback_data` = `ar:<AR12 | AR12.2>:<allow | deny | option number>`), then poll `waiting.json` every second.
  `Stop` with a question (`ask_text`, same rule as waiting) does the same with `remote.reply`: the message shows the last
  `REPLY_TAIL` (1500) characters in an expandable blockquote, the question, Yes / No buttons; a text reply or Yes / No comes
  back as `{"decision": "block", "reason": "The user is away and answered your question from their phone: …"}`, so Claude
  goes on (Claude Code caps consecutive Stop blocks, so a long back-and-forth ends in the terminal). Claude Code shows it as
  "Stop hook feedback" and tells the model hook text is not a message or approval from the user (seen live 14/12/2026), so
  SKILL.md has the agent ask an irreversible step again through AskUserQuestion. Esc while a hook waits kills it (no
  leftover process) before its clean-up: `remote.pid` lets `answer` (exit 3) and `remind_waiting` see the hook is gone.
- A permission message (`asked_for`) holds words, no code (user 25/12/2026: could not tell what was asked for or what would
  run, and mostly does not read the code; 21/12/2026: too long). In order:
  - Claude's sentence, `said_why()`: the call's `description`, else the text before the call in the same message, read from the
    transcript, else the last thing it said in the turn. None at all: the message says so and shows the command cut to `SUMMARY_MAX`.
  - The kind of step, `doing()`: a command here or on another machine (`autoallow.elsewhere`), a piece of code, a file with its +/-.
  - ⚠️ with what the command itself does, `risks()` (`RISKS` on the command or inline code and the tool name, `SENSITIVE` and
    outside-the-repo for file edits). Without one, the reasons of `autoallow` are only named as what it could not rule out: they
    may sit in code the command loads (a script that read one file was announced as "deletes · system / processes").
  - Details button, `ar:<code>:code`: `answer` sends the command or the change as its own message (`asked_detail`) and exits 5
    (`NOTHING_DECIDED`), so the bot shows the line and leaves the buttons.
  In a phone turn `PHONE_NOTE` asks for that sentence with every step, and a request without one goes back to Claude once
  (`send_back`, `SAY_WHY`, at most `SEND_BACK_MAX` a turn): a deny without interrupt, which the user does not see and the result
  does not list. Tested 25/12/2026 with real `claude -p` turns (2.1.353, haiku): the call is not in the transcript yet when the hook
  starts and is 0.3 s later (`WHY_WAIT_S` allows 3 s); a request sent back came again with its sentence 3 s later. `hook.log` keeps the
  command itself: `PermissionRequest wait permission: …`, `PermissionRequest sent back for its reason: …`.
  The bot writes the answer with `reminder.py answer <code> --pick … | --text …`; the hook prints it:
  `PermissionRequest` → `decision.behavior` allow / deny (+ `message`: the user's text); Always allow → allow +
  `updatedPermissions` = the request's `permission_suggestions` that add allow rules or folders (`always_options`; `setMode`,
  e.g. acceptEdits for the session, is left out); the button only shows when there is one; AskUserQuestion → `permissionDecision:
  allow` + `updatedInput` = the original input + `answers {question: label(s) or text}`, so the box never opens. The wait is
  removed once answered. No answer after `AWAY_WAIT_MIN` (240), `away off`, a send that fails (`telegram.py` refuses
  `--buttons` on purpose), or a newer ask of the same session: no output, `remote` is dropped and it stays an ordinary wait.
  `remind_waiting` skips waits with `remote` (the ask already went out). `UserPromptSubmit` in an attended, non-scheduled
  session removes `away.json`: someone is at a keyboard. `answer` exits 3 when the code takes no answer; the bot then treats a
  reply as an ordinary message. Tested 14/12/2026 with a real `claude -p` session (PermissionRequest: allow ran the command,
  deny blocked it; Always allow on a Read outside the working folder applied `Read(//dir/**)` for the session and the second
  Read in that folder did not ask). Claude Code 2.1.310 suggests only "folder X for this session" for a Bash `touch`, which does
  not stop the next `touch` from asking: Always allow gives exactly what Claude Code suggests, nothing more.
  Stop: `claude -p` asked "Red or Blue?", the text answer "Blue" came back and the run ended with `COLOR=Blue`.
  AskUserQuestion does not exist in `claude -p`, so that path is covered by unit tests only.
## 5. Scheduled runs (Claude Desktop scheduled tasks) and run tabs
A scheduled run starts like a session with a person (entrypoint `claude-desktop`, ATTENDED=1) and SessionStart runs before the
prompt exists, so the session-start hook cannot tell: it still adds the `[agent-reminder]` block and records an offer
(`offers`). What happened before the fix (12–13/12/2026): the scheduled run's offer hid the task from real sessions for 20
minutes, also cancelled that task's push message (`needs_notify` took it as seen by the user: AR18 never got one), and the
scheduled run called agent-reminder-manager and copied the relay line into its report.
The fix: when the `UserPromptSubmit` hook sees a prompt starting with `<scheduled-task`, `scheduled_run()` withdraws every offer
of that session (event `unoffered`), writes one `scheduled-task withdrew=…` line to `hook.log`, and adds context telling the
scheduled run to ignore the session-start block. A scheduled run that stops to ask is still tracked as a waiting conversation.

**Run tabs** (user 15/12/2026: an approved task used to run inside the conversation the user was chatting in). "Run" calls
`reminder.py open AR7`, which first records an offer for the current session (a new tab's SessionStart runs as soon as the tab
opens, before its prompt: seen 15/12 in VS Code) and then opens a tab whose first message is `/agent-reminder run AR7: <title>`:
- `--via auto` picks the Claude Code VS Code extension when `CLAUDE_CODE_ENTRYPOINT=claude-vscode` (link
  `vscode://anthropic.claude-code/open?prompt=…`, `vscode-insiders` for Insiders, other editors: exit 3), else `TMUX`, else
  `TERM_PROGRAM` iTerm2 / Apple_Terminal (a new window: a tab would need Accessibility) / WezTerm. `--dry-run` prints it.
- The VS Code link only fills the new tab's box; the user presses Enter. It keeps the leading `/` (a command) only when the text
  holds letters, digits, spaces, `. , : / _` and a `-` / `?` after a letter (extension 2.1.347), so `command_safe()` turns
  every other character of the title into a space.
- When the `UserPromptSubmit` hook sees that message, `run_tab()` withdraws the session's offers (event `unoffered`, a
  `run-tab AR7 withdrew=…` line in `hook.log`) and tells the tab to run AR7 only.
- Exit 3: nothing could open a tab; the message is printed for the user to send in a tab of their own.
- Checked 15/12: the VS Code tab opened (extension log, SessionStart in `hook.log`); `claude -p "/agent-reminder run AR1: …"`
  on a scratch store loaded the skill, claimed, ran and closed AR1. The tmux / iTerm2 / Terminal / WezTerm commands are only
  checked by `--dry-run` tests.
## 6. Push reminders
- launchd `local.agent-reminder-notify` runs `reminder.py notify` every 5 minutes; one message merges waiting conversations and
  follow-up tasks that are due.
- Waiting conversations: reminded after 5, 15 and 45 minutes of waiting (`REMIND_AFTER_MIN`, set by the user 15/12/2026;
  before: 15 min, 1 h, 4 h until 14/12, then 10 min, 1 h, 4 h, then 5 min, 1 h, 4 h); two reminders at least
  `REMIND_GAP_MIN` (10) minutes apart, the shortest step (it was 30, which would push 15 and 45 to 35 and 65); at most 3
  times. notify runs every 5 minutes, so each reminder arrives up to 5 minutes after its mark.
- `"remind_after_min": [10, 60]` in `config.json` replaces those steps on one machine (`remind_after()`); a value that
  is not a list of positive numbers keeps the default. Fewer and later steps mean fewer messages. Measured
  11-19/12/2026 (504 waits): 72% were answered within 5 minutes; 5/15/45 made 209 reminders, 10/60 would have made
  93, 15/120 would have made 59.
- The message is short on purpose (19/12/2026, the user found the reminders long and dense): a first reminder is 3
  lines (code and name; one line with repo, kind, how long and the `/done_AR…` link; the question), a repeat is one
  line under "Still waiting" without the question, names are cut to 48 characters (`NAME_MAX`). Every item keeps
  its `/done_AR…` link: a reply to the message is matched to the item by it.
- **The About line of a waiting conversation sums up what the user typed there** (user 30/12/2026: it said the conversation's
  name, as the title above it does, and a name of a few words did not tell which work it was). `add_work` takes
  the first message and the last three (`typed_prompts`: also the ones typed while Claude worked, not skill text,
  notifications or this script's own prompts) and has a small model write one line of at most 100 characters (`sum_up`).
  - When: only for a message that goes out (a reminder, an away-mode ask), once per new thing typed; waiting.json `works`
    keeps the line. It takes 4 to 8 seconds, so `notify` then leaves out a wait answered meanwhile.
  - Where: on the conversation's own account only, never a fallback one, which must not get its words; with `--safe-mode`,
    no tools and no saved session, so no hook tracks that call as a conversation.
  - No line (no `claude`, account at its limit, error: `summary session=… failed` in `hook.log`): the user's latest words
    stand there, `you wrote "…"`. A conversation nobody typed in, a task's own run, keeps its name, the task's title.
  - `"summary_model"` in `config.json`: another model than `haiku`; `""` asks none and always shows the latest words.
- **What a conversation writes for the phone has one shape** (user 25/12/2026: the result of AR338 arrived as one paragraph
  of 600 characters; "the ideas apart, a bullet for each, a bullet one level down for an idea under another, no idea
  longer than two lines as shown"). `PHONE_SHAPE`: the first line is the result; after it one idea per `- ` line, what
  belongs under an idea as a `  - ` line below it, no line over `IDEA_MAX` (80) characters, which is two lines on a phone
  at about 40 a line.
  - Told to the writer: `PHONE_NOTE` (the reply of a phone turn) and `RESULT_HOW` (`--result`; in `TASK_NOTE`, `RUN_SAID`,
    `AUTO_SAID` and SKILL.md section 3).
  - Read where the text can still be written again (`shape_faults()`): `done --result` from a conversation
    (`CLAUDE_CODE_SESSION_ID`, or a phone run) exits 2, names the lines and leaves the task open (`hook.log`: `done AR7
    refused`); the Stop hook of a phone turn sends its last reply back (`phone_reshapes()`, `RESHAPE`, at most
    `SHAPE_BACK_MAX` = 2 a turn, then it goes as it is; `hook.log`: `Stop sent the reply back for its shape`), unless the
    run closed its task: the message is then that result.
  - Not read: what a person types (`done` at a terminal, `/done AR7 …` through the bot), a code block, the script's own
    lines. The first line needs no bullet, nor does a last line that asks the user something. A link counts as its words.
  - `--result` takes `\n` in front of a bullet as a new line (`result_lines()`): the command stays on one line, so the
    `done AR7:*` rule of a phone run still matches it.
  - `md_html()` shows the list as `•` and, one step in for each level, `◦` (`as_list()`). Where a result stands in one
    line (the list of a chain, a linked task in `show`), its ideas are joined by "; " (`in_line()`).
- Merging: a notify run that already has a message going to a channel (the default channel or a route) also takes that
  channel's conversations close to their next reminder: next reminder ≤ `PULL_AHEAD_MIN` (10) minutes away, waiting ≥
  `PULL_FLOOR_MIN` (5) minutes, the 10-minute spacing still holds. The floor equals the first reminder, so a first reminder
  is never early; a later one comes at most 10 minutes early (it was 15 with reminders at 1 h and 4 h; with 45 that would
  bring the third to minute 30). With no message about to go out, nothing is pulled ahead.
  Reason (approved 13/12/2026): 4 conversations waiting at the same time produced 8 messages in 75 minutes, one conversation
  each; replaying that day's `hook.log` with the new rule: 5 messages, still all 11 reminders. A 10-minute floor (first
  reminder at 15) merges more but reminds 2 conversations the user answered a minute later. The floor was 3 minutes under the
  first reminder (12 for 15, 7 for 10); with the first at 5 it stays at 5, since 2 would remind questions 2 minutes old.
- Follow-up tasks: reminded only once, when due, all tasks that just became due in one message with titles only. A task offered
  at a session start is pushed too: a session brings it up only once its own work is done, maybe much later (user 16/12/2026;
  before, an offer counted as seen and cancelled the push). Snoozing or changing the due time reminds again at the new
  time. A failed send is retried next run.
- **Approving a due task on the phone** (user 18/12/2026: a due task came up in the conversation the user was working in, as
  an AskUserQuestion about opening a new tab). `"task_approval": "phone"` in `config.json` (or `AGENT_REMINDER_TASK_APPROVAL=phone`;
  `setup --telegram` sets it, `setup --no-telegram` removes it; with your own `notify_cmd` you set it by hand) changes three things:
  1. `notify` sends one message per due task (up to `PHONE_PER_RUN` = 8 per run) with what it will do, the last precheck, and the
     buttons Run / Done / Drop / 1 h / 3 h / Tomorrow 9h (`callback_data` `ar:AR7:run|done|drop|z1h|z3h|zmai`, built by `task_message()`).
     `notify_cmd` gets `--buttons <inline_keyboard JSON>` and must exit non-zero when it cannot show them: that task then goes
     out as the plain message and is offered in a conversation as before. A sent task gets `phone_asked_at`.
  2. The `SessionStart` hook leaves a task out of the block while `phone_owned()`: asked within the last `PHONE_WAIT_MIN` (240)
     minutes, or due less than `PHONE_GRACE_MIN` (30) minutes ago and not pushed yet. Past either limit (push failing, bot down)
     a conversation offers it again. A task of a repo with a JSON route (no `"phone"`) is never the phone's; one with a
     phone route is, on that route's bot (section 7).
  2b. Conversations opened before the switch hold the old "ask when your work is done" text. `phone_task_box()` (in `track`, event
     `PreToolUse` of `AskUserQuestion`) denies a choice box whose questions all start with `AR<n>` (or whose header is
     `Task AR<n>` / `Việc AR<n>`) of a `phone_owned` task, with a reason telling the conversation to go on with its own work.
     A box with any other question is asked as usual.
  3. The bot passes a tap on as `reminder.py answer AR7 --pick <pick>` (`task_pick()`; exit 3 = no longer open, so the bot removes
     the buttons). Snooze and Drop are `snooze_task()` / `close()`. Run is `approve_task()`: it marks `phone_run` on the task (a
     second tap while it runs exits 3) and starts `reminder.py carry AR7 --new` detached. That is a `claude -p --session-id <new>
     --name <title>` in the task's folder and Claude Code config dir (`run_conversation()`), permission mode `default`,
     `AGENT_REMINDER_PHONE=AR7` so every Allow / Deny goes to Telegram, `claim` and `done` of that code allowed without a tap, the
     prompt `RUN_SAID` + the task's details. Approving the task does not approve pushes, rollouts or messages inside it: they
     still ask on Telegram. The result message (`phone_message(..., task=t)`, headed as the due message is by `task_head()`:
     `▶️ AR7 (conversation that recorded it)`, then the title on its own line, whole up to `TITLE_MAX`) says whether the task is
     done, snoozed or still open; a reply to it goes on in that conversation (`waiting.json` `codes` now maps AR7 to it).
     A run that fails goes back to `pending` (keeps `phone_asked_at`): reply `run` to try again.
  A reply that is only `run` / `chạy`, `drop` / `bỏ`, or `snooze <time>` / `hoãn <time>` to a task asked this way does the same
  (`task_words()` inside `say`); other words go to the conversation that recorded the task, as for any AR.
  The bot needs only one rule: pass `ar:<code>:<pick>` through to `answer` whatever the pick (`examples/telegram.py` does; the
  bot of the author's setup too).
- Sent through `notify_cmd` in `config.json` (or the variable `AGENT_REMINDER_NOTIFY_CMD`). Without one nothing is sent: tasks
  and conversations wait for the start of the next session.
- Codes always carry a name: `AR7 (conversation name)` (`task_label`, `wait_label`). A task shows the conversation that recorded
  it (`origin.transcript`, found under `$CLAUDE_CONFIG_DIR/projects/*/<session>.jsonl` at `add`, read again each time so a
  rename shows), or its title when it was recorded outside a session; a waiting conversation shows its own name. Asked for
  14/12/2026: a bare AR7 did not say which work it was.
- The message is Telegram HTML (`<notify_cmd> --html`): a bold header with a count; one block per item with a bold name, `•`
  lines (repo in `<code>`, waiting time / due time, reminder number) and the question in a `<blockquote>`; a choice box
  (AskUserQuestion) has one blockquote per question with its options numbered (`choices` in the wait, also in the route
  payload): the user sees what is to be picked, but answers in the conversation (away mode is the way to answer from the phone); a 👉 line with what
  to do at the end of each part; a clickable `/done_AR…` line. Content always goes through `html.escape`. The layout lives in
  `tg_message()`.
- Preview the message without sending it: `reminder.py notify --dry-run`.
- `examples/telegram.py` (stdlib): `--html <msg> [--buttons <json>]` sends to `TELEGRAM_CHAT_ID` (Telegram refuses the HTML:
  sent again as plain text). `serve` long-polls `getUpdates` (taps and messages), accepts only updates whose sender and chat
  are `TELEGRAM_CHAT_ID`, and runs `reminder.py` (the `script` of config.json): a tap `ar:<code>:<pick>` → `answer --pick`
  (then only the picked button stays, or none on exit 3), a reply to a message holding an AR code → `answer --text`,
  `/away` `/back` → `away on|off`, `/done AR7` or `/done_AR7` → `done`. After every successful read it touches
  `telegram-serve.alive`, and removes it on SIGTERM; `--buttons` is refused (exit 2) unless that file is under 120 s old, so
  away mode never waits on a tap nobody reads. 409 from `getUpdates` = another program reads this bot: logged, retried
  every 30 s. Log: `telegram-serve.log` (`install.sh log`).
- **Linked tasks** (user 25/12/2026). `after` (ids) and `part_of` (id) in the task; `chain()` is every task reached through them,
  archive included. `waits_for()` keeps a task out of `due_list` and `notify` while one before it is open; `free_next()` (in
  `close()`) makes it due when the last one closes. `not_passed()`: a task before it was dropped or its result starts with
  FAILED / HỎNG / KHÔNG ĐẠT / CHƯA ĐẠT / LỖI (`FAILED`), so with `auto` it goes out with buttons instead of starting. `detail()`
  hands the linked results to the run. The result message of the last open task lists the others (`chain_end()`).
- **Next start**: with `auto`, `carry` starts the next due task when a run ends (`start_next()`), not 5 minutes later. Still one
  at a time, not counting runs that wait for an Allow or for a folder.
- **One run changes a folder at a time** (`hold_folder()`). 25/12/2026 AR300 waited for its Allow, so it did not count as busy,
  and AR349 and AR351 ran in the same folder. Reading and writing data stay free; the first request that is more than that
  (`reasons` != [], once allowed) takes the folder (`holds` in the run's entry, `root` = git working tree, a worktree is its own)
  until the run ends. Another run that gets there waits in its PermissionRequest hook (`queued`), at most `AWAY_WAIT_MIN`. A
  task a tab is working on (busy) holds its folder too; the other way round `claim` only tells the tab who has the folder. Without `"auto_allow"` nothing tells reads apart: the first allowed request
  takes it. Not covered: a conversation that runs no AR, and what Claude Code's own permission rules allow without a request.
- **The model of a phone turn** (user 25/12/2026: "the default is Sonnet, a conversation I run on another model keeps it, an error like
  'Fable requires usage credits' goes over to the default"). `phone_turn` passes no `--model` for a conversation that exists: `claude
  --resume` keeps the one it was last on. A new one gets config.json `model`. A refused try (`is_error` with `MODEL_REFUSED`) goes on with
  `--resume <same session> --model <next>` and `MODEL_CHANGED` as the prompt, not the message again: the transcript already holds the
  message, and what was done if the refusal came halfway. `hook.log`: `refused: … Next model: …`; the result message has a 🔁 line.
  Tested with Claude Code 2.1.358: resumed without `--model`, a conversation started on Opus stayed on Opus while the default was
  Sonnet; after a Haiku turn it stayed on Haiku; a turn refused on Fable went on with Sonnet and did what the message asked.
  `--fallback-model` does not cover this refusal (a 429). Which models an account may use differs per config dir.
- **A usage limit of the account** (user 25/12/2026; on 24/12 AR350 and a message from the phone both ended on "You've hit your
  5-hour limit · resets 4pm"). Session and weekly limits cover every model (`LIMIT`; "Opus limit" is `MODEL_REFUSED`). Claude Code
  waits for the reset by itself only in an open window, not in `claude -p`. `carry` puts the turn aside with the time of the
  reset, which Claude Code writes into the transcript next to the error (`quotaLimits.resetsAt`, `limit_end()`; not there: one
  hour). A task: `held` on the task, status `pending`, `phone_asked_at` = the reset so that no conversation offers it before. A
  message of the user: `held` in `waiting.json`, by session. `notify` (or the end of another run) calls `resume_held()` one
  minute after the reset: `carry` with `--resume <same session>` and `LIMIT_OVER` as the prompt. Until then `run_due` starts no
  task of the same config dir (`limited_accounts()`). `HELD_MAX` = 3 times by itself, then it is a failed run.
  The user's own word goes first: `run` tries at once in the same conversation, `snooze` keeps `held` for the new time, `claim`
  takes the task over (closed at the computer, the phone hears of it), and a prompt typed into the conversation at the computer takes a message over (`phone_notice`).
  A task's one approval stays given (`held.approved`), "allow all" of the turn does not. `hook.log`: `held until …`,
  `usage limit over, going on with …`.
  **Fallback accounts** (user 26/12/2026: AR346 waited for a weekly limit while another account was free). `fallback_accounts`
  in `config.json`. A refused turn notes the reset (`waiting.json` "limits", `note_limit()`). A due task then starts again, in the
  same `carry`, as a **new** conversation on the first fallback not at its limit (`run_account()`, `CUT_BEFORE`); a task
  already put aside does the same at the next `notify`. A conversation is never resumed on another account: Claude Code 2.1.358
  answers "This session was started with another account" (its history would be sent there; `--fork-session` would copy it,
  not used). So a message of the user waits for the reset. Asked at every start, so the task's own account is used again once
  its reset has passed. A task added by a run on a fallback keeps the first account (`AGENT_REMINDER_ACCOUNT` ->
  `origin.config`). `hook.log`:
  `… Next account: …`; the result message has a 🔁 line. Only turns `carry` runs: a window at the computer is Claude Code's own.
  Tested with Claude Code 2.1.358: a task cut off after its first step, with the error entry of 24/12 in its transcript, went on
  with the second step and did not repeat the first. The limit itself was not reached for the test.
## 7. Per-repo channels (optional)
`~/.claude-agent-reminder/routes.json` = `[{"name", "cwd", "cmd", "waits"?}]`.
- A follow-up task whose `where` is inside `cwd` goes to `cmd`, with JSON `{"tasks": [{id, code, title, due, late}]}` on stdin.
  The channel shows `code` (AR7) to the user, do not build `#id` yourself; exit 0 means sent; `--dry-run` is appended for
  `notify --dry-run`. If the channel fails, the task waits for the next run.
- A route with `"waits": true` also gets waiting conversations whose cwd is inside `cwd`, in a separate call:
  `{"tasks": [], "waits": [{session, code, title, repo, kind, question, waited, nth, of}]}`. Without the flag, conversations
  stay on the default channel (a script that reads only `tasks` would exit 0 without sending).
- A route's bot does not handle `/done`: its messages say how to report done on the default bot. So only add a route when that
  bot can report done; otherwise keep every AR message on the default channel so the user does not have to switch bots.
- **Phone route** `{"name", "cwd", "cmd", "phone": true}`: `cmd` is a second notify command, not a JSON script. It gets the
  same arguments as `notify_cmd` (`--html <text>`, and `--buttons <inline_keyboard JSON>` for messages with buttons), and
  its bot must pass the user's taps and replies back as the default bot does: a tap `ar:<code>:<pick>` → `answer <code>
  --pick <pick>`, a reply to a message with an AR code → `say --text … --replied …`, `/done AR7` or `/done_AR7` → `done`.
  Everything about that repo then goes through it: due tasks with Run / Done / Drop / snooze buttons (`task_approval`
  `phone`), waiting conversations (`waits` is implied), away-mode asks of its conversations, and the results of turns
  run from the phone. `channel(cwd)` picks the command; in notify.log a due task's message there is `via=task:<name>`,
  the other reminders `via=<name>`.
## 8. Environment variables
- `AGENT_REMINDER_OFF=1`: hooks off for one session.
- `AGENT_REMINDER_FORCE=1`: run the hooks in `claude -p` too (for testing).
- `AGENT_REMINDER_HOME=<dir>`: a separate store (for testing).
- `AGENT_REMINDER_NOTIFY_CMD=<command>`: use another notify command (for testing).
- `AGENT_REMINDER_TASK_APPROVAL=phone`: the `"task_approval": "phone"` setting for one run (for testing).
## 9. Tests
At the repo root: `python3 -m unittest tests.test_agent_reminder`. Hooks run with `/usr/bin/python3` (3.9), so run the tests
with it too before committing.
