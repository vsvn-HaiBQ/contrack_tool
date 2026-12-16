# File thật và repository không trùng trong branch

## `file.repository_path`

`repositoryPath` trong entity Java ánh xạ tới cột `repository_path`. Cột này nullable trong schema nên trước đây bảng rỗng có thể sinh thêm record với đường dẫn NULL. Khi nhân dữ liệu nền, bộ sinh cũng có thể chọn record seed đầu tiên có đường dẫn NULL.

Bản sửa yêu cầu đường dẫn file có nội dung:

- Nếu baseline đã có file hợp lệ, nhân dữ liệu từ seed có `repository_path` khác NULL/rỗng. Với luồng seed, project, branch, repository và đường dẫn của file được giữ cùng ngữ cảnh.
- Nếu không có seed hợp lệ, Preview/Build dừng. Không tự tạo đường dẫn giả. Profile JSON có thể khai báo `constant`/`choice` gồm đường dẫn file thật đã được người vận hành kiểm tra; các rule sinh tên đường dẫn tùy ý bị chặn.
- Nếu dữ liệu nền có đường dẫn NULL/rỗng, Preview báo cần sửa baseline. Validate/Activate cũng chặn dataset có lỗi này, kể cả khi bảng được giữ nguyên hoặc không cần sinh thêm.
- Tool không sửa record đang có, không tạo/copy file trong SVN/Git/Box và không xác nhận nội dung repository từ ZIP thống kê. Đường dẫn không rỗng chưa chứng minh file tồn tại hoặc quyền truy cập hợp lệ. Cần mở được file seed bằng ConTrack client trước khi dùng làm nền.

## `branch_in_repository`

Quy tắc người dùng xác nhận và kiểm tra request trong `BranchInRepositoryService` yêu cầu một repository chỉ khai báo một lần trong một branch của project. Vì vậy bộ ba sau phải duy nhất:

```text
project_id, branch_uuid, repository_uuid
```

Primary key vật lý còn có `branch_in_repository_uuid`; đổi UUID đó không làm cho một khai báo repository trùng trở nên hợp lệ.

Bộ sinh hiện lấy các cặp branch/repository còn trống trong cùng project và tạo UUID riêng. Nó loại cả bộ ba đã có trong baseline và bộ ba đã dùng ở các batch trước. Quy tắc này chỉ áp dụng trong sampling, không tự thêm unique constraint hay sửa schema PostgreSQL.

Nếu số record mục tiêu vượt số cặp hợp lệ, Build dừng với `SAMPLE_KEY_SPACE_EXHAUSTED`; DB ứng viên được giữ để kiểm tra. Cần tăng số branch/repository phù hợp trong baseline/profile hoặc giảm mục tiêu bảng này. Không lặp lại repository trong cùng branch để đạt tổng record.

Validate/Activate kiểm tra trùng bộ ba và trả `SAMPLE_DUPLICATE_REPOSITORY_IN_BRANCH` nếu có. Dữ liệu trùng sẵn trong baseline cần được sửa ở nguồn; tool không tự xóa hoặc gộp vì có thể còn tag và các liên kết phụ thuộc.

## Các bước trên môi trường đang dùng

1. Cập nhật backend và đồng bộ bốn helper `host_runner.py`, `sample_runner.py`, `sample_profile.py`, `source_model.py` trên Linux theo [hướng dẫn helper](contrack-sampling-relations-vi.md). Protocol vẫn là 6, fingerprint xác nhận cùng nội dung helper.
2. Với dataset cũ có file NULL hoặc repository trùng: chọn lại baseline sạch phù hợp version. Không dùng dataset lỗi làm nguồn cho lượt nhân dữ liệu tiếp theo.
3. Đăng ký file mẫu thật qua ConTrack client trong project/branch/repository của DB nguồn đang chạy. Mở file để kiểm tra đường dẫn và quyền truy cập. Nếu nguồn đã có seed hợp lệ thì dùng seed đó.
4. Chạy **Preview mới → Build → Validate → Activate** trên cùng môi trường; giữ nguyên source DB/WAR/JDBC trong chuỗi thao tác. Có thể giữ profile ZIP cũ nếu cùng schema. Không tái sử dụng Preview trước khi cập nhật helper.
5. Sau Activate, đăng nhập client, kiểm tra danh sách repository trong branch và mở file sample. Dữ liệu volume có thể tái sử dụng cùng file seed; ZIP chỉ có số lượng, không có danh sách hay nội dung file khách hàng.

Kiểm tra tự động dùng PostgreSQL nhúng, bao gồm giữ đường dẫn seed, giữ record gốc, không trùng repository khi sinh thêm, chặn khi hết cặp, phát hiện dữ liệu bị đổi thành NULL hoặc chèn repository trùng sau Build. Chưa thay đổi DB hay repository trên Linux thật.
