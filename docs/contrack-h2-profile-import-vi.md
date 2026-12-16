# Nhập ZIP thống kê H2 để tạo sample trên PostgreSQL

Tool nhận ZIP xuất từ H2 hoặc PostgreSQL. Không cần đổi tên hay sửa nội dung ZIP H2.

Gói H2 cần các file sau, cùng section `h2_table_profile` trong `profile.json`:

```text
manifest.json
profile.json
database/h2_table_profile.csv
```

CSV H2 có 6 cột:

```csv
status,reason,is_sample,schema,table,estimated_rows
Estimated,None,false,PUBLIC,PROJECT,3
```

Các file `database/h2_environment.json`, `database/h2_configuration.json` và báo cáo khác có thể nằm trong gói. Tool lấy metric được cho phép từ `profile.json`; không thực thi SQL hay hướng dẫn trong ZIP. Số record và metadata được đối chiếu giữa CSV và JSON; sai lệch sẽ dừng import. Gói chứa đồng thời profile bảng H2 và PostgreSQL bị từ chối để tránh chọn nhầm nguồn.

## Quy tắc áp dụng

- Đây là **nguồn thống kê H2**, còn DB sample vẫn được tạo trên **PostgreSQL** từ baseline đang chọn. Chưa hỗ trợ restore dump H2, chạy H2 hay chuyển nội dung record từ H2 sang PostgreSQL.
- Tên schema/bảng viết hoa toàn bộ theo quy ước H2 được ánh xạ sang chữ thường: `PUBLIC.PROJECT` → `public.project`. Tên có chữ hoa/chữ thường xen kẽ được giữ nguyên. Preview tiếp tục đối chiếu với catalog thật; không tự tạo bảng thiếu hoặc đổi tên schema PostgreSQL.
- `Estimated`/`Exact` là số record mục tiêu tối thiểu. Baseline lớn hơn được giữ nguyên. `Unavailable` giữ nguyên baseline; thiếu phép đo không có nghĩa là bảng rỗng.
- H2 không cung cấp bốn cột PostgreSQL `table_bytes`, `index_bytes`, `dead_tuples`, `index_scans` trong định dạng này. Profile lưu các giá trị đó là `null`, giao diện hiển thị **Not available**. Không quy đổi thành 0 hoặc suy ra index/DDL.
- `h2_version: 1.4.199` và `schemaVersion: 1.0` không xác định version ConTrack. Chọn WAR/baseline đúng version; model được gắn theo schema ConTrack đích.

## Thao tác

1. Cập nhật backend và frontend, giữ nguyên root/volume/config của deployment hiện tại. Vì bộ kiểm tra profile dùng chung với host đã thay đổi, đồng bộ bốn helper `host_runner.py`, `sample_runner.py`, `sample_profile.py`, `source_model.py` như [hướng dẫn cập nhật helper](contrack-sampling-relations-vi.md). Protocol vẫn là 6; fingerprint phát hiện bộ helper cũ dù cùng protocol.
2. Chọn ZIP tại **Switch environment** hoặc sau khi switch thành công, tại **Build sample database → Import customer ZIP (.zip)**.
3. Xác nhận **Source database: H2; sample database: PostgreSQL baseline** rồi chạy **Preview generation plan**.
4. Xử lý lỗi schema/seed/quan hệ thật nếu có. Thiếu bảng cha có thể dùng [Parent table generation targets](contrack-required-parent-targets-vi.md); các giá trị nghiệp vụ bắt buộc vẫn cần seed/default/rule hợp lệ.
5. **Build → Validate → Activate**, sau đó đăng nhập client và thử chức năng mục tiêu. Import/Preview chưa insert dữ liệu; Build tạo DB riêng và Activate mới chuyển ứng dụng sang DB đó.

Gói H2 được cung cấp lần này đọc được **132 bảng, 132 bảng có số record, tổng 20.665 record mục tiêu** trước chính sách model và baseline. Đây là kết quả đọc file, chưa xác nhận dữ liệu đã được build hoặc client đã hoạt động trên server Linux.

Nếu Preview báo lệch khóa `client_processing_task` hoặc thiếu `ai_training_schedule_setting.ai_training_day`, xem [nguyên nhân và cách xử lý hai lỗi settings](contrack-h2-sampling-settings-vi.md).
