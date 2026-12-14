#!/bin/bash
# Example notify command: sends a reminder to one Telegram chat through the Bot API.
# reminder.py calls it as:  notify-telegram.sh --html "<message>"   (exit 0 = sent).
# Needs ~/.claude-agent-reminder/telegram.env (chmod 600) with two lines:
#   TELEGRAM_BOT_TOKEN=123456:ABC...
#   TELEGRAM_CHAT_ID=123456789
# Turn it on:  ./install.sh setup --notify-cmd "$PWD/examples/notify-telegram.sh"
set -euo pipefail
# Exactly two arguments: away mode adds --buttons, which needs a bot that reads the taps (exit 2 = not sent,
# so the conversation asks in the terminal instead of waiting for an answer that cannot come).
[ $# -eq 2 ] && [ "$1" = "--html" ] && [ -n "$2" ] || { echo "usage: $0 --html <message>" >&2; exit 2; }
# shellcheck disable=SC1090
. "${AGENT_REMINDER_HOME:-$HOME/.claude-agent-reminder}/telegram.env"
curl -fsS --max-time 30 "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
  -d "chat_id=${TELEGRAM_CHAT_ID}" -d parse_mode=HTML -d disable_web_page_preview=true \
  --data-urlencode "text=$2" > /dev/null
