# Giữ Docker SVN 1.9.7, tạo repo tương thích từ host SVN 1.14

Hướng này tiếp tục dùng container `svn-server`, cổng 3690 và volume hiện có. Host vẫn dùng SVN 1.14.3. Tool tạo repository mới với `svnadmin create --compatible-version 1.9` để có FSFS format 7.

Với job đang lỗi `E160043` ở `repository_endpoint`, script quản trị đi kèm chuyển riêng repository bằng dump/load, giữ nguyên UUID, revision, file bytes và cấu hình repo. DB PostgreSQL, URL và kế hoạch giữ nguyên; sau đó có thể thử lại job cũ. Chỉ hỗ trợ lần Build thất bại mới nhất, trước khi mapping DB đã được áp dụng. Môi trường READY/ACTIVE và repo không khớp marker bị chặn.

## 1. Cập nhật source và giữ cấu hình SVN đang chạy

Cập nhật source mới lên `/home/vsvndev/contrack_tool`, gồm toàn bộ backend/host helpers và script mới. Trên Linux, bằng user `vsvndev`, kiểm tra:

```bash
cd /home/vsvndev/contrack_tool
ls -l deploy/contrack-environments/convert-masked-svn-19.py
svnadmin --version --quiet
docker exec svn-server svnserve --version --quiet
```

Với server đã cung cấp, hai phiên bản vẫn là 1.14.3 và 1.9.7. Không cần khởi động Compose SVN 1.14 riêng. Container hiện tại phải giữ:

- Port `3690:3690`.
- Volume host `.../contrack-env/runtime/repositories/masked-dumps` → container `/home/svn/masked-dumps`.
- Volume dữ liệu `./data:/home/svn` và các cấu hình HTTP/SVNAdmin hiện có.

## 2. Thêm tùy chọn tương thích vào host-switch.json

```bash
nano /home/vsvndev/Contrack-Recreate/config/host-switch.json
```

Trong khối `masked_dumps`, thêm đúng dòng sau, ví dụ ngay sau dòng `"enabled": true,` của khối đó:

```json
"svn_compatible_version": "1.9",
```

Giá trị phải là chuỗi có dấu nháy. Giữ nguyên các trường khác, đặc biệt:

| Trường | Giá trị đang dùng |
| --- | --- |
| `root` của host config | `/home/vsvndev/Contrack-Recreate/contrack-env` |
| `masked_dumps.repositories_root` | `runtime/repositories/masked-dumps` |
| `masked_dumps.public_url` | `svn://10.166.136.7:3690/masked-dumps` |

Ctrl+O → Enter để lưu, Ctrl+X để thoát. Kiểm tra JSON, không in nội dung cấu hình:

```bash
python3 -m json.tool /home/vsvndev/Contrack-Recreate/config/host-switch.json > /dev/null
```

Không có output/lỗi nghĩa là cú pháp hợp lệ. Tùy chọn này chỉ ảnh hưởng lần tạo repo mới; repo format 8 hiện có cần bước chuyển riêng bên dưới.

## 3. Cập nhật backend và host helpers bằng launcher hiện có

```bash
cd /home/vsvndev/contrack_tool
bash deploy/contrack-environments/start-version-switch.sh
```

Launcher đọc lại đường dẫn triển khai đã lưu và rebuild backend/frontend. Bộ helper host và backend phải cùng bản source. Việc này không switch WAR, không restore lại DB và không tạo SVN server khác.

## 4. Chuyển repo của job đang lỗi sang format 7

Chạy bằng `vsvndev`, cùng user sở hữu repo do SSH runner tạo; không chạy script bằng user root khác owner. Không khởi chạy job khác trong lúc chuyển; script tự lấy cả orchestration lock và host lock của tool.

Theo lỗi người dùng đã gửi, prepare job ID là `20261225T090133-feab1e58346d`. Nếu giao diện có lần lỗi mới hơn, thay `--job-id` bằng ID lần Build thất bại mới nhất:

```bash
cd /home/vsvndev/contrack_tool
python3 deploy/contrack-environments/convert-masked-svn-19.py \
  --host-config /home/vsvndev/Contrack-Recreate/config/host-switch.json \
  --job-id 20261225T090133-feab1e58346d
```

Đây là **ID lần chạy Tạo môi trường** trong log, không phải environment ID hoặc plan ID. Script tự đọc các ID còn lại và danh sách repo đã chọn từ trạng thái/kế hoạch đã lưu, tránh chọn nhầm repo.

Script thực hiện:

1. Kiểm tra job thất bại đúng lỗi format, chưa mapping DB và marker repo khớp kế hoạch.
2. Dump repository bằng SVN host hiện tại, tạo repo tạm `--compatible-version 1.9`, rồi load với `--force-uuid`.
3. Giữ `conf/`, `hooks/`; kiểm tra format 7, UUID, revision, cây thư mục, checksum file theo kế hoạch và `svnadmin verify`.
4. Đặt repo tương thích về đúng đường dẫn cũ. Repo gốc, dump và nhật ký chuyển được giữ riêng, ngoài vùng SVN đang công bố.

Kết quả thành công có `"ok": true`, mỗi repo đã tồn tại có `"status": "CONVERTED_TO_FORMAT_7"` hoặc `"ALREADY_FORMAT_7"`, cùng `"database_changed": false`. Trường `url` trả đúng URL từ kế hoạch để copy vào lệnh kiểm tra ở bước 5.

Nếu kế hoạch có nhiều repo, Build có thể đã dừng tại endpoint của repo đầu tiên nên các repo phía sau chưa được tạo. Script báo `NOT_CREATED_YET` / `CREATE_ON_RETRY` khi cả thư mục và marker của repo đó đều chưa tồn tại; đây là trạng thái chờ, không phải lỗi. Script chỉ chuyển repo đã có, còn tool sẽ tạo các repo còn lại theo format 7 khi bấm Thử lại. Không chạy `svn info` cho các repo `NOT_CREATED_YET` trước khi Build tiếp tục.

Nếu có marker nhưng thiếu thư mục repo, hoặc không tìm thấy bất kỳ repo nào của kế hoạch, script vẫn dừng và in đường dẫn cần kiểm tra để phân biệt cấu hình storage sai hoặc lần chuyển bị gián đoạn. Không tự tạo repo rỗng để che trường hợp này.

Backup nằm dưới `contrack-env/runs/masked-dumps/svn-compat19-backups/`. Mỗi lần chuyển có `conversion.json`, repository gốc, file dump và log riêng. Giữ backup cho đến khi client đã kiểm tra thành công; không gửi dump/raw log lên chat. Script yêu cầu vùng repo và backup cùng filesystem để thay thư mục bằng rename. Nếu bị ngắt cứng lúc `SWAPPING`, quản trị viên đối chiếu journal và khôi phục repo gốc về `source` nếu đường dẫn source đang trống trước khi thử lại tool. Lỗi rename thông thường được script thử khôi phục tự động.

Nếu script báo `STOPPED`, dừng ở đây và xử lý đúng thông báo; không xóa marker/plan hoặc sửa `db/format`. Nếu đã có mapping hoặc môi trường đang active, script chủ động không áp dụng luồng chuyển này.

## 5. Kiểm tra truy cập SVN

Lấy URL đầy đủ trong kế hoạch và chạy trên Linux. Giữ nguyên URL đó, ví dụ thay hai phần `<...>` bằng tên thật:

```bash
svn info --non-interactive 'svn://10.166.136.7:3690/masked-dumps/<environment-id>/<repository-key>'
```

Kết quả cần có Repository UUID và Revision; lỗi E160043 phải hết. Container vẫn báo SVN 1.9.7 là đúng, vì repository đã chuyển về định dạng mà reader đó hỗ trợ.

## 6. Tiếp tục trên giao diện

Bấm **Kiểm tra lại cấu hình**, sau đó chọn môi trường/job đang lỗi và bấm **Thử lại tạo môi trường**. Không tạo kế hoạch khác, không đổi URL và không upload lại dump cho trường hợp đủ điều kiện chuyển này. Khi Build thành READY, bấm **Kích hoạt môi trường**, rồi kiểm tra client mở/refresh project và mở file demo.

Các môi trường được tạo sau khi bật `svn_compatible_version: "1.9"` sẽ tạo repo format 7 ngay từ đầu, không cần script chuyển đổi.

Repo mới mặc định có user SVN `demo` / password `ConTrackDemo@2026!` để ConTrack client đăng nhập và commit. Việc chuyển format giữ nguyên toàn bộ `conf/`; với repo cũ chỉ đọc ẩn danh, áp dụng [lệnh cấp tài khoản demo](contrack-svn-demo-account-vi.md) cho repo hiện tại, không cần tạo lại DB/repo.
