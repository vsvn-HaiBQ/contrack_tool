# SVN 1.14 cho repository demo đã tạo bởi tool

Áp dụng cho trường hợp `svnadmin` trên Linux host là 1.14.3 nhưng `svnserve` trong container `svn-server` là 1.9.7, gây `E160043` khi đọc repo. Dịch vụ mới chỉ phục vụ repo demo qua `svn://`; HTTP/SVNAdmin của container cũ tiếp tục dùng cổng 8080. Không thay cả image cũ bằng image mới vì image mới không chứa Apache/SVNAdmin.

Image mới được build từ Ubuntu 24.04 và cài gói Subversion 1.14 của Ubuntu. Build kiểm tra phiên bản thuộc dòng 1.14; không chỉnh định dạng repo, UUID, file cấu hình repo hoặc dữ liệu DB. Nguồn: [Ubuntu Noble: subversion](https://packages.ubuntu.com/noble/subversion), [Apache: FSFS format 8](https://subversion.apache.org/docs/release-notes/1.10#fsfs-format8).

## 1. Chuẩn bị file và build trước

Cập nhật các file `deploy/contrack-environments/compose.svn-demo.yaml` và thư mục `deploy/contrack-environments/svn-demo/` lên Linux cùng cấu trúc trong repository, rồi chạy:

```bash
cd /home/vsvndev/contrack_tool
export CT_ENV_ROOT=/home/vsvndev/Contrack-Recreate/contrack-env
export CT_SVN_UID="$(id -u vsvndev)"
export CT_SVN_GID="$(id -g vsvndev)"

test -d "$CT_ENV_ROOT/runtime/repositories/masked-dumps"
docker compose -p contrack-svn-demo -f deploy/contrack-environments/compose.svn-demo.yaml config --quiet
docker compose -p contrack-svn-demo -f deploy/contrack-environments/compose.svn-demo.yaml build svn-demo
```

Chỉ tiếp tục nếu các lệnh thành công. Bước build cần truy cập Ubuntu image và kho package; chưa đổi container SVN đang chạy. Lưu các giá trị UID/GID vào cấu hình triển khai khi dùng giá trị khác 1000, để các lần cập nhật dùng cùng user của SSH runner. Giữ quyền sở hữu thư mục do tool tạo, không dùng `chmod -R 777`.

## 2. Chuyển cổng 3690 sang dịch vụ demo mới

Nếu trước đó đã công bố `3690:3690` trong service `svn` của container cũ, cần bỏ mapping này để dịch vụ mới sử dụng cùng địa chỉ/port. Giữ nguyên mapping HTTP `8080:80`, image cũ và các volume hiện có. Các client đang truy cập repository cũ qua `svn://...:3690` cần được tính tới khi chuyển cổng: dịch vụ mới chỉ phục vụ thư mục masked-dumps của tool. Repository cũ qua HTTP vẫn dùng container cũ.

Trước khi recreate container cũ, lưu cấu hình authentication/SVNAdmin còn nằm trong writable layer. Các lệnh sau không sửa file trong container:

```bash
export CT_SVN_CONFIG_BACKUP="/home/vsvndev/Contrack-Recreate/backups/svn-config-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$CT_SVN_CONFIG_BACKUP"
chmod 700 "$CT_SVN_CONFIG_BACKUP"
docker cp svn-server:/etc/subversion "$CT_SVN_CONFIG_BACKUP/subversion"
docker cp svn-server:/opt/svnadmin/data "$CT_SVN_CONFIG_BACKUP/svnadmin-data"
```

Chỉ tiếp tục khi đã lưu được cấu hình. `./data:/home/svn` và các mount `dav_svn.conf`/`scripts` trong Compose cũ phải được giữ nguyên tại đúng thư mục/project Compose đang chạy. Kiểm tra mount bằng `docker inspect svn-server --format '{{json .Mounts}}'`.

Trong file Compose **SVN cũ**, phần port sau khi sửa chỉ còn:

```yaml
ports:
  - "8080:80"
```

Tại đúng thư mục chứa Compose SVN cũ, áp dụng riêng service `svn`, rồi khôi phục cấu hình đã lưu vào container được tạo lại:

```bash
docker compose config --quiet
docker compose up -d --no-deps svn
docker cp "$CT_SVN_CONFIG_BACKUP/subversion/." svn-server:/etc/subversion/
docker cp "$CT_SVN_CONFIG_BACKUP/svnadmin-data/." svn-server:/opt/svnadmin/data/
docker restart svn-server
docker port svn-server
```

Kiểm tra HTTP/SVNAdmin và repository HTTP cũ bằng tài khoản đang sử dụng trước khi tiếp tục. Không chạy `docker compose down -v` hoặc xóa repo. Giữ nguyên thư mục backup; nó có thể chứa cấu hình tài khoản nên không gửi nội dung lên chat.

Nếu port 3690 do dịch vụ khác chiếm, kiểm tra và phối hợp chuyển cổng trước khi chạy dịch vụ demo mới. Không tự dừng một service chưa xác định.

## 3. Chạy SVN demo 1.14

Trong cùng terminal đã export các giá trị ở bước 1:

```bash
cd /home/vsvndev/contrack_tool
docker compose -p contrack-svn-demo -f deploy/contrack-environments/compose.svn-demo.yaml up -d --no-build svn-demo
docker exec contrack-svn-demo svnserve --version --quiet
docker port contrack-svn-demo
```

Phiên bản phải thuộc dòng 1.14. Dịch vụ đọc đúng thư mục đã tạo:

| Vị trí | Đường dẫn |
| --- | --- |
| Host | `/home/vsvndev/Contrack-Recreate/contrack-env/runtime/repositories/masked-dumps` |
| Container mới | `/srv/svn/masked-dumps` |
| SVN root | `/srv/svn` |
| URL gốc của tool | `svn://10.166.136.7:3690/masked-dumps` |

Trong `host-switch.json`, giữ nguyên `masked_dumps.repositories_root` là `runtime/repositories/masked-dumps` và `public_url` là `svn://10.166.136.7:3690/masked-dumps`. Không thêm environment ID hoặc repo key vào URL gốc.

Mặc định tool tạo tài khoản `demo` / `ConTrackDemo@2026!` trong `conf/` của từng repo; tài khoản đọc/commit này dùng được qua volume hiện có, không cần mount thêm file mật khẩu. Đọc anonymous vẫn được giữ cho bước kiểm tra của tool. Nếu có `svn_password_file` riêng trong host config, cấu hình ngoài được ưu tiên: mount thêm chính file đó vào container mới, chỉ đọc và **cùng đường dẫn tuyệt đối** đã được ghi trong `conf/svnserve.conf` của repo. User của container cần đọc được file đó. Xem [hướng dẫn tài khoản demo](contrack-svn-demo-account-vi.md).

## 4. Kiểm tra rồi tiếp tục job hiện tại

Lấy URL đầy đủ từ kế hoạch đang lỗi và chạy `svn info --non-interactive` trên Linux host. Ví dụ, thay hai phần `<...>` bằng thư mục thật:

```bash
svn info --non-interactive 'svn://10.166.136.7:3690/masked-dumps/<environment-id>/<repository-key>'
```

Kết quả phải có Repository UUID và Revision. So sánh với `svnlook uuid` trên host nếu cần; tool cũng tự kiểm tra hai UUID trùng nhau.

Khi chỉ đổi reader SVN 1.9.7 sang 1.14, giữ nguyên repo, URL và kế hoạch, bấm **Thử lại tạo môi trường** trong job đang lỗi. Không cần upload dump hoặc restore DB lại. Job tái sử dụng repo đã import và tiếp tục kiểm tra/mapping.

Nếu cần quay về dịch vụ cũ, dừng riêng service `svn-demo` để giải phóng 3690, sau đó khôi phục mapping port trong đúng Compose cũ. Reader 1.9.7 vẫn không đọc được repo format 8; không chỉnh tay `db/format` để ép đọc.
