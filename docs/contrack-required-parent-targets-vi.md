# ZIP có số record nhưng Preview còn thiếu dữ liệu cha

`Requested rows: 2,500,690` là tổng mục tiêu đọc từ các bảng có số đo trong ZIP, trước khi áp chính sách model. Nó không có nghĩa đã insert 2.500.690 record. Import và Preview chỉ đọc/phân tích; Build mới sinh dữ liệu trong DB staging. Các dòng về index, server/repository và smoke test là thông tin giới hạn đầu vào, không phải lỗi import.

## Quan hệ đã bổ sung

Các nhóm dưới đây dùng đầy đủ khóa ghép và được kiểm tra lại với PK/unique/kiểu cột của DB thật:

| Bảng con | Bảng cha/ý nghĩa |
|---|---|
| `attribute_evidence_enum` | `attribute_evidence_setting` qua project, branch, `evidence_attribute_uuid`; UUID của từng giá trị enum được sinh riêng. |
| `diffs_analysis_result`, `element_analysis_result` | `analysis_task` qua project, branch, task ID, file UUID; element UUID ở kết quả phân tích là ID của kết quả, không ép trỏ sang element đã đăng ký. |
| `fmea` | `fmea_set`; FMEA UUID là ID riêng. |
| `fmea_action_priority` | `fmea_vendor`; action-priority UUID là ID riêng. |
| `fmea_display_column_detail` | `fmea_display_column`; detail UUID là ID riêng. |
| `fmea_failure_mode` | `fmea_guideword`; failure-mode UUID là ID riêng. |
| `fmea_rating_involuntary` | `fmea_rating` và `fmea_vendor`, cùng project/branch. |
| `tag` | Tag thuộc `branch_in_repository`. JOIN liệt kê tag không trở thành FK bắt buộc theo chiều branch → tag. FK thật vẫn giữ nguyên. |

Đối chiếu từ các entity/service của source 5.2.0: AttributeEvidenceSettingService, AnalysisTask và result entity, FmeaService/ActionPriority/DisplayColumn/Guideword/Rating, BranchInRepositoryService/TagService. Đây là chính sách sinh dữ liệu có kiểm tra catalog, không phải thao tác thêm constraint vào DB.

## Thao tác mới trên giao diện

1. Cập nhật backend/frontend và đồng bộ bốn helper `host_runner.py`, `sample_runner.py`, `sample_profile.py`, `source_model.py` từ cùng bản source. Giữ nguyên root/config/volume của launcher hiện tại. Protocol vẫn là 6, nhưng backend và host còn so fingerprint nội dung bốn helper; cùng protocol mà khác code cũng bị từ chối. Không cần thêm quyền SSH.
2. Mở input ZIP/CSV/JSON trong môi trường RUNNING và chạy **Preview generation plan mới**. Preview cũ không được dùng để Build sau khi helper thay đổi.
3. Xem **Parent table generation targets**. Tool liệt kê bảng cha đang có 0 record và 0 target, trạng thái đo từ khách hàng và các bảng đang cần nó.
4. Với bảng được phép sinh, nhập số record tại **Set generation targets for required parent tables**, bấm **Apply parent targets to a new recipe**. Không phải sửa CSV. Gợi ý ban đầu dựa trên số project/branch dự kiến và count của các bảng cha khác, để tránh mặc định chỉ tạo một record ở sai scope. Đây là gợi ý cho recipe, không phải số đo khách hàng và không bảo đảm đủ mọi tổ hợp/giá trị nghiệp vụ. Ví dụ bảng có toàn bộ khóa lấy từ rating × vendor cần đủ tổ hợp hợp lệ trong từng project/branch.
5. Bấm **Preview generation plan** lần nữa. Có thể tiếp tục điều chỉnh các target đã đặt ngay trong phần này; bắt buộc Preview lại sau mỗi lần sửa. Mọi lỗi còn lại phải được giải quyết trước Build.
6. Khi Preview hết lỗi: **Build → Validate → Activate**, sau đó kiểm tra client như luồng hiện có.

Thao tác Apply chỉ tạo recipe JSON mới, không ghi record vào DB và không sửa schema. Các bảng không thuộc model, bảng thiếu hẳn trong schema và các bảng bảo mật/protected không được tự mở khóa qua chức năng này. Nếu một bảng cha còn thiếu giá trị nghiệp vụ bắt buộc như XML/config/enum mà schema không có default, cần seed baseline hợp lệ hoặc JSON rule đã xác định; số record không cung cấp các giá trị đó.

## Thống kê gốc và recipe được phân biệt

CSV/ZIP có thể đánh dấu bảng cha `Unavailable` vì không thu thập được count. Mặc định tool giữ dữ liệu nền của bảng đó; không coi ô trống là 0 từ khách hàng. Khi người dùng đặt target, đây là lựa chọn cho bộ sample mới:

- Profile gốc giữ nguyên; recipe mới ghi `derivation` gồm profile/Preview nguồn, các target và thống kê gốc.
- `Imported rows` vẫn hiển thị số đo gốc hoặc `Not available`; target do người dùng chọn được ghi là `Recipe target`.
- `Customer row target total` vẫn là số đọc từ ZIP. `Planned total in listed tables` và `Additional rows to generate` cho biết kế hoạch thực tế sau các thay đổi.
- Input được người dùng chọn trong môi trường RUNNING và recipe điều chỉnh được lưu theo run/DB/WAR, nên reload vẫn dùng đúng input. Gói được stage cho một lần switch tương lai không ghi đè input hiện tại.
- File pointer nằm tại `runs/data-samples/input-<run-id>.json`, recipe và audit nằm trong `runs/data-samples/profiles`. Không đổi đường dẫn state/history hoặc dữ liệu DB đang chạy.

## Phạm vi kiểm tra

Kiểm thử SQL bằng PostgreSQL nhúng với fixture nhỏ: sinh đủ các bảng evidence/result/FMEA, giữ đầy đủ quan hệ cha/con, và tạo branch cơ bản khi tag rỗng bằng default hợp lệ của fixture. Kiểm thử API/UI xác nhận chỉ sửa bảng cha hợp lệ, không sửa input cũ/DB đang chạy, lỗi không bị polling xóa, recipe phục hồi sau reload và bắt buộc Preview lại trước Build. Fixture không phải DDL hay dữ liệu production; cần xác nhận trên server/client thật.
