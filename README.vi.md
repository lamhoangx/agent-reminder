# agent-reminder

[English](README.md) · **Tiếng Việt**

Skill và hook cho Claude Code: nhắc việc của AI agent. Skill, output lệnh và thông báo viết bằng tiếng Anh; bạn vẫn nói
tiếng Việt với Claude được ("mai nhắc tôi", "AR7 xong", hạn `mai 9h`), hook nhận ra câu hỏi tiếng Việt lẫn tiếng Anh.
*Reminders for AI agents in Claude Code: follow-up tasks and conversations waiting for your answer.*

Hai thứ được nhắc:

1. **Việc chờ.** Agent xong một việc mà kết quả chỉ kiểm được sau (log ngày mai, CI, rollout có hiệu lực, bạn thử trên máy)
   thì ghi lại, kèm đủ ngữ cảnh. Khi tới hạn, phiên Claude Code mới mở sẽ hiện việc đó và hỏi bạn **Chạy / Hoãn / Bỏ**.
2. **Conversation đang chờ bạn.** Hook thấy một conversation dừng lại hỏi bạn (câu hỏi, hộp chọn, xin quyền) mà bạn chưa
   trả lời thì ghi nhớ nó. Phiên mới mở sẽ nhắc một dòng; nếu bật tin đẩy, một tin Telegram gộp sẽ tới sau 10 phút, 1 giờ,
   4 giờ; với hộp chọn, tin ghi cả các lựa chọn.

Mỗi việc và mỗi conversation có một mã `AR7`, luôn kèm tên conversation: `AR7 (Sửa lỗi đăng nhập)`. Báo xong ở đâu cũng được: nói "AR7 xong" trong bất kỳ conversation nào, hoặc
`reminder.py done AR7`.

## Cài

Cài cho Codex/GPT bằng `./install.sh setup --codex`, rồi mở phiên Codex mới. Kiểm tra bằng `./install.sh status --codex`, gỡ bằng `./install.sh uninstall --codex`. Skill dùng chung kho việc với Claude, nhưng chưa cài hook Codex, chưa theo dõi hội thoại Codex, không tự bật thông báo nền hay chuyển câu trả lời. Cấu hình thông báo Claude hiện tại không đổi; việc lưu trong kho không bảo đảm có thông báo đúng giờ.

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

## Không dùng Telegram (mặc định)

Chỉ chạy `./install.sh setup` thì không gửi gì ra ngoài: không bot, không job chạy nền, không dữ liệu nào rời máy. Nhắc hiện
ngay trong Claude Code:

- **Việc chờ đến hạn.** Mở phiên mới (hoặc gõ `/clear`) sau giờ hạn thì Claude được báo và hỏi bạn **Chạy / Hoãn / Bỏ**.
  Phiên mở lại (resume) thì không được báo.
- **Conversation đang chờ bạn.** Câu trả lời đầu tiên của phiên mới mở bằng một dòng nêu các conversation khác đang chờ bạn:
  mã AR và mỗi cái đang hỏi gì.
- **Bất cứ lúc nào.** Hỏi Claude "còn gì đang chờ tôi" hay "còn việc chờ nào không", hoặc tự chạy `reminder.py list`,
  `reminder.py waiting`.
- **Đóng việc.** Nói "AR7 xong" trong phiên nào cũng được, hoặc chạy `reminder.py done AR7 --result "…"`.
  `reminder.py waiting --clear AR12` thôi nhắc một conversation.

Không có Telegram thì thiếu hai thứ: nhắc lúc không mở phiên nào, và trả lời từ điện thoại (chế độ vắng mặt). Thêm sau bằng
`./install.sh setup --telegram`; `./install.sh setup --no-telegram` là quay về như trên.

## Telegram: nhắc trên điện thoại, trả lời từ điện thoại (tuỳ chọn)

Muốn nhận tin và trả lời từ điện thoại:

1. Tạo bot với [@BotFather](https://t.me/BotFather), nhắn bot một tin bất kỳ (để bot được phép nhắn bạn). Lấy user id của
   bạn (vd qua [@userinfobot](https://t.me/userinfobot)).
2. Tạo `~/.claude-agent-reminder/telegram.env` (`chmod 600`) gồm `TELEGRAM_BOT_TOKEN=…` và `TELEGRAM_CHAT_ID=<user id của bạn>`.
3. Chạy `./install.sh setup --telegram`.

Lệnh này bật hai job launchd: một job 5 phút kiểm một lần và gửi tin nhắc qua `examples/telegram.py`; một job giữ
`telegram.py serve` luôn chạy để nhận nút bấm và reply của bạn (chỉ từ `TELEGRAM_CHAT_ID`), cùng các lệnh `/away`, `/back`,
`/done AR7`. Telegram chỉ giao tin của một bot cho một chương trình đọc, nên dùng bot không chương trình nào khác đọc.
Tắt cả hai: `./install.sh setup --no-telegram`. Tin ghi dòng `/done_AR7` bấm được để báo xong.

**Dùng kênh của bạn thay thế:** `./install.sh setup --notify-cmd /đường/dẫn/script`, script nhận
`<script> --html "<tin HTML Telegram>"` và thoát 0 khi đã gửi. Muốn `/done_AR7` chạy, bot của bạn chạy
`reminder.py done AR7 --result "…"` (đường dẫn `reminder.py` ở khoá `script` trong `~/.claude-agent-reminder/config.json`).
Không có bot như vậy thì báo xong bằng "AR7 xong" trong conversation.

Có thể thêm kênh riêng theo từng repo bằng `~/.claude-agent-reminder/routes.json`: xem `references/operations.md` mục 7.

## Trả lời từ điện thoại (chế độ vắng mặt)

Bật `reminder.py away on` (hoặc `/away` trong bot), tắt `away off` (hoặc `/back`; gõ vào conversation nào cũng tự tắt). Khi bật,
mọi conversation Claude Code trên máy này:

- hỏi quyền: gửi tin kèm nút **Allow** / **Deny**; reply tin bằng chữ thì là từ chối và chuyển lời bạn cho Claude. Khi Claude Code
  có gợi ý "đừng hỏi lại", thêm nút **Always allow**: áp đúng luật hay thư mục Claude Code gợi ý (tin ghi rõ là gì, cho phiên này
  hay lưu vào project); không bao giờ đổi chế độ quyền;
- hỏi chọn (`AskUserQuestion`): mỗi câu một tin, mỗi lựa chọn một nút; reply bằng chữ hay số thứ tự (`1,3`) cũng được;
- câu trả lời của Claude kết thúc bằng câu hỏi (cùng luật "đang chờ" ở trên): gửi đoạn cuối câu trả lời kèm nút **Yes** / **No**;
  reply tin bằng chữ để trả lời khác, Claude nhận câu đó và làm tiếp. Claude Code chuyển câu đó như phản hồi của hook, không
  phải tin bạn gõ, nên với bước không đảo ngược được (push, deploy) skill dặn Claude hỏi lại bằng hộp chọn;
- conversation chờ câu trả lời. Quá 4 giờ, tắt chế độ, hoặc gửi tin không được thì terminal hỏi như thường. Không bao giờ tự cho phép.

Cần notify command hiện được nút (`--buttons '<JSON inline_keyboard>'`) **và bot nhận lượt bấm**: bot kiểm người bấm là bạn rồi
chạy `reminder.py answer AR12 --pick allow|always|deny|yes|no|<số>` hoặc `reminder.py answer AR12.2 --text "…"` (mã AR đầu tiên của tin
được reply). Thoát 3: mã đó không còn nhận câu trả lời, coi reply là tin thường. Với `setup --telegram` thì có sẵn; không có
chương trình nào nhận lượt bấm thì tin không được gửi và terminal hỏi ngay.

## Dùng

Không cần gõ lệnh: skill tự kích hoạt khi bạn nói "chiều kiểm tra lại", "mai nhắc tôi", "AR7 xong", "còn việc chờ nào"... Cách
dùng đầy đủ ở [skills/agent-reminder/SKILL.md](skills/agent-reminder/SKILL.md); cài đặt, hook, kho, biến môi trường ở
[skills/agent-reminder/references/operations.md](skills/agent-reminder/references/operations.md).

## Cấu trúc

```
install.sh                         cài / gỡ / xem trạng thái
skills/agent-reminder/             SKILL.md, references/operations.md, scripts/reminder.py (hook, CLI, notify), scripts/install.py
agents/agent-reminder-manager.md   agent chỉ đọc, rà việc đến hạn trước khi bạn duyệt
examples/telegram.py               Telegram: gửi tin nhắc (lệnh notify) và nhận câu trả lời (serve)
tests/test_agent_reminder.py       python3 -m unittest tests.test_agent_reminder
```

## Giấy phép

MIT, xem [LICENSE](LICENSE).
