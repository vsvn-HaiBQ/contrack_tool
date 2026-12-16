# Sửa quan hệ sampling và bảy bảng còn thiếu dữ liệu trên 5.2.0

Danh sách đầy đủ cho thấy hai loại lỗi: quan hệ suy luận sai làm nhiều bảng đòi hỏi các bảng cha tùy chọn đang rỗng, và các cột cần quan hệ/miền giá trị nghiệp vụ rõ ràng. Số lượng sampling references lớn không chứng minh model đúng.

## Các thay đổi

- **Bỏ suy luận “PK nhỏ hơn nằm trong cột của bảng con thì là bảng cha” đối với mọi bảng.** Chỉ các tầng sở hữu đã xác định như branch/repository/file/product/element/attribute_setting được áp dụng chính sách này. `trace_line_type_llm`, `unavailable_block`, `attribute_datatype` và các cấu hình FMEA không trở thành bảng cha chỉ vì trùng cột khóa. FK thực và JOIN có bằng chứng vẫn được giữ để kiểm tra.
- **Hai bảng auto-trace setting:** lấy `(project_id, domain_uuid)` từ khóa `(project_id, product_domain_uuid)` của `product_domain`, đồng thời giữ đúng branch/project. Không sinh domain UUID không có bản ghi cha.
- **Hai bảng trace:** lấy cả tuple `(project_id, branch_uuid, product_uuid, element_uuid)` cho từng đầu upper/lower. Các JOIN chỉ có element UUID không đủ để thay thế tuple này. Không tạo self-link cho các bản ghi trace mới.
- **Hai bảng trace status:** chọn tuple khóa từ trace tương ứng đã tồn tại/được sinh, tránh tạo status không có trace.
- **`file_flag_edit`:** hỗ trợ đúng biến thể PK dùng `user_id` đã xác nhận. Source entity ghi `userid` trong khi `FileFlagEditId` ghi `user_id`; chỉ chấp nhận sự thay thế chính xác trong khóa đầy đủ, không bỏ qua các khác biệt PK khác. User lấy từ baseline qua khóa user hợp lệ. Client `EnumActionButton` trong `src/w-SCMS.Commons/Utils.cs` xác định `OpenFile = 1`, `Reanalyze = 2`; action dùng pool hữu hạn `[1,2]`, không dùng 0 hoặc số tăng vô hạn. Nếu DB có unique `file_uuid`, mỗi file chỉ được chọn một lần. Hết tổ hợp hợp lệ thì dừng với `SAMPLE_KEY_SPACE_EXHAUSTED`.
- **Tham chiếu tùy chọn:** khi bảng cha rỗng và không được lên kế hoạch sinh, một thành phần nullable không dùng chung với tham chiếu khác có thể được đặt NULL đúng quy tắc FK. Ví dụ branch không có tag có thể giữ `tag_uuid = NULL`. Không tạo tag giả và không xóa FK. Cột NOT NULL/PK hoặc MATCH FULL không cho phép vẫn cần dữ liệu cha thật.
- **Giảm khối lượng JOIN:** bỏ việc lấy pool lặp lại cho quan hệ đã được chứng minh qua một tuple cha đầy đủ hơn. Đối với trace, giới hạn số endpoint được chọn trong từng project/branch theo mục tiêu record; vẫn kiểm tra đủ tổ hợp và giữ scope. Không dựng toàn bộ bình phương tập element lớn nếu không cần.

Nguồn đối chiếu là nhánh `Branh5.2.0/8383/ConTrack`: các entity, `InProcessTraceService`, `InterProcessTraceService`, các service setting và `FileFlagEditService`, cùng cách gửi `userId`/`EnumActionButton` từ client. Schema, kiểu dữ liệu, nullable, PK/unique thực tế vẫn lấy từ DB đang chọn.

## Cập nhật bắt buộc

Đợt sửa này thay đổi cách sinh/kiểm tra dữ liệu nên yêu cầu **sampling protocol 6**. Cập nhật backend cùng bộ bốn file bên cạnh host runner:

1. `host_runner.py`
2. `sample_runner.py`
3. `sample_profile.py`
4. `source_model.py`

Dùng launcher Switch Version với cấu hình/root/volume đang chạy. Runner kiểm tra marker version trong cả ba helper trước khi quảng bá protocol 6; bộ file bị trộn version sẽ bị từ chối. Không thêm quyền SSH hoặc Python package.

Giữ nguyên deployment RUNNING nếu server hiện tại đang tốt. Sau cập nhật, chạy **Preview mới** trên input hiện tại, rồi **Build → Validate → Activate** khi hết lỗi. Preview protocol cũ không được dùng để Build. Không cần nhập lại ZIP chỉ vì thay đổi chính sách runtime này; lịch sử/profile cũ vẫn giữ nguyên.

## Dữ liệu nền vẫn cần thiết

Bản sửa không lấp lỗi bằng UUID ngẫu nhiên, không tự tạo bảng thiếu và không tự đổi cột NOT NULL hoặc khóa DB. Nếu sau Preview mới còn lỗi **quan hệ thật** như `attribute` cần `attribute_setting` nhưng bảng setting thực sự rỗng, baseline cần có định nghĩa attribute phù hợp hoặc profile phải có mục tiêu/rule hợp lệ cho bảng cha. `Unavailable` trong ZIP là không có phép đo, không phải xác nhận bảng trống hay cho phép đoán dữ liệu nghiệp vụ.

Các kiểm tra SQL dùng fixture nhỏ có bảy bảng này đang rỗng, thêm bảng cấu hình tùy chọn rỗng và FK tag nullable. Kiểm tra count, unique, giá trị action hợp lệ, user seed, domain, hai đầu trace, status thuộc trace, NULL hợp lệ và phát hiện tham chiếu bị làm sai. Fixture là DDL kiểm thử, không phải snapshot schema production. Chưa chạy DB/Tomcat/client thật trên server Linux.
