# Xử lý diversion_situation mất project trong bản sample

Xử lý mất project hiện đã mở rộng sang các bảng project khác và hỗ trợ thứ tự khóa ngoại vật lý. Xem [chính sách baseline hiện tại](contrack-baseline-cleanup-vi.md); tài liệu dưới mô tả trường hợp ban đầu với 17 dòng diversion.

Người vận hành xác nhận DB nguồn có **17 dòng `diversion_situation`** không tìm thấy `project`, và chọn loại các dòng mồ côi khỏi **DB sample mới**, giữ nguyên DB nguồn.

Đối chiếu `DiversionSituationService.save()` trong source ConTrack 5.2.0, 5.2.1 và 5.2.2 cho thấy mỗi dòng được đăng ký qua product thật theo đủ khóa:

```text
diversion_situation(project_id, branch_uuid, product_uuid)
    → product(project_id, branch_uuid, product_uuid)
```

Do đó quan hệ project vẫn cần thiết. Bản sửa bổ sung quan hệ đầy đủ tới product; không bỏ kiểm tra và không tự gán project/product UUID tùy ý.

## Preview

- Đếm các dòng diversion có `project_id` không NULL nhưng không tồn tại trong `project` cùng schema.
- Tính `Existing` từ các dòng nền hợp lệ sau khi dự kiến loại dòng mồ côi. Bảng Preview hiển thị số dòng bị loại và cảnh báo giữ nguyên nguồn.
- Tính `Additional` để đạt tổng mục tiêu trong ZIP, dùng các product hợp lệ. Ví dụ nguồn có 17 dòng mồ côi, không có dòng hợp lệ, mục tiêu 17 thì kế hoạch là loại 17 dòng mồ côi trong clone và tạo 17 dòng hợp lệ.
- Kiểm tra các liên kết nền còn lại ngay tại Preview để không đợi đến cuối Build mới phát hiện dữ liệu nguồn sai. Các lỗi khác vẫn chặn Build.

## Build, Validate và Activate

1. Giữ bản dump nguồn `runs/data-samples/<build-id>/source.dump` và restore sang DB mới `ct_ds_*` như luồng hiện có.
2. Chỉ trên DB clone, xóa các dòng `diversion_situation` mất project đã được kiểm tra. Không sửa DB nguồn và không tự tạo project thay thế.
3. Kiểm tra lại liên kết nền còn giữ, rồi sinh các bộ khóa product chưa có trong diversion. Không lặp một bộ khóa để đủ số lượng; hết product hợp lệ sẽ dừng với `SAMPLE_KEY_SPACE_EXHAUSTED`.
4. Lưu số dòng loại tại `dataset.json → baseline_cleanup` và trong log bước `baseline_cleanup`. Preview giữ số nguồn ban đầu tại `source_existing`, số loại tại `baseline_excluded`.
5. Validate/Activate vẫn kiểm tra đầy đủ project, branch và product. Không bỏ qua dòng mồ côi xuất hiện lại sau Build.

Trường hợp ban đầu áp dụng cho `diversion_situation` không được protected. Chính sách hiện tại cho phép thêm các bảng project đủ điều kiện, xử lý bảng con trước bảng cha và vẫn chặn phụ thuộc ngoài phạm vi, trigger, partition, RLS hoặc chu trình FK. Chi tiết ở tài liệu baseline hiện tại phía trên.

## Cập nhật trên Linux

Cập nhật backend/frontend, đồng bộ bốn helper `host_runner.py`, `sample_runner.py`, `sample_profile.py`, `source_model.py`, rồi chạy **Preview mới → Build → Validate → Activate** trong cùng môi trường nguồn. Protocol vẫn là 6, fingerprint phát hiện helper cũ. Không cần sửa baseline hoặc import lại ZIP chỉ để xử lý 17 dòng mất project này.

Dataset đã Build trước bản sửa được giữ nguyên; cần Build mới để có bản clone đã xử lý. Không chạy lệnh DELETE trên DB nguồn. Các thông tin copy/revision và nội dung file repository vẫn cần seed/rule phù hợp nếu thử đầy đủ nghiệp vụ copy trên client.

Kiểm tra tự động dùng metadata giả lập và PostgreSQL nhúng: 17 dòng gốc được giữ nguyên, 17 dòng mồ côi bị loại chỉ ở bản sample, sinh bù bằng product hợp lệ, giữ dump nguồn, Preview chỉ đọc, chặn ghi vào DB nguồn và chặn cleanup khi có phụ thuộc/trigger. Chưa thay đổi DB trên Linux thật.
