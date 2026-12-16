# Kiểm tra và làm sạch baseline trong bản sample

Theo lựa chọn loại dòng mồ côi khỏi sample và giữ nguyên nguồn, xử lý mất project được mở rộng từ `diversion_situation` sang các bảng thuộc project trong model ConTrack đang chọn, gồm `file`, `product`, `tree`, `individual_data_transfer`, `parsing_rule`, `product_status_transaction` khi đủ điều kiện.

## Dòng mất project

- Preview đếm dòng có `project_id` không NULL nhưng không tồn tại ở `project` cùng schema. Nhiều cảnh báo project/branch/repository có thể trỏ tới cùng một dòng; số loại tính theo dòng, không cộng số cảnh báo.
- Dòng mất project chỉ được loại khỏi DB sample clone `ct_ds_*`. DB nguồn và `source.dump` giữ nguyên. Preview hiển thị số loại, số nền hợp lệ còn giữ và số record cần sinh bù theo mục tiêu ZIP.
- Với khóa ngoại vật lý, xóa bảng con trước bảng cha, ví dụ `tree → product → file`. Không tắt FK, không dùng DELETE CASCADE và không gán lại ID cho project khác.
- Bảng được chọn phải thuộc model đi kèm, được phép sinh dữ liệu và không được protected. Bảng có trigger người dùng, partition hoặc RLS bị chặn.
- Các bảng con có FK vật lý chứa dòng mất project phải cùng được xử lý và FK phải bao gồm cặp `project_id → project_id`. Bảng con chỉ có dữ liệu project hợp lệ vẫn được giữ nguyên. Phụ thuộc ngoài phạm vi/protected có dòng liên quan, FK không cùng project hoặc chu trình khóa ngoại sẽ chặn xử lý trước khi xóa dữ liệu sample.
- Sau khi loại các dòng, bộ sinh đánh giá lại cấu trúc rỗng, mặc định/rule và quan hệ nullable. Các dòng `file` còn giữ nhưng thiếu đường dẫn tiếp tục nhận tên sample, không bỏ sót do đếm cả những dòng đã loại.
- `parsing_rule` và `individual_data_transfer` dùng đúng bộ khóa branch có sẵn trong project, không tạo branch UUID rời rạc chỉ để đạt số lượng.

Việc này xử lý dòng **mất project**, không tự động xóa mọi dòng có liên kết sai. Nếu project vẫn tồn tại nhưng branch/domain/repository thật bị thiếu, Preview vẫn báo liên kết để đối chiếu thay vì tự xóa hoặc gán ID khác.

## Hai quan hệ suy luận đã được điều chỉnh

Đã đối chiếu source 5.2.0, 5.2.1 và 5.2.2:

| Quan hệ | Cách xử lý |
|---|---|
| `tree.repository_uuid → repository_setting` | `TreeService.saveTree` cho phép repository rỗng. Chuỗi rỗng không cần bản ghi cha; UUID không rỗng vẫn phải khớp cả project. |
| `product_status_transaction.status_uuid → product_status` | Xóa status không viết lại transaction; `loadStatusNames` bỏ qua status không còn tồn tại. Đây là tra cứu tùy chọn cho các dòng được giữ, không phải FK bắt buộc suy ra từ JOIN. |

Chỉ điều chỉnh các **quan hệ sampling suy luận** nói trên. Nếu DB thật có FK vật lý tương ứng, kiểm tra FK đó được giữ nguyên. Không miễn kiểm tra project, branch, domain hay FK vật lý.

## Dùng bản sửa

1. Cập nhật backend và đồng bộ bốn helper `host_runner.py`, `sample_runner.py`, `sample_profile.py`, `source_model.py`. Protocol vẫn là 6; fingerprint phải khớp.
2. Giữ nguyên môi trường nguồn, chạy Preview mới. Đọc số dòng loại ở từng bảng và các lỗi còn lại, nếu có.
3. Build tạo bản sample mới, lưu báo cáo tại `dataset.json → baseline_cleanup` và log từng bảng/số dòng. Các dataset cũ không được sửa tại chỗ.
4. Validate rồi Activate trong cùng môi trường. Bộ kiểm tra vẫn phát hiện dòng mồ côi mới phát sinh sau Build.

Nếu loại toàn bộ seed nghiệp vụ của một bảng, cần seed/rule hợp lệ để tạo lại nội dung như XML parsing rule; số record trong ZIP không khôi phục được nội dung đó. Nếu không đủ bộ khóa cha hợp lệ để đạt mục tiêu, Build dừng và giữ DB ứng viên để kiểm tra.

Kiểm tra tự động dùng PostgreSQL nhúng với chuỗi FK thật giữa tree/product/file, giữ nguyên dữ liệu nguồn, giữ dòng hợp lệ, điền tên file còn thiếu và phân biệt tra cứu tùy chọn với FK vật lý. Chưa trực tiếp truy cập hoặc sửa DB Linux của người dùng.
