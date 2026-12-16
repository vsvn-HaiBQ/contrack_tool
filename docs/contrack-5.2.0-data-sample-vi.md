# Sampling model chưa được gắn với schema 5.2.0

Thông báo `Sampling model: not attached; database foreign keys: 19; additional sampling references: 0` cho biết Preview đang sử dụng các FK vật lý của DB mà chưa có model quan hệ bổ sung. Mười chín FK không mô tả hết các liên kết nghiệp vụ theo project/branch/file/product/element. Thống kê CSV/ZIP không cung cấp các liên kết còn thiếu.

Trong trường hợp này schema ở **Database baseline / schema** là `5.2.0`, khác với thông tin 5.2.1 đã xác nhận trước đó. Code trước chỉ có model 5.2.1/5.2.2, nên schema 5.2.0 không được tự gắn model. Model được chọn theo **schema baseline**, không dựa vào tên hiển thị WAR và không đổi nhãn schema để ép dùng model khác.

## Bổ sung

- Model `contrack-5.2.0` được biên dịch từ `Branh5.2.0/8383/ConTrack/src-server` trên máy, có 125 bảng ORM và 91 bảng cho phép sinh theo chính sách project. Source này khai báo Maven version `5.2.0.29`; không được coi đó là xác nhận mọi hotfix/baseline 5.2.0 có schema giống nhau.
- Khóa/cột lấy từ ORM source 5.2.0. Quan hệ ứng viên từ bộ entity-analysis được giữ khi xác nhận được trong khai báo ORM hoặc đủ cặp JOIN của query trong source đích. Preview kiểm tra lại với catalog DB đang chạy; khác khóa/kiểu vẫn chặn Build. Không thực thi source hoặc SQL thu thập.
- CSV, ZIP và JSON có tên bảng ConTrack được nhận diện sẽ tự gắn model chính xác cho schema `5.2.0`, `5.2.1` hoặc `5.2.2`. JSON chỉ định model rõ ràng được giữ nguyên. Profile chỉ chứa các bảng tùy chỉnh không thuộc model vẫn sử dụng constraint/seed/rule của DB, tránh biến thành một plan không sinh record ngoài ý muốn.
- Với profile cũ chưa có model, **Preview mới** tạo một profile dẫn xuất có model tương ứng. File profile cũ và các job cũ không bị sửa. Job mới lưu `input_profile_id` và thông tin `resolved_profile`; giao diện cập nhật ID/model đã dùng. Không bắt buộc upload lại ZIP nếu input cũ vẫn đang được chọn hoặc được khôi phục từ lần switch.

## Thao tác trên môi trường hiện tại

1. Cập nhật/rebuild backend và frontend bằng cấu hình/launcher Switch Version hiện có; giữ nguyên root, volume, history. Bộ helper trên host vẫn dùng protocol 5; cập nhật đồng bộ bốn file như tài liệu Data samples nếu host đang dùng bản cũ. Model JSON được đóng gói trong backend và truyền trong request nên không cần copy riêng model lên thư mục runner.
2. Reload giao diện, giữ môi trường RUNNING hiện tại. Kiểm tra **Database baseline / schema** thực sự là `5.2.0`. Không cần switch lại nếu deployment đang tốt.
3. Chọn input đã nhập/được khôi phục từ lần switch, hoặc nhập ZIP. Bấm **Preview generation plan** mới. Kết quả mong đợi: `Sampling model: contrack-5.2.0`, có thêm sampling references nếu DB có các cấu trúc tương ứng.
4. Kiểm tra các bảng bị loại, cột nghiệp vụ còn thiếu seed/rule và lỗi PK/unique/FK nếu có. Dữ liệu token/license/user/role giữ seed baseline; không sinh giá trị xác thực ngẫu nhiên. Các bảng không thuộc model/version như `impact_analysis_*` không được tạo chỉ từ thống kê ZIP.
5. Khi Preview hết lỗi, dùng **Build → Validate → Activate**, rồi thử client. Model bổ sung quan hệ không thay thế giá trị nghiệp vụ còn thiếu, dữ liệu repository, license hoặc kiểm thử chức năng thật.

Đã đọc thử ZIP được cung cấp: 155 bảng, schema `5.2.0`, gắn được `contrack-5.2.0`. Có [profile core nhỏ](../deploy/contrack-environments/contrack-5.2.0-sample.example.json) để thử trước qua mục JSON nâng cao. SQL với model 5.2.0 đã chạy trên PostgreSQL nhúng bằng fixture core rỗng, kiểm tra count/unique/quan hệ và giữ tài khoản seed. Chưa kiểm thử trực tiếp DB/Tomcat/client trên server Linux của người dùng.
