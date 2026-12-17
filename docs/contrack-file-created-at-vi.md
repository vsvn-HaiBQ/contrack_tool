# Sửa file.created_at để client tải danh sách file

Client ConTrack gọi `DateTime.Parse(_createdAt)` tại `src/w_SCMS.ServerController/Response/File/FileResponse.cs`. Do đó `file.created_at` không được NULL khi client tải danh sách. Sửa `tree.created_at` hoặc `file.updated_at` không thay thế được trường này.

## Hành vi của tool

- Khi sinh file mới, ưu tiên `created_at` hợp lệ của seed row trong đúng destination. Nếu nguồn thiếu/không hợp lệ, dùng rule timestamp được cung cấp, default của cột, cuối cùng là `CURRENT_TIMESTAMP` của PostgreSQL. Đây là thời gian sample thay thế, không phải khôi phục thời gian tạo thật đã bị mất.
- Rule JSON cho `file.created_at` chỉ chấp nhận `constant` hoặc `choice` chứa ISO date/timestamp hợp lệ, ví dụ `2026-12-17T10:20:30Z`. Import từ chối NULL, chuỗi không hợp lệ hoặc rule không phù hợp. CSV/ZIP thống kê không chứa timestamp của từng record nên timestamp được lấy từ DB baseline khi có.
- Build sửa giá trị thiếu/không hợp lệ của các dòng file đã có **chỉ trong DB sample clone** và **đúng destination đã ánh xạ**. Với destination branch, UPDATE có cả điều kiện `project_id` và `branch_uuid`; không bỏ điều kiện khi cột scope bị thiếu. Destination ở mức project áp dụng cho các branch trong project đó.
- Việc sửa chạy kể cả khi `Additional = 0`. Dòng có timestamp hợp lệ giữ nguyên; `file.updated_at` và `tree.created_at` không bị sửa.
- Chỉ sửa bảng file được chọn, không protected, dạng bảng thường, không partition/RLS/user trigger. Không tự sửa các scope khác hoặc DB nguồn; `source.dump` giữ nguyên bản trước sửa. Profile không ánh xạ destination không thực hiện backfill cả bảng một cách ngầm định.
- Cột cần là date/timestamp/timestamptz có thể ghi. Giá trị phải hữu hạn, nằm trong khoảng năm 0001–9999 mà .NET DateTime hỗ trợ. Giá trị NULL, infinity hoặc ngoài khoảng bị thay bằng fallback trong sample.
- Build kiểm tra lại trước khi công bố dataset BUILT. Validate và Activate kiểm tra cùng hợp đồng; còn lỗi sẽ báo `SAMPLE_FILE_CREATED_AT_REQUIRED`. Activate dừng trước khi thay JDBC hoặc stop/start Tomcat nếu kiểm tra này thất bại.
- `dataset.json` ghi `file_created_at_repairs`; run.log có bước `file_created_at` với số dòng được sửa và destination. Validation report ghi `file_created_at_checks`, trong đó `invalid_rows` phải bằng 0.

## Áp dụng cho dataset đang có lỗi

1. Cập nhật backend cùng bốn host helper `host_runner.py`, `sample_runner.py`, `sample_profile.py`, `source_model.py` bằng cấu hình Switch Version đang dùng; giữ nguyên root, volume, enabled và history.
2. Chọn/import lại profile nếu cần, ánh xạ đúng project/branch đang kiểm thử. Bảng `file` phải nằm trong recipe và được phép sửa. Chạy **Preview mới**; preview cũ bị chặn bởi fingerprint helper.
3. **Build mới**, kể cả nếu bảng file không cần thêm record. Build clone DB hiện tại rồi backfill timestamp trong destination; không vá trực tiếp DB đang phục vụ client.
4. **Validate → Activate dataset**. Chỉ sau Activate, server mới dùng DB sample đã sửa. Dataset cũ không tự được sửa chỉ bằng việc cập nhật source hoặc bấm Validate.
5. Kiểm tra bằng truy vấn bên dưới trong DB mà JDBC đang sử dụng. Thay hai giá trị bằng destination thực tế. Kết quả phải là 0.

```sql
SELECT count(*) AS missing_file_created_at
FROM public.file
WHERE project_id = 'PROJECT_ID'
  AND branch_uuid = 'BRANCH_UUID'
  AND created_at IS NULL;
```

6. Đăng nhập ConTrack client, chọn đúng project/branch này, mở và refresh danh sách file/project; xác nhận không còn `ArgumentNullException` ở `FileResponse.createdAt`. HTTP health 200 không thay thế bước kiểm thử này.

Đã kiểm tra trên PostgreSQL nhúng: seed có/thiếu timestamp, bảng trống, rule/default NULL, infinity, ba kiểu date/timestamp/timestamptz, backfill đúng scope khi không tăng số dòng, giữ timestamp cũ và giữ nguyên các scope/trường khác. Các timestamp sinh ra đã được truyền qua `.NET DateTime.Parse` trên Windows. Chưa kết nối PostgreSQL/Tomcat hoặc chạy giao diện client thực tế của Linux server.
