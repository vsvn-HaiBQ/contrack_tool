# Product UUID trùng trong tree-files

## Nguyên nhân đã xác nhận trong bộ sinh sample

`tree` có primary key `(project_id,branch_uuid,domain_uuid,tree_uuid)`. Việc tạo `tree_uuid` mới chỉ bảo đảm khóa chính này không trùng; không bảo đảm `product_uuid` duy nhất trong danh sách file của client. Trước bản sửa, luồng seed giữ nguyên product của seed hoặc luồng joined_fk quay vòng parent pool, nên có thể gán một product cho nhiều tree mới. Các FK rời rạc tới product/file/repository cũng chưa bảo đảm ba giá trị thuộc cùng một bộ.

ZIP đang có `file=12`, `product=10`, `tree=14` trong một nhánh. Đây không phải bằng chứng khách hàng có dữ liệu sai: tổng tree có thể bao gồm folder hoặc các phiên bản tag. Tuy nhiên, không thể biến cả 14 dòng thành 14 file-bearing tree bằng cách quay vòng 10 product. Bộ sinh mới chỉ tạo file-bearing tree trên product chưa được dùng, không tự đoán folder hoặc tạo thêm product để lấp tổng. Preview hiển thị phần mục tiêu không thể sinh trong **Relationship limits applied**, giữ nguyên số đo gốc.

## Bằng chứng từ source ConTrack local

Các đường dẫn sau được đọc, không sửa; cần đối chiếu đúng commit/build của WAR trên server trước khi kết luận query đang triển khai.

- Source snapshot `Branh5.2.0/8383/ConTrack`: `FileService.java:1181` gọi `getTreeFilesByProjectIdAndBranchUuid(projectId,branchUuid)` không truyền user. Trong `repositories/impl/FileRepositoryImpl.java`, method bắt đầu dòng 116, các lời gọi `buildUserTagLeftJoin`, `buildTagFilterCondition` và bind `userId` đang comment. Query thực tế trong file này JOIN `Tree t` / `File f` theo đủ project/branch/file, lọc project/branch và `domain_uuid != 'unmanaged'`.
- Query SELECT DISTINCT cả `t.product_uuid`, `t.tree_uuid`, `t.domain_uuid` và các cột file. Hai dòng có cùng product nhưng khác tree/domain vẫn là hai dòng DISTINCT. Thêm DISTINCT không giải quyết hợp đồng dictionary của client.
- Snapshot `Branch5.2.1/ConTrack` và `Branch5.2.2/.../ConTrack` có dùng filter user/tag trong cùng method. `UserTagQueryBuilder.java:480` JOIN `branch_in_repository` theo project/branch/repository, rồi JOIN `user_tag` theo ba khóa đó và user. Điều kiện dòng 502 chọn `t.tag_uuid = ut.tag_uuid` khi user có tag; nếu không thì chỉ chọn `t.tag_uuid IS NULL`.
- JOIN trên không dùng `branch_in_repository_uuid`, trong khi entity `UserTag` có khóa gồm cả trường này. Khi một user có nhiều selection/tag cho cùng repository, query có thể chọn nhiều phiên bản tree. Chỉ thêm cột JOIN không được coi là bản sửa đã chứng minh đúng: còn phải xác định registration/nhánh repository nào ứng với file theo nghiệp vụ.
- Client `FileRepositoryAPIImpl.cs` gọi `Keys.Add(new NodeKey(file.ProductUuid),newFileInfo)`; có nhánh kiểm tra RepositoryUuid nhưng không thể dựa vào đó để bỏ qua lỗi hợp đồng API.

SHA-256 của hai file thuộc snapshot 5.2.0 đã đọc:

```text
FileRepositoryImpl.java: f65b682accfcf2c0fd686afef88af1270e74bede590da40cbbc9f59961c5c258
FileRepositoryAPIImpl.cs: 13ddad3b24fd07f0cb40ec9b9b2650205f31eff82183c9743b5bd1db95863918
```

Các hash này xác định file local, không chứng minh binary WAR đang chạy có cùng nội dung.

## Thay đổi trong tool

- Bổ sung khóa phân bổ **chỉ cho dòng sinh mới** `(project_id,branch_uuid,product_uuid)`. Lấy product chưa được tree sử dụng trong đích, không quay vòng và không áp unique constraint này lên các phiên bản tag đã có.
- Tuple sinh mới kết hợp `tree.product_uuid/file_uuid` với chính product đó; repository lấy cùng bộ từ file. Không chọn file và product độc lập.
- Dữ liệu thống kê không chứa payload theo tag, nên tree mới mặc định thuộc current view `tag_uuid=NULL`, không sao chép tag của seed sang repository khác. Schema không hỗ trợ NULL/tag FK cần rule được xem xét; không nới lỏng FK.
- Không đổi product UUID đã có, không sửa product/element/trace và không cần remap các liên kết đó. Không gộp theo file UUID: một file chứa nhiều product vẫn có nhiều record hợp lệ.
- Với schema có `user_tag`, giữ các registration/version baseline để audit theo selection; không coi mọi registration trùng ba khóa repository là lý do xóa dữ liệu. Dòng registration sinh mới vẫn dùng tuple chưa đăng ký.
- Preview, Build và Validate/Activate chạy audit. Preview có mục **Tree-files / user-tag audit**; mỗi job ghi `tree-files-audit.json`. Projection user/tag đang xét, mapping current view sai hoặc query chưa được xác định trong trường hợp hai projection cho kết quả khác nhau sẽ chặn với `SAMPLE_TREE_FILES_INVALID` trước khi Activate. Nhóm cùng tag được báo riêng; không suy ra request của user từ một GROUP BY toàn bảng.

## Nội dung audit và UUID bị ảnh hưởng

Mỗi report gắn `table`, `where.project_id`, `where.branch_uuid` và gồm:

- `unfiltered_duplicates`: product UUID lặp khi không lọc tag. Chỉ trùng giữa các tag khác nhau chưa đủ để kết luận dữ liệu sai.
- `same_tag_duplicates`: product UUID lặp trong cùng một tag, phân biệt NULL và chuỗi rỗng.
- `user_tag_duplicates`: projection trùng theo filter thực tế của QueryBuilder, kèm user ID. User NULL trong report đại diện cho ngữ cảnh không có user_tag, không phải một request anonymous.
- `user_tag_selections`: các selection liên quan, gồm branch_in_repository_uuid và tag_uuid, để nhận diện chọn nhiều phiên bản.
- `bindings`: các tree/file/domain/repository/tag liên quan tới nhóm product trùng trong đúng scope.
- `current_mapping_conflicts`: current/untagged tree không khớp product.file_uuid hoặc repository của file. Không diễn giải khác biệt file của tag lịch sử thành lý do rewrite hàng loạt.

Audit mô phỏng hai query từ source, không thay thế response HTTP thực tế. Nó kiểm tra từng user có selection trong scope, cùng một ngữ cảnh không có selection, không giả định đó chính là user của request lỗi. Nếu chỉ projection không filter bị trùng còn user/tag hợp lệ, tool giữ nguyên các tag và chặn để xác minh query WAR, thay vì kết luận dữ liệu tag phải bị xóa. Report giới hạn 101 nhóm và 301 binding/selection; khi chạm giới hạn cần tiếp tục kiểm tra trong DB.

Sau khi đối chiếu đúng source/WAR hoặc response API, quản trị viên có thể thêm `tree_files_query_mode` vào object `data_samples` hiện có trong `config/host-switch.json`:

```json
"data_samples": {
  "max_rows": 50000000,
  "batch_rows": 100000,
  "tree_files_query_mode": "user_tag"
}
```

Giá trị hỗ trợ: `unknown` (mặc định), `unfiltered`, `user_tag`. Phải chọn theo query **thực sự triển khai**. Đặt `user_tag` không tự thêm filter vào Java/WAR và không được dùng để ép Activate khi API thật vẫn trả trùng. Với `unknown`, dữ liệu không trùng ở cả hai projection vẫn đi tiếp; kết quả khác nhau bắt buộc xác minh query trước. Với `unfiltered`, mọi nhóm product trùng trong projection không filter đều bị chặn. Với `user_tag`, kiểm tra theo selection và yêu cầu bảng user/tag phù hợp; các tag hợp lệ khác được giữ nguyên.

Chưa có response/DB thực tế trong phiên sửa source này, nên chưa thể liệt kê UUID thật đang lỗi trên server. UUID trong kiểm thử đều là dữ liệu giả. Để hoàn tất đối chiếu cần response `GET /api/projects/{project_id}/branches/{branch_uuid}/tree-files`, project/branch, user và tag của request hoặc report audit mới; không gửi token/cookie/password.

## Áp dụng và kiểm tra

1. Cập nhật backend/frontend và đồng bộ bốn helper `host_runner.py`, `sample_runner.py`, `sample_profile.py`, `source_model.py`, giữ nguyên cấu hình triển khai/root/volume/history.
2. Chạy Preview mới và mở audit để lấy các UUID thực tế. Nếu nguồn đã chứa tree trùng do dataset cũ, tool báo lỗi; **không tự xóa, đổi UUID hoặc chọn một dòng tùy ý** vì các tree cùng product có thể khác tag/domain và source thống kê không đủ để suy ra cách chia lại element/trace.
3. Để tạo lại phần sample, Switch về baseline sạch/original tương thích rồi Import/Apply destination → Preview → Build mới → Validate → Activate. Không lấy dataset đang lỗi làm seed rồi chỉ Build nối tiếp mà mong các duplicate cũ tự biến mất. Bản DB cũ giữ nguyên để đối chiếu/rollback.
4. Nếu audit chứng minh chỉ query bỏ filter hoặc selection nhiều tag làm trùng, sửa query/selection theo đúng version ứng dụng sau khi đối chiếu WAR; không làm sạch bằng cách xóa tag hợp lệ. Tool không sửa source Java/C# nằm ngoài repository này.
5. Gọi lại API bằng đúng user/tag trước đó, group response theo productUuid, kết quả phải không có nhóm count > 1. Sau đó mở/refresh cùng project trên client.

Kiểm thử PostgreSQL nhúng đã tái hiện DISTINCT vẫn trùng, cùng product ở nhiều branch/project nhưng scope chỉ lấy đúng đích, hai tag hợp lệ chỉ chọn một theo user, trường hợp nhiều selection làm query chọn cả hai tag, mapping file/repository sai, và sinh mới không trùng dù một file chứa nhiều product. Đã kiểm tra Validate và chặn Activate. Chưa kết nối DB/API hoặc chạy client thật của Linux server.
