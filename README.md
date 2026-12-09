# K4 L3A — Multi-Agent MCP + A2A

## Mục tiêu

Xây dựng hệ thống multi-agent điều tra khiếu nại thương mại điện tử.

Agent phải:

- đọc yêu cầu của khách hàng;
- lấy dữ liệu có thẩm quyền qua MCP Evidence Gateway;
- phối hợp giữa các agent để đưa ra kết luận;
- tạo output và trace đúng public contract.

Customer message không phải ground truth. Không được tự đoán dữ liệu hoặc tạo `evidence_ref` giả.

Ngoài bài chính (có chấm điểm) còn có 2 bài nâng cao **không tính điểm**: MCP Apps và AG-UI.
Xem [mục 8](#8-bài-tập-nâng-cao).

## Dữ liệu

Tham khảo dữ liệu tại: https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce

## Quy tắc đặt tên

Làm nhóm hoặc cá nhân, khi fork về các bạn giữ nguyên tên gốc repo, không đổi tên

## 1. Cài đặt

Yêu cầu Python 3.11 trở lên.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
# Tuỳ chọn, nếu dùng LLM: python -m pip install -e ".[dev,llm]"
cp .env.example .env
```

Kiểm tra (không cần key hay input):

```bash
pytest -q
day09 --help
day09 simulate   # giả lập lỗi MCP/LLM: so sánh naive và resilient
```

## 2. Đăng ký team

1. Mở `/register` trên Competition Workspace.
2. Điền tên team, mã học viên và các thành viên.
3. Nhập registration code của lớp.
4. Lưu Team API Key dạng `sk-team-...` được hiển thị sau khi đăng ký.

Điền thông tin thật vào `.env`:

```dotenv
COMPETITION_API_URL=http://127.0.0.1:8081
COMPETITION_TEAM_API_KEY=sk-team-your_key
MCP_ENDPOINT=http://127.0.0.1:8001/mcp
```

## 3. Tải input

Tải ZIP input **L3A** từ GitHub Release và giải nén vào root repo:

```bash
unzip l3a-inputs-<version>.zip -d .
day09 validate-inputs
```

Cấu trúc đúng:

```text
case-set.json
inputs/
├── L3A_CASE_001.json
├── ...
└── L3A_CASE_100.json
```

### Luyện tập offline với mock MCP server

Khi chưa có (hoặc mất kết nối) Evidence Gateway thật, dùng bộ case mock dựng từ dữ liệu Olist và
chạy `day09 mock-server` ở local. Mock có cùng giao thức và evidence contract với server thật,
nhưng ref `ev_MOCK_...` **không nộp được**. Hướng dẫn: [`docs/mock-server.md`](docs/mock-server.md).

## 4. Sử dụng MCP

MCP Gateway cung cấp evidence về order, item, payment, shipment, seller và policy. Mọi call sẽ được server audit nên mọi người lưu ý config đúng để đảm bảo quyền lợi

Xem các tool hiện có:

```bash
day09 mcp-tools
```

Ví dụ gọi tool trong `workflow.py`:

```python
evidence = await gateway.call(
    "get_order",
    case_id=case["case_id"],
    order_id=order_id,
)

evidence_ref = evidence["evidence_ref"]
order_data = evidence["data"]
```

Khi dùng evidence để đưa ra kết luận, ghi lại trong trace:

```python
trace.emit(
    case_id=case["case_id"],
    event_type="tool_result_consumed",
    actor="order-agent",
    tool_name="get_order",
    evidence_refs=[evidence_ref],
)
```

Quy tắc quan trọng:

- luôn truyền đúng `case_id`;
- dùng tool discovery, không đoán tên tool;
- không sửa hoặc tự tạo `evidence_ref`;
- không dùng evidence chéo case;
- chỉ trích dẫn evidence thật sự hỗ trợ kết luận.

`gateway` truyền vào `solve_case` là `ResilientGateway`:

- gọi lại cùng `(case_id, tool, args)` sẽ nhận lại cùng evidence, server không bị gọi thêm (idempotency);
- lỗi tạm thời (timeout, 5xx, 429) được retry tối đa 3 lần;
- nguồn vẫn không truy cập được thì `gateway.call(...)` raise `GatewayError`, và CLI ghi fallback
  `insufficient_evidence` cho case đó;
- muốn agent tự xử lý lỗi thay vì raise, dùng `gateway.try_call(...)` (trả `ToolOutcome`):

```python
outcome = await gateway.try_call("get_order", case_id=case["case_id"], order_id=order_id)
if not outcome.ok:
    ...  # hạ cấp kết luận (needs_investigation), không đoán dữ liệu
```

Nếu dùng LLM (ví dụ để đọc lời khiếu nại), luôn gọi qua `llm_gateway.py` và luôn có `fallback`
bằng luật. Xem [`docs/resilience.md`](docs/resilience.md).

## 5. Xây dựng multi-agent workflow

Triển khai tại:

```text
src/student_agent/workflow.py
```

Hàm chính:

```python
async def solve_case(case, gateway, trace) -> dict:
    ...
```

Gợi ý có thể tổ chức các vai trò:

- coordinator;
- order/item agent;
- payment agent;
- shipment agent;
- policy agent;
- verifier.

Competition không chấm tên framework hay số lượng class. Scorer đánh giá kết quả, evidence và sự phối hợp thể hiện trong trace.

Hoàn thiện mô tả thiết kế trong `ARCHITECTURE.md`.

### Độ bền: idempotency, retry, fallback, LLM gateway

`day09 run` bọc MCP Gateway bằng `ResilientGateway`. Gateway này cache theo idempotency key,
retry có giới hạn với lỗi transient, và khi một case không lấy được evidence thì ghi fallback
`insufficient_evidence` thay vì làm dừng cả lần chạy. LLM là tùy chọn, và phải đi qua
`llm_gateway.py` với rule fallback.

Kiểm thử offline, không cần key hay input:

```bash
day09 simulate
```

Chi tiết và checklist sau khi triển khai: [`docs/resilience.md`](docs/resilience.md).

Sau khi hoàn thành bài chính, xem thêm [mục 8: Bài tập nâng cao](#8-bài-tập-nâng-cao).

## 6. Chạy và kiểm tra

```bash
day09 run
day09 validate
```

Kết quả được tạo tại:

```text
outputs/<case_id>.json
traces/trace.jsonl
```

Cuối lần chạy, `day09 run` in ra:

```text
MCP stats: {"requests": ..., "server_calls": ..., "cache_hits": ..., "retries": ..., "failures": {...}}
Fallback cases: N [...]
```

- `server_calls` < `requests` nghĩa là idempotency đang giảm số lần gọi thừa.
- `Fallback cases` > 0: xem dòng `FALLBACK <case_id>: ...` trong stderr. Fallback giữ cho lần chạy
  không dừng, nhưng case thiếu evidence bắt buộc vẫn có thể bị 0 điểm.
- Lần chạy thật đầu tiên: dùng các thông báo lỗi thật để cập nhật `TRANSIENT_MARKERS` /
  `NOT_FOUND_MARKERS` trong `src/student_agent/resilience.py`.

Nếu output pass schema nhưng điểm thấp, cần kiểm tra lại semantic, evidence, consistency, confidence và workflow — schema chỉ là một phần nhỏ của điểm.

## 7. Đóng gói và nộp bài

```bash
day09 package --output dist/submission.zip
```

ZIP chỉ được chứa:

```text
manifest.json
trace.jsonl
outputs/<case_id>.json
```

Không đưa source, input, `.env`, API key hoặc debug log vào ZIP. `day09 package` sẽ từ chối nếu phát hiện Team API key hoặc evidence giả lập (`ev_SIM_...`) trong output hay trace. Sau đó upload `dist/submission.zip` tại workspace `/l3a`

## 8. Bài tập nâng cao

Hai bài này **không tính vào điểm competition**. Nên làm khi `solve_case` đã chạy ổn, kể cả với
[mock server](docs/mock-server.md). Mỗi bài có đề đầy đủ (bối cảnh, ràng buộc, tiêu chí hoàn
thành, câu hỏi thảo luận) trong `docs/advanced/`.

```bash
python -m pip install -e ".[dev,advanced]"   # ag-ui-protocol, uvicorn; MCP Apps đã có sẵn trong gói mcp
```

### Bài 1: MCP Apps, màn hình duyệt case có người kiểm tra

Đề bài: [`docs/advanced/01-mcp-apps.md`](docs/advanced/01-mcp-apps.md)

Bài chính chỉ dùng MCP để lấy dữ liệu. Với **MCP Apps**, một tool có thể trả kèm **giao diện HTML**
mà host (ứng dụng chat AI, IDE...) hiển thị ngay trong cuộc hội thoại.

Cần xây:

- Một MCP server `case-review`, tách riêng với Evidence Gateway và chỉ **đọc** `outputs/`, `traces/`.
- Tool `review_case(case_id)` gắn với UI `ui://case-review/review.html`. UI hiển thị:
  - kết luận và refund;
  - timeline trace;
  - mỗi `evidence_ref` do agent nào sử dụng, đánh dấu những ref không liên kết với trace.
- Tool `flag_case` để người vận hành đánh dấu case cần kiểm tra lại. Tool này chỉ cho UI gọi và
  phải idempotent.
- Phía UI: HTML/JS thuần, nói chuyện với host bằng JSON-RPC qua `postMessage`.

Kiến thức rèn được: MCP resource và tool metadata, sandbox iframe, human-in-the-loop, chống path
traversal.

### Bài 2: AG-UI, timeline điều tra và chat theo thời gian thực

Đề bài: [`docs/advanced/02-ag-ui.md`](docs/advanced/02-ag-ui.md)

**AG-UI** là giao thức stream sự kiện từ agent lên giao diện người dùng qua SSE. MCP nối agent với
dữ liệu; AG-UI nối agent với con người.

Cần xây một web app hai khung:

- **Timeline:** chọn một case, backend chạy chính `solve_case` của bạn và stream từng bước.
  - Mỗi lời gọi MCP thành `TOOL_CALL_*`.
  - Mỗi lần giao việc hoặc bàn giao giữa agent thành `STEP_*`.
  - Trạng thái cập nhật bằng `STATE_DELTA`.
- **Chat:** hỏi tiếp về kết quả, ví dụ "hoàn bao nhiêu?", "ai chịu trách nhiệm?". Agent chỉ trả lời
  từ output đã có. Nếu dùng LLM thì đi qua `llm_gateway.py`.
- Không sửa `solve_case`. Bọc `gateway` và `trace` bằng các lớp quan sát để phát sự kiện.

Kiến thức rèn được: SSE streaming, thứ tự sự kiện, JSON Patch, xử lý lỗi giữa chừng (`RUN_ERROR`),
không lộ dữ liệu nhạy cảm ra frontend.

## Tiêu chí chấm điểm công khai

| Thành phần                                     | Trọng số |
| ---------------------------------------------- | -------: |
| Độ đúng nghiệp vụ (`semantic`)                 |      45% |
| Chất lượng bằng chứng (`evidence`)             |      15% |
| Evidence đúng MCP audit (`provenance`)         |      15% |
| Tính nhất quán giữa các field (`consistency`)  |      10% |
| Đúng JSON Schema (`schema`)                    |       5% |
| Confidence hợp lý (`calibration`)              |       5% |
| Quy trình multi-agent trong trace (`workflow`) |       5% |
| Hiệu quả gọi tool (`efficiency`)               |       0% |

L3A không cộng điểm efficiency trực tiếp, nhưng MCP calls vẫn được audit để kiểm tra tính hợp lệ.

Case có thể nhận 0 điểm nếu:

- sai `case_id` hoặc output không thể chấm theo schema;
- thiếu evidence bắt buộc;
- evidence ref không tồn tại;
- evidence thuộc team, run hoặc case khác.
