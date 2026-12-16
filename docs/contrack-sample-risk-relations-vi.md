# Quan hệ risk type và risk level trong dữ liệu sample

Lỗi `public.risk_level.risk_type_uuid: empty table needs ...` xuất hiện vì model có khóa composite của `risk_level`, nhưng thiếu quan hệ đầy đủ tới loại risk. Trước bản sửa, bộ sinh không biết lấy UUID của risk type từ đâu; không nên tự sinh UUID không có cha.

Đã đối chiếu entity và `RiskLevelService` trong source ConTrack 5.2.0, 5.2.1 và 5.2.2. Bản sửa bổ sung các liên kết theo đầy đủ khóa trong cùng project:

| Bảng con | Các cột tham chiếu | Bảng cha |
|---|---|---|
| `risk_level` | `project_id, risk_type_uuid` | `risk_type` |
| `element_risk_level` | `project_id, risk_type_uuid, risk_level_uuid` | `risk_level` |

Đây là quan hệ bổ sung cho sampling; không thêm hay sửa FK vật lý trong PostgreSQL. Kiểu cột và unique/primary key vẫn được đối chiếu với DB thật. Validate/Activate kiểm tra đầy đủ project và loại risk; UUID tồn tại ở project khác không được coi là hợp lệ.

ZIP H2 được cung cấp có mục tiêu `risk_type: 1`, `risk_level: 3`, `element_risk_level: 0`. Khi baseline rỗng, tool sinh risk type trước rồi dùng UUID đó cho ba risk level. Nếu risk type không được đo, đang giữ nguyên hoặc vẫn không có record cha, Preview báo thiếu parent và cung cấp **Parent table generation targets** để đặt mục tiêu phù hợp; không tự thay số record khách hàng.

Cập nhật backend và đồng bộ bốn helper `host_runner.py`, `sample_runner.py`, `sample_profile.py`, `source_model.py` trên Linux. Protocol vẫn là 6, fingerprint phát hiện helper chưa đồng bộ. Chạy **Preview mới → Build → Validate → Activate** trong cùng môi trường. Không cần chỉnh UUID bằng tay hoặc import lại ZIP nếu schema/profile vẫn đúng.

Kiểm tra tự động bao gồm bảng rỗng theo số lượng 1/3 trong ZIP, seed có cùng UUID loại risk ở hai project khác nhau, liên kết tới element và phát hiện level bị đổi sang project khác. Các kiểm tra này xác nhận quan hệ; tên, icon, giá trị và giới hạn nghiệp vụ của risk level vẫn cần seed/rule phù hợp nếu muốn thử đầy đủ chức năng cấu hình risk trên client. Chưa triển khai hoặc kiểm tra trên Linux thật.
