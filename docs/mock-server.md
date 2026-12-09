# Mock MCP Evidence Gateway: luyện tập khi chưa có (hoặc mất kết nối) server thật

`day09 mock-server` chạy một MCP server local, nói **đúng giao thức và đúng evidence contract**
của Evidence Gateway thật:

- Bearer key `sk-team-...`;
- evidence envelope `day09-mcp-evidence-v1`;
- mỗi lời gọi bị giới hạn trong phạm vi một case;
- mọi lời gọi được ghi audit.

Dữ liệu là đơn hàng thật của bộ **Olist** (Kaggle), được BTC chọn lọc và tiêm thêm các tình huống
mà Olist không có: refund, trừ tiền trùng, thu thừa, xung đột nguồn dữ liệu.

> Mock chỉ dùng để luyện tập. Evidence của mock có dạng `ev_MOCK_...` nên **không nộp được**:
> `day09 package` sẽ từ chối. Trước khi nộp, phải chạy lại `day09 run` với `MCP_ENDPOINT` thật.

## 1. Lấy dữ liệu mock

Tải `l3a-mock-inputs-<version>.zip` từ GitHub Release, rồi giải nén vào root repo:

```bash
unzip l3a-mock-inputs-mock-olist-v1.zip -d .
day09 validate-inputs        # OK: l3a / mock-olist-v1 / 100 cases
```

ZIP chứa `case-set.json`, `inputs/L3A_MOCK_*.json` và `mock-data/world.json`.

**Không có đáp án** trong ZIP. Case mock có cùng 11 nhãn `primary_issue` với bài thật, nhưng
`case_id`, dữ liệu và cách viết lời khiếu nại khác bài thật.

Khi chuyển sang bài thật, giải nén ZIP input thật đè lên `case-set.json` và `inputs/`.

## 2. Chạy server

```dotenv
# .env
COMPETITION_TEAM_API_KEY=sk-team-mock_local_key_000001   # mock chấp nhận đúng key trong .env
MCP_ENDPOINT=http://127.0.0.1:8001/mcp
```

```bash
day09 mock-server                       # terminal 1: 127.0.0.1:8001/mcp
day09 mcp-tools                         # terminal 2
day09 run && day09 validate
```

Các tuỳ chọn để luyện retry và fallback:

```bash
day09 mock-server --fault-rate 0.05     # 5% lời gọi trả lỗi "503 service unavailable"
day09 mock-server --latency-ms 300      # thêm độ trễ cho mỗi lời gọi
```

## 3. Tool của mock

| Tool | Tham số (ngoài `case_id`) | `domain` |
| --- | --- | --- |
| `get_order` | `order_id` | order |
| `get_order_items` | `order_id` | item |
| `get_payments` | `order_id` | payment |
| `get_shipment` | `order_id` | shipment |
| `get_refunds` | `order_id` | refund |
| `get_seller` | `seller_id` | seller |
| `get_customer` | `customer_id` | customer |
| `get_product` | `product_id` | product |
| `get_policy` | `topic`: `refund`, `late_delivery`, `refund_sla`, `payments`, `data_sources` | policy |

Tên tool của server thật **có thể khác**. Luôn lấy danh sách bằng `day09 mcp-tools`, đừng
hard-code tên tool.

## 4. Hành vi cần biết

| Tình huống | Mock trả về | Code phía học viên xử lý thế nào |
| --- | --- | --- |
| Entity không tồn tại (nhưng thuộc case) | Evidence bình thường, `data.found=false`, có `warnings` | Đây là **bằng chứng của sự vắng mặt**: trích dẫn nó khi kết luận `insufficient_evidence` |
| Entity thuộc case khác | Tool error `... outside the scope of case ...` | `GatewayError(invalid_request)`, không retry |
| `--fault-rate` | Tool error `503 service unavailable, try again` | `ResilientGateway` tự retry |
| Sai hoặc thiếu key | HTTP 401; MCP client báo `Server returned an error response` | Kiểm tra `COMPETITION_TEAM_API_KEY` |

Audit nằm ở `mock-data/audit.jsonl`, mỗi lời gọi một dòng:
`team, case_id, tool, args, domain, evidence_ref, outcome`.

Đây là cách server thật kiểm tra provenance. Hãy đối chiếu `evidence_refs` trong output với file
này để tự phát hiện ref bịa hoặc ref dùng chéo case.

## 5. Giới hạn

- Mock không có scorer cho học viên. Điểm thật chỉ có trên Competition Workspace.
- Cache idempotency nằm trong bộ nhớ, và mỗi lần khởi động mock server sinh `run_id` mới.
