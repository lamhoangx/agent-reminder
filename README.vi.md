# agent-reminder

[English](README.md) · **Tiếng Việt**

Nhắc việc cho AI agent trong [Claude Code](https://claude.com/claude-code). Việc agent hứa kiểm lại sau không bị quên, conversation đang chờ bạn trả lời không bị bỏ sót.

![agent-reminder hoạt động thế nào](docs/images/how-it-works.svg)

## Làm được gì

- **Việc chờ.** Kết quả quan trọng mà chưa có ngay (số liệu thật, đưa lên production, chờ người khác trả lời) thì agent ghi lại kèm đủ ngữ cảnh. Việc đã qua test là xong, không hẹn kiểm lại. Tới hạn, phiên mới mở sẽ hỏi bạn **Chạy / Hoãn / Bỏ**, sau khi làm xong việc của chính nó. Bạn chưa duyệt thì không có gì chạy.
- **Conversation đang chờ bạn.** Conversation dừng lại hỏi bạn (câu hỏi, hộp chọn, xin quyền) mà bạn chưa trả lời. Phiên mới mở sẽ nhắc bằng một danh sách ngắn ở cuối, mỗi conversation một dòng, khi đã xong việc của chính nó, không chen vào giữa lúc đang làm.
- **Mỗi mục một mã**, luôn kèm tên conversation: `AR7 (Sửa lỗi đăng nhập)`. Nói "AR7 xong" trong phiên nào cũng đóng được.
- **Điện thoại (tuỳ chọn).** Nhắc qua Telegram khi không mở phiên nào, và trả lời từ điện thoại (chế độ vắng mặt).

Skill, output lệnh và tin nhắc viết bằng tiếng Anh. Bạn vẫn nói tiếng Việt với Claude được.

## Cài

```bash
git clone https://github.com/lamhoangx/agent-reminder.git
cd agent-reminder
./install.sh setup
```

Xong thì mở lại các phiên Claude Code đang chạy.

- **Cần:** Claude Code và `/usr/bin/python3` 3.9 trở lên (chỉ thư viện chuẩn). Mới thử trên macOS; tin đẩy dùng launchd nên chỉ có trên macOS.
- **Xem / gỡ:** `./install.sh status`, `./install.sh uninstall` (giữ lại kho việc).
- **Cập nhật:** `./install.sh update --check` xem commit mới, `./install.sh update` kéo về (chỉ fast-forward) rồi tự chạy lại setup.
- **Codex:** `./install.sh setup --codex` (`status`, `uninstall` cũng thêm `--codex`). Dùng chung kho việc với Claude, nhưng không có hook, không theo dõi conversation, không gửi tin nhắc.

<details>
<summary><code>setup</code> thay đổi những gì</summary>

Trong `$CLAUDE_CONFIG_DIR` (mặc định `~/.claude`). Chạy lại bao nhiêu lần cũng được.

- Symlink `skills/agent-reminder` và `agents/agent-reminder-manager.md` về repo này.
- Thêm 8 hook vào `settings.json` (bản cũ lưu ở `settings.json.bak-agent-reminder`): `SessionStart`, `Stop`, `UserPromptSubmit`, `SessionEnd`, `PreToolUse` và `PostToolUse` cho `AskUserQuestion`, `Notification`, `PermissionRequest`.
- Thêm một khối 4 luật có đánh dấu vào `CLAUDE.md`:
  - chỉ ghi việc chờ khi kết quả quan trọng chưa có, không hẹn kiểm lại việc đã qua test;
  - dùng skill này thay cho cloud agent khi bạn nói "chiều kiểm tra lại";
  - làm theo dòng `[agent-reminder]` lúc mở phiên;
  - lượt nào chờ bạn quyết thì kết thúc bằng một câu hỏi rõ ràng.
- Tạo kho việc `~/.claude-agent-reminder/` ở lần dùng đầu.

</details>

## Dùng

Cứ nói chuyện với Claude như thường, không cần nhớ lệnh.

| Bạn nói | Kết quả |
|---|---|
| "chiều kiểm tra lại" | ghi việc chờ, hạn chiều nay |
| "mai 9h nhắc tôi" | ghi việc chờ, hạn 9:00 mai |
| "AR7 xong" | đóng AR7, lời bạn thành kết quả |
| không cần nói gì, khi điều AR7 hỏi đã làm xong | Claude kiểm lại (commit đã có trên remote, CI đạt), tự đóng AR7 và báo một dòng. Còn điều bạn phải chọn thì vẫn hỏi |
| "hoãn AR7 tới 17h", "bỏ AR7" | hoãn, bỏ |
| "còn gì đang chờ tôi" | liệt kê việc chờ và conversation còn mở |

Tới hạn, phiên mới mở (hoặc sau `/clear`) trông như sau:

![Việc chờ tới hạn lúc mở phiên](docs/images/session.svg)

- Một agent chỉ đọc kiểm trước xem việc đã sẵn sàng chưa (có dữ liệu chưa).
- **Run in a new tab:** một tab Claude Code mới mở ra cho việc đó (VS Code: bấm Enter ở tab đó; tmux, iTerm2, Terminal hay WezTerm: tự chạy). Tab đó nhận việc, làm, rồi đóng lại; conversation bạn đang chat vẫn tiếp tục.
- Phiên mở lại (resume) thì không được báo. Mở phiên mới.

<details>
<summary>CLI phía sau</summary>

Skill gọi một script. Việc chờ phải mang đủ ngữ cảnh, vì phiên chạy nó không nhớ gì:

```bash
python3 ~/.claude/skills/agent-reminder/scripts/reminder.py add \
  --title "Re-check crashes of release 3.2.0 after 24 h" \
  --due "mai 9h" \
  --context "Released 3.2.0 on 11/12 (repo /abs/app, commit abc1234). Fixed an NPE at ChatScreen.kt:120." \
  --precheck "Crashlytics has a full 24 h of data for 3.2.0." \
  --run "Count NPE crashes in ChatScreen on 3.2.0. Pass: 0 crashes. Fail: report the count and add a new task."
```

- `--context`: đã làm gì, ở đâu (repo, nhánh, commit, `file:dòng`, môi trường).
- `--run`: duyệt xong thì làm gì, thế nào là đạt hay không đạt.
- `--precheck` (tuỳ chọn): kiểm nhanh, chỉ đọc, xem đã sẵn sàng chưa.
- `--due`: `+30m`, `+2h`, `+1d`, `15:30` (giờ đã qua thì là mai), `mai 9h`, `tomorrow 9h`, `morning`, `noon`, `afternoon`, `evening`, `2026-12-12 09:00`, `12/12 9:00` (ngày/tháng), `now`. CLI in ra giờ nó hiểu để bạn kiểm.

| Lệnh | Việc |
|---|---|
| `add`, `edit` | ghi, sửa việc |
| `list`, `due`, `show [AR7]` | việc đang mở, việc tới hạn, chi tiết |
| `open AR7 [--dry-run]` | mở tab mới chạy việc đó |
| `claim`, `release`, `done`, `snooze`, `cancel`, `note` | nhận chạy, trả lại, đóng, hoãn, bỏ, ghi kết quả kiểm trước |
| `waiting` | conversation đang chờ bạn; `waiting --clear AR12` thôi nhắc một cái |
| `notify [--dry-run]` | gửi (hoặc xem trước) tin nhắc |
| `hook`, `track`, `where` | hook gọi; `where` in thư mục kho |

Thêm: [SKILL.md](skills/agent-reminder/SKILL.md) (skill chạy thế nào trong phiên), [operations.md](skills/agent-reminder/references/operations.md) (hook, kho, giờ nhắc, xử lý sự cố).

</details>

<details>
<summary>Khi nào một conversation tính là đang chờ?</summary>

- **Đang chờ:** tin cuối kết thúc bằng câu hỏi (dấu `?` ngoài code và URL, hoặc "want me to…"), đang mở hộp `AskUserQuestion`, hoặc đang hỏi quyền.
- **Hết chờ:** bạn gõ, trả lời hộp chọn, hoặc đóng phiên. Quá 48 giờ thì bỏ qua.
- Hook bỏ qua lượt chạy tự động (`claude -p`) và không bao giờ chặn phiên. Lỗi ghi vào `~/.claude-agent-reminder/hook.log`.

</details>

## Telegram (tuỳ chọn)

Không dùng Telegram (mặc định) thì **không có gì rời khỏi máy**: nhắc chỉ hiện trong Claude Code. Thêm Telegram thì có thêm:

- **Nhắc khi không mở phiên nào:** conversation đang chờ được nhắc sau 5, 15 và 45 phút; việc chờ tới hạn nhắc một lần. Tất cả gộp vào một tin.
- **Tin nhắc không bị cũ:** bạn trả lời trên máy tính rồi thì tin trên điện thoại đổi thành "Không còn chờ … đã trả lời trên máy tính lúc 14:35".
- **Duyệt việc tới hạn ngay trên điện thoại:** nút Chạy / Hoãn / Bỏ; Chạy mở conversation mới và gửi kết quả về.
- **Chế độ vắng mặt:** trả lời hỏi quyền, hộp chọn và câu hỏi của Claude từ điện thoại.

![Tin nhắc và hỏi quyền ở chế độ vắng mặt trên Telegram](docs/images/telegram.svg)

**Cài (khoảng 5 phút):**

1. Tạo bot với [@BotFather](https://t.me/BotFather), nhắn bot một tin bất kỳ. Lấy user id của bạn qua [@userinfobot](https://t.me/userinfobot).
2. Tạo `~/.claude-agent-reminder/telegram.env` rồi `chmod 600`:
   ```
   TELEGRAM_BOT_TOKEN=123456:ABC...
   TELEGRAM_CHAT_ID=123456789
   ```
3. Chạy `./install.sh setup --telegram`.

- Lệnh này bật hai job launchd: một job 5 phút kiểm một lần và gửi tin nhắc, một job nhận nút bấm và reply của bạn (chỉ từ `TELEGRAM_CHAT_ID`).
- Dùng bot không chương trình nào khác đọc (Telegram chỉ giao tin của một bot cho một chương trình).
- Bấm `/done_AR7` trong tin để đóng mục đó.
- Tắt: `./install.sh setup --no-telegram`.
- Tin nhắn bằng tiếng Việt: thêm `"lang": "vi"` vào `~/.claude-agent-reminder/config.json`.
- Dòng "Việc" của một conversation đang chờ tóm tắt những gì bạn đã gõ ở đó: một lượt gọi Haiku ngắn, bằng chính tài khoản của conversation ấy. Thêm `"summary_model": ""` vào cùng file để tắt; khi đó dòng này hiện câu bạn nhắn gần nhất.

### Reply để làm tiếp

Reply một tin có mã AR, hoặc tự gõ mã (`AR7 push đi`). Không cần bật chế độ vắng mặt; câu hỏi cũ hay đã trả lời rồi cũng được. Tin chỉ hỏi mã đó là gì (`AR7 là của project nào`, `which project is AR7`) được trả lời ngay bằng conversation, repo và thư mục của nó; không chuyển vào conversation.

1. Conversation của mã đó nhận lời của bạn và chạy thêm một lượt, trong một tiến trình `claude` riêng. Nếu nó đang làm việc, tin của bạn chờ tới khi nó xong.
2. Kết quả gửi về dưới đúng mã đó. Reply tin kết quả để làm tiếp.
3. Conversation không mở lại được, hoặc việc hẹn không có conversation, thì mở conversation mới trong cùng thư mục.

- **Kết quả và câu trả lời gửi về dạng danh sách:** dòng đầu là kết quả, sau đó mỗi ý một gạch đầu dòng, ý con lùi vào một cấp ngay dưới ý của nó, không ý nào dài quá hai dòng trên điện thoại (80 ký tự). Claude viết thành đoạn văn thì bị trả lại để viết lại trước khi tới bạn.
- **Hỏi quyền gửi về điện thoại bằng lời, không kèm code:** câu của Claude nói bước này để làm gì và thay đổi gì; loại việc (chạy lệnh, sửa file, chạy trên máy khác); và ⚠️ khi nó xoá, push, gửi ra ngoài, huỷ thay đổi hay dừng tiến trình. Nút **Xem chi tiết** gửi lệnh hoặc nội dung sửa thành một tin riêng, chưa quyết gì cả. Yêu cầu nào Claude chưa giải thích thì bị trả lại để viết câu đó, rồi mới tới bạn. Các lượt này luôn chạy ở chế độ quyền `default`, kể cả khi tab đang bỏ qua hỏi quyền.
- **Hỏi quyền không được trả lời thì lượt dừng**: sau 4 giờ, hoặc khi bạn thôi nhắc mã đó. Claude không thử cách khác dưới mã mới; tin kết quả nói nó đã xin làm gì, lúc nào, và bước đó chưa chạy.
- **Bớt hỏi quyền:** đặt `"auto_allow": true` trong `config.json` thì lượt chạy kiểu này không hỏi những việc chỉ đọc hoặc ghi dữ liệu: lệnh đọc, tải về thư mục tạm, file mới và ghi chú trong dự án, `ssh máy` kèm lệnh đọc, script Python chỉ làm từng ấy. Xoá, di chuyển, sửa code hay cấu hình, thay đổi git, gửi tin, push, đụng khoá bí mật và mọi thứ nó không nhận ra thì vẫn hỏi, lý do ghi sau ⚠️. Lệnh gọi script nào thì nó mở script đó ra xét. Đây là lớp chống nhầm, không phải sandbox.
  - Có lệnh bọc `ssh` riêng: `"remote_shells": [["~/bin/box", "sh"]]` để `box sh '<lệnh>'` được xét như `ssh máy '<lệnh>'`.
- **Cho phép hết lượt này** thì không hỏi nữa tới khi Claude trả lời xong: mọi lệnh đều chạy, kể cả xoá, push, gửi tin. Tin kết quả liệt kê những lệnh đã chạy như vậy. Luật `deny` của bạn vẫn có hiệu lực.
- Tab đang mở sẵn conversation không hiện lượt này. Khi bạn gõ tiếp ở đó, Claude được báo phần đã bỏ lỡ. Muốn xem: bấm ⌘R trong app Claude Desktop, chỗ khác thì đóng conversation rồi mở lại.
- `claude` lấy từ `claude_cmd` trong `config.json`, rồi `PATH`, rồi bản trong extension VS Code.
- **Chạy bằng model nào:** conversation đang có thì giữ model nó dùng gần nhất. Việc tới hạn mở conversation mới, chạy bằng model mặc định: `"model": "claude-sonnet-5-6"` trong `config.json`, không đặt thì theo mặc định của Claude Code. Nên đặt, vì gõ `/model <tên>` trong một conversation bất kỳ là đổi mặc định của Claude Code cho tất cả.
- **Chạy bằng tài khoản nào:** việc tới hạn chạy bằng thư mục cấu hình Claude Code đã ghi việc đó. Muốn mọi việc tới hạn chạy bằng một tài khoản: đặt `"task_account": "~/.claude"` trong `config.json`. Nội dung bản ghi việc được gửi sang tài khoản đó. Lời bạn reply vào conversation đang có vẫn chạy bằng tài khoản của conversation ấy.
- **Tài khoản đang không được dùng model đó** ("Fable 5.2 requires usage credits…", "You've hit your Opus limit…", không có quyền): lượt đó chạy tiếp ngay trong conversation ấy bằng model mặc định, tin kết quả có ghi rõ. Từ đó conversation dùng model mặc định. Model mặc định cũng bị từ chối thì tới `opus`, rồi `sonnet`. Muốn danh sách khác: `"fallback_models": ["sonnet"]`; `[]` là tắt.
- **Tài khoản hết hạn mức 5 giờ hoặc hạn mức tuần:** model nào cũng dừng, nên lượt đó chờ. Telegram báo chờ tới mấy giờ (💤), hết giờ chờ thì tự làm tiếp ngay trong conversation ấy, không làm lại phần đã xong. Việc tới hạn khác của tài khoản đó cũng chờ, việc của tài khoản khác vẫn chạy. Bị chặn lần thứ tư liên tiếp thì báo là không chạy được. Muốn chạy sớm hơn thì reply `chạy`.
- **Có tài khoản thứ hai để làm tiếp trong lúc chờ:** đặt `"fallback_accounts": ["~/.claude"]` trong `config.json`, là các thư mục cấu hình, thử theo thứ tự. Việc tới hạn bị chặn vì hạn mức chạy lại ngay, trong conversation mới, bằng tài khoản dự phòng đầu tiên còn hạn mức, tin kết quả có ghi rõ. Giờ reset của tài khoản chính được nhớ lại: trước giờ đó các lượt của nó chạy bằng tài khoản dự phòng, qua giờ đó tự quay về tài khoản chính. Conversation đã có không bao giờ chuyển sang tài khoản kia (Claude Code từ chối, vì lịch sử sẽ bị gửi sang đó), nên lời bạn reply vẫn chờ tới giờ reset. Nội dung bản ghi việc thì có gửi sang tài khoản dự phòng: chỉ khai tài khoản được phép thấy việc của bạn.

### Duyệt việc tới hạn trên điện thoại

Mặc định việc tới hạn được đưa ra ở conversation tiếp theo bạn mở, có thể chen ngang việc bạn đang làm. Đặt `"task_approval": "phone"` trong `config.json` (`setup --telegram` tự đặt) thì không còn chen ngang:

1. Việc tới giờ thì bạn nhận một tin riêng cho nó: nó sẽ làm gì, kèm nút **Chạy**, **Xong**, **Bỏ**, **1 giờ**, **3 giờ**, **Mai 9h**. Conversation trên máy không nhắc tới nó.
2. **Chạy** mở một conversation mới trong thư mục nơi việc được ghi. Nó nhận việc, làm và đóng việc. Xin quyền vẫn gửi về điện thoại như mục trên, nên duyệt việc không có nghĩa là duyệt luôn push hay deploy nằm trong đó.
3. Kết quả về lại dưới mã của việc, kèm việc đã xong chưa. Reply tin đó để làm tiếp trong conversation ấy.

- Thay vì bấm, reply tin bằng `chạy`, `bỏ` hoặc `hoãn 17h`.
- Nút không hiện được, hoặc 4 giờ không quyết gì, thì conversation trên máy lại đưa việc ra như trước.
- Lượt chạy lỗi thì việc vẫn mở: reply `chạy` để thử lại. Nếu sau đó một conversation trên máy tính đóng việc ấy thì chính tin báo lỗi được sửa lại (✅ đã xong kèm kết quả, hoặc 🗑 đã bỏ), để tin báo lỗi không còn là tin cuối trên điện thoại. Notify command riêng của bạn mà không sửa được tin thì nhận một tin thứ hai (`references/operations.md`, mục 1: `message_id=` và `--edit`).
- **Không cần bấm:** `"task_approval": "auto"` thì việc tới giờ tự chạy, mỗi lúc một việc, chỉ gửi kết quả và những gì phải hỏi. Nên dùng kèm `"auto_allow": true`. Lượt lỗi không tự chạy lại.
- **Việc nối nhau:** `add --after AR7` chờ AR7 đóng rồi tự chạy, có sẵn kết quả của AR7; việc ghi ra trong lúc chạy AR7 thì tự nối với nó. Việc cuối báo kết quả cả chuỗi. AR7 không đạt thì hỏi bạn trước. Các lượt tự chạy hoặc chạy từ điện thoại lần lượt sửa một thư mục: lượt sau chờ, còn đọc thì tự do.
- **Chỉ chọn chạy hay không, một lần:** `"turn_approval": "once"` (dùng kèm `"auto_allow": true`). Lượt bạn đã cho chạy, bằng tin nhắn hoặc nút Chạy, sẽ tự làm tới xong: sửa code, chạy test, build, commit cục bộ đều không hỏi; hộp lựa chọn thì lấy phương án khuyến nghị; câu hỏi ở cuối trả lời được đáp là "cứ làm theo khuyến nghị" (tối đa 3 lần mỗi lượt). Xoá, `git push` và các lệnh git làm mất hoặc công bố thay đổi, gửi ra ngoài, máy khác, sửa DB, khoá bí mật, cấu hình, và connector tác động lên dịch vụ ngoài thì vẫn hỏi từng lần. Việc hẹn tự khởi động thì hỏi **Cho chạy / Từ chối** một lần, ở yêu cầu đầu tiên không phải đọc hay ghi dữ liệu. Tin kết quả liệt kê lệnh đã chạy không hỏi và những gì đã tự quyết. Script nó không đọc được cũng chạy: đây là lớp chống nhầm, không phải sandbox.

### Chế độ vắng mặt

- **Bật:** `/away` trong bot, hoặc `reminder.py away on`.
- **Tắt:** `/back`, `reminder.py away off`, hoặc gõ vào conversation bất kỳ.

Khi bật, mọi conversation Claude Code trên máy này gửi câu hỏi lên điện thoại và chờ:

| Câu hỏi | Trên điện thoại |
|---|---|
| Hỏi quyền | nói bằng lời bước này để làm gì, kèm nút **Cho phép** / **Từ chối** và **Xem chi tiết** (lệnh hoặc nội dung sửa), thêm **Luôn cho phép** khi Claude Code có gợi ý "đừng hỏi lại". Reply bằng chữ là từ chối và chuyển lời bạn cho Claude. |
| Hộp `AskUserQuestion` | mỗi lựa chọn một nút, hoặc reply bằng chữ hay số thứ tự (`1,3`) |
| Câu trả lời kết thúc bằng câu hỏi | **Yes** / **No**, hoặc reply bằng lời của bạn |

- Quá 4 giờ không trả lời, tắt chế độ, hoặc gửi tin không được: terminal hỏi như thường.
- **Không bao giờ tự cho phép**, không bao giờ đổi chế độ quyền.
- Với bước không đảo ngược được (push, deploy), Claude hỏi lại bằng hộp chọn, vì reply bằng chữ tới Claude dưới dạng phản hồi của hook, không phải tin bạn gõ.

<details>
<summary>Dùng kênh của bạn thay cho Telegram</summary>

- `./install.sh setup --notify-cmd /đường/dẫn/script`: script được gọi `<script> --html "<tin HTML kiểu Telegram>"` và thoát 0 khi đã gửi.
- **Nút bấm (chế độ vắng mặt, duyệt việc tới hạn):** script nhận thêm `--buttons '<JSON inline_keyboard>'`, `callback_data` dạng `ar:<mã>:<lựa chọn>`. Script không hiện được nút thì phải thoát khác 0; khi đó terminal hỏi ngay.
- **Bot của bạn**, sau khi kiểm người bấm hay reply đúng là bạn, chạy:
  ```bash
  reminder.py answer AR12 --pick allow            # allow | always | deny | code | yes | no | số thứ tự
  reminder.py answer AR7 --pick run               # việc tới hạn: run | drop | z1h | z3h | zmai (hoãn 1 giờ / 3 giờ / mai 9h)
  reminder.py answer AR12.2 --text "lời của bạn"  # reply: mã AR đầu tiên trong tin là đích
  reminder.py done AR7 --result "…"               # cho /done_AR7
  ```
  Thoát 3: mã đó không còn nhận câu trả lời, coi reply là tin thường. Thoát 5 (`code`, nút Xem chi tiết): lệnh hoặc nội dung sửa đã gửi thành tin riêng và chưa quyết gì, nên giữ nguyên các nút. Đường dẫn `reminder.py` ở khoá `script` trong `~/.claude-agent-reminder/config.json`.
- **Theo từng repo:** `~/.claude-agent-reminder/routes.json` gửi nhắc của một repo sang kênh riêng; có `"phone": true` thì bot riêng của repo nhận mọi tin của repo đó, kể cả nút bấm ([operations.md](skills/agent-reminder/references/operations.md) mục 7).

</details>

## Chống lặp khi chạy từ điện thoại

Mỗi tin xin quyền ghi mã việc và số thứ tự. Mã trong ngoặc xác định đúng yêu cầu cho nút và lời trả lời.
Một nút của việc đã sửa, đã hoãn hoặc đã bắt đầu chạy sẽ hết hiệu lực. Sau khi bị ngắt, kiểm tra
`show AR7` trước khi yêu cầu chạy tiếp. Dùng `note AR7 "bước đã xong và bằng chứng"` để lưu tiến độ.
Lượt Claude mới nhận được các ghi chú. Khi không chắc thao tác ghi đã thành công, kiểm tra đích trước khi thử lại.

Cấu hình tuỳ chọn trong `config.json` là `"turn_limits": {"repeats": 3, "permissions": 5, "tools": 80}`.
Lượt chạy dừng sau ba kết quả giống nhau cho cùng thao tác, trước lần xin quyền thứ sáu hoặc trước thao tác
thứ 81. Thay đổi phần mô tả vẫn tính là cùng thao tác. Các lệnh khác cú pháp có thể được tính riêng.

### Việc có điều kiện hoàn thành cố định

Chỉ dùng `add --check ten:YYYY-MM-DD` nếu các bước đã đăng ký là đủ để đóng việc.
Ví dụ cấu hình cục bộ trong `config.json` sau khi đã duyệt mã đọc dữ liệu và kiểm tra SHA-256

```json
{
  "read_checks": {
    "ten": {
      "label": "Đọc ngày công bố và xác nhận log",
      "cwd": "/path/to/repo",
      "script": "/path/to/approved_reader.py",
      "sha256": "thay-bang-64-ky-tu-hex",
      "steps": ["host", "log"]
    }
  }
}
```

Nút **Chỉ đọc và đối chiếu** chạy bản Python đã kiểm tra bằng `python -I - <bước> <ngày>`.
Mã đọc phải tự giới hạn nguồn, chỉ trả tóm tắt an toàn ra stdout và thoát 0 khi đạt. `-I` tách môi trường
Python, mã vẫn có quyền của tài khoản macOS. Tuyệt đối không chuyển văn bản task thành lệnh.
Bước thành công còn hiệu lực 5 phút khi thử lại. Nếu tất cả đạt, hệ thống đóng việc và gửi một báo cáo.
Nếu thiếu bằng chứng, việc vẫn mở. Nút **Chạy** mở Claude theo cách thông thường.

## Riêng tư

- Mọi thứ nằm trong `~/.claude-agent-reminder/` trên máy bạn.
- Chỉ tin nhắc rời máy, và chỉ khi bạn cài kênh gửi. Tin gồm tên conversation, tên repo, nội dung câu hỏi; ở chế độ vắng mặt và trong lượt chạy từ điện thoại có thêm câu nói mỗi lần hỏi quyền là để làm gì, và chính lệnh hay nội dung sửa khi bạn bấm **Xem chi tiết** (100 ký tự đầu của lệnh nếu Claude không giải thích).
- Skill dặn agent không bao giờ ghi bí mật vào việc chờ.

<details>
<summary>File, biến môi trường, cấu trúc repo, test</summary>

**File** trong `~/.claude-agent-reminder/`: `tasks.json`, `waiting.json` (session id, thư mục làm việc, repo, tên conversation, câu hỏi cuối), `archive.jsonl`, `hook.log`, `notify.log`, `config.json`, `routes.json`, `away.json` (khi đang vắng mặt), `telegram.env`, `telegram-serve.log`.

| Biến | Tác dụng |
|---|---|
| `CLAUDE_CONFIG_DIR` | thư mục cấu hình Claude Code mà `setup` dùng (mặc định `~/.claude`) |
| `AGENT_REMINDER_HOME` | chỗ đặt kho việc (mặc định `~/.claude-agent-reminder`) |
| `AGENT_REMINDER_OFF=1` | tắt hook cho một phiên |
| `AGENT_REMINDER_FORCE=1` | chạy hook cả trong `claude -p` (để test) |
| `AGENT_REMINDER_NOTIFY_CMD` | dùng lệnh gửi này thay cho lệnh trong `config.json` (để test) |

```
install.sh                         cài, gỡ, xem trạng thái, log, cập nhật
skills/agent-reminder/             SKILL.md, references/operations.md, scripts/reminder.py, scripts/install.py
agents/agent-reminder-manager.md   agent chỉ đọc, kiểm trước việc tới hạn
examples/telegram.py               Telegram: gửi tin nhắc, nhận câu trả lời (serve)
tests/test_agent_reminder.py       unit test
```

Test: `python3 -m unittest tests.test_agent_reminder`. Test dùng thư mục tạm và thay mọi lệnh launchd. Đừng chạy `setup` với một `CLAUDE_CONFIG_DIR` tạm: nhãn launchd là chung cho cả máy.

</details>

## Giấy phép

MIT, xem [LICENSE](LICENSE).
