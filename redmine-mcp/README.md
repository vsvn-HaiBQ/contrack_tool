# Kết nối Redmine MCP

## Bắt đầu trong 2 bước

1. Trong ứng dụng AI, thêm server **Streamable HTTP**. Nhập URL HTTPS do quản trị viên cung cấp, ví dụ `https://redmine-mcp.example.internal/mcp`.
2. Lấy API key trong **My account → API access key** trên từng Redmine. Thêm khóa vào phần **Headers** của client: `X-Redmine-JP-API-Key` cho JP, `X-Redmine-VN-API-Key` cho VN. Chỉ thêm header cho dự án bạn sử dụng. Để phân tích đầu bài JP và tìm ticket VN tương ứng, thêm cả hai.

Thử hỏi: **“Phân tích yêu cầu ticket 7824.”** Không dán khóa vào chat. Máy cần ở mạng nội bộ hoặc kết nối VPN.

Không cần đăng nhập ConTrack, token MCP riêng hoặc cấu hình tài khoản trên server. Kết nối và xem danh sách tool không cần khóa; đọc hoặc ghi ticket cần khóa của đúng dự án. JP luôn chỉ đọc; VN chỉ ghi khi tài khoản Redmine có quyền.

<details>
<summary>Ví dụ cấu hình VS Code</summary>

Mở **MCP: Open User Configuration** và thêm cấu hình dưới đây. Thay URL ví dụ bằng URL của bạn. VS Code sẽ hỏi khóa; không lưu khóa thật trong JSON. Nếu chỉ dùng một dự án, bỏ header và input của dự án kia.

```json
{
  "inputs": [
    { "id": "redmine-jp-key", "type": "promptString", "description": "Redmine JP API key", "password": true },
    { "id": "redmine-vn-key", "type": "promptString", "description": "Redmine VN API key", "password": true }
  ],
  "servers": {
    "redmine": {
      "type": "http",
      "url": "https://redmine-mcp.example.internal/mcp",
      "headers": {
        "X-Redmine-JP-API-Key": "${input:redmine-jp-key}",
        "X-Redmine-VN-API-Key": "${input:redmine-vn-key}"
      }
    }
  }
}
```

</details>

## Dành cho quản trị viên

1. Thêm `REDMINE_MCP_ORIGIN=https://redmine-mcp.example.internal` vào `.env` ở thư mục gốc CT Tool. Thay bằng origin HTTPS thực tế, không kèm `/mcp` hoặc dấu `/` cuối.
2. Từ thư mục gốc, chạy `docker compose up -d --build redmine-mcp`. Để chạy cùng toàn bộ CT Tool, dùng `docker compose --profile mcp up -d --build`.
3. Cấu hình reverse proxy HTTPS chuyển `/mcp` tới `http://127.0.0.1:8010/mcp`, giữ nguyên `Host` và các header API key. Mapping `8010:8010` mở cổng trên mọi interface của máy chủ; dùng firewall để chặn truy cập trực tiếp từ bên ngoài vào cổng `8010`. Chỉ cho người dùng truy cập qua HTTPS nội bộ/LAN/VPN, và không ghi API key vào log.

## Tool và quy tắc

| Đọc | Ghi — chỉ VN |
|---|---|
| `list_issues`, `search_issues`, `get_issue`, `get_issue_tree`, `find_vn_by_jp`, `list_members`, `get_issue_metadata` | `create_vn_issue`, `update_vn_issue`, `comment_vn_issue`, `create_vn_subtask`, `relate_vn_issues` |

JP là đầu bài; VN là nơi thực hiện. Tìm cả ticket VN mở và đóng có mã JP nguyên vẹn trong 15 ký tự đầu tiêu đề. Khi phân tích, AI đọc con trực tiếp, không đọc cháu và không tự ghi. Nếu ghi theo mã JP, đúng một kết quả thì dùng ticket đó; nhiều kết quả phải chọn, không có thì dừng.
