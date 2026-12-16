# Tạo DB sample từ ZIP thu thập môi trường khách hàng

Tool nhận trực tiếp `ConTrack_Production_Profile.zip`. Có thể nhập khi chọn version để switch, hoặc tại Data samples sau khi switch thành công.

Hỗ trợ cả ZIP PostgreSQL (`database/table_profile.csv`, 10 cột) và ZIP H2 (`database/h2_table_profile.csv`, 6 cột). Xem [nhập thống kê H2 để tạo sample trên PostgreSQL](contrack-h2-profile-import-vi.md). Không cần sửa ZIP; DB sample đích vẫn là PostgreSQL theo baseline đã chọn.

Thu thập Server/Database/Repository thực hiện tại **tool khác**. Tool này chỉ nhận ZIP đầu ra để tạo DB sample và triển khai ConTrack; giao diện/API thu thập trực tiếp không nằm trong luồng này. Mục **Build sample database** nằm ngay sau phần Switch Version trên màn hình chính. CSV/JSON được giữ trong lựa chọn nâng cao.

## Thao tác trên giao diện

1. Mở **ConTrack → Switch version and database**. Chọn WAR và DB baseline tương thích. Baseline cần khởi động được với WAR này, có tài khoản đăng nhập, role/quyền và cấu hình nghiệp vụ cần dùng.
2. Tại **Customer ZIP from external collection tool (optional)**, chọn ZIP xuất từ công cụ thu thập. Tool hiển thị số bảng, số bảng có số record và schema ConTrack đích. Lỗi import giữ nguyên trên màn hình, chặn switch cho đến khi nhập lại thành công hoặc bấm **Remove customer ZIP**.
3. Bấm **Validate selection → Switch Version**. Bước này restore baseline vào DB làm việc mới, cập nhật JDBC/WAR và kiểm tra server như luồng hiện có. Chưa sinh data sample trong bước này.
4. Khi switch thành công, **Build sample database** tự lấy đúng gói đã liên kết với lần switch. Reload trang cũng lấy lại được gói. Nếu switch thất bại thì không lấy gói vào môi trường cũ.
5. Đọc tóm tắt collection và **Environment information from imported ZIP**. Bấm **Preview generation plan**. Đối chiếu Imported rows / Existing / Target / Additional; xem các bảng protected, bảng bị loại, cảnh báo và lỗi. Cần giải quyết hết lỗi trước Build. Tổng record trong ZIP có thể khác tổng sẽ sinh vì bảng protected/bị loại và dữ liệu nền được giữ lại.
6. Bấm **Build Data Sample**. Tool clone DB đang chạy sang DB riêng `ct_ds_*`, giữ schema/index/dữ liệu nền và sinh thêm theo plan. Ứng dụng vẫn dùng DB cũ trong thời gian build.
7. Bấm **Validate** để kiểm tra số record, schema, FK thực và các quan hệ bổ sung đã xác nhận bởi sampling model. Dataset cần ở trạng thái **VALIDATED** mới Activate được.
8. Chọn **Activate dataset → Activate and restart Tomcat**. Tool dừng Tomcat, trỏ JDBC sang DB sample, khởi động và kiểm tra HTTP/process/port/kết nối DB. WAR và cấu hình repository tiếp tục dùng bộ đang chạy. Nếu lỗi, luồng rollback hiện có phục hồi cấu hình DB trước đó; giữ DB ứng viên và log để kiểm tra.
9. Dùng **ConTrack client cùng version/protocol với server**, kết nối endpoint server đang dùng. Đăng nhập bằng tài khoản baseline, mở project có quyền và thử chức năng mục tiêu. Có thể dùng **Save validated snapshot as baseline** để tái sử dụng.

Nếu server đã switch xong, bỏ qua bước 1–4 và nhập ZIP tại **Build sample database → Import customer ZIP (.zip)**. Schema đích lấy từ môi trường đang RUNNING.

## Thông tin trong ZIP được sử dụng như thế nào

| Thành phần | Cách xử lý |
|---|---|
| `manifest.json` | Xác định định dạng collection; hỗ trợ `schemaVersion: "1.0"`. |
| `profile.json` | Đọc `table_profile` (PostgreSQL) hoặc `h2_table_profile` (H2) và các metric đã biết. So sánh thống kê bảng với CSV, báo lỗi nếu khác nhau. |
| `database/table_profile.csv` hoặc `database/h2_table_profile.csv` | Chuyển số record và thống kê có sẵn sang profile sinh dữ liệu. Giữ thông báo lỗi kèm số dòng CSV. |
| DB environment/configuration | Hiển thị version/cấu hình PostgreSQL hoặc H2 để đối chiếu; không tự sửa PostgreSQL demo. |
| Server/runtime | Hiển thị cấu hình máy, Java/Tomcat/JVM thu thập được; không thay tài nguyên/cấu hình host. |
| SVN/GitHub/branch statistics | Hiển thị để đối chiếu; không tạo repository, revision, commit hoặc file thật. |
| File hướng dẫn, SQL, lệnh trong ZIP | Không thực thi. Không giải nén ra filesystem. |

`schemaVersion: "1.0"` là phiên bản **định dạng ZIP**; `postgresql_version: "16.3"` là phiên bản **PostgreSQL**. Cả hai không phải schema ConTrack. Tool gắn profile với schema WAR được chọn và kiểm tra lại khi switch/Preview.

Count `Estimated`/`Exact` trở thành mục tiêu tổng tối thiểu: nếu baseline có nhiều record hơn thì giữ nguyên. `Unavailable` giữ `rows: null` và không sinh thêm. Không lấy table/index bytes để suy ra DDL index, độ dài trường hay phân bố giá trị. Dead tuples/index scans không được giả lập thành hoạt động trên DB.

Schema **5.2.0**, **5.2.1** và **5.2.2** tự gắn model tương ứng `contrack-5.2.0` / `contrack-5.2.1` / `contrack-5.2.2`, gồm composite key và quan hệ theo project. Model từng version được đối chiếu source ORM/query tương ứng; xem [hướng dẫn schema 5.2.0](contrack-5.2.0-data-sample-vi.md) và [hướng dẫn 5.2.1](contrack-5.2.1-data-sample-vi.md). Preview vẫn đối chiếu catalog DB thực. Bảng tài khoản/role/session/license, bảng chưa xác định hoặc ngoài phạm vi model được bảo vệ/loại theo chính sách model và hiển thị trong plan. Model là phân tích source, chưa phải xác nhận schema server khách hàng. Schema khác sử dụng constraint thực và seed baseline; nếu thiếu quan hệ/cột bắt buộc thì Preview chặn để bổ sung seed hoặc dùng JSON có rule được hỗ trợ.

## Điều kiện dùng ConTrack client

ZIP thống kê không có dump, mật khẩu/tài khoản, license, enum nghiệp vụ, file repository hay phân bố chi tiết dữ liệu. Không thể dùng riêng ZIP để tái tạo đầy đủ môi trường hoạt động hoặc mọi bug.

Baseline cần schema đúng version, user/role/quyền hợp lệ, cấu hình bắt buộc và dữ liệu nền phù hợp chức năng cần thử. Tool giữ giá trị nền và dùng seed/quan hệ đã xác nhận khi tăng dữ liệu. Thiếu giá trị bắt buộc hoặc key/kiểu không hỗ trợ thì dừng, không đoán thông tin xác thực/cấu hình nghiệp vụ. Quan hệ chưa được model/FK ghi nhận, phân bố dữ liệu giữa các project và quyền từng project vẫn cần kiểm tra nghiệp vụ.

**VALIDATED** xác nhận các kiểm tra DB; Activate xác nhận server chạy với DB đó. Chưa có xác nhận mọi chức năng client hoạt động. Smoke test tối thiểu: đăng nhập, thấy project có quyền, mở cây product/element/attribute và thử chức năng mục tiêu. Git/SVN, đọc file hoặc binary attachment cần repository/file thật tương ứng ngoài DB.

## Lưu trữ và cập nhật

Preview mới có thể tạo profile dẫn xuất có model đúng schema cho input ConTrack cũ chưa có model. Profile/job cũ được giữ nguyên, không bắt buộc upload lại ZIP. JSON có model được chỉ định rõ ràng giữ nguyên lựa chọn đó.

Profile chuẩn hóa, SHA-256 ZIP và tóm tắt metric nằm tại `runs/data-samples/profiles/profile-*.json` dưới `root` hiện có. Không lưu ZIP gốc hoặc file không dùng. ID bao gồm metadata collection, không trộn hai gói có số record giống nhau. Request switch lưu `sample_profile_id` tại `runs/<run-id>/request.yaml`; backend khôi phục liên kết theo run đang RUNNING, không phụ thuộc bộ nhớ trình duyệt hay filesystem tạm container.

ZIP tối đa 5 MB, 100 entry, tổng sau giải nén tối đa 10 MB, mỗi entry tối đa 2 MB, giới hạn tỷ lệ nén. Từ chối đường dẫn không an toàn, entry trùng, symlink, mã hóa, JSON lỗi/trùng field hoặc CSV/JSON thống kê mâu thuẫn. CSV/JSON nhập riêng giữ giới hạn và hành vi cũ.

Cập nhật backend/frontend cùng nhau, giữ nguyên volume/root/config và dùng launcher Switch Version hiện có. Không đổi sang cấu hình Docker mặc định khác làm mất kết nối state/history. Nhập ZIP được xử lý tại backend, không thêm quyền SSH. Sinh dữ liệu cần cập nhật đồng bộ `host_runner.py`, `sample_runner.py`, `sample_profile.py`, `source_model.py` lên protocol 6; xem [sửa quan hệ sampling và hướng dẫn chuyển phiên bản helper](contrack-sampling-relations-vi.md).

## Kiểm tra

Đã đọc thử gói được cung cấp: 155 bảng, 87 bảng có số record, 68 bảng chưa có số record; tổng yêu cầu trước chính sách model là 2.500.690. Không truy cập DB khách hàng hoặc chạy nội dung ZIP.

Test dùng collection tổng hợp để kiểm tra API/quyền, giữ lỗi, liên kết qua switch/reload, Preview/Build/Validate/Activate với Tomcat/PostgreSQL giả lập. SQL sinh từ ZIP chạy trên PostgreSQL nhúng để kiểm tra count, unique, liên kết cha/con và giữ seed. Docker PostgreSQL 16, Tomcat và client thật cần xác nhận tại môi trường triển khai; test nhúng chưa phải smoke test client.
