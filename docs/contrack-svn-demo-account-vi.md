# Tài khoản SVN demo cho ConTrack client

Luồng tái tạo từ masked dump tự tạo tài khoản SVN cho mỗi repo mới khi không cấu hình `svn_password_file` riêng:

| Trường | Mặc định |
| --- | --- |
| Username | `demo` |
| Password | `ConTrackDemo@2026!` |
| Quyền | Đọc và commit trên repository demo đó |

Đây là tài khoản SVN cho môi trường demo. Tài khoản đăng nhập ứng dụng ConTrack và HTTP/SVNAdmin vẫn dùng cấu hình riêng.

## Cách tool áp dụng

Repo mới và repo được thử lại Build sẽ nhận tài khoản nếu đang dùng cấu hình mặc định đọc ẩn danh của tool hoặc cấu hình demo do tool quản lý. Các file nằm trong `conf/` của chính repo:

- `contrack-demo.passwd`: username/password, quyền file 600.
- `contrack-demo.authz`: đọc chung và chỉ user demo được ghi, quyền file 600.
- `svnserve.conf`: dùng đường dẫn tương đối tới hai file trên.
- `contrack-demo-auth.json`: đánh dấu cấu hình do tool quản lý, không chứa mật khẩu.

Docker đã mount thư mục repo nên đọc được các file này mà không cần mount thêm thư mục secrets hay recreate container. Tool giữ đọc ẩn danh cho `svn info`/kiểm tra readiness; thao tác ghi yêu cầu tài khoản hợp lệ. Mật khẩu không được đưa vào plan, report, run.log hay tham số command của host runner.

Cấu hình authentication tùy chỉnh có sẵn được giữ nguyên. Nếu `svn_password_file` đã được quản trị viên cấu hình, tùy chọn đó được ưu tiên và tiếp tục dùng file tài khoản riêng; không tự thêm/reset user demo vào file này.

## Đổi giá trị mặc định

Trong `/home/vsvndev/Contrack-Recreate/config/host-switch.json`, có thể thêm khối sau **bên trong `masked_dumps`**, giữ các trường khác:

```json
"svn_demo_account": {
  "enabled": true,
  "username": "demo",
  "password": "ConTrackDemo@2026!"
}
```

Nếu không khai báo khối này, tool vẫn dùng giá trị mặc định trên. `svn_password_file` cần để trống khi dùng tài khoản demo do tool quản lý. Đặt `enabled: false` để quay về chế độ chỉ đọc ẩn danh khi tạo/thử lại repo đang dùng policy do tool quản lý.

## Triển khai code mới

Đồng bộ đầy đủ source, gồm backend/host helpers và `deploy/contrack-environments/apply-masked-svn-auth.py`. Trên Linux:

```bash
cd /home/vsvndev/contrack_tool
bash deploy/contrack-environments/start-version-switch.sh
```

Repo được tạo sau cập nhật sẽ có tài khoản tự động. Với repo đã tạo trước cập nhật, dùng lệnh dưới đây; không cần restore DB hoặc tạo lại repository.

## Áp dụng cho repository hiện tại

Chạy bằng user SSH runner sở hữu repo, hiện tại là `vsvndev`:

```bash
cd /home/vsvndev/contrack_tool
python3 deploy/contrack-environments/apply-masked-svn-auth.py \
  --host-config /home/vsvndev/Contrack-Recreate/config/host-switch.json \
  --repository-url 'svn://10.166.136.7:3690/masked-dumps/20261225T103019-115b558dab5c/repo-924db02e8077f056f52c'
```

Script kiểm tra URL, environment, plan, marker sở hữu repo và lấy các lock của tool. Nó chỉ sửa các file authentication thuộc repo đã chọn, giữ DB, UUID, revision, nội dung file và trạng thái môi trường. Cấu hình cũ được lưu trong `conf/.contrack-demo-auth-backups/` riêng tư trước khi thay đổi. Lệnh có thể chạy lại: cấu hình đã khớp sẽ trả `changed: false`.

Kết quả cần có `ok: true`, `username: demo`, `database_changed: false` và `repository_revision_changed: false`. Mật khẩu không xuất ra console; dùng giá trị mặc định hoặc giá trị bạn đã cấu hình.

Nếu repo dùng authentication riêng, script dừng để quản trị viên giữ/đối chiếu policy hiện có. Nếu tool báo bận, đợi job đang chạy kết thúc rồi thực hiện lại. Không cần Docker restart để thay đổi cấu hình repo có hiệu lực trên kết nối SVN mới.

## Sử dụng trong ConTrack client

Khi client yêu cầu SVN username/password, nhập tài khoản trên. Repo-browser có thể tiếp tục đọc ẩn danh; commit sẽ yêu cầu tài khoản.

Hoàn thành Build/Validate/Activate trước khi test commit. Commit thực sự thay đổi revision repository; kiểm tra lại snapshot Build cũ sau đó sẽ phát hiện repo đã thay đổi (`MASKED_REPOSITORY_CHANGED`), đúng với cơ chế kiểm tra nhất quán hiện tại. Việc cấp tài khoản tự nó không tạo revision mới.

Tham khảo: [SVN svnserve authentication](https://svnbook.red-bean.com/en/1.7/svn.serverconfig.svnserve.html), [SVN path-based authorization](https://svnbook.red-bean.com/en/1.7/svn.serverconfig.pathbasedauthz.html).
