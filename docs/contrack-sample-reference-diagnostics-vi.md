# Xác định liên kết sample không có bản ghi cha

`SAMPLE_SAMPLING_REFERENCE_INVALID` nghĩa là dữ liệu không thỏa một quan hệ bổ sung của sampling model. Đây có thể là dữ liệu nền đã có tham chiếu thiếu cha, dữ liệu sinh chưa đúng liên kết, hoặc model đang áp dụng quan hệ không phù hợp với schema/version cụ thể. Chỉ riêng mã lỗi chưa xác định được nguyên nhân nào.

Bản cập nhật thêm chẩn đoán vào cả thông báo trên giao diện và `run.log`, ví dụ:

```text
Reference: public.risk_level(project_id, risk_type_uuid) -> public.risk_type(project_id, risk_type_uuid); kind=sampling; evidence=feature_ownership_policy; match=SIMPLE.
```

Ví dụ chỉ minh họa định dạng, chưa kết luận lỗi trên server nằm ở bảng risk. Bảng con, thứ tự cột, bảng cha, loại quan hệ và nhãn evidence giúp phân biệt sai dữ liệu với suy luận JOIN sai. Với FK vật lý, mã lỗi vẫn là `SAMPLE_FOREIGN_KEY_INVALID` và `kind=database_fk`.

Chi tiết còn được lưu tại `error.reference` trong state của job. Không đưa SQL, nội dung record, project ID, UUID, mật khẩu, JDBC URL hay tên constraint tùy ý vào chẩn đoán. Kiểm tra liên kết và việc chặn Activate được giữ nguyên.

## Lấy chi tiết cho dataset đã Build

1. Cập nhật backend và đồng bộ bốn helper `host_runner.py`, `sample_runner.py`, `sample_profile.py`, `source_model.py`. Protocol vẫn là 6; fingerprint kiểm tra helper khớp backend.
2. Giữ nguyên môi trường nguồn, WAR và JDBC của lần Build. Không switch hoặc Activate dataset khác trong lúc chẩn đoán.
3. Chọn lại **chính dataset vừa Build** và bấm **Validate**. Không cần Build lại chỉ để nhận chi tiết lỗi. Job Validate thất bại trước đó được giữ nguyên; thao tác mới tạo job mới.
4. Xem dòng `Reference: ...` trong lỗi/job log. Nếu thất bại ở Activate, chạy Validate để lấy thông tin mà không khởi động lại server.

Không sửa UUID bằng một giá trị ngẫu nhiên, không xóa FK hoặc tắt kiểm tra để ép Activate. Cần đối chiếu đầy đủ project/branch/type theo các cột được nêu trước khi sửa dữ liệu hoặc mapping. Dataset, DB nguồn và các bản sao lưu được giữ lại khi Validate thất bại.

Kiểm tra tự động bao gồm FK vật lý, quan hệ sampling, thông báo/state/log giữ đúng mapping và kiểm tra SQL trên PostgreSQL nhúng với risk type thiếu thật. Chưa truy cập dataset hoặc DB trên Linux của người dùng, nên chưa thể kết luận bảng gây lỗi thực tế cho đến khi có chi tiết này.
