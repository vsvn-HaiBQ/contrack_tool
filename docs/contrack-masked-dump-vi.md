# Tái tạo ConTrack từ PostgreSQL dump đã masking

Đây là luồng riêng tại **ConTrack Rebuild → Từ DB đã masking**. Luồng collection ZIP / sinh DB sample giữ nguyên.

## Đầu vào và phạm vi

- Nhận PostgreSQL **custom archive** (`pg_dump -Fc`), có schema và data. Kiểm tra magic `PGDMP` và archive TOC; không chỉ dựa vào đuôi `.dump`.
- Không nhận H2, SQL text, data-only hoặc schema-only trong bản này. Không thực hiện masking thêm và không tự xác nhận mức độ ẩn danh của dump.
- Restore toàn bộ DB. Lựa chọn project/branch chỉ giới hạn phần repository cần chuẩn bị; không xóa dữ liệu project/branch khác.
- Mặc định giữ loại nguồn và chỉ tạo **Subversion**. Với nguồn **GitHub**, người dùng có thể chọn rõ **GitHub → SVN demo trong DB tạm** ở bước kế hoạch. Git/GitLab/BitBucket hoặc loại thiếu thông tin vẫn bị chặn; không tự chuyển đổi.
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
   - `svn_compatible_version`: tùy chọn, đặt chuỗi `"1.9"` để host SVN mới tạo repo theo FSFS format 7 cho Docker SVN 1.9.7. Bỏ trống để giữ định dạng mặc định của host. Repo cũ không tự chuyển khi bật tùy chọn này.
   - `max_files`: tối đa số bản ghi file trong phạm vi chọn, mặc định 10.000; tăng có kiểm soát khi cần.
   - `application_url`: tùy chọn, URL HTTP(S) công bố cho người dùng. Để trống nếu chỉ dùng client. HTTPS cần chứng chỉ/trust phù hợp; tool không tắt xác minh TLS.
   - `tree_files_query_mode`: để `unknown` nếu chưa đối chiếu query của WAR. Chỉ đặt `user_tag` hoặc `unfiltered` sau khi xác minh truy vấn thực tế. Với tag hợp lệ nhưng query chưa rõ, kế hoạch sẽ chặn thay vì xóa dữ liệu.
   - `svn_demo_account`: mặc định bật, tạo user `demo` / password `ConTrackDemo@2026!` cho đọc/commit trên repo demo; có thể đổi username/password hoặc đặt `enabled: false`. File tài khoản nằm trong `conf/` của repo, dùng đường dẫn tương đối để Docker đọc được qua volume hiện có. Xem [hướng dẫn tài khoản SVN demo](contrack-svn-demo-account-vi.md).
   - `svn_password_file`: tùy chọn ưu tiên cho quản trị viên dùng file `[users]` riêng. Khi khai báo trường này, tool giữ cơ chế tài khoản ngoài thay vì tự tạo user demo; cần mount file cùng đường dẫn tuyệt đối vào container SVN và cấp quyền đọc phù hợp.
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
2. **Kế hoạch:** chọn project, branch (tối đa 20), WAR tương thích và cách tái tạo repository. Nếu nguồn là GitHub và dùng hạ tầng SVN demo, chọn **GitHub → SVN demo trong DB tạm**. Bấm **Xem kế hoạch tái tạo**. Nếu không cấu hình truy vấn schema, người dùng phải chọn WAR đúng phiên bản; tool không đoán phiên bản từ export format.
3. Xem số file vật lý, mapping, timestamp cần bổ sung, lỗi và giới hạn. Khi kế hoạch hợp lệ, bấm **Tạo môi trường**. Không có nút Apply destination riêng.
4. Tool tạo SVN, file demo và cập nhật **DB tạm**: URI demo, revision SVN thực tế, `base_revision`, missing/invalid `file.created_at` trong scope. Timestamp hợp lệ giữ nguyên; không lấy `tree.created_at` thay thế. Các URL repository ngoài scope chuyển sang `unprepared.invalid` để không liên hệ repository khách hàng.
5. Khi **Sẵn sàng**, bấm **Kích hoạt môi trường**. Tool sao lưu JDBC/WAR/exploded/parallel deployment và trạng thái trước, dừng Tomcat, chuyển DB/repository/WAR rồi kiểm tra HTTP và kết nối DB.
6. Mở ConTrack client bằng tài khoản còn dùng được trong DB masking; thử đăng nhập, mở/refresh project, mở file. Nếu muốn parse/nhảy tới element, cần kiểm thử thêm với nội dung template và parsing rule tương ứng. Dùng working copy mới cho repository demo.
7. **Quay lại môi trường trước** khôi phục JDBC/WAR và trạng thái trước activation. Chỉ cho rollback nếu môi trường này còn đang active và các file triển khai chưa bị thay ngoài luồng. Nếu rollback lỗi sau khi bắt đầu khôi phục, môi trường chung chuyển `UNKNOWN` và cả hai tab chặn kích hoạt/switch tiếp cho đến khi kiểm tra deployment và backup. Để chuyển trực tiếp sang baseline của Collection, cấu hình [JDBC riêng của Collection](contrack-version-switch.md#chuyển-từ-masked-db-về-collection).

## Cách lưu và cách ly

- Mỗi dump có PostgreSQL container, internal Docker network và named volume riêng (`ct-md-<id>`). Tomcat chạy trên chính Linux Docker host kết nối tới IPv4 của container trên bridge nội bộ, cổng 5432. Không phụ thuộc cổng publish từ mạng `--internal`, không mount host/customer directories hoặc Docker socket vào container PostgreSQL.
- Địa chỉ container được đọc lại và kiểm tra đúng container/network/subnet khi chuẩn bị và Validate/Activate. Docker Desktop, rootless Docker hoặc bridge gateway mode `isolated` không thuộc topology host Tomcat được hỗ trợ ở bản này. Sau thay đổi/hủy tạo lại network/container ngoài tool cần kiểm tra và kích hoạt lại đúng cặp môi trường.
- Giới hạn container: 2 GiB RAM, 2 CPU, 512 PID; root filesystem read-only, `/tmp` và `/var/run/postgresql` là tmpfs. Không restore vào DB của tool hoặc `pg16` hiện có.
- Mật khẩu ngẫu nhiên lưu riêng trong file quyền 600; không trả qua API/log/argv. JDBC dùng tài khoản demo không có quyền superuser. Dump owner/ACL/tablespace không áp dụng từ khách hàng.
- SQL trong dump có thể được thực thi trong quá trình restore, vì vậy cần giữ container cách ly; masking không biến dump thành dữ liệu chỉ đọc. Container PostgreSQL không có đường ra mạng ngoài. Cấu hình integration của ứng dụng vẫn cần quản trị viên vô hiệu hóa trước khi kích hoạt.
- Job, archive, plan, log và backup ở `runs/masked-dumps/<id>/`; repository ở `runtime/repositories/masked-dumps/<environment-id>/repo-…`. Không ghi vào URL repository nguồn.
- Môi trường và lịch sử được đọc lại từ managed root sau rebuild. Bảng hiển thị 5 môi trường/trang, thời gian tạo/build và kết quả kiểm tra gần nhất. Khi tắt manager hoặc cấu hình host lỗi, không xóa dữ liệu lịch sử đã lưu.
- Lỗi trước kích hoạt không đổi Tomcat đang chạy. Lỗi kích hoạt thử khôi phục deployment cũ. Nếu rollback thất bại, trạng thái `UNKNOWN`/`UNCERTAIN` chặn thao tác tiếp theo.
- Tài nguyên của job lỗi được giữ để điều tra; bản này chưa tự xóa container/volume/repository/dump hoặc cung cấp nút xóa. Quản trị viên quản lý dung lượng và retention theo ID, không chạy prune toàn hệ thống.
- Thử lại bước tạo hỗ trợ lỗi dịch vụ/quyền tạm thời tại đúng kế hoạch và URL đã chọn. Nếu đổi DB, phạm vi, cấu trúc repository hoặc URL sau khi đã bắt đầu tạo, nhập dump thành môi trường mới; tool không ghi đè lịch sử SVN cũ để ép khớp kế hoạch khác. Giữ tài nguyên của môi trường đang active và deployment cần rollback khi dọn dung lượng.

## Chuyển GitHub sang SVN demo

Không cần thêm cấu hình vào `host-switch.json`; dùng `public_url` và SVN service demo hiện có. Sau khi cập nhật đồng bộ backend, frontend và host helpers rồi chạy lại launcher, mở môi trường đang bị chặn bởi `Unsupported repository type ... GitHub`, chọn chế độ chuyển đổi và xem lại kế hoạch. **Không cần upload lại dump nếu môi trường chưa bắt đầu Tạo môi trường.** Đổi chế độ hoặc phạm vi cần xem lại kế hoạch trước khi tạo.

Kế hoạch hiển thị loại nguồn → đích, URL mới và mapping từng branch/ref:

| GitHub nguồn | SVN demo |
| --- | --- |
| `main` hoặc `refs/heads/main` | `branches/main` |
| `refs/heads/feature/demo` | `branches/feature/demo` |
| `refs/tags/v1` hoặc ref được đánh dấu `is_branch_tag=true` | `tags/v1` |

Chỉ khi bấm **Tạo môi trường**, tool mới đổi `repository_setting.repository` thành `Subversion`, URL sang repository demo, đường dẫn branch sang mapping đã xem và `base_revision`/`file.revision` sang revision SVN thực tế. `file.hash_commit` được làm rỗng. Cờ Git `is_branch_tag` được tắt cho binding đã chuyển; binding vốn là tag được giữ ý định chỉ đọc bằng `is_direct_push_prohibition` nếu schema có cột này. Không đoán ref bị thiếu hoặc bỏ qua đường dẫn không hợp lệ.

Thao tác chỉ chạy trong DB tạm đã restore. Giữ nguyên UUID project/branch/repository/file/product/element/trace, XML/hashes đã parse và các bản ghi `tag`, `user_tag`, tree snapshot. Lịch sử Git và thao tác chuyển tag/commit cũ không được tái tạo trong SVN. Loại repo được khai báo ở cấp project/repository nên các branch khác cùng repo cũng thấy loại mới, nhưng chỉ branch được chọn có file demo. Những branch chưa chuẩn bị không dùng để kiểm thử.

Khi kích hoạt, dùng **working copy mới trên client** cho repository đã chuyển; không tái sử dụng thư mục checkout Git cũ. Tool không tự xóa thư mục client. Kiểm tra mở/refresh project và mở file demo; tương thích parse/nhảy element vẫn cần kiểm thử vì nội dung gốc không có trong dump.

## Kiểm chứng

Test tự động kiểm tra archive/giới hạn upload, phân quyền, mapping, định dạng file, SVN thật, scope/tag/timestamp, vòng đời job, kích hoạt và khôi phục. Test PostgreSQL tích hợp có thể bật bằng `CT_MASKED_PG_BIN` trỏ tới thư mục chứa `initdb`, `postgres`, `pg_ctl`, `psql`, `pg_dump`, `pg_restore`; test khởi tạo cluster tạm riêng, không dùng DB đang chạy. Docker/Tomcat thật và ConTrack Windows client cần kiểm chứng thêm trên môi trường Linux demo.

## Lỗi khi tạo repository SVN

`MASKED_SVN_OPERATION_FAILED` ở các bản cũ chỉ có nghĩa một lệnh SVN trả lỗi: code bỏ stderr nên không phân biệt được lỗi tạo repo, import file trên host hay truy cập `public_url`. Không thể kết luận dịch vụ chưa chạy chỉ dựa vào mã này.

Bản mới ghi rõ các bước `repository_create`, `repository_revision`, `repository_import`, `repository_local_info`, `repository_endpoint`, `repository_verify_files`. Khi lỗi, giao diện hiển thị thao tác (`svnadmin create`, `svn import`, `svn info`...), truy cập local hay qua URL, mã SVN và nhóm lỗi:

| Mã lỗi | Kiểm tra |
| --- | --- |
| `MASKED_SVN_CONNECTION_REFUSED` | Dịch vụ svnserve, địa chỉ lắng nghe, port và firewall |
| `MASKED_SVN_NAME_RESOLUTION_FAILED` | Hostname trong `public_url` và DNS trên Linux host |
| `MASKED_SVN_CONNECTION_TIMEOUT` | Địa chỉ, định tuyến và firewall |
| `MASKED_SVN_AUTHENTICATION_FAILED` | Quyền đọc anonymous hoặc tài khoản demo trong cấu hình SVN |
| `MASKED_SVN_PERMISSION_DENIED` | Quyền thư mục/file cho cả SSH runner user và SVN service user, kể cả thư mục cha |
| `MASKED_SVN_STORAGE_FULL` | Dung lượng, inode và quota của filesystem chứa repo |
| `MASKED_SVN_FORMAT_UNSUPPORTED` / `E160043` | SVN reader không hỗ trợ định dạng filesystem của repo; đối chiếu `svnadmin` trên host và `svnserve` trong Docker |
| `MASKED_SVN_REPOSITORY_UNAVAILABLE`, `MASKED_SVN_PATH_NOT_FOUND` | `svnserve --root`, URL đầy đủ và đường dẫn/file tại bước lỗi |
| `MASKED_SVN_OPERATION_FAILED` | Quản trị viên đọc log riêng nếu lỗi chưa được phân loại |

Chạy các kiểm tra chỉ đọc sau trên **Linux host**, bằng user SSH runner (hiện tại là `vsvndev`):

```bash
command -v svn svnadmin svnlook
systemctl status contrack-demo-svn --no-pager
systemctl show contrack-demo-svn -p User -p Group -p ExecStart
ss -ltnp 'sport = :3690'
```

Nếu chưa cài service, thực hiện bước cấu hình SVN ở phần quản trị viên bên trên. Nếu đã có SVN service khác dùng port 3690, kiểm tra service đó và root đang phục vụ trước khi thay đổi; không khởi chạy thêm một svnserve tranh cùng port.

Sau đó lấy **URL đầy đủ của repository trong kế hoạch**, thay `<environment-id>` và `<repository-key>` bằng giá trị thật, ví dụ:

```bash
svn info --non-interactive 'svn://10.166.136.7:3690/<environment-id>/<repository-key>'
svnlook uuid '/home/vsvndev/Contrack-Recreate/contrack-env/runtime/repositories/masked-dumps/<environment-id>/<repository-key>'
```

`public_url` là URL gốc, không phải bản thân một SVN repository. Với `--root=.../runtime/repositories/masked-dumps`, URL đầy đủ là `svn://10.166.136.7:3690/<environment-id>/<repository-key>`. Nếu service đang dùng `--root=.../runtime/repositories`, URL gốc tương ứng phải thêm `/masked-dumps`. Lệnh `svn info` chỉ vào URL gốc có thể báo không tìm thấy repo dù svnserve vẫn chạy. Tool đối chiếu UUID local và remote để tránh dùng nhầm repository.

Chẩn đoán đã lọc được lưu trong job tạo tại `runs/masked-dumps/<prepare-job-id>/svn-diagnostic.json`; tối đa 64 KiB stderr cuối được giữ riêng tại `svn.stderr.log`, quyền 600. API và `run.log` không trả raw stderr vì có thể chứa tên đường dẫn hoặc thông tin đăng nhập. Không gửi toàn bộ log riêng lên chat.

Sau khi cập nhật đồng bộ source/backend/frontend/host helpers và chạy lại launcher, có thể bấm **Thử lại tạo môi trường** để lấy chẩn đoán mới. Khi chỉ sửa dịch vụ/quyền tại đúng URL của kế hoạch cũ, tool giữ DB staging và tái sử dụng repo đã import, không thêm revision thứ hai nếu nội dung đã tạo. Nếu phải đổi URL hoặc kế hoạch sau khi đã bắt đầu tạo, nhập dump thành môi trường mới; không xóa repo hay sửa marker để ép dùng lại.

### SVN trong Docker không đọc được repo do host tạo (`E160043`)

Tool gọi `svnadmin create` trên host rồi kiểm tra cùng repo qua `svnserve`. Nếu reader trong container không hỗ trợ định dạng mà host tạo, `svn info` có thể trả chuỗi lỗi `E170013` và `E160043`. Bản mới nhận diện `E160043` bằng mã, kể cả khi stderr có ngôn ngữ khác, và hiển thị `FORMAT_UNSUPPORTED` thay cho lỗi chung.

Đối chiếu bằng các lệnh chỉ đọc trên Linux:

```bash
svnadmin --version --quiet
docker exec svn-server svnserve --version --quiet
```

Quản trị viên đối chiếu thêm dòng `E160043` trong log riêng để biết định dạng mà reader hỗ trợ và định dạng thực tế. Ví dụ, Subversion 1.10 đưa vào FSFS format 8; reader 1.9 không đọc được định dạng này. Đây là tương thích filesystem của reader, không phải phiên bản PostgreSQL hoặc version WAR. Tham khảo [Apache Subversion 1.10: filesystem format](https://subversion.apache.org/docs/release-notes/1.10#fsfs-format8).

Hướng xử lý là dùng SVN server hỗ trợ định dạng repo hiện có, ưu tiên đồng bộ với dòng SVN của host. Khi giữ nguyên dữ liệu repository, quyền truy cập, volume, URL và kế hoạch, có thể thử lại job tạo mà không restore lại DB. Không chỉnh tay `db/format` hoặc chạy `svnadmin upgrade` để ép reader cũ đọc định dạng mới. Việc tạo repo mới theo định dạng tương thích thấp hơn là một thay đổi riêng, cần policy rõ ràng; tool không tự downgrade hoặc tạo lại repo đã có.

Với host 1.14.3 và container 1.9.7, có sẵn [hướng dẫn SVN demo 1.14 bằng Docker](contrack-svn-demo-docker-vi.md) và [Compose riêng](../deploy/contrack-environments/compose.svn-demo.yaml). Cấu hình này giữ URL `svn://10.166.136.7:3690/masked-dumps` để tiếp tục job hiện tại; hướng dẫn chuyển cổng có bước giữ cấu hình và kiểm tra HTTP/SVNAdmin của container cũ.

Nếu giữ Docker SVN 1.9.7 hiện có, dùng [hướng dẫn tạo repo tương thích và chuyển repo của job lỗi](contrack-svn-19-compat-vi.md). Luồng này giữ DB hiện tại, URL và plan; script quản trị chỉ áp dụng cho Build thất bại trước mapping DB, có backup và kiểm tra UUID/revision/nội dung.

## Lỗi trong lúc đọc archive

Các bản cũ gộp kiểm tra archive và tạo PostgreSQL tạm vào `archive_check`, và có thể chỉ ghi `MASKED_OPERATION_FAILED` cho exception Python. Dòng này không chứng minh dump bị hỏng. Cập nhật backend và host helper cùng bản source để nhận các bước/mã lỗi cụ thể:

Đã sửa trường hợp SSH chạy `host_runner.py` như `__main__`, nhưng helper import lại nó bằng tên `host_runner`, tạo hai lớp `RunnerError` khác nhau. Khi PostgreSQL container vừa khởi động và kết nối đầu tiên chưa sẵn sàng, lỗi không được vòng chờ bắt lại và có thể xuất hiện dưới dạng `MASKED_OPERATION_FAILED`, trong khi container vẫn tiếp tục khởi động bình thường. Entry point hiện dùng chung một module/lớp lỗi với các helper.

| Bước / mã lỗi | Cần kiểm tra |
| --- | --- |
| `archive_tools` / `MASKED_DOCKER_UNAVAILABLE` | Docker daemon và quyền Docker của SSH runner user |
| `archive_tools` / `MASKED_POSTGRES_IMAGE_MISSING` | Image đúng tên `masked_dumps.postgres_image` có sẵn trên host |
| `archive_list` / `MASKED_ARCHIVE_LIST_FAILED` | Container kiểm tra có khởi động được không, dump có bị thiếu/hỏng hoặc cần pg_restore mới hơn không |
| `archive_list` / `MASKED_ARCHIVE_LIST_TIMEOUT` | Đọc danh sách archive quá 300 giây; kiểm tra Docker và tốc độ lưu trữ |
| `archive_header` / `MASKED_ARCHIVE_HEADER_INVALID` | Header phiên bản PostgreSQL rỗng/không nhận diện được; không tự đoán phiên bản |
| `MASKED_STORAGE_PERMISSION_DENIED`, `MASKED_STORAGE_FULL`, `MASKED_STORAGE_READ_ONLY` | Quyền, dung lượng/quota và mount tại bước lỗi |
| `MASKED_OUTPUT_ENCODING_INVALID` | Output command không phải UTF-8; kiểm tra encoding dump và locale host |

Job không tự tải image. Quản trị viên cần pull/load image trước khi import. Kiểm tra bằng chính SSH runner user trên Linux:

```bash
docker info --format '{{.ServerVersion}}'
docker image inspect postgres:16 --format '{{.Id}}'
docker run --rm --network none --pull=never postgres:16 pg_restore --version
docker ps -a --filter name=ct-md- --format '{{.Names}} | {{.Status}}'
```

Thay `postgres:16` nếu cấu hình dùng image khác. Container cũ `pg16` đang chạy không đồng nghĩa image mang đúng tag `postgres:16` còn tồn tại. Nếu thiếu image, quản trị viên pull/load image đã chọn; không đổi version tùy tiện để bỏ qua kiểm tra tương thích.

Log mới ghi loại exception, mã hệ điều hành hoặc timeout khi có, không ghi raw stderr, SQL, mật khẩu hay toàn bộ command arguments. Giữ job cũ để đối chiếu; sau khi sửa nguyên nhân và cập nhật source, nhập lại dump thành môi trường mới. Các bước trước Activate không chuyển JDBC/WAR của ứng dụng đang chạy.

### `HOST_COMMAND_FAILED` sau restore và cột PORTS trống

Các bản cũ để nhãn `restore` kéo dài qua cả bước tạo role, GRANT và đọc cổng Docker. Vì vậy nhãn này chưa chứng minh `pg_restore` thất bại. Một lỗi đã xác định: container chỉ gắn mạng `--internal` nhưng code lại đọc `.NetworkSettings.Ports["5432/tcp"][0].HostPort`. Docker có thể giữ yêu cầu PortBindings nhưng không tạo mapping cho container chỉ có internal network, khiến phép lấy phần tử đầu tiên thất bại và trả `HOST_COMMAND_FAILED`, mặc dù container/DB đang chạy.

Kiểm chứng chỉ đọc:

```bash
docker ps -a --filter name=ct-md- --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
```

Bản sửa giữ network nội bộ và dùng địa chỉ bridge của container, không thêm external network. Với bản sửa, **PORTS trống là bình thường**. Trạng thái được tách thành `restore`, `database_role`, `database_grants`, `database_ready`; bước `database_endpoint` kiểm tra IP/container/network trước khi restore. Vòng chờ cũng kiểm tra `pg_isready` qua TCP trước `SELECT 1`, tránh nhầm PostgreSQL tạm dùng Unix socket trong entrypoint với server cuối cùng.

Sau khi cập nhật đồng bộ host helpers và backend image, chạy lại launcher rồi tạo môi trường mới từ dump. Giữ job cũ để đối chiếu; không tự xóa container/volume đang giữ DB cũ.

Tham khảo: [Docker/Moby giải thích published port trên internal-only network](https://github.com/moby/moby/discussions/53256), [Docker về host truy cập bridge nội bộ](https://docs.docker.com/engine/network/port-publishing/).

### Chẩn đoán lỗi PostgreSQL khi `pg_restore` thật sự thất bại

Nếu log mới thất bại ngay trong `restore` với mã `MASKED_RESTORE_*`, cần lỗi PostgreSQL/pg_restore cụ thể để xác định phần dump không thể nạp. Các bước role, GRANT và endpoint đã có nhãn riêng.

Bản mới lưu stderr tại `runs/masked-dumps/<environment-id>/restore.stderr.log` (quyền 600), và lưu chẩn đoán đã lọc trong `restore-diagnostic.json`. API/run.log chỉ trả loại lỗi và một số tên bảng/cột/ràng buộc/extension/role hợp lệ. Raw stderr có thể chứa câu SQL hoặc giá trị record nên không trả qua API hoặc yêu cầu người dùng gửi toàn bộ.

| Mã lỗi | Hướng xử lý |
| --- | --- |
| `MASKED_RESTORE_EXTENSION_MISSING` | Image PostgreSQL phải có extension/library tương thích mà dump yêu cầu |
| `MASKED_RESTORE_ROLE_MISSING` | Kiểm tra policy/đối tượng còn tham chiếu role từ cluster nguồn; `--no-owner`/`--no-privileges` không tự thay mọi tham chiếu role |
| `MASKED_RESTORE_COLLATION_MISSING` | Đối chiếu collation/locale nguồn với Linux image, nhất là dump từ Windows |
| `MASKED_RESTORE_FOREIGN_KEY_INVALID` | Sửa masking để PK/FK vẫn nhất quán; không bỏ FK để ép restore |
| `MASKED_RESTORE_DUPLICATE_KEY` | Masking cần giữ tính duy nhất của PK/unique; không tự loại dòng trùng |
| `MASKED_RESTORE_NOT_NULL_INVALID`, `MASKED_RESTORE_CHECK_INVALID`, `MASKED_RESTORE_VALUE_INVALID` | Sửa giá trị masking theo kiểu dữ liệu và constraint của schema |
| `MASKED_RESTORE_ARCHIVE_DAMAGED` | Đối chiếu checksum/kích thước file, export/copy lại nếu thiếu/hỏng |
| `MASKED_RESTORE_CONNECTION_LOST`, `MASKED_RESTORE_STORAGE_FULL` | Kiểm tra container, bộ nhớ, disk/quota và PostgreSQL logs |
| `MASKED_DATABASE_RESTORE_FAILED` | Quản trị viên đọc log riêng để tìm lỗi chưa phân loại; không kích hoạt DB staging này |

Đối với job cũ chưa có file stderr, có thể lấy dòng lỗi server từ container đúng job bằng `docker logs --since ... --until ... TEN_CONTAINER` rồi chỉ lọc dòng `ERROR:`/`FATAL:`. Không gửi `DETAIL`, `CONTEXT`, `STATEMENT` hoặc mật khẩu. Nếu lỗi chỉ nằm ở client pg_restore, log server có thể không có lỗi; cần chạy job mới với bản có chẩn đoán stderr.
