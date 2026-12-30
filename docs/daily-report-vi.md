# Daily Report

Màn hình: mục **Daily Report** riêng trên thanh menu, hiển thị cho mọi role đã đăng nhập. Người có quyền biên tập mở `/daily-report`; các role còn lại được chuyển đến `/daily-report/published` để xem báo cáo đã chốt. Tất cả thao tác chạy qua API FastAPI hiện có tại `/api/daily-reports`; không yêu cầu Node server trên máy PM hoặc Redmine API key. Dùng đăng nhập cookie, database và phân quyền của ConTrack.

Nguồn hiện tại: dùng **Nhập workbook** với file Excel người dùng cung cấp, đọc ticket từ **Estimate** và **Defect/Defects**; ghép tiến độ kiểm thử từ **Est_Test** vào các ticket này theo mã JP. Không cần kết nối Box khi nhập file. Các sheet khác không tham gia upload. Hai nguồn bổ sung được bật mặc định, đọc khi có trong file; có thể tắt từng nguồn trong **Cấu hình nguồn**. Workbook cũ chỉ có Estimate tiếp tục dùng được. Nếu cấu hình đã lưu còn tên sheet `Progress`, đổi thành `Estimate` trước khi nhập.

Daily Report hỗ trợ **Tiếng Việt / 日本語** ở cả chế độ Chuẩn bị và Trình bày. Bấm nút ngôn ngữ ở đầu màn hình; trình duyệt ghi nhớ lựa chọn cho các lần mở sau. Nhãn thao tác, cấu hình, thông báo, cảnh báo và bảng tiến độ thay đổi theo ngôn ngữ. Hai cột biên tập VI/JP luôn hiển thị cùng nhau, với nhãn tương ứng từng ngôn ngữ.

Chuyển ngôn ngữ không gọi tác vụ nhập/phân tích, không sửa số liệu hay nội dung đã chốt. Dữ liệu gốc Excel, câu hỏi theo dõi, ghi chú PM và đề xuất Codex được giữ nguyên; chỉ phần tóm tắt/ảnh hưởng/bước tiếp theo/câu hỏi VI hoặc JP đã được PM duyệt được chọn theo ngôn ngữ khi trình bày. Nếu thiếu bản dịch, màn hình thông báo thiếu nội dung đã duyệt.

## File Estimate thực tế đã cung cấp

File `aaaaaaaaa.xlsx` được người dùng cung cấp để kiểm thử, có duy nhất sheet `estimate` viết thường. Bộ đọc chấp nhận `Estimate`/`estimate` và khoảng trắng quanh tên nếu chỉ có một sheet khớp. Không đổi tên hoặc ghi lại file gốc, không truy cập Box.

## Bổ sung Defects và Est_Test

Đã đối chiếu thêm workbook `Estimation Ver5.3.0 (1).xlsx` do người dùng cung cấp. **Defects** có cùng cấu trúc ba dòng tiêu đề và dòng ticket/task con với Estimate; hỗ trợ cả tên `Defect` và `Defects`, không phân biệt hoa/thường và khoảng trắng ngoài tên. Giữ nguyên thông tin ticket, ghi chú, trạng thái và số liệu nguồn; không cộng trùng dòng tổng với task con. Màn hình nguồn ghi rõ các sheet thực tế đã đọc.

**Est_Test** dùng các cột:

| Cột | Dữ liệu |
| --- | --- |
| B / C | Mã JP / tiêu đề tham khảo; giữ tiêu đề ticket gốc khi ghép |
| D / I / L | Ước tính / Spent / ngân sách còn lại cho Study & Est của kiểm thử |
| E / G / J / M | Ước tính / % / Spent / công sức còn lại cho Checklist |
| F / H / K / N | Ước tính / % / Spent / công sức còn lại cho Execute, hiển thị là Run test |
| O / P | Người phụ trách Checklist / Execute |

Chỉ ghép khi **tất cả mã JP trong dòng** cùng trỏ tới đúng một ticket đã có trong Estimate/Defects. Không ghép theo tiêu đề hoặc vị trí dòng, không dùng Est_Test để tạo ticket mới hay gộp hai ticket khác nhau. Mã không khớp, liên kết nhiều ticket hoặc nhiều dòng Est_Test cho cùng ticket được cảnh báo để PM xác minh; không tự chọn hoặc cộng số liệu. Bỏ qua dòng tổng, nhóm và ô công thức của khung mẫu không có mã JP.

Một dòng Est_Test khớp hợp lệ là nguồn chính cho tiến độ test của ticket: thêm Checklist và Run test; không cộng hoặc hiển thị thêm Test tổng của Estimate/Defects như một phần việc riêng. Các ô Test gốc vẫn giữ trong dữ liệu nguồn để đối chiếu. Dòng Est_Test thiếu số thì giữ thiếu, không lấy số cũ từ Estimate để điền hoặc coi Remain=0 mặc định là đã xong. Không lấy trung bình Checklist/Execute để tạo % test tổng. Study & Est kiểm thử giữ trong phần chi tiết công việc Est_Test, không cộng vào Study của phát triển.

Chi tiết Est_Test được gắn làm công việc con bên trong ticket, để so %/Spent trước–hiện tại, ghi nhận thay đổi và hiển thị trong tab member. O/P dùng đúng người của từng công đoạn; phần kiểm thử không ghi người phụ trách được đưa vào nhóm Chưa có người phụ trách, không tự gán cho developer của ticket. Dấu `+` là cùng phụ trách; theo xác nhận của người dùng, `A => B` là bàn giao xong và hiện tại dùng B. Nếu ticket chỉ có dòng tổng phát triển, bổ sung công việc test vẫn giữ công việc của developer và không đếm tester hai lần.

Hai công tắc `include_defects` và `include_test` được lưu trong JSON cấu hình nguồn; không cần migration database. Chúng áp dụng cho lần nhập Excel/lấy Box tiếp theo. Báo cáo cũ không tự có số liệu mới: **nhập lại workbook** để cập nhật bản nháp. Bản đã chốt và mốc ngày/tuần vẫn giữ nguyên; lần đầu thêm Est_Test chưa có dữ liệu test của kỳ trước thì hiện thiếu mốc so sánh.

Kiểm tra nguồn thực tế chỉ đọc: đặt `DAILY_REPORT_MULTI_WORKBOOK` tới workbook đầy đủ rồi chạy `python -m unittest test_daily_report_sources` với `PYTHONPATH=backend;backend/tests`. Bộ test còn có workbook giả lập để kiểm tra ghép mã, duplicate/unmatched, %/Spent, phân công, upload thật và giữ nguyên bản chốt.

Trong **Cấu hình nguồn → Cấu trúc dữ liệu**, mặc định **Tự nhận diện mẫu Estimate**. Mẫu được xác nhận bằng bộ tiêu đề Redmine / User Story / Task / Estimation / Progress cùng A3=VN, B3=JP; không đoán từ tên file. Chọn **Mẫu Estimate (ticket và công việc con)** để bắt buộc mẫu này hoặc **Ánh xạ cột thủ công** để dùng cấu hình bảng thông thường.

| Cột | Ý nghĩa trong file thực tế |
| --- | --- |
| A / B / C | VSVN / VSJP / tiêu đề ticket |
| D / E | User Story / công việc con |
| F / G / H / I | Estimation: Study & Est / Dev / Fixbug / Test |
| J / K | % Dev / %Test |
| L / M / N | Spent: Study / Dev / Fixbug |
| O / P / Q / R | Remaining: Study & Est / Dev / Fixbug / Test |
| S / T | Người phụ trách / trạng thái |
| U / V | Ngày push thực tế / ngày push dự kiến |
| W / Y | Ghi chú nguồn VI / JP |

Ba dòng đầu là tiêu đề/tổng hợp. Bắt đầu từ dòng 4, dòng có mã A/B mở một ticket; các dòng D/E phía sau thuộc công việc con của ticket đó. Vùng merge D được dùng để giữ User Story. Khối ticket rỗng ngắt quan hệ kế thừa; các dòng định dạng sẵn/0% không có nội dung công việc được bỏ qua. Dòng có tên công việc nhưng không có ticket cha được cảnh báo.

Giữ riêng dòng tổng ticket và chi tiết công việc, không cộng hai cấp. Dùng các kết quả Excel đã lưu, kể cả công thức tham chiếu workbook bên ngoài; không tải nguồn ngoài, không tính lại số thiếu. Công thức đã lưu kết quả chuỗi rỗng `""` được phân biệt với công thức thiếu cached result. Cột Remain của Study và Fixbug mang nghĩa ngân sách công còn lại theo công thức Est−Spent, có thể âm khi vượt dự toán, không phải bằng chứng công đoạn chưa hoàn tất. Cột P của Dev là công còn lại theo tiến độ. Phần trăm Study/Fixbug không tồn tại trong mẫu, vì vậy không dùng phần ngân sách còn lại để kết luận Done mâu thuẫn.

File này có **19 ticket, 147 công việc con**. `%Test` đang trống; không tạo phần trăm Test, Checklist hay Run test từ số Est/Spent. Nguồn cũng không có ngày hoàn thành thực tế hoặc timestamp cập nhật đáng tin cậy theo member; ngày push không được dùng thay thế các trường đó.

Một chẩn đoán đọc dữ liệu thực tế: **`estimate!O122` chứa `AI` trong cột Remaining**. Backend giữ nội dung gốc trong đối chiếu ô và chẩn đoán nội bộ; không tự chuyển giá trị này thành số hoặc dời sang cột khác. Màn hình đã bỏ phần **Kiểm tra nguồn & số liệu** và ô đếm **Cần xác minh**; các chẩn đoán này không yêu cầu PM xác nhận và không chặn chốt báo cáo.

Để kiểm tra lại file tạm mà không đưa file vào repo:

```powershell
$env:PYTHONPATH='backend;backend/tests'
$env:DAILY_REPORT_TEST_WORKBOOK='C:\duong-dan\aaaaaaaaa.xlsx'
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -p 'test_daily_report*.py' -v
# Với browser harness vừa khởi động, database trắng:
node frontend/tests/daily-report-estimate.browser.cjs
```

Kiểm thử Daily Report gồm mẫu giả lập không chứa dữ liệu dự án và một ca opt-in đọc file người dùng. Ca opt-in được skip nếu chưa đặt biến môi trường. Browser kiểm tra upload file thật, công việc con, số liệu gốc, chốt khi có chẩn đoán nguồn mà không cần xác nhận, bật/tắt sao ưu tiên, duyệt/chốt và trình bày VI/JP; kiểm tra byte file gốc giữ nguyên.

## Triển khai

1. Cập nhật backend và frontend cùng phiên bản, rồi chạy `docker compose up -d --build`. Migration `sql/018_daily_reports.sql` được cơ chế migration hiện có áp dụng khi backend khởi động. Có thêm dependency Python `openpyxl==3.1.5`.
2. Mọi role đã đăng nhập, bao gồm dev/qa và role tùy chỉnh, được xem chung báo cáo đã chốt. **Admin, PM và PA** có đầy đủ quyền Daily Report: cấu hình nguồn, nhập Excel/lấy Box, biên tập, duyệt, chốt, trình bày, phân tích và quản lý việc theo dõi. Backend tự tạo role `pm` và `pa` khi khởi động; nếu role đã tồn tại thì bổ sung `daily_report` và giữ các quyền khác. Hai role này luôn có quyền Daily Report, kể cả khi gửi yêu cầu lưu role thiếu quyền đó. Vào **Settings → Admin Settings → Users** để gán `pm` hoặc `pa` cho tài khoản. Role tùy chỉnh khác có thể được cấp **Daily Report (edit)** (`daily_report`). Nguồn, bản nháp, ghi chú PM và việc theo dõi được tách theo tài khoản người lập; nên dùng một tài khoản PM xuyên suốt.
3. Trên Daily Report, bấm **Cấu hình nguồn** để ánh xạ cột của sheet `Estimate`, sau đó **Nhập workbook**. Box file ID có thể để trống khi kiểm thử bằng file tải lên.

Chưa có địa chỉ/quyền truy cập server triển khai trong phiên làm việc này. Source và bản build đã được kiểm tra cục bộ; chưa cập nhật một server từ xa.

## Xem báo cáo cho mọi role

Người chỉ xem mở **Daily Report**, chọn báo cáo theo ngày và người lập trong danh sách **Báo cáo đã chốt**. Có thể đổi VI/JP và mở/thu gọn ticket. Danh sách hiển thị tối đa 180 bản đã chốt gần nhất. Người biên tập cũng có thể dùng nút **Xem báo cáo đã chốt** để mở cùng màn hình này.

API đọc chung gồm `GET /api/daily-reports/shared/history` và `GET /api/daily-reports/shared/{id}/presentation`, đều yêu cầu đăng nhập. Nội dung đọc trực tiếp từ bản trình bày đã lưu tại thời điểm chốt. Bản nháp, ghi chú riêng, dòng Excel thô và đề xuất chưa duyệt được giữ trong luồng riêng của người lập. Các API nhập file, cấu hình, biên tập, chốt và theo dõi tiếp tục kiểm tra quyền `daily_report` ở backend; role chỉ xem nhận 403 khi gọi các thao tác đó.

## Kết nối Box

Dùng lại cấu hình OAuth dùng chung trong **Settings → Admin Settings → Box** và token Box theo tài khoản người dùng đã có của dự án. Không đưa token về trình duyệt để tải workbook.

- Daily Report dùng lại kết nối Box của tài khoản đang đăng nhập, cùng Box app, token và cấu hình đang dùng trên tool. Bấm **Kết nối Box** sẽ kiểm tra/làm mới kết nối qua `/api/box/authenticate` trước: nếu đã kết nối thì dùng luôn và không mở lại OAuth. Nếu cần cấp quyền lại, Daily Report và Build Source cùng dùng `startBoxAuthorization` với callback hiện có, không cần tạo Box app hay luồng xác thực riêng cho báo cáo.
- Nếu Box báo **insecure_redirect_uri**, kiểm tra giao thức của callback: `http://10.166.136.7:8888/api/box/oauth/callback` là HTTP trên địa chỉ LAN, không thuộc ngoại lệ localhost/loopback nên Box từ chối. Box yêu cầu HTTPS cho địa chỉ server và URI phải khớp chính xác URI trong **Box Developer Console → ứng dụng OAuth → Configuration → OAuth 2.0 Redirect URI**. Xem [Box OAuth setup](https://developer.box.com/guides/authentication/oauth2/oauth2-setup/).
- Mặc định tool đã dùng callback local `http://127.0.0.1:3219/box/oauth/callback`. Khi phải cấp quyền lại, mở local Node helper như khi xác thực ở Build Source; helper chuyển callback về API backend của web và token tiếp tục lưu trong cùng `UserSettings`. Daily Report đồng bộ `box.oauth.backend_base` và `box.oauth.callback_path` bằng đúng helper dùng chung với Build Source. Nếu đã kết nối Box thì lấy báo cáo trực tiếp qua backend, không cần chạy helper chỉ để tải Excel. Callback loopback đã dùng với Box app hiện tại được tái sử dụng; không đăng ký callback LAN HTTP riêng cho Daily Report.
- Nếu tool đã có HTTPS callback riêng, vẫn dùng `window.CONTRACK_CONFIG.boxRedirectBase` hoặc `VITE_BOX_REDIRECT_BASE` hiện có. URL phải thực sự phục vụ HTTPS và được đăng ký đúng trong Box; không chỉ thay chữ `http` thành `https` trên cổng còn đang phục vụ HTTP. Backend chặn callback HTTP không phải localhost/loopback trước khi chuyển sang Box.
- Lấy file ID dạng số từ URL file Box, không dùng folder ID hoặc URL chia sẻ thay cho file ID.
- Backend lấy metadata, download đúng `file_version.id` bằng tham số `version`, rồi hiển thị tên file, version và thời điểm lấy. Tải file theo [Box Download API](https://developer.box.com/reference/get-files-id-content).
- Cần tài khoản Box có quyền đọc file và ứng dụng OAuth có scope tải nội dung. Nếu kết nối hoặc ánh xạ lỗi, giữ dữ liệu đã lưu cùng thời gian của bản đó và báo lỗi trên màn hình.
- Giới hạn: file nén 20 MB, tổng nội dung ZIP 100 MB, mỗi sheet tối đa 20.000 dòng / 500 cột. Hỗ trợ `.xlsx` và `.xlsm`; không thực thi macro. `.xls` cũ cần chuyển sang `.xlsx`.

## Ánh xạ Excel

Trong chế độ **Ánh xạ cột thủ công**, mỗi sheet có tên, dòng tiêu đề và ánh xạ bằng **chữ cột** Excel. Dữ liệu bắt đầu ngay sau dòng tiêu đề. Bỏ trống trường không có. Có thể thêm nhiều sheet cho nguồn Box; upload chọn Estimate và các sheet bổ sung được hỗ trợ ở trên. Defect/Defects cùng mẫu thực tế được tự nhận diện; Est_Test dùng adapter ghép tiến độ riêng, bật bằng công tắc và không cần thêm ánh xạ ticket. Các bảng khác dùng ánh xạ đã lưu ở nguồn Box.

Workbook mẫu tải từ nút **Tải workbook mẫu** là bảng đơn giản dùng sheet `Estimate`, dòng tiêu đề 1 (khác adapter 3 dòng tiêu đề của file thực tế):

| Cột | Trường |
| --- | --- |
| A / B | VSJP / VSVN |
| C / D / E | Tiêu đề / người phụ trách / trạng thái |
| F / G / H / I | Dev / Checklist / Run test / Fixbug (%) |
| J / K / L | Est / Spent / Remain (giờ) |
| M / N / O | Ngày dự kiến / thực tế / push |
| P / Q | Ghi chú / dấu cập nhật đáng tin cậy |

Trường `group` có thể ánh xạ thêm sang cột nhóm/version. Cấu hình có hai dạng:

- **Cột ngang:** `stages.Dev.percent = "F"`, có thể ánh xạ riêng Est/Spent/Remain/ngày/ghi chú/người phụ trách cho từng công đoạn trong JSON. Các trường tổng ticket ở `columns` được giữ riêng.
- **Nhiều dòng công đoạn:** ánh xạ `columns.stage`, `columns.percent`, `columns.est`, ... Các số/ngày của dòng này thuộc công đoạn, không tự cộng thành tổng ticket. Nếu một công đoạn có nhiều dòng, ánh xạ `columns.task_id` tới mã ổn định của phần việc để so sánh qua ngày. `stage_names` ánh xạ tên thực tế sang `Dev`, `Checklist`, `Run test`, `Fixbug`, ví dụ `{"開発":"Dev","チェック":"Checklist"}`.

Các giả định cần đối chiếu workbook thật:

- Ô có định dạng Excel `%` dùng giá trị phân số: `0.68` hiển thị `68%`. Chuỗi `68%` được đọc trực tiếp. Với ô số không có định dạng `%`, chọn **68 nghĩa là 68%** hoặc **0.68 nghĩa là 68%**; không đoán dựa trên độ lớn. Ô trống là `null`, không chuyển thành 0.
- Ngày là ô ngày Excel hoặc chuỗi ISO (`2026-12-24`, `2026-12-24T09:00:00+07:00`). Chuỗi ngày mơ hồ theo locale phải được chuyển/định dạng trong workbook. Tách riêng expected/actual/push.
- Công thức cần có cached value do Excel lưu. Thiếu kết quả hoặc lỗi ô được hiển thị để PM kiểm tra; backend không tự tính lại công thức.
- Mã hỗ trợ `#8568`, `8568`, `VSJP-8568`, `VSVN:12001`; nhiều mã có thể phân cách bởi dấu phẩy, chấm phẩy, `/`, khoảng trắng hoặc xuống dòng. Mã trần nhận phía JP/VN theo cột ánh xạ.
- Các dòng liên thông qua mã ticket là cùng một phần việc. Registry trong database giữ định danh khi lần sau chỉ còn một bên mã. Nếu mã nối nhiều định danh cũ, hiển thị cảnh báo thay vì đổi liên kết đã lưu. PM đối chiếu các dòng nguồn, sửa mapping/nguồn nếu cần, nhập lại, hoặc ghi kết quả xác minh trước khi chốt.
- Ô merge theo chiều dọc dùng giá trị ô đầu vùng merge. Các ô trống bình thường không tự lấy mã của dòng phía trước. Dòng có dữ liệu nhưng không có mã xuất hiện trong cảnh báo thay vì bị bỏ qua âm thầm.
- Nhiều dòng trùng công đoạn chưa có `task_id` hoặc metadata mâu thuẫn đều có cảnh báo và giữ dòng/ô gốc. Không tự lấy trung bình %, cộng giờ hay suy đoán dòng mới nhất.
- Công đoạn hoàn toàn trống hoặc `N/A`/`-` không được coi là đang áp dụng. Cấu hình công đoạn bắt buộc áp dụng cho công đoạn thực sự có dữ liệu. Cần đối chiếu quy ước này với workbook thật, nhất là ticket có công đoạn bắt buộc chưa được điền.
- Trạng thái nhận diện Done: Done/Closed/Resolved/完了/Đã hoàn thành; Pending: Pending/Blocked/保留/Chờ; Chưa tiến hành: New/Open/Not started/未着手/Chưa bắt đầu/Chưa tiến hành. Open được xếp riêng vào nhóm Chưa tiến hành, kể cả khi nguồn có phần trăm lớn hơn 0; giữ nguyên số liệu để PM đối chiếu. Trạng thái khác được giữ nguyên và xem là đang làm.
- Chỉ ánh xạ `updated_at` khi đó là dấu cập nhật đáng tin theo ticket/công đoạn. Timestamp tải Box không được dùng để kết luận member cập nhật hoặc quên cập nhật.

## Luồng PM

Màu nhóm và trạng thái thống nhất trong bảng chuẩn bị, trình bày và màn hình chỉ xem: **tím = Ưu tiên confirm**, **xanh dương = Đang tiến hành**, **cam = Pending**, **xám = Chưa tiến hành**, **xanh lá = Đã xong**. Nhãn chữ và số lượng vẫn hiển thị cùng màu; ticket Pending được ghim giữ nhãn Pending màu cam trong nhóm Ưu tiên confirm màu tím. Nội dung đã duyệt mang nhãn xanh lá, nội dung chưa duyệt mang nhãn cam.

Mã VSJP/VSVN là liên kết mở ticket trong tab mới trên đúng Redmine JP/VN, sử dụng `redmine_jp_host` và `redmine_vn_host` trong **Settings → Admin Settings**. Nếu có nhiều mã, từng mã mở riêng ticket tương ứng; đường dẫn cài Redmine dạng `/redmine` được giữ nguyên. Khi chưa có host hợp lệ, mã vẫn hiển thị cùng gợi ý cấu hình thay vì tạo liên kết đoán. Liên kết dùng được trong bảng, báo cáo đã chốt, việc theo dõi và đề xuất Codex.

1. Chọn ngày báo cáo và bấm **Lấy tiến độ từ Box** hoặc **Nhập workbook**. Mỗi lần nhập thành công tăng revision, giữ ghi chú PM và đặt lại duyệt nội dung do nguồn đã thay đổi. Bản nháp mới không thay đổi bản đã chốt.
2. Mốc là bản đã chốt gần nhất **trước** ngày chọn. Backend tính chênh lệch từng công đoạn từ số gốc theo điểm phần trăm. Nếu thiếu một bên, hiển thị **Chưa có số để so sánh**. Không có thay đổi thì hiển thị **Chưa thấy thay đổi**. Timestamp cũ chỉ là mục cần PM xác nhận.
3. Chuẩn bị báo cáo trực tiếp trong bảng ticket. Phần **Kiểm tra nguồn & số liệu** đã được bỏ; không cần ghi kết quả xác minh chẩn đoán nguồn trước khi chốt. Backend vẫn giữ dữ liệu gốc và chẩn đoán nội bộ để đối chiếu/phân tích, không sửa số liệu hoặc tự coi ticket mất khỏi nguồn là Done. Lỗi nhập file khiến không đọc được workbook vẫn hiển thị thông báo và giữ bản đã lưu trước đó.
4. Mục **Tiến độ & nội dung báo cáo** hiển thị bảng có nút sao ở đầu mỗi dòng, STT, VSJP, VSVN, tiêu đề, phụ trách, trạng thái, tiến độ từng công đoạn, nội dung và nút **Chi tiết**; không có cột Thay đổi. Bấm **☆** để bật **★**: ticket chuyển ngay vào nhóm **Ưu tiên confirm** ở đầu bảng. Bỏ sao đưa ticket về nhóm theo trạng thái nguồn. Thứ tự nhóm: **Ưu tiên confirm → Đang tiến hành → Pending → Chưa tiến hành → Đã xong**; ticket chỉ xuất hiện một lần và giữ nguyên nhãn trạng thái. Nhóm có số lượng và nút thu/mở, Đã xong mặc định thu gọn. STT liên tục theo danh sách đang lọc/sắp xếp. Mở **Chi tiết** ngay dưới dòng để xem số liệu/công việc con và nhập tình hình/ảnh hưởng/bước tiếp theo/câu hỏi VI, JP. Đặt thứ tự nói trong nhóm, đánh dấu **PM duyệt nội dung cho khách** rồi **Lưu nháp**. Ticket New/Open thuộc nhóm Chưa tiến hành / 未着手 và giữ nhãn gốc. Nội dung sửa tiếp cần duyệt lại. Codex không tự duyệt. Giá trị 0% hiển thị **Chưa tiến hành / 未着手** ở cả tiến độ trước/hiện tại, chi tiết công việc con và bản trình bày; ô trống vẫn là **—**. Giá trị số 0 trong database và phép tính chênh lệch giữ nguyên. Không tự cộng/lấy trung bình nhiều công đoạn cùng tên; trường hợp đó mở chi tiết để đối chiếu.
5. **+ Việc cần theo dõi** lưu câu hỏi/quyết định, bên phụ trách, mốc và trạng thái trong database, độc lập bản báo cáo. Việc còn mở luôn xuất hiện ở kỳ sau, kể cả ticket không còn trong Excel. Chỉ đóng khi PM ghi kết quả; cũng có thể mở lại.
6. Bấm **Chốt báo cáo**. Mỗi tài khoản/ngày chốt một lần; không ghi đè bản đã chốt. Ticket ghim phải được PM duyệt; tóm tắt nhập tay là tùy chọn, có thể chốt với số liệu tiến độ hiện có. Nếu còn ticket ưu tiên chưa duyệt, thông báo nêu mã ticket và hướng dẫn bấm **Duyệt toàn bộ**. Số liệu, mốc, thứ tự và nội dung duyệt được chụp cố định. Báo cáo đã chốt dùng được làm mốc ngày sau dù không nhập tóm tắt.
7. **Trình bày** mở lớp trình bày toàn màn hình của bản đã chốt. Chuyển VI/日本語; nhóm theo thứ tự **Ưu tiên confirm → Đang tiến hành → Pending → Chưa tiến hành → Đã xong**, mỗi ticket một lần, Pending bật sao vẫn giữ nhãn, Done mới ưu tiên đầu nhóm. Đã xong mặc định thu gọn. Phần nguồn thô, cảnh báo, dấu cập nhật member, ghi chú riêng, việc theo dõi chưa biên tập và đề xuất AI không nằm trong response trình bày. Bản dịch chưa duyệt/không có hiển thị thông báo thiếu nội dung. Báo cáo cũ đã chốt theo bốn hoặc sáu nhóm vẫn hiển thị theo bản đã lưu; không phân nhóm lại hay sửa snapshot cũ. Nút sao dùng trường `pinned` hiện có nên không cần migration; các ticket từng ghim trong nháp cũng thuộc Ưu tiên confirm.
8. Sau họp cập nhật kết quả việc theo dõi. Có thể tiếp tục biên tập bản nháp của ngày đã chốt; bản Trình bày vẫn giữ bản đã chốt. Chuẩn bị ngày kế tiếp bằng lần nhập mới.

Hai tab sửa đồng thời được kiểm tra revision; API trả 409 khi dữ liệu đã thay đổi để tránh ghi đè. Khi điều hướng ngày hoặc chạy lấy/chốt/phân tích, màn hình lưu chỉnh sửa đang có trước. Nếu PM vừa chốt thêm một ngày cũ làm đổi mốc so sánh, thao tác chốt ngày sau tính lại diff từ dữ liệu đã lưu, đặt lại duyệt và yêu cầu tải lại để PM kiểm tra.

Chi tiết từng ticket mặc định thu gọn, bao gồm ticket Ưu tiên confirm, trong bảng chuẩn bị, Trình bày và báo cáo chỉ xem. Bấm sao giữ trạng thái thu/mở đang chọn; mở báo cáo ngày khác trở về mặc định thu gọn.

Nút **Duyệt toàn bộ / すべて承認** cạnh ô tìm kiếm duyệt và lưu toàn bộ ticket của ngày đang chuẩn bị, kể cả ticket đang bị lọc hoặc nằm trong nhóm thu gọn. Quyền dùng theo quyền chỉnh sửa Daily Report (admin, PM, PA và role được cấp quyền). Có thể duyệt riêng từng ticket như trước; sửa nội dung hoặc nhập lại nguồn cần duyệt lại. Không bắt buộc nhập tóm tắt cho từng ticket trước khi chốt. Trong Trình bày và màn hình chỉ xem, ticket không có nội dung bổ sung chỉ hiện số liệu tiến độ, không tạo các ô lời dẫn trống hoặc tự đưa ghi chú nguồn/ghi chú riêng vào nội dung khách xem.

Với ticket khớp bản đã chốt trước đó, cột **Nội dung báo cáo** hiển thị thêm **% trước → hiện tại** theo công đoạn và ngày so sánh, ngay khi chi tiết đang thu gọn. Ví dụ báo cáo ngày 24 dùng số đã chốt ngày 23: **Dev: 68% → 76%**. Nếu ngày trước không chốt, dùng ngày đã chốt gần nhất trước ngày báo cáo; chỉ đánh dấu duyệt trong nháp chưa tạo mốc. Không suy diễn % thiếu hoặc cộng/trung bình công đoạn trùng tên.

## Spent và thay đổi task con

Cột **Nội dung báo cáo** hiển thị cùng nhau % và **Spent trước → hiện tại** theo từng công đoạn, kèm ngày của hai bản. Ví dụ **Dev: 68% → 76%; Spent: 14h → 22h**. Mốc Spent dùng đúng mốc của %, bao gồm mốc tuần khi đánh dấu báo cáo tuần. Công đoạn chỉ có Spent vẫn được hiển thị; số tổng ticket/công đoạn lấy từ dòng tổng nguồn, không cộng lại task con. Chưa có mốc hoặc thiếu một bên thì hiển thị **—**; Spent 0 vẫn là **0h**, không nhầm với ô trống. % hiển thị số nguyên như trước; Spent giữ phần giờ lẻ.

Mở **Chi tiết** để xem bảng **Task con thay đổi Spent / %**, gồm STT, tên task, công đoạn, % trước/hiện tại, Spent trước/hiện tại, chênh lệch Spent và trạng thái. Chỉ số thực sự thay đổi có nền xanh; task chỉ đổi Spent vẫn được liệt kê dù % không đổi. So khớp bằng key task và công đoạn, giữ đúng khi đổi thứ tự dòng. Task/công đoạn mới hoặc không còn trong nguồn được ghi rõ, không tự thay số thiếu bằng 0 hay kết luận đã hoàn thành. Bảng có ở Chuẩn bị, Trình bày và màn hình chỉ xem VI/JP; ghi chú nguồn, dòng/ô gốc và ghi chú riêng PM không được đưa vào phần thay đổi chia sẻ.

Các nháp và báo cáo cũ thiếu trường Spent trước được bổ sung khi đọc từ snapshot nguồn và **đúng mốc đã lưu của bản đó**, không cần nhập lại Excel hay gọi Box. Với báo cáo đã chốt, chỉ bổ sung thông tin so sánh suy ra từ snapshot đã chốt; không sửa dữ liệu lưu, số hiện tại, mốc ngày, nhóm/thứ tự cũ hay nội dung đã duyệt. Nhập Excel mới sau khi chốt không làm đổi Spent và task con đang trình bày. Dữ liệu JSON bổ sung `previous_spent`, `spent_delta`, `task_changes`, không cần migration bảng.

## Công việc theo member

Trong **Tiến độ & nội dung báo cáo** có hai tab **Tiến độ theo ticket** và **Công việc theo member**. Tab member dùng một bảng tổng hợp với các cột STT, Member, Ticket JP, Trạng thái và Chi tiết. Mỗi member chỉ hiện tên và STT một lần trong ô gộp dọc; bên cạnh là các ticket lớn được giao cho người đó, mỗi ticket một dòng. Các task con được gộp vào ticket; chỉ hiển thị mã JP có liên kết Redmine và tiêu đề, không liệt kê mã VN hay trạng thái ticket gốc ở bảng tổng hợp. Ticket chưa có mã JP vẫn giữ trong nhóm với dấu — và tiêu đề để không mất công việc. Mỗi dòng ticket có đúng một trạng thái cập nhật: có ít nhất một task của member đổi % hoặc logtime/Spent thì In progress; tất cả không đổi thì Pending; chưa đủ dữ liệu so sánh thì hiển thị trạng thái tương ứng. Tổng số ticket được tính theo cặp member–ticket; một ticket có nhiều member được liệt kê trong từng nhóm tương ứng.

Mặc định các dòng thu gọn. Bấm **Chi tiết** để xem task/User Story của member trong ticket đó, nhịp cập nhật, % trước → hiện tại và Spent trước → hiện tại; bấm **Thu gọn** để đóng lại. Ô member tự điều chỉnh khi mở nhiều ticket hoặc lọc bảng, không lặp tên. Không cộng Spent hoặc lấy trung bình % giữa các task để tạo số liệu ticket. Có tìm kiếm theo member/ticket/task và lọc theo trạng thái tổng hợp của ticket; tìm thấy một task vẫn giữ đủ các task của member trong ticket đó ở phần chi tiết. Chuyển tab không lưu hay làm mất nội dung ticket đang soạn. Bản Trình bày và màn hình chỉ xem cũng dùng bảng thu gọn này với hai ngôn ngữ VI/JP; bộ lọc chỉ đổi cách xem, không ghi dữ liệu.

Trạng thái được tính từ **số gốc**, trước khi làm tròn % để hiển thị:

| Nhịp cập nhật | Điều kiện |
| --- | --- |
| **In progress** — xanh dương | Có ít nhất một cặp Spent hoặc % trước/hiện tại đủ dữ liệu và khác nhau. Chỉ đổi Spent vẫn là In progress. |
| **Pending** — cam | Các chỉ số đang áp dụng đều đủ dữ liệu so sánh và không thay đổi. |
| **Chưa đủ dữ liệu so sánh** — xám | Chưa có mốc, task/công đoạn mới hoặc thiếu số liệu khiến chưa thể xác nhận thay đổi hay giữ nguyên. Không tự coi ô trống là 0. |

Tab member dùng **đúng mốc của tab tiến độ**: báo cáo ngày so với bản đã chốt gần nhất trước đó; ngày đánh dấu báo cáo tuần so với bản tuần trước đã chốt, không tự đổi sang mốc daily. Mốc thực tế hiện ở đầu bảng. Nhịp cập nhật này khác trạng thái ticket gốc. Thay đổi người phụ trách, ghi chú hoặc trạng thái ticket mà không đổi Spent/% không tự làm task thành In progress.

Người phụ trách ưu tiên theo công đoạn nếu có, sau đó theo task, rồi theo ticket. Sheet Estimate đọc cột **S** ở dòng task con, gồm cả ô merge; dòng task trống người phụ trách dùng thông tin ticket và hiện nhãn **Người phụ trách theo ticket**. Không có tên thì gom nhóm **Chưa có người phụ trách**. Các tên phân cách bằng dấu phẩy, chấm phẩy hoặc xuống dòng được xem là phân công chung, loại tên trùng khi khác chữ hoa/thường. Mỗi member có một dòng cho task được giao chung; không chia Spent hay cộng thành tổng giờ của member. Nếu ticket có task con thì không đếm dòng tổng thành một task nữa; ticket chưa có task con được ghi rõ.

Dữ liệu cũ được bổ sung view member từ snapshot và mốc đã lưu, giữ nguyên nhóm ticket/nội dung đã chốt và không gọi Box khi xem. Snapshot cũ chưa lưu người phụ trách trên dòng task chỉ có thể dùng người phụ trách ticket; **nhập lại Excel/lấy lại Box một lần** để đọc cột S task con cho bản nháp mới. Sau khi chốt, task/người phụ trách/số liệu của bản trình bày không đổi khi sửa nguồn hoặc nhập lại. Payload chia sẻ chỉ chứa phân công và chỉ số cần thiết, không có ghi chú riêng PM, ghi chú nguồn, raw rows hay đề xuất AI. Trường JSON `member_work` không cần migration bảng.

## Ngày báo cáo tuần

Đánh dấu **Báo cáo tuần / 週次報告** cạnh **Ngày báo cáo** để ngày đó dùng mốc là **báo cáo tuần đã chốt gần nhất trước ngày đang chọn**, cùng tài khoản. Các bản daily xen giữa và bản tuần chưa chốt không được dùng làm mốc tuần. Ngày thường vẫn so với bản đã chốt gần nhất, kể cả khi bản đó là một ngày báo cáo tuần. Mỗi ngày vẫn có một báo cáo, dùng cùng bảng, nhóm ticket, nội dung, định dạng và luồng duyệt/chốt hiện tại; không tạo bản báo cáo thứ hai.

Ví dụ ngày 18/12 được đánh dấu tuần và chốt Dev 68%; daily 24/12 chốt Dev 74%; ngày 25/12 nhập Dev 76%. Nếu đánh dấu 25/12 là báo cáo tuần, hiển thị **18/12 → 25/12: 68% → 76% (+8 điểm %)**. Bỏ dấu tuần sẽ so **24/12 → 25/12: 74% → 76% (+2 điểm %)**. Khi tuần sau tiếp tục đánh dấu ngày 01/01, mốc tuần mới nhất là 25/12. Không cần ngày họp luôn trùng thứ hoặc cách đúng bảy ngày; mốc lấy theo ngày đã đánh dấu thực tế. Tuần đầu chưa có mốc tuần thì % trước là **—**, không tự dùng số daily thay thế.

Dấu tuần tự lưu khi thay đổi, giữ qua tải lại và nhập lại Excel; đổi dấu tính lại chênh lệch từ dữ liệu đang lưu và đặt lại duyệt nội dung. Không cần kết nối Box hay nhập lại file chỉ để đổi mốc. Ngày mới mặc định là daily; ghi chú PM tiếp tục được kế thừa từ bản đã chốt gần nhất, còn so sánh tiến độ dùng mốc theo dấu tuần.

Có thể mở ngày **đã chốt** rồi đánh dấu tuần để dùng làm mốc cho các tuần sau. Thao tác chỉ đổi dấu của ngày và bản nháp, không sửa snapshot, số liệu hay mốc so sánh đã chốt trước đó. Dù nháp của ngày đó đã nhập số liệu mới sau khi chốt, báo cáo tuần sau vẫn so với **số tại thời điểm chốt**. Bỏ dấu sẽ loại ngày khỏi danh sách mốc tuần; nếu mốc thay đổi sau khi một báo cáo tuần mới đã được chuẩn bị, thao tác chốt kiểm tra lại mốc, tính lại chênh lệch và yêu cầu kiểm tra/duyệt lại.

Lịch sử có nhãn **Báo cáo tuần** cho ngày được đánh dấu. Bản trình bày đã chốt ở chế độ tuần có nhãn tuần cạnh ngày; các role chỉ xem vẫn xem được nội dung đã chốt và không có quyền đổi dấu. Quyền chỉnh sửa, kể cả đổi dấu, dùng quyền Daily Report hiện có của admin, PM, PA và role được cấp quyền. Dấu tuần lưu trong JSON của `daily_reports.draft.is_weekly`, được chụp vào bản chốt mới; dữ liệu cũ thiếu trường này được hiểu là daily, không cần migration database.

## Rà soát cùng Codex: dùng kết nối hiện có

Khi backend chưa đặt cấu hình Codex riêng, nút **Phân tích bản nháp** dùng Codex CLI của **Local Server**, cùng kết nối đăng nhập đang dùng cho Dịch tài liệu. Không tạo thêm OAuth hay lưu/copy token Codex vào database. Cần chạy bản Local Server có chức năng Daily Report mới; bản cũ được thông báo cập nhật ngay khi bấm phân tích.

Model và mức suy luận ưu tiên cấu hình riêng của Daily Report trong Local Server (`daily_report.codex.model`, `daily_report.codex.reasoning_effort`, qua API settings có sẵn). Nếu chưa đặt riêng, dùng **Codex config** đã lưu trong Dịch tài liệu của tài khoản đang dùng, sau đó đến biến môi trường Codex hiện có của Local Server (`CODEX_DEFAULT_MODEL`/`CONTRACK_CODEX_MODEL`, tương tự cho reasoning); nếu model vẫn trống thì lấy model đầu tiên trong danh sách CLI trả về. Cấu hình riêng không thay đổi thiết lập Dịch tài liệu. Model/mức Reasoning được đối chiếu với danh sách CLI trước khi tạo job; model đã lưu nhưng không còn được hỗ trợ sẽ báo rõ lỗi, không tự thay thế model đã chọn. Màn hình hiển thị model/Reasoning thực tế sau khi bắt đầu rà soát.

Command và `CODEX_HOME` dùng chung Local Server; không yêu cầu cài CLI hay đăng nhập thêm trong container backend. Thư mục tạm, chế độ read-only, tắt web search/subagents và bỏ cấu hình tool cá nhân vẫn được áp dụng cho tác vụ rà soát. Lỗi CLI được phân loại riêng cho model không hỗ trợ, Reasoning không phù hợp, đầu vào vượt giới hạn và timeout; không đưa toàn bộ stdout/stderr hoặc nội dung nguồn vào thông báo lỗi. Đã tái hiện CLI từ chối `gpt-5.5` với tài khoản ChatGPT; người dùng chọn cấu hình riêng `gpt-6.2-sol / medium` cho Daily Report.

Backend giữ snapshot đầu vào và revision trong `daily_analysis_jobs`; CLI chạy trên máy Local Server. Trình duyệt chuyển kết quả về backend để kiểm tra schema và mã ticket trước khi lưu. Tải lại trang trên cùng máy vẫn tiếp tục theo dõi tác vụ. Nếu đóng trang, tác vụ Local vẫn chạy; mở lại đúng báo cáo trên cùng máy trong thời gian timeout để nhận kết quả. Local Server giữ kết quả trong bộ nhớ tối đa một giờ; khởi động lại Local Server làm mất tác vụ đang chạy và có thể chạy lại. Đề xuất chỉ được đưa vào nội dung sau khi PM chọn, kiểm tra và duyệt. Đầu vào thay đổi thì kết quả được đánh dấu cũ; không tự sửa số liệu hoặc tự duyệt.

### Cấu hình riêng cho Codex CLI phía server

Nếu đã đặt đủ command/model phía backend, hệ thống tiếp tục ưu tiên cấu hình server này. Chạy theo `BackgroundTasks` như các tác vụ hiện có của repo, lưu trạng thái/input/output trong PostgreSQL. Ở chế độ này không cần PM chạy CLI hay Node trên máy cá nhân. Tác vụ nhận snapshot nháp, diff và việc theo dõi còn mở; kết quả được validate JSON schema và mã ticket, gắn revision, hiển thị stale khi đầu vào thay đổi.

Cấu hình môi trường backend:

```dotenv
CONTRACK_DAILY_CODEX_COMMAND=codex
CONTRACK_DAILY_CODEX_MODEL=<model tài khoản được phép dùng>
CONTRACK_DAILY_CODEX_TIMEOUT=300
```

`COMMAND` là một executable hoặc đường dẫn executable, không phải chuỗi lệnh shell. CLI cần hỗ trợ `exec --sandbox read-only --skip-git-repo-check --ephemeral --ignore-user-config --web-search disabled --no-subagents --output-schema --output-last-message`. Tác vụ chạy trong thư mục tạm, gửi dữ liệu qua stdin, dùng đăng nhập từ `CODEX_HOME` và bỏ qua cấu hình tool cá nhân; không đưa token Box vào prompt. Không thay provider khi CLI lỗi. CLI phải được cài và đăng nhập bởi tài khoản hệ điều hành chạy backend; timeout cho phép 30–1800 giây.

Docker có file override để cài CLI trên server và lưu đăng nhập trong named volume:

```bash
# Đặt CONTRACK_DAILY_CODEX_MODEL trong .env của Compose, sau đó:
docker compose -f docker-compose.yml -f deploy/daily-report.compose.yml up -d --build
docker compose -f docker-compose.yml -f deploy/daily-report.compose.yml exec backend codex login --device-auth
```

CLI được pin `0.180.0` trong build arg `CONTRACK_CODEX_VERSION`; chỉ override khi đã kiểm tra CLI tương thích. Backend Dockerfile mặc định không cài CLI; bật bằng `CONTRACK_INSTALL_CODEX=true`. File override đã bật sẵn và thêm Node cần cho launcher. Mọi lần rebuild/deploy sau cần giữ cùng các file `-f` để duy trì cấu hình/volume. Worker Celery không chạy job này.

Nếu chưa cấu hình CLI phía server, nút phân tích chuyển sang kết nối Local Server đã có. Lỗi CLI/JSON/timeout lưu trạng thái failed. Job đang chạy khi process bị dừng được đánh dấu quá hạn sau timeout + 120 giây khi đọc trạng thái; không tự chạy lại. Có thể bấm phân tích lại. Đây là tác vụ hỗ trợ của một PM, chưa dùng durable queue cho khôi phục process.

## Xác minh

Kiểm thử kết nối Local Server: khởi động harness mới với `$env:DAILY_TEST_LOCAL_CODEX='1'`, sau đó chạy `node frontend/tests/daily-report-codex.browser.cjs`. Script tự khởi động Local Server thật trên cổng kiểm thử 33219 với CLI giả lập, dùng file Estimate mẫu, kiểm tra model/reasoning đã lưu, khôi phục theo dõi sau reload, schema/kết quả lưu phía backend, lỗi JSON/đăng nhập và thông báo VI/JP. Không dùng account hay token thật. Kiểm thử CLI cục bộ: `node --test local-server/tests/daily-report-review.test.cjs`. Đã kiểm tra thêm một lượt kết nối thật với CLI 0.180.0 và đăng nhập có sẵn bằng ticket hoàn toàn giả lập; tác vụ hoàn tất và trả JSON hợp lệ.

Backend: `PYTHONPATH=backend:backend/tests .venv/bin/python -m unittest discover -s backend/tests -p test_daily_report.py -v` (Windows dùng `.venv\Scripts\python.exe`, dấu `;` trong PYTHONPATH).

Browser harness dùng **route/auth/UI thật**, database SQLite và bộ nhớ thay Redis, không kết nối account Box/Codex. Để tái chạy:

```powershell
npm.cmd --prefix frontend run build
npm.cmd install --prefix .tmp/daily-report-tools --no-save --package-lock=false @playwright/test vue-tsc
$env:PYTHONPATH='backend;backend/tests'
.\.venv\Scripts\python.exe backend/tests/daily_report_harness.py
# Terminal thứ hai, với Chrome đã cài:
node frontend/tests/daily-report.browser.cjs
```

Harness cổng 8019, user `daily-pm`, mật khẩu test `DailyReport-test-123!`. Chỉ dùng harness cục bộ; khởi động lại để có database trắng trước khi chạy lại browser test. Có thể đặt `DAILY_TEST_BROWSER=msedge`, `DAILY_TEST_PYTHON`, `DAILY_TEST_URL` khi cần. Ảnh kiểm thử lưu trong `.tmp/daily-report-e2e/`, không commit.

Để kiểm tra báo cáo tuần, khởi động harness mới rồi chạy `node frontend/tests/daily-report-weekly.browser.cjs`. Test tạo tài khoản role PM thật trong database kiểm thử, thao tác qua UI để đánh dấu ngày đã chốt, nhập các kỳ daily/weekly, đổi mốc và kiểm tra duyệt lại, tải lại/nhập lại vẫn giữ dấu tuần, chốt 68% → 76% qua một bản daily 74%, tuần tiếp theo lấy mốc tuần mới nhất, hiển thị VI/JP và role chỉ xem. Không gọi Box/Codex và không thay đổi định dạng bảng. Kiểm tra bổ sung tại workspace: 38 ca backend Daily Report, 84 ca frontend, build production và ba luồng browser daily/weekly/file Estimate đều đạt; `vue-tsc` vẫn còn các lỗi cũ ở LoginView và DocumentTranslationPage.

Kiểm thử Spent/task con: với harness mới, chạy `node frontend/tests/daily-report-spent.browser.cjs`. Fixture Estimate giả lập kiểm tra % số nguyên và Spent giờ lẻ trong cùng cột, mốc weekly bỏ qua daily, task đổi cả hai chỉ số hoặc chỉ Spent, số cha không bị cộng lại từ con, nội dung chốt giữ nguyên sau nhập lại, trình bày VI/JP và role chỉ xem. Backend kiểm tra thêm missing/0/Spent giảm, thêm hoặc mất task, nháp/báo cáo cũ được bổ sung từ đúng snapshot và nhóm lịch sử được giữ nguyên. Tại workspace: 44 ca backend Daily Report và 89 ca frontend đạt; build production và luồng browser Spent đạt. File Excel người dùng không bị thay đổi.

Kiểm thử tab member: khởi động harness mới và chạy `node frontend/tests/daily-report-members.browser.cjs`. Luồng UI kiểm tra người có nhiều task, đổi Spent hoặc % và Pending không đổi, mốc tuần giống tab ticket, tìm/lọc, tab điều khiển bằng bàn phím và giữ nháp chưa lưu, desktop/mobile, trình bày VI/JP, role chỉ xem và snapshot không đổi sau nhập nguồn mới. Backend kiểm tra thêm người phụ trách task/ô merge/công đoạn, fallback ticket, phân công chung, missing/0, đổi thứ tự task, so sánh trước khi làm tròn và không lộ ghi chú riêng. Bộ Daily Report backend hiện có 51 ca.

Các ca kiểm tra bao gồm hai kỳ và delta từng công đoạn; % giữ nguyên; Testing với Dev 100%; Pending ghim xuất hiện một lần; việc VSJP chuyển kỳ và ghi kết quả; nguồn thay đổi sau chốt; lỗi Box/Codex vẫn biên tập được. Backend kiểm tra thêm quyền 401/403, xung đột revision, dữ liệu trống/0, mã nhiều/thiếu bên, mapping lỗi, công thức thiếu cache, cảnh báo Done/Remain, ưu tiên Done mới và không lộ nội dung chưa duyệt.

Kết quả tại workspace ngày 2026-12-24:

- 28 kiểm thử Daily Report backend: đạt với file tạm thực tế được cung cấp. Bao gồm nhận diện mẫu 3 dòng tiêu đề, tách số tổng/công việc con, ô công thức trả rỗng, ngân sách công âm, so sánh khi đổi thứ tự công việc, upload chỉ đọc Estimate và không gọi Box, giữ bản đã lưu khi thiếu sheet Estimate, Box HTTP mô phỏng với version download và không gửi Authorization sang host redirect, Codex JSON thành công/lỗi và revision stale, mốc so sánh được chốt bổ sung, ghi chú PM khi ticket mất/xuất hiện lại.
- 76 kiểm thử frontend: đạt, bao gồm kiểm tra VI/JP, thông báo động, giữ nguyên dữ liệu và lưu lựa chọn ngôn ngữ. Build Vite production: đạt.
- Browser Chrome headless: đạt toàn bộ luồng đăng nhập → menu → nhập hai workbook → ghim/duyệt → việc theo dõi → chốt → trình bày VI/JP → lỗi Box/CLI → cập nhật sau chốt; không có lỗi runtime JavaScript. Không mock request frontend trong kiểm thử này.
- Bộ hồi quy backend đã chạy 359 ca, đạt với 35 ca cần hạ tầng riêng được skip; sau đó các ca Daily Report bổ sung được chạy riêng như trên.
- Kiểm tra `vue-tsc` toàn repo chưa đạt: lỗi ở `auth/LoginView.vue` và `document_translation/DocumentTranslationPage.vue`; không có lỗi kiểu được báo tại module Daily Report. Các file ngoài phạm vi đó được giữ nguyên.

Phạm vi chưa xác minh với hạ tầng thật: các biến thể workbook ngoài file Estimate đã cung cấp; OAuth/quyền tải Box của PM; CLI/model đăng nhập thật; migration và build container trên PostgreSQL/Redis/Docker server. Hiện chỉ kiểm thử file tải lên theo yêu cầu; không cần kết nối Box.
