# Bonus · Day 24 · Track 3

Làm cả 2 bài nâng cao: [MCP Apps](../docs/advanced/01-mcp-apps.md) và
[AG-UI](../docs/advanced/02-ag-ui.md). Không sửa `solve_case`, `tests/` hay `contracts/`.

```sh
python -m pip install -e ".[dev,advanced]"
pytest -q advanced/tests              # 18 test: 11 MCP Apps + 7 AG-UI
```

```text
advanced/
  case_review/server.py      MCP Apps server "case-review" (stdio hoặc --http)
  case_review/review.html    UI ui://case-review/review.html (HTML thuần, tự chứa)
  case_review/demo_host.py   host tối giản để demo (thay cho ext-apps basic-host)
  agui_app/server.py         AG-UI backend: SSE /agent, ObservingGateway, ObservingTrace, chat
  agui_app/index.html        frontend 2 khung: timeline + chat (fetch + ReadableStream + JSON Patch)
  tests/                     test client in-process (MCP) và test thứ tự sự kiện (AG-UI)
  screenshots/               ảnh demo
```

## Bài 1 · MCP Apps: `case-review`

Chạy:

```sh
python advanced/case_review/server.py --root .            # stdio, cho host MCP Apps
python advanced/case_review/server.py --root . --http     # streamable HTTP ở :8010/mcp
python advanced/case_review/demo_host.py --root .         # demo trên trình duyệt: http://127.0.0.1:8030/
```

| Tool | Ai gọi | Việc |
|---|---|---|
| `review_case(case_id)` | model + app, `_meta.ui.resourceUri = ui://case-review/review.html` | `structuredContent`: assessment, refund + `refund_lines`, `responsible_parties`, `data_conflicts`, timeline trace, mỗi `evidence_ref` kèm agent đã `tool_result_consumed` nó (hoặc "không liên kết"); `content` là tóm tắt dạng text cho host không hỗ trợ Apps |
| `flag_case(case_id, reason_code)` | chỉ app (`visibility=["app"]`) | ghi `review/flags.jsonl`, idempotent theo `(case_id, reason_code)`, không bao giờ sửa `outputs/` |
| `list_cases()`, `list_flagged()` | model | liệt kê case và các flag |

- Server chỉ **đọc** `outputs/` và `traces/trace.jsonl`. Không gọi Evidence Gateway, không tạo ref.
- `case_id` được kiểm bằng `CASE_ID_PATTERN` **trước** khi ghép đường dẫn, nên `../secrets`,
  `/etc/passwd` bị từ chối. `reason_code` phải khớp `^[A-Z][A-Z0-9_]{2,79}$`. Lỗi trả về là
  `ToolError`, có thông báo rõ ràng.
- UI: handshake `ui/initialize` → `ui/notifications/initialized`; nhận `tool-input` / `tool-result`;
  gọi `tools/call` cho `flag_case` và `review_case`; gửi `size-changed` khi kích thước nội dung
  đổi. Chỉ nhận message có `event.source === window.parent`; mọi dữ liệu được hiển thị bằng
  `textContent`; không tải script từ CDN.

**Về host demo:** đề gợi ý dùng `examples/basic-host` của repo ext-apps (cần Node). Mình viết
`demo_host.py`, một host tối giản bằng Python làm đúng vai trò host trong giao thức: iframe
`sandbox="allow-scripts"` với `srcdoc` từ `resources/read`, trả lời `ui/initialize`, đẩy
`tool-input`/`tool-result`, chuyển `tools/call` sang server qua `mcp.Client`, đổi chiều cao iframe
khi nhận `size-changed`. Server không phụ thuộc host này, nên host nào hỗ trợ MCP Apps cũng dùng được.

Demo: duyệt 3 case và đánh dấu 1 case. Bấm "Đánh dấu" 2 lần, `review/flags.jsonl` vẫn chỉ có 1 dòng.

| Case | Ảnh |
|---|---|
| `L3A_MOCK_007`: `insufficient_evidence`, ref `found=false` do order-agent dùng | ![case 007](screenshots/mcp-apps-1-case007.png) |
| `L3A_MOCK_022`: `late_delivery_seller`, có `data_conflicts` | ![case 022](screenshots/mcp-apps-2-case022-conflict.png) |
| `L3A_MOCK_067`: `refund_failed`, đánh dấu `NEEDS_MANUAL_REVIEW` | ![case 067](screenshots/mcp-apps-3-case067-flagged.png) |

Câu hỏi thảo luận:

1. *Vì sao tách server duyệt khỏi Evidence Gateway?* Hai server có quyền khác nhau. Gateway cấp
   evidence và ghi audit theo key của học viên; server duyệt chỉ đọc kết quả đã có và ghi flag.
   Nếu gộp, mỗi lần người duyệt mở UI có thể sinh lời gọi gateway và ref mới, làm bẩn audit và
   provenance. Tách ra thì UI không thể tạo hay sửa evidence.
2. *Khi nào cần người duyệt trước khi hoàn tiền?* Khi `confidence` < 0,9; khi có `data_conflicts`;
   khi số tiền lớn (ví dụ trên 500 BRL như `L3A_MOCK_010` 1528,99 BRL hay `L3A_MOCK_047` 517,64 BRL);
   khi có ref "không liên kết"; và khi nguồn mâu thuẫn mà policy không xử lý (đơn huỷ nhưng
   shipment `in_transit`, như case 067).
3. *Dữ liệu nào không được đi qua `postMessage`?* `.env`, `MCP_API_KEY`, token, prompt hay
   chain-of-thought, và dữ liệu cá nhân thô của khách (`customer_id`, địa chỉ...). UI chỉ nhận
   những gì `review_case` trả về.

## Bài 2 · AG-UI: timeline điều tra và chat

Chạy (cần mock-server; demo dùng fault 0,05 để thấy retry):

```sh
day24 mock-server --fault-rate 0.05          # terminal 1
python advanced/agui_app/server.py --root .  # terminal 2 → http://127.0.0.1:8020/
```

- `POST /agent` nhận `RunAgentInput` và trả SSE. `solve_case` được chạy với hai lớp bọc:
  - `ObservingGateway`: mỗi lời gọi MCP thành `TOOL_CALL_START` → `ARGS` → `END` → `RESULT`.
    `RESULT` chỉ chứa `{evidence_ref, domain, found, retries}`, không chứa dữ liệu khách hàng.
  - `ObservingTrace`: vẫn ghi trace (ra `traces/agui-trace.jsonl`, tách khỏi trace nộp bài).
    `task_assigned` / `handoff` thành `STEP_STARTED` / `STEP_FINISHED`; mỗi event thành
    `STATE_DELTA add /timeline/-`.
- Thứ tự sự kiện: `RUN_STARTED` → `STATE_SNAPSHOT` → … → `STATE_DELTA replace /output, /status`
  → tin nhắn tóm tắt → `RUN_FINISHED`. Nếu solver lỗi (kể cả `NotImplementedError`) thì kết thúc
  bằng `RUN_ERROR`. Nếu gateway hết retry thì giống CLI: fallback `insufficient_evidence`, không đoán.
- Chat trả lời **chỉ từ output** đã lưu theo `threadId`, dùng luật (không dùng LLM). Hỏi được về
  số tiền hoàn, bên chịu trách nhiệm, bằng chứng, xung đột, hành động.
- Frontend tự đọc SSE từ `fetch` (`ReadableStream`) và tự áp JSON Patch; không dùng React.

Demo với `--fault-rate 0.05`, case `L3A_MOCK_022`: lời gọi `get_policy(late_delivery)` gặp lỗi 503
và được retry (↻ 1, chờ backoff khoảng 0,58 giây trong timeline) nhưng vẫn hoàn tất (`6 / 1` =
6 request, 1 retry). Sau đó chat hỏi 3 câu, câu trả lời lấy đúng từ output.

![AG-UI timeline + chat](screenshots/agui-1-timeline-chat.png)

Test (`advanced/tests/test_agui.py`) chạy `solve_case` thật trên một nguồn MCP giả:

| Test | Kiểm |
|---|---|
| `test_investigation_respects_event_ordering` | `RUN_STARTED` đầu; đúng một sự kiện kết thúc ở cuối; mỗi `toolCallId` đủ 4 sự kiện; `TEXT_MESSAGE_*` cùng `messageId`; `STEP_*` khớp `stepName` |
| `test_state_replay_reaches_done` | áp `STATE_SNAPSHOT` + mọi `STATE_DELTA` thì được `status="done"`, đúng `output.case_id`, timeline có đủ 5 event bắt buộc |
| `test_follow_up_answered_from_output_in_same_thread` | câu hỏi sau trả lời từ output, không gọi MCP; thread khác thì chưa có kết quả |
| `test_solver_error_ends_with_run_error` | solver ném `NotImplementedError` thì stream kết thúc bằng `RUN_ERROR` |
| `test_transient_failure_is_retried_and_visible` | 2 lỗi 503 thì `TOOL_CALL_RESULT.retries = 2`, vẫn `RUN_FINISHED` |
| `test_unrecoverable_source_becomes_fallback_not_error` | hết retry thì fallback `insufficient_evidence` |
| `test_trace_goes_to_separate_file` | trace ghi vào `agui-trace.jsonl`, không đụng `trace.jsonl` |

Câu hỏi thảo luận:

1. *Vì sao `TOOL_CALL_RESULT` chỉ mang tóm tắt?* Frontend là kênh ít tin cậy nhất: dữ liệu đơn
   hàng, thanh toán, khách hàng không cần cho việc hiển thị tiến trình. Gửi ít đi thì lộ ít đi và
   stream nhẹ hơn. Người cần xem chi tiết vẫn tra được bằng `evidence_ref` qua kênh có kiểm soát.
2. *`STATE_SNAPSHOT` hay `STATE_DELTA`?* Gửi snapshot khi bắt đầu run, khi client mới kết nối hoặc
   kết nối lại, và khi state cũ có thể đã lệch (sau lỗi, sau một patch không áp được). Trong lúc
   chạy thì gửi delta để stream nhỏ.
3. *Người dùng đóng tab giữa chừng?* Khi client ngắt, generator SSE bị huỷ và khối `finally` gọi
   `task.cancel()` cho lần điều tra đang chạy. Các lời gọi MCP đã gửi vẫn nằm trong audit, nhưng
   output không được dùng. Nếu muốn chạy tiếp ở nền thì phải lưu kết quả theo `threadId` để client
   lấy lại bằng snapshot khi quay lại.
