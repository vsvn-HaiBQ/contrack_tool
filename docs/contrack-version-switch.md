# Chuyển WAR + baseline DB trên Tomcat Linux hiện có

Luồng `switch_version` dành cho mô hình hiện tại: tool chạy bằng Docker, PostgreSQL chạy bằng Docker trên cùng host, Tomcat có sẵn trong `/home/vsvndev/Contrack-Recreate/contrack-env/runtime/server`.

User chọn **ConTrack WAR** và **Database Profile** trên giao diện, nhấn **Validate selection**, sau đó **Switch Version**. Tool tạo DB làm việc mới, restore baseline, kiểm tra schema thật nếu có cấu hình query, stop Tomcat, đổi URL JDBC, thay WAR, start Tomcat và kiểm tra HTTP cùng kết nối đến DB mới. Không cần bundle/repository manifest cho luồng này. Repository và các DB cũ được giữ lại.

Đây là chức năng riêng. `deploy_war` vẫn copy WAR như trước. Không đổi sang `prepare_environment` để dùng luồng này.

## 1. Catalog của 5.2.0 và 5.2.1

```text
/home/vsvndev/Contrack-Recreate/contrack-env/
  catalog/
    wars/
      5.2.0/{app.war,manifest.yaml}
      5.2.1/{app.war,manifest.yaml}
    databases/
      5.2.0/standard-v1/{baseline.dump,manifest.yaml}
      5.2.1/standard-v1/{baseline.dump,manifest.yaml}
  runtime/server/
    bin/startup.sh
    bin/shutdown.sh
    conf/
    webapps/
```

Ví dụ manifest DB 5.2.1:

```yaml
database_id: "DB-521-STANDARD-V1"
schema_version: "5.2.1"
profile_type: "standard"
artifact:
  file: "baseline.dump"
status: "available"
```

Ví dụ manifest WAR 5.2.1:

```yaml
war_id: "WAR-521-RELEASE-001"
display_version: "5.2.1"
build_type: "release"
build_id: "001"
artifact:
  file: "app.war"
compatibility:
  database_schema: "5.2.1"
status: "available"
```

Các ID phải duy nhất; 5.2.0 dùng ID khác. `schema_version` là schema thực tế của ConTrack, không phải major PostgreSQL và không nhất thiết trùng tên release. WAR/baseline chỉ ghép được khi hai trường schema khớp. Có thể bổ sung SHA256 thật vào `artifact.sha256`; khi chạy tool luôn ghi checksum vào recipe và kiểm tra lại trước khi switch.

Baseline cần custom archive (`pg_dump -Fc`), cả schema và data. Bộ `pg_restore` trong PostgreSQL container phải đọc được version archive. Không dùng DB metadata `contrack` của tool làm baseline ứng dụng.

## 2. Xác định cấu hình thật trên host

Chạy trên Linux bằng user quản lý Tomcat, ví dụ `vsvndev`. User này cần Python 3.9+, SSH server, quyền dùng Docker và quyền đọc/ghi Tomcat hiện có.

```bash
cd /home/vsvndev/contrack_tool
docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Ports}}'
ls -l /home/vsvndev/Contrack-Recreate/contrack-env/runtime/server/bin/startup.sh
ls -l /home/vsvndev/Contrack-Recreate/contrack-env/runtime/server/bin/shutdown.sh

# Chỉ liệt kê tên file có nhắc PostgreSQL, không in URL/password.
grep -RIl --include='*.xml' --include='*.properties' 'postgresql' \
  /home/vsvndev/Contrack-Recreate/contrack-env/runtime/server/conf
```

Ghi lại **tên container PostgreSQL chứa các DB ứng dụng**, role restore, cổng Tomcat và URL health. Tên container khác với tên service Compose; điền đúng tên từ `docker ps`.

JDBC phải nằm trong file cấu hình bên ngoài WAR mà ứng dụng thật sự đọc. Không dùng file trong thư mục exploded `webapps/app`, vì thư mục đó được thay khi deploy. Hai dạng được hỗ trợ:

* XML: một `<Resource name="jdbc/ConTrack" url="jdbc:postgresql://.../old_db?..." .../>` duy nhất, chọn theo tên Resource.
* Properties UTF-8: một dòng URL duy nhất, chọn theo key, ví dụ `jdbc.url=jdbc:postgresql://127.0.0.1:5439/old_db`.

Runner giữ nguyên host/port/options JDBC, username/password và các cấu hình khác; chỉ đổi tên DB trong URL. Không hỗ trợ URL JDBC nhiều host, URL rút gọn hoặc properties nhiều dòng. File JDBC phải nằm dưới root `contrack-env`, không trùng WAR, catalog hoặc file state.

**`schema_version_query` là tùy chọn trong host-switch.json.** Có thể bỏ trường này, đặt `""` hoặc `null`. Khi đó tool vẫn kiểm tra schema khai báo trong manifest WAR/baseline, restore DB, kiểm tra HTTP/process/port và kết nối DB mới; bước `database_schema` ghi **SKIPPED**, `schema_verified: false`. Giao diện nói rõ schema chưa được truy vấn từ DB. Chỉ riêng bước query bị bỏ qua; schema manifest khác nhau vẫn bị từ chối.

Nếu bật query, cung cấp SELECT thật trả về đúng một giá trị schema, ví dụ từ bảng metadata ConTrack đang dùng. Source tool không chứa schema ConTrack nên không có sẵn tên bảng/cột này. Không dùng `SELECT '5.2.1'` để giả lập kiểm tra. Chuỗi placeholder `REPLACE_WITH_...` vẫn là lỗi cấu hình; xóa nó hoặc để chuỗi rỗng nếu muốn tắt query.

## 3. Tạo cấu hình host runner

Chạy một lần, không ghi đè file đã được chỉnh:

```bash
mkdir -p /home/vsvndev/Contrack-Recreate/config
cp -n deploy/contrack-environments/host-switch.example.json \
  /home/vsvndev/Contrack-Recreate/config/host-switch.json
chmod 600 /home/vsvndev/Contrack-Recreate/config/host-switch.json
nano /home/vsvndev/Contrack-Recreate/config/host-switch.json
```

Điền các trường:

| Trường | Giá trị cần xác nhận |
|---|---|
| `root` | `/home/vsvndev/Contrack-Recreate/contrack-env` |
| `war_filename` | `app.war`, phải giống basename `artifact.file` của WAR |
| `postgres.container` | Server hiện tại: `pg16` |
| `postgres.user` | Server hiện tại: `postgres`, cần quyền tạo DB/restore các đối tượng trong baseline |
| `jdbc.file` | Server hiện tại: `runtime/server/conf/universal/application.properties` |
| `jdbc.property` | Server hiện tại: `hibernate.connection.url` khi `format: properties` |
| `jdbc.resource_name` | Chỉ dùng khi chọn XML Resource, không dùng với cấu hình properties hiện tại |
| `collection_jdbc_profile_file` | File JSON JDBC riêng của Collection. Chỉ bắt buộc khi chuyển từ môi trường Masked DB đang chạy về Collection. |
| `schema_version_query` | Tùy chọn: SELECT schema thật; bỏ hoặc để `""` để chỉ đối chiếu manifest |
| `start_command` | Mặc định `['/bin/bash', './startup.sh']` trong JSON phải dùng dấu nháy kép |
| `stop_command` | Mặc định `['/bin/bash', './shutdown.sh']` |
| `server_port` | Server hiện tại: `8282`, HTTPS Connector trong server.xml |
| `health_url` | `https://localhost:8282/app/`; chứng chỉ Tomcat hiện tại có SAN `DNS:localhost`; URL trả 2xx, ưu tiên endpoint có truy cập DB |
| `health_ca_file` | Tùy chọn: đường dẫn tuyệt đối tới PEM certificate/CA trên Linux host. Bỏ hoặc để `""` để dùng trust store mặc định. Vẫn kiểm tra hostname và thời hạn chứng chỉ; chỉ dùng với HTTPS |

Runner chạy lệnh trong `runtime/server/bin`. Server hiện tại dùng `startup.sh` và `shutdown.sh`. Nếu tên script khác, sửa đúng tên trong JSON. Script start phải chạy nền Tomcat và trả về. `jdbc.file` trong mẫu chỉ là ví dụ: thư mục `conf/Catalina/localhost` trống không đồng nghĩa ứng dụng đang dùng `app.xml`; phải tìm cấu hình DB thật thay vì tạo file giả để vượt kiểm tra.

Server đã xác nhận key URL `hibernate.connection.url` nằm tại `runtime/server/conf/universal/application.properties` bên ngoài WAR. Mẫu dùng file này với `format: properties`, `property: hibernate.connection.url`. File `webapps/app##5.2.0.20/WEB-INF/classes/application.properties` là bản bên trong WAR; không sửa trực tiếp bản đó. Các dòng `hibernate.dialect`, `hibernate.connection.driver_class`, `hibernate.hbm2ddl.auto` không phải URL kết nối và được giữ nguyên. URL hiện có cần chứa địa chỉ/port thật trỏ tới PostgreSQL ứng dụng; runner giữ nguyên endpoint và chỉ thay tên DB.

### Chuyển từ Masked DB về Collection

Nếu hiện tại đang chạy DB masking, **không lấy URL và tài khoản từ JDBC đang chạy để làm cấu hình Collection**. Quản trị viên đặt `collection_jdbc_profile_file` trong `host-switch.json` thành đường dẫn tuyệt đối đến một file JSON riêng trên Linux host. File lưu bên ngoài thư mục được backend phục vụ, không commit vào Git, không dùng symlink, có quyền `0600` và đọc được bởi user SSH runner. Dùng cấu hình Collection đã xác nhận trước khi kích hoạt DB masking:

```json
{
  "url": "jdbc:postgresql://127.0.0.1:5439/collection_db?sslmode=disable",
  "username": "collection_app",
  "password": "<mật khẩu tài khoản ứng dụng Collection>"
}
```

URL phải trỏ đến chính PostgreSQL mà tool restore baseline cho Collection; dùng host, port và tùy chọn kết nối thật của hệ thống, không lấy nguyên giá trị mẫu. Tool giữ URL (ngoại trừ tên DB), username và password của profile, chỉ đổi tên DB thành DB mới restore. Với JDBC properties, mặc định dùng các key `.username` và `.password` cùng tiền tố với key `.url`; cấu hình `jdbc.user_property` và `jdbc.password_property` nếu dùng tên khác. Với XML, Resource phải có đủ thuộc tính `url`, `username`, `password`. Những cấu hình JDBC khác không đổi.

Nếu profile thiếu, không đọc được hoặc không áp dụng được vào file JDBC, lần switch dừng trước khi tạo DB và dừng Tomcat; môi trường Masked DB được giữ nguyên. Nếu bản Collection mới không qua health check, runner thử khôi phục JDBC/WAR của môi trường trước đó. Luồng Collection → Collection không cần file profile. Cập nhật backend và host helpers đồng bộ trước khi sử dụng luồng chuyển trực tiếp.

Nếu webapps có bản cùng context như `app##5.2.0.20` hoặc `app##5.2.0.20.war`, runner liệt kê chúng trong preview. Sau khi stop Tomcat, các mục này được rename vào `runs/<run_id>/backup/parallel-webapps` để `app.war` được chọn phục vụ request. Các context khác được giữ nguyên. Rollback khôi phục cả các bản parallel này. Danh sách được kiểm tra lại để phát hiện thay đổi giữa validate/execute. Nếu có descriptor `conf/Catalina/localhost/app##*.xml`, runner dừng trước khi tạo DB để quản trị viên kiểm tra mapping; không tự sửa descriptor.

Nếu dùng properties, thay cả object `jdbc` bằng:

```json
{
  "file": "runtime/server/conf/universal/application.properties",
  "format": "properties",
  "property": "hibernate.connection.url"
}
```

Đây chỉ là ví dụ; không tạo file/key mới rồi giả định WAR tự đọc. Với Tomcat chạy trên host và PG demo publish `5439:5432`, URL hiện có thường dùng `127.0.0.1:5439`. Runner không tự sửa host/port JDBC.

Mặc định runner xác định Tomcat qua `/proc` với đúng tham số `-Dcatalina.base=<root>/runtime/server` và lớp `org.apache.catalina.startup.Bootstrap`. Nếu Tomcat dùng cơ chế khác, cấu hình thêm `status_command`, ví dụ `["systemctl", "is-active", "--quiet", "TEN_SERVICE_THAT"]` cùng `inactive_status_codes: [3]`. Chỉ dùng lệnh status xác định đúng Tomcat này. Runner đợi cả process và cổng dừng trước khi đổi file.

PostgreSQL CLI chạy bên trong container bằng `docker exec`, không mount Docker socket vào backend. Auth nội bộ container cần hoạt động sẵn; nếu cần password, cấu hình `.pgpass` ở trong PostgreSQL container theo cách quản trị hiện tại. Không đưa password vào argv, manifest hay recipe. User/role JDBC hiện có cần quyền kết nối và sử dụng các DB mới; dễ demo nhất là dùng cùng role ứng dụng/restore, sau đó tách quyền khi triển khai chính thức.

Kiểm tra trên host; lệnh này không tạo DB hay deploy WAR:

```bash
python3 backend/app/modules/contrack_environments/host_runner.py \
  --config /home/vsvndev/Contrack-Recreate/config/host-switch.json check
```

Kết quả phải có `"ok": true`. `schema_verification` là `query` khi bật SQL hoặc `manifest_only` khi bỏ qua query. Nếu báo `TOMCAT_STATUS_MISMATCH`, cổng đang mở nhưng runner chưa nhận diện đúng process; sửa cấu hình status trước. `JDBC_*` là lỗi file/selector/URL JDBC. `HOST_CONFIGURATION_INVALID` thường do còn placeholder, thiếu file hoặc query được điền nhưng không hợp lệ.

## 4. Cấu hình SSH key chỉ được gọi runner

Mặc định dùng `auth_method: key`. Nếu muốn đăng nhập bằng user/password, làm theo [hướng dẫn password](contrack-version-switch-password.md) và bỏ qua bước tạo/đăng ký key bên dưới. Password mode vẫn cần `known_hosts` và `host-switch.json`.

Backend cần SSH đến host bằng một key riêng. Các lệnh sau chạy trên host, không in private key:

```bash
mkdir -p /home/vsvndev/Contrack-Recreate/secrets/switch-ssh
chmod 700 /home/vsvndev/Contrack-Recreate/secrets/switch-ssh

ssh-keygen -t ed25519 -N '' \
  -f /home/vsvndev/Contrack-Recreate/secrets/switch-ssh/id_ed25519 \
  -C contrack-version-switch

mkdir -p "$HOME/.ssh"
chmod 700 "$HOME/.ssh"
touch "$HOME/.ssh/authorized_keys"
chmod 600 "$HOME/.ssh/authorized_keys"
```

Nếu key đã tồn tại, dùng lại key dành riêng cho tính năng này; không chọn overwrite key khác. Thêm **một dòng** vào `~/.ssh/authorized_keys` của user `vsvndev`:

```text
restrict,command="python3 /home/vsvndev/contrack_tool/backend/app/modules/contrack_environments/host_runner.py --config /home/vsvndev/Contrack-Recreate/config/host-switch.json serve" ssh-ed25519 NOI_DUNG_PUBLIC_KEY contrack-version-switch
```

Lấy phần `ssh-ed25519 ...` từ file `id_ed25519.pub`. `restrict` chặn forwarding/PTY; forced command chỉ chấp nhận `check` hoặc `run <run_id>`, không cho chạy shell tùy ý bằng key này. File runner/config cần thuộc user quản trị tin cậy.

Thay `IP_SERVER` bằng IP host mà backend Docker truy cập được:

```bash
ssh-keyscan -t ed25519 IP_SERVER \
  > /home/vsvndev/Contrack-Recreate/secrets/switch-ssh/known_hosts

ssh-keygen -lf /home/vsvndev/Contrack-Recreate/secrets/switch-ssh/known_hosts
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

Đối chiếu hai fingerprint rồi kiểm tra kết nối (không deploy):

```bash
ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes \
  -o UserKnownHostsFile=/home/vsvndev/Contrack-Recreate/secrets/switch-ssh/known_hosts \
  -i /home/vsvndev/Contrack-Recreate/secrets/switch-ssh/id_ed25519 \
  vsvndev@IP_SERVER check
```

Nếu SSH dùng port khác, thêm `-p PORT` vào ssh/ssh-keyscan và cấu hình backend tương ứng. Host cần cho phép SSH từ mạng Docker.

## 5. Bật backend và build Docker

```bash
cd /home/vsvndev/contrack_tool
cp -n deploy/contrack-environments/config.switch-version.example.yaml \
  /home/vsvndev/Contrack-Recreate/config/environment.yaml
nano /home/vsvndev/Contrack-Recreate/config/environment.yaml
```

Điền `switch_version.ssh_host` cùng IP đã ghi vào `known_hosts`, `ssh_user: vsvndev`, port thật. Không chỉnh file `war-deploy.generated.yaml`; launcher WAR cũ có thể tạo lại file đó.

```bash
CT_ENV_ROOT=/home/vsvndev/Contrack-Recreate/contrack-env \
CT_ENV_CONFIG=/home/vsvndev/Contrack-Recreate/config/environment.yaml \
CT_SWITCH_SSH_DIR=/home/vsvndev/Contrack-Recreate/secrets/switch-ssh \
  bash deploy/contrack-environments/start-version-switch.sh
```

Launcher build trực tiếp backend/Dockerfile từ source hiện tại, bao gồm assets/local-server và SSH client qua build arg opt-in, rồi build frontend. Không phụ thuộc image `switch-base` tạo thủ công. Chỉ recreate backend/frontend; không xóa volume. Cuối cùng kiểm tra host runner, root, JDBC selector, kết nối PostgreSQL và số catalog. Không switch WAR/DB trong launcher.

Backend và runner phải dùng cùng root/layout. Backend Docker mặc định chạy root, runner chạy vsvndev; khi bắt đầu run, tool chuyển ownership **các file state/lock và run mới** sang UID/GID của runner để giữ quyền private 0700/0600. Không chmod 777 và không đổi ownership toàn bộ Tomcat/catalog. Nếu backend chạy non-root, cần bố trí cùng UID/GID và quyền state tương thích.

### Giữ cấu hình qua các lần cập nhật code

Launcher mới lưu `CT_ENV_ROOT`, `CT_ENV_CONFIG`, `CT_SWITCH_SSH_DIR`, `COMPOSE_FILE` và `COMPOSE_PATH_SEPARATOR` vào `.env` local của contrack_tool. File này được Git/Docker build bỏ qua, nên cập nhật source không thay đường dẫn triển khai. Các biến khác được giữ nguyên; `.env` cũ được backup một lần vào `.env.contrack-switch.bak` (private, cũng được ignore). Không ghi mật khẩu SSH vào phần cấu hình do launcher quản lý.

Mặc định ưu tiên file thật `Contrack-Recreate/config/environment.yaml`; nếu chưa có mới dùng tên cũ `switch-version.yaml`. Giá trị đã lưu được dùng lại khi không truyền biến shell. Có thể đổi đường dẫn bằng cách truyền CT_ENV_* rõ ràng khi chạy lại launcher.

Sau lần chạy launcher mới đầu tiên, `docker compose up --build -d` thông thường từ thư mục contrack_tool sẽ tự nạp override Switch Version qua COMPOSE_FILE trong `.env`. `create-version.bat --deploy` cũng dùng cấu hình Compose này. Những override local khác được giữ, override chế độ cũ được thay bằng override switch, và override switch được đặt cuối để giữ mount/build args bắt buộc. Có thể chạy lại launcher không kèm biến mỗi lần update:

```bash
cd /home/vsvndev/contrack_tool
bash deploy/contrack-environments/start-version-switch.sh
```

`--env-file`, `-f`, COMPOSE_FILE/CT_ENV_* export trong shell hoặc COMPOSE_ENV_FILES/COMPOSE_DISABLE_ENV_FILE có thể thay đổi cách Docker đọc `.env`; dùng chúng có chủ đích và giữ override/mount tương ứng. Không chạy `start-war-deploy.sh` để cập nhật một môi trường đang dùng switch_version. Không xóa `.env` khi đồng bộ source hoặc copy các file `.env` giữa Windows/Linux.

Nếu backend bị recreate bằng Compose gốc mà không có cấu hình, `load_settings()` mặc định enabled=false: API trả current=null và history=[] mà không đọc dữ liệu đã lưu. Đây không chứng minh file history/DB bị xóa. Bản UI mới hiển thị MANAGER DISABLED để phân biệt với môi trường chưa từng chuẩn bị. Chạy launcher mới để nạp lại đúng root/config; không tạo/xóa version.yaml hoặc runs để chữa lỗi này.

## 6. Demo user trên giao diện

1. Truy cập `http://IP_SERVER:8888`, Ctrl+F5, mở **ConTrack Environments**.
2. Phải thấy **Switch version and database**.
   Trước lần chuyển thành công đầu tiên, Current environment hiển thị **NO RECORDED SWITCH**. Copy baseline/build Docker chưa tạo môi trường và không chứng minh Tomcat đang dừng. Nếu vẫn thấy **NOT PREPARED**, kiểm tra form bên dưới: **Prepare environment** là mode cũ hoặc frontend chưa cập nhật; phải kiểm tra `enabled`, `operation_mode` và root bên trong backend đang chạy, rồi dùng đúng launcher và Ctrl+F5. Không tự tạo `runtime/current/version.yaml` để bỏ qua trạng thái ban đầu.
3. Chọn WAR 5.2.0. Danh sách **Database Profile** chỉ hiển thị baseline có schema tương ứng.
4. Chọn `standard — DB-520-STANDARD-V1`, nhấn **Validate selection**. Bước này không tạo DB.
5. Nhấn **Switch Version** một lần. Theo dõi Run history / View run.
6. Chờ các bước `database_create`, `database_restore`, `stage`, `server_stop`, `war_deploy`, `server_start`, `health_check`, `runtime_state` thành công và run **READY**. `database_schema` là SUCCESS nếu bật query, SKIPPED nếu không cấu hình query.
7. Current environment hiển thị tên DB mới dạng `ct_520_...`. Truy cập ứng dụng và kiểm tra chức năng cần dùng.
8. Chọn WAR 5.2.1 + baseline 5.2.1, thao tác tương tự. Tool tạo DB mới; DB lần trước còn nguyên.

Mỗi lần bấm Switch Version đều restore một DB mới. Chưa có lựa chọn reuse DB làm việc hoặc sinh dữ liệu theo chức năng/bug trong tính năng này. Muốn quay lại version cũ, chọn lại WAR/baseline cũ để dựng DB mới; thao tác này không tự kết nối lại DB đã test trước đó.

Health yêu cầu HTTP 2xx, process/cổng Tomcat hoạt động và PostgreSQL có ít nhất một client connection khác đến đúng DB mới. Nếu ứng dụng chỉ mở kết nối DB khi thao tác, chọn endpoint health có truy cập DB hoặc truy cập chức năng trong thời gian health check. URL đăng nhập trả 200 một mình chưa đủ để báo READY.

### HTTPS với chứng chỉ tự ký của Tomcat hiện tại

Server hiện tại dùng HTTPS trên 8282, chứng chỉ tự ký có SAN `DNS:localhost`. Vì vậy dùng `https://localhost:8282/app/`; IP `127.0.0.1` không khớp SAN. `server_host` kiểm tra TCP vẫn có thể là `127.0.0.1`. `curl -k` trả 200 chưa chứng minh Python runner xác minh được chứng chỉ.

Sau khi cập nhật `backend/app/modules/contrack_environments/host_runner.py` trên Linux host, có thể cấu hình chứng chỉ riêng cho health check, không phải thay trust store toàn hệ thống. Với Tomcat local đang chạy, lưu chứng chỉ công khai và đối chiếu với chứng chỉ của Tomcat:

```bash
cd /home/vsvndev/Contrack-Recreate/config
openssl s_client -connect 127.0.0.1:8282 -servername localhost </dev/null 2>/dev/null |
  openssl x509 -outform PEM -out tomcat-localhost.crt
openssl x509 -in tomcat-localhost.crt -noout -subject -issuer -dates -ext subjectAltName -fingerprint -sha256
```

Trong `host-switch.json`, đặt các trường sau (giữ các trường cấu hình khác):

```json
"server_host": "127.0.0.1",
"server_port": 8282,
"health_url": "https://localhost:8282/app/",
"health_ca_file": "/home/vsvndev/Contrack-Recreate/config/tomcat-localhost.crt"
```

Chỉ rõ `health_ca_file` làm Python dùng PEM đó làm nguồn chứng chỉ tin cậy cho các request health, bao gồm redirect. Không tắt kiểm tra TLS/hostname. File thiếu, không phải PEM certificate hợp lệ, dùng đường dẫn tương đối hoặc dùng CA file với HTTP sẽ bị từ chối ở cấu hình. Khi đổi chứng chỉ Tomcat, cập nhật file tin cậy tương ứng sau khi xác minh.

Lệnh chẩn đoán local sau chỉ thực hiện một probe HTTP/process/cổng. Không start/stop, không sửa WAR/JDBC/runtime state và không tạo/restore DB; dùng được cả khi current là UNKNOWN:

```bash
cd /home/vsvndev/contrack_tool
python3 backend/app/modules/contrack_environments/host_runner.py \
  --config /home/vsvndev/Contrack-Recreate/config/host-switch.json diagnose-health
```

Mong đợi `ok: true`, `custom_ca: true`, HTTP 200, process/cổng true. `database_status: not_requested` nghĩa là lệnh chẩn đoán này không kiểm tra kết nối DB ứng viên. Exit code 1 đi kèm các trạng thái chẩn đoán khi chưa healthy. Đây là lệnh local, SSH forced command vẫn chỉ nhận `check`/`run`.

Nếu health timeout, log của cả candidate và rollback ghi các trạng thái an toàn: `TLS_CERTIFICATE_INVALID` (trust/hostname/thời hạn), `TLS_ERROR`, `CONNECTION_REFUSED`, `HTTP_ERROR` kèm mã HTTP, process/cổng và `database_status`. Không ghi nội dung response, URL có query token, exception text hoặc JDBC credentials. Chỉ sửa runner/JSON/chứng chỉ trên host không cần rebuild Docker.

Nếu rollback đã FAILED, current UNKNOWN được giữ nguyên dù `diagnose-health` thành công. Xác nhận WAR/JDBC/parallel apps đã khôi phục đúng backup và kiểm tra ứng dụng/DB thực tế trước khi quản trị viên khôi phục state; lệnh này không tự đánh dấu READY hoặc cho phép switch tiếp. Không dùng `recover-stop` cho run đã deploy WAR.

### Khôi phục trạng thái sau rollback bị lỗi health check

Sau khi sửa HTTPS/chứng chỉ và `diagnose-health` báo `ok: true`, cập nhật runner có lệnh `recover-rollback` rồi chạy trên Linux host:

```bash
cd /home/vsvndev/contrack_tool
python3 backend/app/modules/contrack_environments/host_runner.py \
  --config /home/vsvndev/Contrack-Recreate/config/host-switch.json recover-rollback
```

Lệnh quản trị local này giữ cả khóa host và khóa điều phối. Nó chỉ nhận current UNKNOWN trỏ tới run switch_version FAILED ở `health_check`, với các bước stage/stop/deploy/start SUCCESS. Run phải có rollback_status FAILED và log rollback cuối xác nhận lỗi APPLICATION_HEALTH_FAILED: trong runner, vị trí này chỉ xảy ra sau khi đã hoàn tất các thao tác khôi phục file và gọi start lại. Kiểm tra thêm checksum WAR staged theo recipe, JDBC hiện tại bằng backup, WAR hiện tại bằng previous.war (hoặc không có WAR nếu trước đó cũng không có), các bản parallel đã trở lại và backup exploded/parallel không còn chờ khôi phục. Bản exploded do Tomcat tạo từ WAR parallel đã khôi phục được chấp nhận.

Tomcat phải đang chạy, cổng mở và health check xác minh HTTPS/process/cổng thành công. Các file và current state được đối chiếu lại sau health trước khi ghi state. Lệnh không sửa/deploy WAR hoặc JDBC, không start/stop, không restore/drop DB và không tự khôi phục một rollback còn dở dang. Nếu còn lỗi kiểm tra, current UNKNOWN được giữ để xử lý thực tế.

Kết quả thành công có `recovery: rollback_verified`, `current_status: RESTORED`, `database_connection: not_checked`. UNKNOWN cũ được lưu thành `runtime/current/version.failed-rollback-*.yaml.bak`, run FAILED/rollback FAILED và DB ứng viên được giữ nguyên, kèm một bản ghi kiểm chứng khôi phục riêng trong history. Không đánh dấu READY, không khẳng định kết nối DB ứng viên hoặc schema đã đúng. Refresh giao diện rồi Validate selection / Switch Version để tạo run mới; chỉ run mới đạt health với kết nối đúng DB mới được READY. Chạy lại lệnh sau khi khôi phục thành công trả `not_required`.

Các mã từ chối gồm `RECOVERY_JDBC_CHANGED`, `RECOVERY_WAR_CHANGED`, `RECOVERY_WEBAPPS_NOT_RESTORED`, `RECOVERY_TOMCAT_NOT_RUNNING`, `RECOVERY_STATE_CHANGED`, `RECOVERY_NOT_ALLOWED` và `ENVIRONMENT_BUSY`. Không xóa `version.yaml` để bỏ qua các kiểm tra này. `recover-rollback` không được backend API hoặc SSH forced command gọi; chỉ cập nhật runner trên host là đủ, không cần rebuild Docker.

## 7. Khi lỗi và cách khôi phục

### Lỗi dừng Tomcat do nhầm port 8080/8282

Server hiện tại khai báo shutdown port `8005`, HTTPS Connector `8282`. Nếu `host-switch.json` vẫn đặt `server_port: 8080`, Tomcat có thể đã dừng nhưng tool tiếp tục chờ một dịch vụ khác trên 8080 đóng, dẫn đến `TOMCAT_STOP_FAILED` và rollback timeout. Sửa cả `server_port` thành `8282` và `health_url` thành `https://localhost:8282/app/`, cấu hình chứng chỉ tin cậy như phần HTTPS ở trên. Không tăng timeout hoặc dừng process giữ cổng 8080 khi chưa xác định đó là ứng dụng nào.

Runner mới đối chiếu port HTTP(S) tĩnh trong server.xml (có tính portOffset, bỏ qua AJP) trước khi tạo DB. Nếu port dùng biến `${...}`, runner không đoán giá trị runtime. Log stop timeout mới phân biệt `process_running` và `configured_port_open`.

Nếu run đã FAILED ở `server_stop`, chưa có bước `war_deploy`, thì WAR/JDBC/webapps chưa được tool đổi; DB ứng viên được giữ lại. Current environment có thể UNKNOWN vì bước rollback chưa xác nhận được process/port. Sau khi cập nhật file runner trên host và sửa port trong JSON, chạy trực tiếp trên host bằng user vsvndev:

```bash
cd /home/vsvndev/contrack_tool
python3 backend/app/modules/contrack_environments/host_runner.py \
  --config /home/vsvndev/Contrack-Recreate/config/host-switch.json check

python3 backend/app/modules/contrack_environments/host_runner.py \
  --config /home/vsvndev/Contrack-Recreate/config/host-switch.json recover-stop
```

`recover-stop` là lệnh quản trị local, backend API/SSH forced command không nhận action này. Nó giữ cả khóa host và khóa điều phối, yêu cầu Tomcat đã dừng/cổng đúng đã đóng, current UNKNOWN trỏ tới run FAILED ở server_stop, chưa deploy WAR, JDBC còn giống backup và WAR staged khớp checksum. Khi hợp lệ, chỉ rename file state UNKNOWN thành `version.failed-stop-*.yaml.bak`; không sửa WAR/JDBC, không drop DB, không đánh dấu READY và không xóa lịch sử. Nếu file đã được đổi hoặc lỗi xảy ra sau deploy, recovery bị từ chối để kiểm tra thủ công. Sau khi báo `ok: true`, Refresh giao diện và chạy Switch Version lại.

Riêng sửa JSON không cần rebuild image. Để dùng lệnh recovery mới, cần cập nhật source `host_runner.py` trên Linux; chạy trực tiếp script không cần build Docker. Các thay đổi backend trong image cần build khi triển khai bản tool mới.

### Các trường hợp khác

* Restore hoặc schema sai: giữ Tomcat/WAR/JDBC hiện tại, giữ DB ứng viên để điều tra.
* Lỗi sau khi stop/đổi file: runner cố stop ứng viên, khôi phục WAR, JDBC và thư mục exploded cũ; start lại bản cũ nếu trước đó nó đang chạy. Run vẫn FAILED, kèm `rollback_status: SUCCESS` hoặc `FAILED`.
* Backup nằm ở `runs/<run_id>/backup`, có thể chứa JDBC credentials; giữ private và không đưa vào Git. `failed-exploded` giữ file ứng viên nếu rollback.
* Không drop DB cũ hoặc DB lỗi tự động. Cần có chính sách dọn DB/run sau demo để tránh đầy đĩa.
* SSH bị ngắt: host có thể tiếp tục chạy. Host giữ khóa phụ `.host`; thao tác môi trường khác bị chặn đến khi host hoàn tất. Refresh giao diện để đọc state/log trên filesystem chung, không bấm lặp.
* Nếu process bị kill hoặc rollback thất bại, Current environment có thể UNKNOWN. Kiểm tra thực tế Tomcat, JDBC, WAR và DB; lưu backup rồi sửa/reset state theo kết quả kiểm tra trước khi chạy lại. Không đánh dấu READY bằng tay để bỏ qua health.

Rollback chỉ khôi phục các file triển khai và kết nối DB; không hoàn tác thao tác trên repository hoặc dịch vụ bên ngoài. Các DB cũ không bị migration trong luồng này. Candidate DB có thể đã có dữ liệu do app tạo trước khi health lỗi, nên được giữ lại.

## Data samples sau khi switch

Xem [luồng import thống kê, build DB tạm, validate và activate dataset](contrack-data-samples.md). Chức năng này giữ nguyên WAR và chỉ đổi JDBC khi Activate.

## Kiểm chứng trong source

Unit tests chạy orchestration thực trên filesystem tạm, giả lập biên PostgreSQL/Tomcat: chọn schema, restore trước stop, checksum, backup/rollback, khóa sau mất SSH, và chỉnh JDBC XML/properties. Frontend tests kiểm tra chọn baseline tương thích, chặn click trùng và gọi đúng endpoint. Docker build/SSH/Tomcat/PostgreSQL thật phải được kiểm chứng trên server bằng các bước trên; không có truy cập server từ workspace Windows này.
