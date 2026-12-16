# Hai lỗi Preview sau khi nhập ZIP H2

## `client_processing_task`: lệch primary key

ZIP H2 được cung cấp đặt số record mục tiêu của bảng này là **0**. Nếu baseline cũng có **0** record, tool giữ bảng rỗng và không cần khóa sinh dữ liệu cho bảng đó. Bản sửa chuyển trường hợp này thành cảnh báo, không chặn các bảng khác. Không thay đổi khóa chính hay schema.

Nếu bảng có dữ liệu nền hoặc yêu cầu sinh thêm record, kiểm tra khóa vẫn được giữ. Thông báo mới hiển thị cả **Live** và **model** để đối chiếu bằng pgAdmin/DBeaver. Model hiện có bốn cột `project_id`, `branch_uuid`, `client_processing_id`, `client_processing_mode` theo các annotation `@Id` trên entity; `ClientProcessingTaskId` trong source lại có ba cột đầu. Vì source có khác biệt, không tự sửa khóa DB hoặc chấp nhận mọi cấu trúc khóa để bỏ qua lỗi.

## `ai_training_schedule_setting.ai_training_day`: thiếu seed/rule

ZIP chỉ có số record, không có nội dung lịch AI. Với bảng baseline rỗng, tool trước đây không có rule cho chuỗi `ai_training_day`, nên chặn Preview.

Đã đối chiếu `AiTrainingSettingService.insertAiTrainingScheduleInFirstTime` trong source 5.2.0, 5.2.1 và 5.2.2. Khi schema/kiểu cột khớp model tương ứng, tool sử dụng bộ giá trị khởi tạo của ứng dụng cho record sample mới:

| Cột | Giá trị |
|---|---|
| `ai_training_day` | `"0,6"` |
| `ai_training_time_from` | `1200` |
| `ai_training_time_to` | `480` |
| `ai_training_max_time` | `20` |

Đây là mặc định của ứng dụng, không phải giá trị lịch thu thập từ khách hàng. Các cột thời gian nullable vẫn nhận mặc định ứng dụng nếu không có mặc định DB/rule. Rule được chỉ định rõ, mặc định trong DB và seed hiện có được giữ nguyên; không cập nhật record đã có. Chuỗi ngày không bị cắt ngắn nếu cột quá nhỏ; trường hợp đó vẫn cần sửa baseline/rule cho hợp lệ.

## Áp dụng bản sửa

Cập nhật backend và đồng bộ bộ bốn helper `host_runner.py`, `sample_runner.py`, `sample_profile.py`, `source_model.py` trên Linux theo [hướng dẫn cập nhật helper](contrack-sampling-relations-vi.md). Protocol vẫn là 6; fingerprint phát hiện helper cũ.

Chạy **Preview generation plan** mới, sau đó **Build → Validate → Activate** khi hết lỗi. Không dùng lại Preview cũ để Build. Không cần sửa hay nhập lại ZIP đã import thành công. Root/volume/config/state/history của deployment giữ nguyên.

Kiểm tra tự động dùng metadata giả lập và PostgreSQL nhúng để xác nhận giá trị lịch, khóa/liên kết project, bảng task vẫn rỗng và không nới lỏng kiểm tra khi yêu cầu sinh thêm. Chưa xác nhận baseline, Tomcat và ConTrack client thật trên Linux.
