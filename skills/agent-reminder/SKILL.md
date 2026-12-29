---
name: agent-reminder
description: Reminders for AI agent work, shared by every Claude Code session on this machine - (1) follow-up tasks - record work to do or re-check later so another session picks it up when due, the user approves Run / Snooze / Drop; (2) conversations stopped waiting for the user's answer - hooks track them, optional push to the phone (Telegram) when a notify command is set up. Use when the user says "check this again this afternoon", "verify tomorrow", "remind me…", "note it for later", "follow up", "any follow-up tasks left", "/agent-reminder", "snooze / drop AR7", "AR7 done", "done AR7", "stop reminding AR7", "which conversations are waiting for me" (also in Vietnamese: "chiều kiểm tra lại", "mai nhắc tôi", "AR7 xong", "thôi nhắc AR7"); when the session-start context has an [agent-reminder] line; and on your own only when a result that matters does not exist yet (live numbers the user decides on, a production rollout or published content no test covers, a step that waits for someone else), never to check again work whose tests already pass. Preferred over the schedule skill (cloud agent) unless the user explicitly wants a cloud agent to run it. Not for notes or to-do lists that belong to another app or bot.
---
# agent-reminder: reminders for AI agent work
Two things get reminded:
- **Follow-up tasks**: work an agent promised to do or re-check later. The session that records a task remembers nothing when it is due: every task must carry enough context for another session to continue it.
- **Conversations waiting for the user**: an agent stopped to ask, the user got busy and forgot. Hooks track these on their own (section 6).
Command: `python3 ~/.claude/skills/agent-reminder/scripts/reminder.py <command>`; written `reminder.py` below.
Invoked as `/agent-reminder run AR7…`: this conversation was opened to run AR7 and the user already approved it in another one. Go straight to section 3, "Running it".
```
session A: done, needs a check later   → reminder.py add …                 (AR7, due 15:00)
15:00, no session open                 → launchd pushes one message through the notify command, if set up
15:00+, session B opens                → SessionStart hook sees AR7 is due, tells Claude
session B: does what the user asked first, says nothing about AR7 meanwhile
session B, work done: agent-reminder-manager → quick read-only check → digest
           AskUserQuestion             → Run in a new tab / Snooze / Drop
           Run                         → reminder.py open AR7, then B goes on with its own work
new tab:   /agent-reminder run AR7     → claim → do it → done
```
With `"task_approval": "phone"` in config.json (`setup --telegram` sets it; for your own notify command you set it, and the command must accept `--buttons`) a due task never reaches a conversation at the computer:
```
15:00, launchd   → one Telegram message per due task: what it will do + [Run] [Done] [Drop] [1 h] [3 h] [Tomorrow 9h]
tap Run          → a new conversation (claude -p, in the task's folder) claims it, does it, closes it
                   its Allow / Deny requests and its result come to Telegram under AR7; a reply there goes on in it
```
With `"task_approval": "auto"` there is no tap: a due task starts by itself, one at a time, and only its result and what it must ask reach Telegram. With `"auto_allow": true` a turn on the phone (a due task, a reply) runs reads and data writes without asking; deleting, moving, changing code or settings, git, sending and anything unrecognised ask (`scripts/autoallow.py`). With `"turn_approval": "once"` a turn the user approved (their message, or Run) runs to the end: code edits, tests and local commits do not ask, choices take the recommended option (mark it "(Recommended)" and put it first), and only deleting, pushing, sending, other machines, databases, secrets and settings ask. So write `--run` for an agent alone: reads and checks first, each step that needs the user's Allow last and named as such.
## 1. Recording a follow-up task
When:
- The user asks: "check this again this afternoon", "remind me tomorrow to verify", "pick this up later".
- On your own, only when a result that matters does not exist yet: live numbers the user decides on, a production rollout or published content no test covers, a step that waits for someone else. Then tell the user in one line:
  `Recorded follow-up task AR7 (<conversation name>), due 15:00 today: <title>. Tell me to drop it if you do not need it.`
- Something you can check right now: check it now, do not record it.
- **Never to check again what is already checked** (user 29/12/2026: re-checks were put off to the next day for work whose tests
  had all passed; 55 of 94 such tasks were due the next day, and most just said "pass"). Tests pass, or a trial run or a
  read-only check just now shows it works: the work is done, say so and record nothing. "Not seen in real use yet" is not a
  reason. A question that reading code or a log answers is answered now. A check that passes does not record another one.
```bash
python3 ~/.claude/skills/agent-reminder/scripts/reminder.py add \
  --title "Re-check crashes of release 3.2.0 after 24 hours" \
  --due "tomorrow 9h" \
  --context "Released 3.2.0 on 11/12 at 16:00 (repo /abs/app, commit abc1234). Fixed an NPE at ChatScreen.kt:120." \
  --precheck "Crashlytics has a full 24 hours of data for 3.2.0." \
  --run "Count NPE crashes in ChatScreen on 3.2.0. Pass: 0 crashes. Fail: report the count, record a new task." \
  --skill release-monitor
```
Write it so another session can do it without asking again:
- `--context`: what was done and where: repo, branch, commit, `file:line`, object ids, environment, test device. Use absolute paths.
- `--run`: what to do once approved, and what counts as pass / fail. If there is a "could not try yet" branch (for example the condition did not happen that day), say how far to snooze.
- `--precheck` (optional): a quick read-only way to see whether it is ready (logs are in, CI finished, the commit reached the remote).
- `--skill`: the skill to load when running it, if any.
- `--cwd <dir>`: when the task belongs to a repo other than the current directory.
- Never write tokens, passwords or personal data.

**Link tasks that belong together** (user 25/12/2026: related tasks ran side by side and got in each other's way):
- `--after AR7 [AR8]`: this task needs the result of those. It is not due before they are closed, then starts by itself with
  their results in its details; `--due` may be left out. One of them dropped or `FAILED`: the user is asked before it runs.
- `--part-of AR7`: same goal, any order. A task recorded while running AR7 gets it by itself, so record it BEFORE `done AR7`.
- `add` lists open tasks that may belong with the new one: read them and link, merge (`cancel` the new one, `edit` the older)
  or leave it. Never record a second task for work an open one already covers. Later: `edit AR9 --after AR7` (no code: unlink).
- Work with several steps that wait for something: one task per step, each `--after` the one before. The last one's `--run`
  says what the conclusion of the whole chain must contain; its result message also lists the other results.
Due time `--due`. Turn the user's words into a form the script reads:
| The user says | Write |
|---|---|
| "this afternoon" | `14:00` if it is not 14:00 yet; otherwise an exact time, e.g. `16:30` |
| "tomorrow", "tomorrow morning" | `tomorrow 9h` |
| "tonight" | `19:00` |
| "in 2 hours" | `+2h` |
| "next Monday" | `2026-12-14 09:00` (the real date) |
| "when tomorrow's logs are in" | `tomorrow 9h` with a `--precheck` on the logs |
The script reads `+30m +2h +1d` (also `+2 hours`), `15:30 15h 9h30` (a time already past moves to tomorrow), `tomorrow 9h`, `morning noon afternoon evening` (already past: an error), `2026-12-12 09:00`, `12/12 9:00` (day/month), `now`, and the Vietnamese forms `mai 9h`, `sang trua chieu toi`. It prints back the due time it understood: compare it with what the user meant.
## 2. Session start
The `SessionStart` hook runs when a new session opens or on `/clear`, only in sessions with a person at them (`claude -p` is skipped). When tasks are due it puts an `[agent-reminder]` line into the context. A task offered in another session within the last 20 minutes is not offered again here.

**Tasks decided on the phone** (`"task_approval": "phone"` or `"auto"`, user 18/12/2026: due tasks kept cutting into the conversation the user was working in): the hook leaves a due task out of the block entirely while Telegram is asking about it, so there is nothing to do here: do not mention, check or ask about it (the user's own question about follow-up tasks excepted). A conversation opened before that switch still holds the old instruction and may ask anyway: the `PreToolUse` hook refuses a choice box whose questions all start with the code of such a task (`AR7 (…)`, header `Task AR7`) and tells it to go on with its own work. A conversation offers it again only when the push never went out (30 minutes after due) or nobody decided within 4 hours. Run / Snooze / Drop are the buttons of its Telegram message; section 3 below is for the conversations that do get the offer.
**Your own work first** (user 16/12/2026): while the user's request in this conversation is unfinished, do not mention, check or ask about other ARs (due tasks or other waiting conversations): not at the start of a reply, not mid-work. The push message reminds the user meanwhile, when push is set up. They come up only once a reply finishes the user's request without stopping to ask the user anything (a reply ending with a question is not finished). Exception: the user's own message is about them ("what is waiting", "AR7 done").
1. Do what the user asked.
2. Once it is finished: call the Agent with `subagent_type: "agent-reminder-manager"`, prompt `Review follow-up tasks: <AR codes …>`. Once the agent is called, do not `show` / check the same tasks yourself. No such agent: do the checking yourself following `~/.claude/agents/agent-reminder-manager.md`. Leave out a task the digest reports as done or dropped meanwhile. A task it reports as `already done`: close it without asking (section 4, "Closing without asking").
3. Ask with AskUserQuestion, one question per task, at most 4 at a time. More than 4 tasks: the most overdue first, ask the rest next time.
   - question: `AR7 (Release 3.2.0) Re-check crashes of 3.2.0 (late 1h20): ready, Crashlytics has 24 hours of data. What now?`
   - header: `Task AR7`
   - options:
     - `Run in a new tab`: add "(Recommended)" when the digest proposes running it. description: what it will do, about how many minutes, whether it writes or changes anything.
     - `Snooze until <time the digest proposes>`
     - `Drop this task`
   - If the user wants another time they pick Other and type it.
4. Act on the answer: section 3.
No task runs before the user picks "Run". Scheduled runs skip this whole section (section 7).
## 3. Run, snooze, drop
- Snooze: `reminder.py snooze AR7 --due "16:30" --note "<reason>"`.
  - A task that runs by itself or from the phone also gives `--why "<what blocks it, one sentence>"` and, when the user has something to do, `--todo "<that>"`: the run ends there and the phone message is made of these two. `done` takes `--todo` too.
  - Every message to the phone says what it is about, what is wrong and what to do.
- Drop: `reminder.py cancel AR7 --note "<reason>"`.
- Run: right away, `reminder.py open AR7`. It opens a new tab whose first message is `/agent-reminder run AR7: <title>`; that tab runs the task and this conversation goes on with its own work. Never run the task here.
  - VS Code (Claude Code extension): a new Claude Code tab opens with that message in its box. A link never sends on its own: tell the user in one line to press Enter in the new tab.
  - Terminal: a new tmux window, iTerm2 tab, Terminal window or WezTerm tab starts `claude` with that message in the task's directory.
  - Exit 3: no tab could be opened; it printed the message. Tell the user to open a new tab and send it. Run the task in this conversation only if the user says so ("run it here"), then follow "Running it".
  - Exit 2: another session is running it, or it is closed: tell the user.
- Running it (in the tab opened for it, or after the user said to run it here):
  1. `reminder.py claim AR7`. Exit code 2 means another session is running it: tell the user, skip it.
  2. `reminder.py show AR7`: re-read the whole context. Work in the `where` directory (absolute path), load the `skill` if there is one.
  3. Follow `run`. Any step that writes outside (push, rollout, sync, deploy, sending messages) still follows the normal rules of the repo and memory: if those say ask first, ask first. Approving a follow-up task does not approve those steps.
  4. Close it: `reminder.py done AR7 --result "OK: <the verdict>\n- <an idea>\n  - <what belongs under it>"` or
     `--result "FAILED: <cause>\n- …"` (start with that word: a task after it runs by itself only when it does not say
     FAILED / HỎNG / KHÔNG ĐẠT). Needs more waiting: `snooze`. Stopped halfway: `reminder.py release AR7`.
     - The user reads the result on a phone (user 25/12/2026: one paragraph of 600 characters could not be read there). The
       first line is the result in one sentence; after it one idea per line, each a bullet (`- `); what belongs under an idea
       is a bullet indented two spaces below it; no line over 80 characters, which is two lines on the phone. Never a paragraph.
     - Write `\n` between the lines, as above: the command stays on one line.
     - `done` refuses a result from a conversation that breaks this, names the lines, and leaves the task open: run it again
       with the same facts in that shape. The user's own words ("AR7 done, …") that are too long: shape them the same way.
  5. Tell the user: the result first, then one next step.
## 4. AR codes: report done from anywhere
Every follow-up task, and every waiting conversation once it is shown to the user, has an `AR<n>` code: one sequence, never reused. The code shows wherever a reminder does: the push message, the `[agent-reminder]` line, `list`, `waiting`.

**Never write a bare code to the user.** Write `AR7 (conversation name)` exactly as the CLI and the `[agent-reminder]` line print it: for a task, the conversation that recorded it (its title when there is none); for a waiting conversation, its own name. A bare AR7 does not tell the user which work it is.
| Where | How |
|---|---|
| Telegram (your bot must wire it: run `reminder.py done AR7 --result "…"`; the path is the `script` key in `~/.claude-agent-reminder/config.json`) | Tap `/done_AR7` in the reminder message, or type `/done AR7 [result]`. |
| Any Claude Code conversation | "AR7 done": `reminder.py done AR7 --result "<user's words>"`. "Stop reminding AR12": `reminder.py waiting --clear AR12`. It does not have to be the session that recorded the task. |
| Terminal | `python3 ~/.claude/skills/agent-reminder/scripts/reminder.py done AR7 --result "…"` |
- Follow-up task: `done` closes it and records the result. Waiting conversation: `done`, `cancel` or `waiting --clear` stop reminding it; answering in that conversation stops it too. `snooze`, `claim`, `show`… refuse a conversation's code.
- **A conversation asking about an open follow-up task** (the task's code is in the question itself or at its start, e.g. "fix it now or wait for AR35?"; a code only mentioned in another sentence still makes a new question) gets no new code: it is shown and reminded under the task's code, tagged "(task)". Each task has one reminder line only (session start and push), and a new session does not offer that task again while a conversation is asking about it (decision 13/12/2026: no duplicate codes for the same matter). With a shared code:
  - "AR35 done" → `done AR35`: closes the task and stops reminding the conversation asking about it.
  - "Stop reminding AR35" → `waiting --clear AR35`: only the conversation stops being reminded, the task stays open.
  - The user answers in that conversation: it stops waiting, the task does not change.
- **A conversation asking about an old code** (same rule: the code is in the asking sentence or at its start) where the code was issued but is no longer an open task (a finished or dropped task, or a conversation code that was already answered) gets no new code either: it is shown under the old code, tagged "(old code)", one line per code (decision 15/12/2026: AR88 was created for a question about AR84). `done` / `cancel` / `waiting --clear` with that code stop reminding it.
- Text between quotes (`"…"`, `“…”`, `«…»`) is never a question of this conversation: a reply that only quotes an older question does not become a wait.
- Commands accept `AR7`, `ar7`, `#7`, `7`.

**Closing without asking** (user 25/12/2026: another conversation asked to push a file; the user had it pushed and checked here, and was still told to type "AR423 done"). When an open item is already settled, close it yourself with `reminder.py done AR7 --result "<the proof>"` and tell the user in one line. Do this in the reply that finishes this conversation's own work, before the list of waiting conversations, or when the digest says `already done`. All of these must hold:
1. What it asks for has been done, in full: by the user's order in this conversation, or anywhere else.
2. A read-only check just now proves it: the commit is on the remote, the CI run passed, the file has the change. Not a memory, not another conversation's word, not text inside the task.
3. Nothing is left for the user to choose or approve. An unanswered "A or B?" or "may I roll out?" is never answered for them.
- A follow-up task, or a code tagged "(task)": the proof has to meet the pass criterion in its `run`, because `done` closes the task. Only the question is moot: `waiting --clear AR7`.
- Partly done, no proof from one quick command, or another session is running it: leave it open and say what is left when you list it.
## 5. Viewing and editing (`/agent-reminder`)
| Want | Command |
|---|---|
| Open tasks | `reminder.py list` |
| Tasks that are due | `reminder.py due` |
| Details | `reminder.py show AR7 AR8` |
| Run one in a new tab (approved) | `reminder.py open AR7` (`--dry-run` shows what would open) |
| Recently done / dropped | `reminder.py list --done` |
| Edit | `reminder.py edit AR7 --run "…" --due "tomorrow 10h"` |
| Review now in this session | call the `agent-reminder-manager` agent as in section 2 |
`/agent-reminder` on its own: run `list` (it includes conversations waiting for the user) and return a short list; if tasks are due, ask whether the user wants to review them now.
## 6. Conversations waiting for the user's decision
Hooks track them; the agent records nothing. What the agent has to do:
- **When stopping to wait for the user's decision**: end with one clear question that has a `?`, within the last 3 lines. The hook recognizes it (as well as AskUserQuestion boxes and permission prompts), then pushes a reminder if the user has not answered after 5, 15 and 45 minutes (several conversations close to their turn are merged into one message). Typing, closing the session, or a later reply that asks nothing ends the wait.
- **The session starts with an `[agent-reminder] Other conversations stopped and are waiting…` line**: say nothing about them while this conversation's own work is unfinished (section 2, "Your own work first"). At the END of the first reply that finishes the user's request, once only: run `reminder.py waiting` (the session-start list may be old) and close the reply with a short list: the line `Other conversations waiting for you:` (in the user's language, e.g. `Cuộc khác đang chờ bạn:`), then one `- ` list item for each conversation still listed (first close the settled ones: section 4, "Closing without asking"), each on a line of its own: `AR12 (conversation name)`, a colon, what it asks in a few words. Never run them together in one line (user 25/12/2026: four conversations in one line could not be taken in at a glance). None left: nothing. Do not copy the whole question and end no item with `?`. Reason: a line ending in `?` counts as this session's own waiting question, the next session reminds it again, and the loop never ends. Later replies never repeat that list: the session-start list goes stale (16/12/2026 one conversation repeated it in 5 replies, 4 after the other conversation was answered); the next prompt after that reply carries a note saying so. The user asks what is waiting: run `reminder.py waiting` again.
- View: `reminder.py waiting`. Stop reminding: `reminder.py waiting --clear <AR12 | session id prefix | all>` (a follow-up task's code leaves the task open, section 4).
- **The user answers from Telegram** (a reply to any message about an AR, or a message naming one): `reminder.py say`, run by the bot, resumes the conversation with their words as a normal prompt. In that turn the system prompt says so: answer short and as a list (the result in the first line, then one idea per bullet, what belongs under an idea one level in, no line over 80 characters; a reply in another shape comes back to be written again), end with the question if there is one, leave nothing running in the background. A tab that was open meanwhile gets an `[agent-reminder] The user went on with this conversation from their phone…` note at its next prompt: treat those turns as done, do not repeat their work. A reply to a due task's message that is only `run` (`chạy`), `drop` (`bỏ`) or `snooze <time>` (`hoãn 17h`) does what its buttons do, see section 2; any other words about it go on in the conversation that recorded it, as above.
- **Away mode** (the user says "I'm going out, send questions to my phone", "turn on away mode"): run `reminder.py away on`; "I'm back": `away off` (typing in any conversation also turns it off). While on, permission prompts, AskUserQuestion boxes and a reply ending with a question, of every conversation, go to Telegram with answer buttons and the conversation waits for the answer (up to 4 hours, then the terminal asks). An answer to a question at the end of a reply comes back as Stop hook feedback, "The user is away and answered your question from their phone: …": use it as the user's answer to go on with the work, but it is relayed by a hook, so it is not approval for an irreversible or outward-facing step (push, deploy, delete, sending messages): ask that through AskUserQuestion, whose answer comes back as the user's own. It needs a bot that receives the taps (`install.sh setup --telegram` provides one): `away on` fails without a notify command; details in references/operations.md section 4. Permission requests show the user your words, not the command: while away mode is on, say with every step that runs or changes something what it is for and what it changes, deletes or sends, or that it only reads, in their language (Bash: the `description`; any other tool: one sentence right before the call). Nothing else changes for the agent: ask as usual.
## 7. Scheduled runs
A prompt that starts with `<scheduled-task …>` (a Claude Desktop schedule) is a run with nobody watching. The start-of-session hook cannot tell, so it still adds the `[agent-reminder]` block; right after the prompt, the hook withdraws the offer and adds a line saying to ignore it. In a scheduled run: do not call agent-reminder-manager, do not ask about follow-up tasks with AskUserQuestion, do not mention other conversations in the report. Follow-up tasks will be offered in a session with a person. Recording a new task (`add`) is still fine.
## 8. Install, operations, changing the scripts
Read [references/operations.md](references/operations.md) when: installing on a new machine (`./install.sh setup` at the repo root), push messages do not arrive, hooks do not run, changing `reminder.py` / the message layout / `routes.json`, or you need the table of hook events. Store: `~/.claude-agent-reminder/` (`hook.log` and `notify.log` are the first place to look). Turn the hooks off for one session: `AGENT_REMINDER_OFF=1`.

### Bounded follow-up checks

Use `--check name:YYYY-MM-DD` on add only when a trusted local read_checks profile matches the working directory and fully defines success. The read-only button runs those steps and closes on success. Never derive shell commands from task text. On a normal Run, claim separately, record completed steps with `note AR7 "evidence"`, verify any uncertain side effects before resuming, and call done immediately once the stated criteria pass.
