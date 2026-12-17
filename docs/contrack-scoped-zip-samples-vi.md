# Tạo sample theo project và branch trong ZIP

Tool đọc phần thống kê mới trong ZIP của công cụ thu thập, gồm:

- `database/project_branch_profile.csv` và section `database_project_branch_profile` trong `profile.json`.
- `database/scope_info.json` và section `database_scope_info` nếu có. Hai bản phải thống nhất.
- Các file toàn DB vẫn được kiểm tra. Khi có thống kê project/branch, số lượng toàn DB chỉ là tham khảo, không dùng làm mục tiêu sinh dữ liệu.

CSV dùng các cột `status,reason,is_sample,scope,project_id,project_name,branch_id,branch_name,schema,table,row_count,count_method,mapping_version`. Hiện hỗ trợ các dòng đo thành công `Collected` hoặc `Exact`, `count_method=exact`, số nguyên không âm. Dòng không đo được không bị diễn giải thành 0; import dừng và giữ thông báo để sửa export. CSV và JSON phải khớp cả tên, phạm vi và số đếm. Một bảng trong một project không được đồng thời khai báo tổng project và tổng branch vì sẽ đếm chồng.

## Đánh giá ZIP cập nhật

Bản ZIP đã kiểm tra có 155 thống kê toàn DB và 88 thống kê của một project/branch. Tổng mục tiêu của phần branch là **18.022**, khác tổng ước lượng toàn DB **2.482.736**. Ví dụ: file 12, product 10, element 4.403. Các con số này là tổng mong muốn trong phạm vi đích, không phải số record cộng thêm và cũng không bảo đảm mọi bảng sẽ được model cho phép sinh.

Metadata của collector có hai điểm cần sửa ở công cụ thu thập:

- `scope_mode=all_projects_branches` dù file chi tiết chỉ có một context. Tool chỉ dùng những context thực sự có trong CSV, không suy ra các project/branch còn lại.
- Section project/branch ghi `Unavailable/Redacted` trong khi 88 dòng con ghi `Collected/None`, đếm exact. Tool hiển thị cảnh báo rõ ràng và chỉ dùng các dòng chi tiết đã đối chiếu CSV/JSON; không coi section này là export đầy đủ của toàn khách hàng.

`mapping_version=contrack_current_522_v1` là thông tin nguồn của collector, không thay thế schema của baseline đang chọn. Schema 5.2.0 vẫn dùng model 5.2.0 và đối chiếu với cột/khóa thực tế. Bảng không tương thích hoặc thiếu seed nghiệp vụ sẽ chặn Preview thay vì tự tạo schema hay giá trị nghiệp vụ.

## Cách thao tác

1. Cập nhật backend/frontend bằng cấu hình triển khai Switch Version đang dùng, giữ nguyên root, volume, environment.yaml và dữ liệu lịch sử. Cập nhật đồng bộ bốn helper trên host: `host_runner.py`, `sample_runner.py`, `sample_profile.py`, `source_model.py`. Fingerprint của backend và helper phải khớp. Không dùng Preview hoặc dataset cũ để kiểm tra chính sách mới.
2. Switch môi trường thành công, Current environment ở trạng thái RUNNING.
3. Chọn project/branch baseline mà tài khoản client có quyền truy cập. Project nên được chuẩn bị hợp lệ trên ConTrack, có cấu hình domain, repository, đăng ký repository theo branch và các seed nghiệp vụ cần cho chức năng muốn kiểm thử. Tool không sao chép tài khoản, password hay quyền từ ZIP.
4. Import ZIP rồi bấm **Preview generation plan**. Preview đầu chưa cho Build vì chưa chọn đích.
5. Trong **Destination project / branch**, ánh xạ mỗi context nguồn vào project/branch có sẵn. ID nguồn không cần tồn tại trong baseline; tool dùng ID đích có thật. Không gộp hai nhánh nguồn vào cùng một nhánh đích; các nhánh của một project nguồn phải nằm trong cùng một project đích.
6. Bấm **Apply destinations to a new recipe**, sau đó **Preview generation plan** lại. Recipe cũ và ZIP gốc không bị ghi đè. Bảng **Counts by destination** hiển thị Imported, Existing, Target, Additional cho từng bảng/đích. Ví dụ nhánh đích có 1.000 element, mục tiêu 4.403 thì Additional là 3.403; nếu có 5.000 thì giữ 5.000.
7. Xử lý hết blocker. Parent/configuration bị thiếu phải chuẩn bị trong baseline/đích; không tự tạo user, quyền, XML hay cấu hình repository từ số đếm. Với recipe theo scope, chỉnh tổng parent toàn DB bị chặn vì không xác định được parent thuộc nhánh nào.
8. **Build Data Sample → Validate → Activate dataset**. Không switch hoặc Activate dataset khác giữa các bước vì guard nguồn sẽ báo `SAMPLE_SOURCE_CHANGED`. Activate mới chuyển JDBC/Tomcat sang DB sample; Build riêng chưa áp dụng lên ứng dụng.
9. Đăng nhập client bằng tài khoản baseline, chọn project/branch đích và kiểm tra danh sách file/product/element, trace và chức năng cần dùng. Health HTTP và Validate không thay thế kiểm thử nghiệp vụ của client.

## Quy tắc sinh và giới hạn

### Status vượt số trace

Trong ZIP đã cung cấp, `inter_process_trace=1` nhưng `inter_process_trace_status=16`. Source ConTrack dùng cùng bộ khóa sáu cột cho trace/status; `InterProcessTraceStatusService.save` chỉ lưu status khi trace tương ứng tồn tại. Theo lựa chọn giữ mục tiêu trace của người dùng, Preview giới hạn status sample theo số trace có sẵn hoặc dự kiến trong **đúng phạm vi đích**: trường hợp này là **1 status**, hiển thị **15 dòng yêu cầu không sinh** trong **Relationship limits applied**. Các số đo 1/16 của ZIP vẫn giữ nguyên trong profile và lịch sử; không tự nâng trace lên 16.

Quy tắc áp dụng cho `in_process_trace_status` và `inter_process_trace_status` của recipe theo project/branch, sau khi đối chiếu model/khóa live. Parent thiếu số đo hoặc protected chỉ dùng số trace baseline của đích. Nếu baseline đã có nhiều trace hợp lệ hơn mục tiêu ZIP thì dùng số đó để tính giới hạn. Không xóa status baseline; status baseline không có trace tương ứng vẫn bị kiểm tra liên kết chặn. FK vật lý và quy tắc kiểm tra không bị nới lỏng. Dùng Preview/Build mới sau khi đồng bộ helper; dataset Build thất bại trước bản sửa không được Activate.

Nếu một bảng khác vẫn hết tổ hợp khóa, thông báo job và run.log ghi thêm tên bảng, khóa phân bổ, Existing / Target / Actual / Missing và destination. Không chỉ dựa vào tổng số dòng của bảng cha: tổ hợp khóa phải tồn tại trong cùng project/branch và chưa được dùng.

### Các quy tắc còn lại

- Chỉ thêm dòng trong phạm vi được ánh xạ; không lấy tổng toàn DB nhân cho mỗi project/branch. Bảng không có phép đo scoped giữ baseline. Dòng ngoài phạm vi không nhận thêm dữ liệu.
- Seed row cũng lấy trong đúng project/branch đích. Khi nhánh chưa có seed, bộ sinh chỉ dùng parent tuple hợp lệ của cùng project/branch, cùng các rule và default được cho phép. Parent ở nhánh khác không được dùng thay. Reference nullable không có parent trong scope được đánh giá riêng theo scope.
- File sample chỉ tham chiếu repository đã đăng ký trong branch đích. Mỗi bộ `(project_id,branch_uuid,repository_uuid)` trong `branch_in_repository` phải duy nhất. Không tự đăng ký repository thật trên server ngoài.
- Validate kiểm tra cả tổng bảng, mục tiêu từng scope, FK vật lý và các liên kết sampling. Thay đổi số lượng ở nhánh khác không thể bù cho nhánh đích bị thiếu.
- Quy tắc làm sạch đã được duyệt trước đây vẫn áp dụng trong DB clone: loại dòng mất project ở các bảng đủ điều kiện và bổ sung filename sample cho `file.repository_path` rỗng. Preview hiển thị số loại; DB nguồn và source.dump giữ nguyên. Lỗi liên kết khác trong baseline vẫn có thể chặn Preview/Validate, kể cả khi nằm ngoài nhánh muốn tăng dữ liệu.
- Tên `sample_<hash>.dat` không tạo file thật trong repository. Muốn client mở nội dung file phải có file thật và đường dẫn/cấu hình repository tương ứng. Thống kê không chứa XML, nội dung tài liệu, phân phối giá trị hay đầy đủ trạng thái nghiệp vụ; tool không thể tái tạo toàn bộ ứng dụng chỉ từ số đếm.
- Tối đa 20 context, 1.000 dòng thống kê scoped/recipe; danh sách lựa chọn tối đa 2.000 branch và 2.000 project mỗi schema. Baseline lớn hơn cần thu gọn để demo. Giới hạn ZIP và giới hạn số dòng sample hiện có vẫn áp dụng.

Đã kiểm tra bằng dữ liệu kiểm thử và PostgreSQL nhúng: hai project/branch đích, một branch UUID lặp ở project khác, nhánh có seed và nhánh trống, sinh đăng ký repository trước file, lookup nullable chỉ tồn tại ngoài scope, giữ nguyên nhánh không chọn, mục tiêu 0 và baseline lớn hơn mục tiêu. Chưa thực hiện thao tác trên PostgreSQL/Tomcat/client thật của Linux server.
