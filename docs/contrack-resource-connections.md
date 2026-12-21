# Server, Database và Repository theo vị trí

> Tài liệu của luồng thu thập trước đây, giữ để tham khảo mã cũ. Giao diện và API thu thập không còn được đăng ký trong tool này. Thu thập thực hiện ở tool riêng, xuất ZIP; tool ConTrack nhận ZIP để switch version và sinh DB sample. Dùng [hướng dẫn nhập ZIP và tạo DB sample](contrack-customer-zip-samples-vi.md) cho luồng hiện tại. Không cần cài resource agent để sử dụng luồng nhập ZIP.

Menu **Operations → ConTrack** mở màn hình quản lý môi trường. Route và quyền `contrack_environments` được giữ để các quyền đã cấp và bookmark tiếp tục hoạt động.

Màn hình chính có ba mục: **Server ConTrack**, **Database**, **Repository**. Mỗi mục có hai lựa chọn:

- **Cùng máy với Tool**: tài nguyên trên máy triển khai dịch vụ Tool. Browser ở máy khác và các container riêng trên cùng máy không thay đổi cách gọi này.
- **Trên máy khác**: tài nguyên trên thiết bị khác, kết nối bằng địa chỉ bộ thu thập của thiết bị đó.

Không có lựa chọn Windows/Linux. Bộ thu thập chạy trên máy đích tự nhận diện hệ điều hành. Chi tiết hệ điều hành chỉ nằm trong mục mở rộng **Thông tin máy**.

## Người sử dụng

1. Mở **Operations → ConTrack**.
2. Quản trị viên chọn vị trí cho từng mục. Với máy khác, nhập địa chỉ bộ kết nối và mã kết nối do quản trị viên máy đó cấp. Với Database, có thể điền tên DB cần đọc; để trống dùng mặc định của bộ kết nối.
3. **Lưu kết nối**. Lưu chỉ thay đổi lựa chọn thu thập, không restart Tomcat, đổi JDBC, restore DB hay sửa repo.
4. **Thu thập thông tin**. Người có quyền ConTrack có thể đọc từ các kết nối đã lưu; chỉ admin được thay đổi kết nối dùng chung.

Thông tin thu thập:

| Mục | Thông tin |
|---|---|
| Server | Đường dẫn Tomcat, các Connector, trạng thái lắng nghe cổng, WAR/thư mục ứng dụng, sự tồn tại của script startup/shutdown. Cổng đang mở không khẳng định ứng dụng đã healthy. |
| Database | Phiên bản PostgreSQL, DB đang đọc, tối đa 100 tên DB và 500 bảng cùng số record ước tính, dung lượng bảng/index. Các câu SQL chỉ đọc, có giới hạn thời gian. |
| Repository | Đường dẫn được quản trị viên cho phép, loại Git/SVN/thư mục, tối đa 100 thư mục con. Không chạy hook, fetch, checkout, cập nhật working copy hoặc đọc file chứa credential. |

Mỗi tài nguyên độc lập: DB trên máy khác không bắt buộc Server/Repo cũng chuyển theo. Mã kết nối được mã hóa khi lưu và không được trả lại về frontend. Đổi địa chỉ sẽ bỏ credential của địa chỉ cũ. Lỗi hiển thị tại đúng mục, không ảnh hưởng việc đọc hai mục còn lại.

Kết nối và báo cáo cuối cùng được giữ tại `<root>/runtime/resource-connections/`, trong volume runtime hiện có. Nâng cấp code không yêu cầu chọn lại khi tiếp tục dùng cùng root/mount. Không lưu vào browser localStorage. Không thay root hay đường dẫn history khi đổi lựa chọn vị trí.

## Phân biệt thu thập và triển khai phiên bản

Lựa chọn vị trí ở ba mục dùng cho **thu thập thông tin**. Phần **Tác vụ phiên bản và lịch sử triển khai** được thu gọn riêng; vẫn dùng target/runner đã cấu hình trước đó. Chọn một máy khác để xem thông tin không tự chuyển target triển khai WAR/JDBC/restore sang máy đó.

Switch Version và Data Samples tiếp tục giữ cơ chế lock/rollback, kiểm tra source và lịch sử. Thu thập tài nguyên hoạt động độc lập với cờ bật/tắt các tác vụ phiên bản. Hỗ trợ đọc metadata trên Windows/Linux không đồng nghĩa runner triển khai Tomcat/Linux đã trở thành runner triển khai Windows.

## Bộ thu thập trên máy đích: cấu hình một lần bởi quản trị viên

Trình duyệt và backend Docker không thể tự xác định tài nguyên vật lý trên máy chủ bằng `localhost`. Bộ thu thập chạy **trực tiếp trên máy có tài nguyên**, bên ngoài container backend. Mỗi máy có thể chỉ cung cấp một loại tài nguyên; không cần Tomcat để thu thập Database/Repository.

Hai file Python stdlib, không cần pip package bổ sung:

- `backend/app/modules/contrack_environments/resource_agent.py`
- `backend/app/modules/contrack_environments/resource_probe.py`

Có thể dùng `host-switch.json` hiện có. Bộ thu thập chỉ dùng các trường liên quan tới tài nguyên được yêu cầu. Ví dụ: [resource-agent.example.json](../deploy/contrack-environments/resource-agent.example.json). `repository_path` mặc định là `runtime/repositories`; có thể đặt đường dẫn tuyệt đối khác do quản trị viên quản lý. `root`, `server`, `repository_path` đều được diễn giải trên máy chạy bộ thu thập.

PostgreSQL Docker dùng `postgres.container`, `postgres.user`. PostgreSQL native bỏ `container`, đặt `host` là loopback trên máy có PostgreSQL, `port`, `user`, tùy chọn `password` hoặc `passfile`, và `bin` là thư mục chứa psql nếu chưa có trong PATH. Tool tự chọn psql/psql.exe. File cấu hình chứa credential cần được giới hạn quyền đọc. Với Docker, cấu hình pgpass trong container hoặc dùng `postgres.password`; passfile của host không tự xuất hiện trong container.

### Ví dụ trên server hiện tại

Thực hiện dưới tài khoản `vsvndev`, sau khi cập nhật source. Các bước dưới là thiết lập vận hành, không phải công việc mỗi lần sử dụng UI.

Tạo mã kết nối dùng chung cho bộ thu thập và backend:

```bash
python3 - <<'PY'
from pathlib import Path
import secrets
p = Path('/home/vsvndev/Contrack-Recreate/secrets/resource-agent.token')
p.parent.mkdir(parents=True, exist_ok=True)
with p.open('x', encoding='utf-8') as f:
    f.write(secrets.token_urlsafe(48))
p.chmod(0o600)
PY
```

Lệnh cố ý không ghi đè token đã tồn tại. Giữ nguyên token đó khi cập nhật tool. Dùng HTTPS khi kết nối qua mạng. Nếu chưa có chứng chỉ cho bộ thu thập, có thể tạo chứng chỉ riêng cho IP hiện tại:

```bash
openssl req -x509 -newkey rsa:2048 -sha256 -days 365 -nodes \
  -keyout /home/vsvndev/Contrack-Recreate/secrets/resource-agent.key \
  -out /home/vsvndev/Contrack-Recreate/config/resource-agent.crt \
  -subj '/CN=contrack-resource-agent' \
  -addext 'subjectAltName=IP:10.166.136.7'
chmod 600 /home/vsvndev/Contrack-Recreate/secrets/resource-agent.key
```

Chạy thử bộ thu thập ở foreground; dừng bằng Ctrl+C khi cần:

```bash
cd /home/vsvndev/contrack_tool/backend/app/modules/contrack_environments
python3 resource_agent.py \
  --config /home/vsvndev/Contrack-Recreate/config/host-switch.json \
  --token-file /home/vsvndev/Contrack-Recreate/secrets/resource-agent.token \
  --listen 0.0.0.0 --port 3220 \
  --certfile /home/vsvndev/Contrack-Recreate/config/resource-agent.crt \
  --keyfile /home/vsvndev/Contrack-Recreate/secrets/resource-agent.key
```

Tài khoản này cần đọc thư mục được cấu hình và có quyền dùng PostgreSQL/Docker tương ứng. Cho backend truy cập cổng 3220 của bộ thu thập. Để chạy lâu dài bằng systemd, điều chỉnh và cài [unit mẫu](../deploy/contrack-environments/contrack-resource-agent.service.example), sau đó enable/start service như các service nội bộ khác. Windows chạy cùng hai file Python với đường dẫn cấu hình Windows và cơ chế service của quản trị viên; người dùng UI không phải chọn hệ điều hành.

### Kết nối “Cùng máy với Tool” từ backend

Thêm vào file `environment.yaml` đang được backend đọc:

```yaml
resource_agent_url: https://10.166.136.7:3220
resource_agent_token: "MA_TRONG_FILE_resource-agent.token"
resource_agent_ca_file: "/srv/contrack-env/runtime/resource-connections/collector-ca.pem"
```

Copy **chứng chỉ public** `resource-agent.crt` thành `<CT_ENV_ROOT>/runtime/resource-connections/collector-ca.pem` để backend đọc qua volume hiện có. Thay prefix `/srv/contrack-env` bằng giá trị `root` thực tế **trong backend** nếu khác. Giữ private key ở thư mục secrets ngoài runtime. Với CA đã được backend tin cậy sẵn, có thể bỏ `resource_agent_ca_file`.

Có thể dùng các biến môi trường backend tương ứng `CONTRACK_RESOURCE_AGENT_URL`, `CONTRACK_RESOURCE_AGENT_TOKEN`, `CONTRACK_RESOURCE_AGENT_CA_FILE` nếu được truyền vào container. Lựa chọn “Cùng máy với Tool” luôn dùng địa chỉ đã được quản trị viên gắn với máy Tool; người dùng không thể đổi thành IP máy mở browser. Chứng chỉ cho các collector máy khác cũng phải được backend tin cậy; có thể dùng một CA bundle tại `resource_agent_ca_file`. Không tắt kiểm tra TLS.

Rebuild backend/frontend bằng launcher triển khai hiện tại, rồi reload UI. Collector là tiến trình riêng trên host, cần restart khi hai file collector được cập nhật. Việc rebuild container không tự khởi động tiến trình collector trên host.

Máy khác dùng cùng cơ chế, nhưng chạy collector và dùng cấu hình/token riêng trên máy đó. Trong UI chọn **Trên máy khác**, nhập địa chỉ HTTPS và token của máy ấy. Nếu PostgreSQL ở một máy thứ ba, collector Database phải được triển khai trên máy PostgreSQL, không gắn nhãn “Cùng máy” cho một kết nối DB trỏ sang thiết bị khác.

## API và kiểm tra

Các endpoint dưới `/api/contrack-environments/resources`:

- `GET`: kết nối đã lưu, quyền sửa và kết quả thu thập cuối cùng.
- `PUT /server`, `/database`, `/repository`: lưu từng kết nối, admin only, có kiểm tra revision chống ghi đè thay đổi của phiên khác.
- `POST /{resource}/collect`: đọc tài nguyên từ kết nối đã lưu. Không nhận lệnh shell, SQL tùy ý, đường dẫn máy đích hay lựa chọn OS từ browser.

Collector chỉ có `POST /collect`, xác thực Bearer token, nhận loại tài nguyên và tên DB đã giới hạn. Kết quả được kiểm tra schema/kích thước; không theo redirect và không gửi token qua proxy môi trường. Một lần đọc lỗi không thay kết nối hoặc lịch sử triển khai. Báo cáo cũ bị ẩn khi đổi kết nối, và lỗi thu thập không bị xóa tự động bởi polling của phần phiên bản.

Test backend gồm HTTP thật tới collector cục bộ, xác thực, read-only metadata, mã hóa token, đổi máy, revision, cache và quyền API. SQL PostgreSQL và việc triển khai thật trên server cần kiểm tra trong hạ tầng đích; test không tự sửa cấu hình hoặc kết nối server thật.
