# Data sample ConTrack 5.2.2 từ bộ entity-analysis

Đã tạo profile để import trực tiếp: [contrack-5.2.2-sample.example.json](../deploy/contrack-environments/contrack-5.2.2-sample.example.json).

## Bộ tài liệu đầu vào và mức xác nhận

Đã sử dụng cả bảy file được cung cấp: tables.csv, columns.csv, relationships.csv, project-export-mapping.json, project-relationship-diagram.md, README.md, unresolved-items.md. Trường dữ liệu và bằng chứng được đọc riêng; nội dung hướng dẫn, SQL selection/export/import và các câu lệnh trong tài liệu không được thực thi.

README/JSON hiện ghi `static_source_analysis_only` và `live_database_verified: false`. Do đó bộ này được giữ đúng vai trò **mô hình từ source**, không gắn nhãn snapshot DB thực tế. Mô hình đóng gói có 126 mục server-current, trong đó 91 mục được phép sinh dữ liệu theo chính sách project mặc định. Không gộp model Java/Scala legacy, SQLite hoặc backup runtime vào schema hiện tại.

Mỗi lần Preview/Build, tool đọc catalog DB đang chọn để lấy bảng/cột, PK/unique, FK, kiểu PostgreSQL, default, trigger và số record thực tế. PK hoặc kiểu tham chiếu không tương thích sẽ chặn build. Nếu thiếu PK nhưng có unique key tương đương và tất cả cột NOT NULL, tool có thể dùng key đó mà không tạo/sửa constraint.

## Bộ sample ban đầu

Profile chọn schema `public`, phiên bản `5.2.2`, chế độ **minimum**:

| Bảng | Tổng record tối thiểu |
|---|---:|
| project | 2 |
| branch | 4 |
| project_member | 2 |
| repository_setting | 2 |
| file | 20 |
| product | 20 |
| element | 200 |
| attribute_setting | 8 |
| attribute | 400 |

Khi chưa có record nghiệp vụ, đây là 658 record mới. Nếu baseline đã nhiều hơn một mức tối thiểu, tool giữ nguyên số lượng đang có. Đây là kích thước mẫu chủ động chọn để demo, không phải số liệu khách hàng trong tài liệu. Có thể sửa `rows` trong JSON hoặc import CSV số lượng khách hàng để dùng mức mục tiêu khác.

Các quan hệ lấy mẫu được ghép theo project/branch và key thật của parent:

- Branch và repository_setting thuộc project có thật.
- File chọn branch và repository trong cùng project; không gán repository_uuid ngẫu nhiên.
- Product tham chiếu file theo đủ project_id + branch_uuid + file_uuid khi catalog xác nhận key đó.
- Element lấy ngữ cảnh product; attribute chọn element và attribute_setting cùng project/branch.
- Project_member dùng contrack_user/user_role đã có trong baseline.

Các quy tắc này không tạo FK mới trong DB. Quan hệ ORM được khai báo và quy tắc key-scoped được kiểm tra trên catalog. JOIN suy luận chỉ được dùng làm chính sách lấy mẫu khi tham chiếu tới key đầy đủ, có ngữ cảnh project và không mơ hồ hướng quan hệ. Những JOIN chỉ có file_uuid/product_uuid, thiếu phần project/branch của key, không tự trở thành FK.

Nếu bảng đã có seed, ưu tiên nhân bản trong ngữ cảnh seed, giữ các tham chiếu nghiệp vụ chưa đủ thông tin để remap. Không cam kết phân bố đều hoặc giống độ lệch dữ liệu khách hàng. Nếu key chỉ gồm các FK, tool chọn tổ hợp chưa dùng; thiếu tổ hợp hợp lệ sẽ dừng và giữ candidate DB để kiểm tra.

## Điều kiện đầu vào

1. Đã Switch Version thành công với WAR/baseline có schema version 5.2.2.
2. Baseline ConTrack có ít nhất một record hợp lệ trong **contrack_user** và **user_role**. Đây là bảng của ứng dụng ConTrack, khác DB tài khoản của Tool. Không tự sinh password hash, token hay license.
3. Các bảng/cột của profile phải có trong DB thực tế. Nếu schema ứng dụng khác `public`, sửa `schema` của các entry theo schema thật trước khi import.

Các tên, flag `removed=false` và số lượng trong profile là giá trị sample được chọn, không phải default DB hay record khách hàng. Đối với bảng rỗng, scalar bắt buộc đơn giản có thể nhận giá trị giả theo kiểu DB; giá trị này được liệt kê trong warning. Cột secret, định danh chưa biết parent hoặc đường dẫn/URL ngoài DB vẫn yêu cầu seed/rule hợp lệ. Rule/default của DB và input được ưu tiên hơn giá trị tự sinh.

Trong chế độ source-model, rule text đánh số tiếp sau số record hiện có để giảm trùng tên khi tăng kích thước sample; rule sequence vẫn giữ `start` được chỉ định. Các quy tắc unique/check thật của DB vẫn được giữ nguyên.

## Thao tác trên Tool

1. Cập nhật/rebuild backend và frontend. Backend image chứa model JSON đã biên dịch.
2. Cập nhật cùng phiên bản bốn helper host_runner.py, sample_runner.py, sample_profile.py, source_model.py ở đường dẫn runner đang dùng. Runner phải báo `data_samples_protocol: 6`.
3. Mở ConTrack → Tác vụ phiên bản → Data samples.
4. Import file profile JSON mẫu ở đầu tài liệu. Với CSV, schema đang RUNNING là 5.2.2 sẽ được tự gắn mô hình này. Những schema khác giữ luồng generic; không dùng source 5.2.2 để tự đoán schema phiên bản cũ.
5. Chạy **Preview mới**. Xem bảng được tạo thêm, bảng được bảo vệ/bỏ qua, các rule scalar giả và các blocker.
6. **Build Data Sample** tạo DB staging mới và chạy INSERT theo dependency; DB/JDBC đang chạy chưa đổi.
7. **Validate** kiểm tra count, DB FK và tham chiếu lấy mẫu. Sau đó mới **Activate dataset** nếu muốn ứng dụng dùng DB mới.

Không tự tạo SVN/Git repository, commit hoặc nội dung file/binary. Các record file/repository trong sample DB không chứng minh tài nguyên bên ngoài tồn tại. Muốn test chức năng đọc file, parse repository hoặc tái hiện bug nghiệp vụ, cần seed/cấu hình/nội dung tương ứng và kiểm tra trên ứng dụng trước khi lưu sample thành baseline dùng chung. Health check và liên kết SQL hợp lệ không thay thế smoke test nghiệp vụ.

## Cập nhật mô hình khi bộ phân tích thay đổi

Chạy compiler offline trong source Tool, chỉ ghi output vào vị trí chỉ định:

```bash
python deploy/contrack-environments/compile-source-model.py /path/to/entity-analysis \
  --schema-version 5.2.2 \
  --output backend/app/modules/contrack_environments/sample_models/contrack-5.2.2.json
```

Model giữ SHA-256 của bảy file đầu vào để truy vết, không chứa credential hoặc record nguồn. Không cần copy thư mục source-analysis ngoài Tool lên host chạy ConTrack: model đã được chuẩn hóa vào request của từng job. Nếu phiên bản/mapping thay đổi, cần review mô hình, rebuild backend và chạy Preview lại; không dùng kết quả Preview cũ.

## Kiểm chứng

Test PostgreSQL nhúng dùng fixture rút gọn có key/cột tương ứng, với kiểu dữ liệu **do test chủ động chọn**, không tuyên bố là DDL live. Fixture cố ý không có business FK để xác nhận việc ghép project/branch và kiểm tra tham chiếu sampling hoạt động độc lập. Test tạo đủ bộ sample trên, giữ nguyên user/role, không tạo FK mới, và phát hiện product trỏ tới file không tồn tại.
