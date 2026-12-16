# Sửa lỗi Preview sinh sample trên ConTrack 5.2.1

Trong log đã cung cấp có 189 lỗi thiếu seed/rule trên 54 bảng, bảy bảng có số liệu nhưng không tồn tại trong schema, và 21 bảng backup bị bỏ qua vì không có số liệu.

Nguyên nhân chính của nhóm `project_id`, `branch_uuid`, `file_uuid`, `product_uuid`, `element_uuid` là profile trước đó chưa có model quan hệ 5.2.1. Backend cũ chỉ tự gắn model cho 5.2.2. Với DB ít/không khai báo FK và bảng rỗng, bộ sinh chung không thể xác định các ID này phải lấy từ bảng cha nào. Các trường nghiệp vụ như action/status hoặc dữ liệu xác thực cũng không được đoán từ thống kê record.

## Phần đã bổ sung

- Model `contrack-5.2.1` được đóng gói với backend. CSV/ZIP mới nhập cho schema `5.2.1` tự nhận model này.
- Model đọc đúng entity trong `Branch5.2.1/ConTrack/src-server`, không dùng module Java cũ hoặc Scala. Có 121 bảng ORM, 87 bảng cho phép sinh theo chính sách project.
- Khóa/cột và quan hệ ORM lấy từ source 5.2.1. Bộ entity-analysis 5.2.2 chỉ cung cấp chính sách phạm vi và các JOIN ứng viên; JOIN chỉ được giữ khi tìm thấy đầy đủ bảng/alias và các cặp cột tương ứng trong biểu thức SQL hằng của source 5.2.1. Khóa thay đổi/không xác nhận được làm bảng được bảo vệ. Không thực thi Java, SQL hay hướng dẫn trong tài liệu.
- Preview vẫn kiểm tra lại PK/unique, kiểu cột và quan hệ với catalog DB thật; source không thay thế schema đang chạy. File model ghi digest bộ tài liệu và manifest source đã đọc, `live_database_verified: false`.
- Giữ nguyên dữ liệu nền của user/role/session/license thay vì sinh token/mật khẩu hoặc bản ghi bảo mật ngẫu nhiên.
- UI hiển thị schema, model đang dùng, số FK, số quan hệ sample, nhóm bảng/cột rỗng cần seed/rule và bảng đo được nhưng thiếu trong schema.

## Áp dụng trên server hiện tại

1. Cập nhật/rebuild backend và frontend bằng launcher Switch Version đang sử dụng, giữ nguyên root/volume/config. Không đổi sang Compose mặc định khác. Cập nhật `sample_profile.py` và `source_model.py` bên cạnh host runner; bộ bốn helper hiện có vẫn dùng protocol 5.
2. Giữ môi trường RUNNING 5.2.1 nếu switch trước đã thành công; không cần switch lại chỉ để thử model mới.
3. Trong **Build sample database**, chọn input đã nhập/được khôi phục hoặc nhập ZIP gốc. Với bản cập nhật mới, Preview sẽ tạo profile dẫn xuất có model nếu input ConTrack cũ chưa có model; không bắt buộc upload lại. Nếu muốn thử trước trên dữ liệu nhỏ, có thể nhập [profile core 5.2.1](../deploy/contrack-environments/contrack-5.2.1-sample.example.json) trong phần nâng cao JSON. Profile và Preview cũ vẫn là audit bất biến.
4. Chạy **Preview generation plan** mới, kiểm tra nhãn **Sampling model: contrack-5.2.1**. Không dùng lại kết quả Preview trước khi cập nhật. Nếu mục Database baseline / schema hiển thị `5.2.0`, dùng [model/hướng dẫn 5.2.0](contrack-5.2.0-data-sample-vi.md) thay vì ép đổi schema.
5. Kiểm tra **Generation diagnostics**, danh sách bảng protected/bị loại và các lỗi còn lại. Build chỉ được bật khi hết lỗi. Seed/rule vẫn cần thiết cho cột nghiệp vụ hoặc tham chiếu chưa được xác định; model không bảo đảm mọi giá trị/enum hay mọi chức năng của client đã được xác nhận.
6. **Build → Validate → Activate**. DB sample được tạo riêng, không insert trực tiếp vào DB đang phục vụ. Sau Activate thử đăng nhập và chức năng bằng client cùng version.

Bảy bảng `impact_analysis_*` trong log không có trong ORM 5.2.1 đang được đối chiếu; ZIP có thể chứa thống kê của môi trường/version khác hoặc phần mở rộng. Chúng được báo trong nhóm bị loại theo model, không tạo bảng mới hoặc áp schema 5.2.2 vào 5.2.1. Nếu cần tái hiện chức năng đó thì phải có WAR/baseline/schema tương ứng. Các bảng backup metadata-only không có trong DB là thông tin bỏ qua, không phải lỗi insert.

## Tái tạo model từ source

Trong thư mục tool, chạy compiler với đúng thư mục source version và bộ entity-analysis tham chiếu:

```powershell
.venv/Scripts/python.exe deploy/contrack-environments/compile-source-model.py `
  "D:/path/to/ConTrack-5.2.2/docs/entity-analysis" `
  --version-source "D:/path/to/ConTrack-5.2.1" `
  --schema-version 5.2.1 `
  --output backend/app/modules/contrack_environments/sample_models/contrack-5.2.1.json
```

Source chỉ dùng khi biên dịch model. Server Linux dùng JSON đã đóng gói và request chứa snapshot model, không cần truy cập source trên máy Windows.

SQL với model 5.2.1 đã được thử trên PostgreSQL nhúng bằng fixture core nhỏ, gồm trường hợp bảng nghiệp vụ rỗng và không có FK vật lý: sinh đủ mục tiêu, kiểm tra liên kết, giữ hash tài khoản seed và phát hiện tham chiếu sai. Đây chưa phải thử nghiệm trên DB/Tomcat/client thật của server triển khai.
