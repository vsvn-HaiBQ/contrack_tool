# Tái tạo ConTrack từ PostgreSQL dump đã masking

Đây là luồng riêng tại **Operations → ConTrack → Từ DB đã masking**. Luồng collection ZIP / sinh DB sample giữ nguyên.

## Đầu vào và phạm vi

- Nhận PostgreSQL **custom archive** (`pg_dump -Fc`), có schema và data. Kiểm tra magic `PGDMP` và archive TOC; không chỉ dựa vào đuôi `.dump`.
- Không nhận H2, SQL text, data-only hoặc schema-only trong bản này. Không thực hiện masking thêm và không tự xác nhận mức độ ẩn danh của dump.
- Restore toàn bộ DB. Lựa chọn project/branch chỉ giới hạn phần repository cần chuẩn bị; không xóa dữ liệu project/branch khác.
- Chỉ tạo repository nguồn có loại **Subversion**. Git/cloud hoặc loại thiếu thông tin trong phạm vi chọn được báo lỗi, không tự đổi sang SVN.
- Tạo file mẫu hợp lệ: XLSX, DOCX, TXT, CSV, Markdown, JSON, XML, HTML, PDF. PDF demo dùng chữ ASCII. Không dựng lịch sử SVN gốc hoặc nội dung tài liệu khách hàng.
- File không có đường dẫn, không có template phù hợp, va chạm đường dẫn Windows/Unicode hoặc mapping branch/repository không duy nhất sẽ chặn bước tạo.
- Một file vật lý có thể chứa nhiều product; không tạo file theo từng tree/product, không xóa các phiên bản tree theo tag và không đổi UUID nghiệp vụ.
- `product.xml`, parsing rule, element position và parsed hashes được giữ lại. **Mở được file không đồng nghĩa parse/nhảy tới element khớp nội dung demo.** Tool luôn hiển thị phần kiểm thử client là chưa xác nhận tự động.

## Quản trị viên cấu hình một lần trên Linux

Giữ `environment.yaml` đang dùng với `enabled: true`, `operation_mode: switch_version`, đúng root/mount và SSH runner. Không cần thay baseline, DB hay repository của luồng collection.

1. Cập nhật source trên Linux và rebuild backend/frontend bằng launcher hiện có. Host runner dùng Python chuẩn, cần toàn bộ các file trong `backend/app/modules/contrack_environments/` của cùng bản source; không copy riêng một helper. Fingerprint kiểm tra riêng cho luồng mới.
2. Cài Subversion trên host và chuẩn bị Docker image PostgreSQL. Ví dụ trên Ubuntu:

   ```bash
   sudo apt-get install subversion
   docker pull postgres:16
   mkdir -p /home/vsvndev/Contrack-Recreate/contrack-env/runtime/repositories/masked-dumps
   ```

3. **Gộp khóa `masked_dumps`** từ [masked-dumps.example.json](../deploy/contrack-environments/masked-dumps.example.json) vào `/home/vsvndev/Contrack-Recreate/config/host-switch.json` hiện có. Không thay cả file bằng đoạn cấu hình này.
4. Kiểm tra các giá trị:
   - `postgres_image` / `postgres_major`: image có sẵn trên host, PostgreSQL 16 hoặc 17, phù hợp phiên bản dump/pg_dump. Không dùng image major 18+ với layout volume của bản này.
   - `repositories_root`: thư mục riêng, nằm dưới root; không dùng catalog, server, runs, current hay thư mục database.
   - `public_url`: địa chỉ SVN mà **máy Windows chạy client** và Linux host đều truy cập được. Không dùng localhost/container name. Ví dụ `svn://10.166.136.7:3690`.
   - `max_files`: tối đa số bản ghi file trong phạm vi chọn, mặc định 10.000; tăng có kiểm soát khi cần.
   - `application_url`: tùy chọn, URL HTTP(S) công bố cho người dùng. Để trống nếu chỉ dùng client. HTTPS cần chứng chỉ/trust phù hợp; tool không tắt xác minh TLS.
   - `tree_files_query_mode`: để `unknown` nếu chưa đối chiếu query của WAR. Chỉ đặt `user_tag` hoặc `unfiltered` sau khi xác minh truy vấn thực tế. Với tag hợp lệ nhưng query chưa rõ, kế hoạch sẽ chặn thay vì xóa dữ liệu.
   - `svn_password_file`: tùy chọn, đường dẫn tuyệt đối tới file SVN `[users]` dành riêng cho demo. Mặc định repository cho phép đọc ẩn danh, không cho ghi. Nếu cần thao tác ghi từ client, quản trị viên cấu hình tài khoản demo ở đây; không tái sử dụng thông tin khách hàng.
   - `post_restore_sql_file`: tùy chọn, SQL tin cậy do quản trị viên quản lý, chạy duy nhất sau restore để vô hiệu hóa mail/webhook/job/integration hoặc chỉnh cấu hình demo. Không được lấy SQL từ form người dùng. SQL chỉ chạy trong DB tạm.
5. Cài service SVN từ [contrack-demo-svn.service.example](../deploy/contrack-environments/contrack-demo-svn.service.example), sửa User/Group/root theo host thực tế:

   ```bash
   sudo cp deploy/contrack-environments/contrack-demo-svn.service.example /etc/systemd/system/contrack-demo-svn.service
   sudo systemctl daemon-reload
   sudo systemctl enable --now contrack-demo-svn
   ```

   SVN service và SSH runner cần cùng quyền đọc/ghi repository. Cho phép máy client truy cập port 3690 trong mạng demo.

6. JDBC hiện có cần đủ URL, username và password để tool tạo file cấu hình kích hoạt. Với trường hợp hiện tại:

   ```json
   "jdbc": {
     "file": "runtime/server/conf/universal/application.properties",
     "format": "properties",
     "property": "hibernate.connection.url",
     "user_property": "hibernate.connection.username",
     "password_property": "hibernate.connection.password"
   }
   ```

   Ba key phải tồn tại đúng một lần. Nếu bỏ hai selector cuối, tool suy ra `.username` / `.password` từ URL key kết thúc `.url`. XML Resource cần thuộc tính `url`, `username`, `password`.

7. Chạy lại launcher đang dùng, mở tab mới và bấm **Kiểm tra lại cấu hình**. Luồng mới không yêu cầu đã Switch thành công trước đó, nhưng cần host/Tomcat/JDBC/PostgreSQL của Environment Manager được cấu hình hợp lệ.

Giới hạn upload backend mặc định 10 GiB; có thể thêm `masked_dump_max_bytes` trong `environment.yaml`. Nginx có location upload riêng giới hạn 11 GiB, timeout 1 giờ; nếu tăng backend trên mức này, cập nhật proxy tương ứng. FastAPI có thể spool multipart vào thư mục tạm, nên cần dung lượng cho file upload và bản lưu job. Dump không được nạp toàn bộ vào RAM.

## Người dùng thao tác

1. **Nhập DB:** đặt tên, chọn `.dump`, bấm **Đọc và phân tích**. Upload và restore có log/trạng thái riêng; lỗi được giữ trên màn hình.
2. **Kế hoạch:** chọn project, branch (tối đa 20) và WAR tương thích. Bấm **Xem kế hoạch tái tạo**. Nếu không cấu hình truy vấn schema, người dùng phải chọn WAR đúng phiên bản; tool không đoán phiên bản từ export format.
3. Xem số file vật lý, mapping, timestamp cần bổ sung, lỗi và giới hạn. Khi kế hoạch hợp lệ, bấm **Tạo môi trường**. Không có nút Apply destination riêng.
4. Tool tạo SVN, file demo và cập nhật **DB tạm**: URI demo, revision SVN thực tế, `base_revision`, missing/invalid `file.created_at` trong scope. Timestamp hợp lệ giữ nguyên; không lấy `tree.created_at` thay thế. Các URL repository ngoài scope chuyển sang `unprepared.invalid` để không liên hệ repository khách hàng.
5. Khi **Sẵn sàng**, bấm **Kích hoạt môi trường**. Tool sao lưu JDBC/WAR/exploded/parallel deployment và trạng thái trước, dừng Tomcat, chuyển DB/repository/WAR rồi kiểm tra HTTP và kết nối DB.
6. Mở ConTrack client bằng tài khoản còn dùng được trong DB masking; thử đăng nhập, mở/refresh project, mở file. Nếu muốn parse/nhảy tới element, cần kiểm thử thêm với nội dung template và parsing rule tương ứng. Dùng working copy mới cho repository demo.
7. **Quay lại môi trường trước** khôi phục JDBC/WAR và trạng thái trước activation. Chỉ cho rollback nếu môi trường này còn đang active và các file triển khai chưa bị thay ngoài luồng.

## Cách lưu và cách ly

- Mỗi dump có PostgreSQL container, internal Docker network và named volume riêng (`ct-md-<id>`). PostgreSQL chỉ publish vào loopback host, cổng ngẫu nhiên. Không mount host/customer directories hoặc Docker socket vào container PostgreSQL.
- Giới hạn container: 2 GiB RAM, 2 CPU, 512 PID; root filesystem read-only, `/tmp` và `/var/run/postgresql` là tmpfs. Không restore vào DB của tool hoặc `pg16` hiện có.
- Mật khẩu ngẫu nhiên lưu riêng trong file quyền 600; không trả qua API/log/argv. JDBC dùng tài khoản demo không có quyền superuser. Dump owner/ACL/tablespace không áp dụng từ khách hàng.
- SQL trong dump có thể được thực thi trong quá trình restore, vì vậy cần giữ container cách ly; masking không biến dump thành dữ liệu chỉ đọc. Container PostgreSQL không có đường ra mạng ngoài. Cấu hình integration của ứng dụng vẫn cần quản trị viên vô hiệu hóa trước khi kích hoạt.
- Job, archive, plan, log và backup ở `runs/masked-dumps/<id>/`; repository ở `runtime/repositories/masked-dumps/<environment-id>/repo-…`. Không ghi vào URL repository nguồn.
- Môi trường và lịch sử được đọc lại từ managed root sau rebuild. Bảng hiển thị 5 môi trường/trang, thời gian tạo/build và kết quả kiểm tra gần nhất. Khi tắt manager hoặc cấu hình host lỗi, không xóa dữ liệu lịch sử đã lưu.
- Lỗi trước kích hoạt không đổi Tomcat đang chạy. Lỗi kích hoạt thử khôi phục deployment cũ. Nếu rollback thất bại, trạng thái `UNKNOWN`/`UNCERTAIN` chặn thao tác tiếp theo.
- Tài nguyên của job lỗi được giữ để điều tra; bản này chưa tự xóa container/volume/repository/dump hoặc cung cấp nút xóa. Quản trị viên quản lý dung lượng và retention theo ID, không chạy prune toàn hệ thống.
- Thử lại bước tạo hỗ trợ lỗi dịch vụ/quyền tạm thời tại đúng kế hoạch và URL đã chọn. Nếu đổi DB, phạm vi, cấu trúc repository hoặc URL sau khi đã bắt đầu tạo, nhập dump thành môi trường mới; tool không ghi đè lịch sử SVN cũ để ép khớp kế hoạch khác. Giữ tài nguyên của môi trường đang active và deployment cần rollback khi dọn dung lượng.

## Kiểm chứng

Test tự động kiểm tra archive/giới hạn upload, phân quyền, mapping, định dạng file, SVN thật, scope/tag/timestamp, vòng đời job, kích hoạt và khôi phục. Test PostgreSQL tích hợp có thể bật bằng `CT_MASKED_PG_BIN` trỏ tới thư mục chứa `initdb`, `postgres`, `pg_ctl`, `psql`, `pg_dump`, `pg_restore`; test khởi tạo cluster tạm riêng, không dùng DB đang chạy. Docker/Tomcat thật và ConTrack Windows client cần kiểm chứng thêm trên môi trường Linux demo.
