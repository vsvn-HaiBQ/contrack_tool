# Tên file sample và repository không trùng trong branch

## `file.repository_path`

`repositoryPath` trong entity Java ánh xạ tới cột `repository_path`. Cột này nullable trong schema nên trước đây bảng rỗng có thể sinh thêm record với đường dẫn NULL. Khi nhân dữ liệu nền, bộ sinh cũng có thể chọn record seed đầu tiên có đường dẫn NULL.

Bản cập nhật cho phép dùng tên file sample một cấp, theo lựa chọn mới của người dùng:

- Các giá trị `repository_path` đã có được giữ nguyên. Với luồng seed, project, branch, repository và đường dẫn của file được giữ cùng ngữ cảnh.
- NULL, chuỗi rỗng hoặc chỉ gồm dấu cách được điền thành `sample_<hash>.dat`. Hash ổn định lấy từ `file_uuid`, nên tên không chứa `/` hoặc `\`. Tổng chiều dài tên mẫu là 43 ký tự.
- Việc điền các record nền chỉ chạy trên DB clone `ct_ds_*` trong bước Build. DB nguồn, WAR, ID, liên kết và các đường dẫn đã có được giữ nguyên. Record mới trong bảng rỗng cũng có tên mẫu, kể cả khi cột là NOT NULL.
- Preview chuyển thông báo thiếu đường dẫn thành cảnh báo có kế hoạch điền tên. Không cần sửa baseline chỉ để bỏ NULL. Bảng `file` được đánh dấu protected rõ ràng vẫn không bị cập nhật; cần bỏ bảo vệ hoặc cung cấp đường dẫn hợp lệ cho các dòng đó.
- Profile JSON vẫn có thể khai báo `constant`/`choice` chứa tên/đường dẫn cụ thể. Validate/Activate tiếp tục chặn nếu đường dẫn còn NULL/rỗng sau Build.
- Tên mẫu là nhãn dữ liệu, không tạo/copy nội dung file trong SVN/Git/Box. Khi cần client mở file thật, phải dùng đường dẫn tới file thật cùng quyền truy cập tương ứng.

## `branch_in_repository`

Cập nhật cho dữ liệu có phiên bản user/tag: quy tắc cấp tuple chưa dùng vẫn áp dụng cho dòng sample mới, nhưng không dùng bộ ba này để xóa/gộp các registration/version baseline. Với schema có `user_tag`, kiểm tra projection theo user/tag và báo ambiguity nếu nhiều tag cùng được chọn. Xem [audit tree-files và bằng chứng query](contrack-tree-files-integrity-vi.md).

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
2. Nếu dataset cũ chỉ thiếu `repository_path`, có thể dùng DB đó làm nguồn cho lượt Build mới; các giá trị thiếu sẽ được điền trên bản clone. Nếu có repository trùng, vẫn cần nguồn đã sửa hoặc baseline sạch; tool không tự gộp/xóa các dòng đó.
3. Không cần đăng ký file thật khi chỉ cần tên sample. Nếu muốn kiểm tra mở file thật, đăng ký file qua ConTrack client trong project/branch/repository của DB nguồn và xác nhận truy cập trước khi Build.
4. Chạy **Preview mới → Build → Validate → Activate** trên cùng môi trường; giữ nguyên source DB/WAR/JDBC trong chuỗi thao tác. Có thể giữ profile ZIP cũ nếu cùng schema. Không tái sử dụng Preview trước khi cập nhật helper.
5. Sau Activate, đăng nhập client và kiểm tra dữ liệu/repository trong branch. Chỉ thử mở file thật khi đã có file tương ứng; ZIP chỉ có số lượng, không có danh sách hay nội dung file khách hàng.

Kiểm tra tự động dùng PostgreSQL nhúng, bao gồm giữ đường dẫn đã có, điền tên một cấp cho NULL/rỗng trong clone, sinh tên khi bảng rỗng, không trùng repository khi sinh thêm, chặn khi hết cặp, phát hiện dữ liệu bị đổi thành NULL hoặc chèn repository trùng sau Build. Chưa thay đổi DB hay repository trên Linux thật.
