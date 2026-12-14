# agent-reminder

[English](README.md) · **Tiếng Việt**

Skill và hook cho Claude Code: nhắc việc của AI agent. Skill, output lệnh và thông báo viết bằng tiếng Anh; bạn vẫn nói
tiếng Việt với Claude được ("mai nhắc tôi", "AR7 xong", hạn `mai 9h`), hook nhận ra câu hỏi tiếng Việt lẫn tiếng Anh.
*Reminders for AI agents in Claude Code: follow-up tasks and conversations waiting for your answer.*

Hai thứ được nhắc:

1. **Việc chờ.** Agent xong một việc mà kết quả chỉ kiểm được sau (log ngày mai, CI, rollout có hiệu lực, bạn thử trên máy)
   thì ghi lại, kèm đủ ngữ cảnh. Khi tới hạn, phiên Claude Code mới mở sẽ hiện việc đó và hỏi bạn **Chạy / Hoãn / Bỏ**.
2. **Conversation đang chờ bạn.** Hook thấy một conversation dừng lại hỏi bạn (câu hỏi, hộp chọn, xin quyền) mà bạn chưa
   trả lời thì ghi nhớ nó. Phiên mới mở sẽ nhắc một dòng; nếu bật tin đẩy, một tin Telegram gộp sẽ tới sau 15 phút, 1 giờ,
   4 giờ.

Mỗi việc và mỗi conversation có một mã `AR7`. Báo xong ở đâu cũng được: nói "AR7 xong" trong bất kỳ conversation nào, hoặc
`reminder.py done AR7`.

## Cài

Cần Claude Code và `/usr/bin/python3` (3.9 trở lên, chỉ dùng thư viện chuẩn). Mới thử trên macOS; tin đẩy dùng launchd nên
chỉ có trên macOS.

```bash
git clone https://github.com/lamhoangx/agent-reminder.git && cd agent-reminder
./install.sh setup
```

Lệnh này symlink skill và agent vào `$CLAUDE_CONFIG_DIR` (mặc định `~/.claude`), thêm 8 hook vào `settings.json` (bản cũ lưu
`settings.json.bak-agent-reminder`), thêm một khối luật vào `CLAUDE.md`. Chạy lại bao nhiêu lần cũng được. Mở lại các phiên
Claude Code đang chạy để nhận hook. Gỡ: `./install.sh uninstall` (giữ kho việc ở `~/.claude-agent-reminder/`). Xem: `./install.sh status`.

## Cập nhật

```bash
./install.sh update --check    # xem GitHub có commit mới không, không đổi gì
./install.sh update            # kéo về (chỉ fast-forward), rồi tự chạy lại setup
```

Clone có thay đổi hay commit cục bộ thì `update` không đụng vào và báo cách xử lý. Cập nhật xong, mở lại các phiên Claude Code
đang chạy.

## Tin đẩy ra điện thoại (tuỳ chọn)

Không có thì mọi thứ vẫn chạy, chỉ là nhắc ở đầu phiên mới. Muốn có tin, đưa vào một script nhận
`<script> --html "<tin HTML Telegram>"` và thoát 0 khi đã gửi:

```bash
./install.sh setup --notify-cmd /đường/dẫn/script    # bật launchd, 5 phút kiểm một lần
./install.sh setup --no-telegram                      # tắt
```

`examples/notify-telegram.sh` là một script mẫu gửi qua Telegram Bot API (cần `~/.claude-agent-reminder/telegram.env` chứa
`TELEGRAM_BOT_TOKEN` và `TELEGRAM_CHAT_ID`, xem đầu file). Tin ghi dòng `/done_AR7` bấm được, nhưng bấm chỉ có tác dụng khi
bot của bạn nhận lệnh đó và chạy `reminder.py done AR7 --result "…"` (đường dẫn `reminder.py` nằm ở khoá `script` trong
`~/.claude-agent-reminder/config.json`). Không có bot như vậy thì báo xong bằng "AR7 xong" trong conversation.

Có thể thêm kênh riêng theo từng repo bằng `~/.claude-agent-reminder/routes.json`: xem `references/operations.md` mục 7.

## Trả lời từ điện thoại (chế độ vắng mặt)

Bật `reminder.py away on` (hoặc `/away` trong bot), tắt `away off` (hoặc `/back`; gõ vào conversation nào cũng tự tắt). Khi bật,
mọi conversation Claude Code trên máy này:

- hỏi quyền: gửi tin kèm nút **Allow** / **Deny**; reply tin bằng chữ thì là từ chối và chuyển lời bạn cho Claude. Khi Claude Code
  có gợi ý "đừng hỏi lại", thêm nút **Always allow**: áp đúng luật hay thư mục Claude Code gợi ý (tin ghi rõ là gì, cho phiên này
  hay lưu vào project); không bao giờ đổi chế độ quyền;
- hỏi chọn (`AskUserQuestion`): mỗi câu một tin, mỗi lựa chọn một nút; reply bằng chữ hay số thứ tự (`1,3`) cũng được;
- câu trả lời của Claude kết thúc bằng câu hỏi (cùng luật "đang chờ" ở trên): gửi đoạn cuối câu trả lời kèm nút **Yes** / **No**;
  reply tin bằng chữ để trả lời khác, Claude nhận câu đó và làm tiếp như bạn gõ trong terminal;
- conversation chờ câu trả lời. Quá 4 giờ, tắt chế độ, hoặc gửi tin không được thì terminal hỏi như thường. Không bao giờ tự cho phép.

Cần notify command hiện được nút (`--buttons '<JSON inline_keyboard>'`) **và bot nhận lượt bấm**: bot kiểm người bấm là bạn rồi
chạy `reminder.py answer AR12 --pick allow|always|deny|yes|no|<số>` hoặc `reminder.py answer AR12.2 --text "…"` (mã AR đầu tiên của tin
được reply). Thoát 3: mã đó không còn nhận câu trả lời, coi reply là tin thường. Script mẫu không nhận được lượt bấm nên với nó
chế độ này trả về terminal ngay.

## Dùng

Không cần gõ lệnh: skill tự kích hoạt khi bạn nói "chiều kiểm tra lại", "mai nhắc tôi", "AR7 xong", "còn việc chờ nào"... Cách
dùng đầy đủ ở [skills/agent-reminder/SKILL.md](skills/agent-reminder/SKILL.md); cài đặt, hook, kho, biến môi trường ở
[skills/agent-reminder/references/operations.md](skills/agent-reminder/references/operations.md).

## Cấu trúc

```
install.sh                         cài / gỡ / xem trạng thái
skills/agent-reminder/             SKILL.md, references/operations.md, scripts/reminder.py (hook, CLI, notify), scripts/install.py
agents/agent-reminder-manager.md   agent chỉ đọc, rà việc đến hạn trước khi bạn duyệt
examples/notify-telegram.sh        lệnh gửi tin mẫu
tests/test_agent_reminder.py       python3 -m unittest tests.test_agent_reminder
```

## Giấy phép

MIT, xem [LICENSE](LICENSE).
