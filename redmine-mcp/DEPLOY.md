# Triển khai Redmine MCP

Service chạy riêng, không phụ thuộc backend, DB hoặc Redis ConTrack. Người dùng tự cấu hình khóa Redmine trong MCP client.

## Chạy cùng CT Tool (khuyến nghị)

1. Thêm `REDMINE_MCP_ORIGIN=https://redmine-mcp.example.internal` vào `.env` ở thư mục gốc CT Tool. Thay bằng origin HTTPS nội bộ thực tế, không kèm `/mcp` hay dấu `/` cuối. Không commit `.env`.
2. Từ thư mục gốc, chạy cùng cả stack hoặc chỉ bật MCP mà không khởi động lại các service khác:

   ```powershell
   docker compose --profile mcp up -d --build
   # Hoặc chỉ chạy Redmine MCP:
   docker compose up -d --build redmine-mcp
   ```

   `docker compose up -d` như trước không bật MCP nếu chưa chọn profile.

## Chạy standalone

Trong thư mục `redmine-mcp`, sao chép `.env.example` thành `.env`, đặt `REDMINE_MCP_ORIGIN` rồi chạy `docker compose up -d --build`. Chọn một cách chạy; hai cách dùng cùng cổng mặc định.

## Mở truy cập qua HTTPS

Port mặc định chỉ bind `127.0.0.1:8010` (đổi bằng `REDMINE_MCP_PORT` nếu cần). Dùng reverse proxy HTTPS trên cùng máy, chuyển `/mcp` đến `http://127.0.0.1:8010/mcp`, giữ `Host` và hai header `X-Redmine-JP-API-Key`, `X-Redmine-VN-API-Key`. Chỉ cho truy cập LAN/VPN; không cache hoặc log các header khóa, truy vấn hay body.

Gửi URL MCP cho người dùng rồi kiểm tra bằng câu hỏi chỉ đọc. Thu hồi các khóa đã chia sẻ trước đó; không dùng chúng để thử.

Nếu từng thử bản cũ, bỏ cấu hình mount file tài khoản, cấu hình broker tại proxy và các biến môi trường liên quan. Xóa khóa cũ khỏi cấu hình client; bản này chỉ nhận header Redmine trực tiếp.

## Kiểm tra cục bộ

```powershell
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

Suite dùng Redmine giả, không kết nối hệ thống thật.
