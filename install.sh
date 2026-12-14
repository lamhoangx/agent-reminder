#!/bin/bash
# Install the agent-reminder skill into Claude Code: reminds you of AI agents' follow-up tasks and of
# conversations waiting for your answer, at the start of a new session and (optional) on your phone.
# Details: README.md, skills/agent-reminder/SKILL.md (use), skills/agent-reminder/references/operations.md (install, hooks, push)
#   ./install.sh setup                      install (safe to rerun)
#   ./install.sh setup --telegram           also push reminders to Telegram and take answers from it
#                                           (needs ~/.claude-agent-reminder/telegram.env, see examples/telegram.py)
#   ./install.sh setup --notify-cmd SCRIPT  push reminders through your own SCRIPT (called as: SCRIPT --html "<message>")
#   ./install.sh setup --no-telegram        stop pushing, keep the rest
#   ./install.sh uninstall                  remove (keeps the task store)
#   ./install.sh status
#   ./install.sh log [N]                    last N lines of the push reminder logs (default 20)
#   ./install.sh update [--check]           pull the latest version from GitHub, then setup again
set -euo pipefail
REPO="$(cd "$(dirname "$0")" && pwd)"
exec /usr/bin/python3 "$REPO/skills/agent-reminder/scripts/install.py" "$@"
