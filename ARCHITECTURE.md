# Architecture Record · Day 24 · Track 3

Nguyễn Thảo Quyên · 2A202603895. Code: [src/student_agent/workflow.py](src/student_agent/workflow.py).

## 1. System overview

```text
inputs/<case_id>.json
   │  (CLI ghi case_received)
   ▼
Coordinator (solve_case) ── đọc claim bằng regex: order_id + miền (delivery / payment)
   │ task_assigned
   ├─► order-agent ──── get_order, get_order_items ──┐
   │      └─ found=false → dừng: insufficient_evidence │
   ├─► payment-agent ── get_payments ─────────────────┤
   ├─► (canceled)  refund-agent ── get_refunds ───────┤   ResilientGateway
   ├─► (delivered) shipment-agent ── get_shipment ────┤── idempotency · retry · timeout ──► MCP Evidence Gateway
   └─► policy-agent ── get_policy(topic) ─────────────┘                                       (audit.jsonl)
   │ handoff (decision_code + evidence_refs)
   ▼
Coordinator ghép output nháp (primary_issue, refund_lines, parties, refs, data_conflicts)
   ▼
Verifier (không gọi tool) ── PASS hoặc hạ cấp → verification_completed
   ▼
outputs/<case_id>.json · traces/trace.jsonl (CLI ghi case_finalized)
```

Không dùng LLM: lời khách sinh từ 18 mẫu câu, regex là đủ. Việc phân loại dựa vào **evidence**,
lời khách chỉ dùng để chọn miền ưu tiên khi dữ liệu cho phép nhiều cách hiểu.

Cây quyết định của coordinator (thứ tự ưu tiên):

1. Không có order hoặc `get_order` trả `found=false` → `insufficient_evidence`.
2. `order_status=canceled` → refund-agent:
   có refund `failed` → `refund_failed`; có refund `pending` → `refund_pending`
   (quá `expected_by` thì `needs_investigation`); chưa có refund mà đã capture → `canceled_order_paid`.
3. `order_status=unavailable` và đã capture → `unavailable_order_paid`.
4. Payment: hai capture cùng `authorization_id` và cùng số tiền → `duplicate_charge`; tổng capture lớn hơn
   tổng `price + freight_value` → `payment_mismatch`; nhiều capture có tổng khớp và claim không nói về
   giao hàng → `valid_split_payment`.
5. Shipment: ngày lịch của `delivered_at` sau ngày `estimated_delivery_date` thì trễ;
   `handed_to_carrier_at` (ngày + giờ) sau `shipping_limit_date` muộn nhất thì `late_delivery_seller`,
   ngược lại `late_delivery_logistics`.
6. Còn lại: evidence nói ngược lời khách → `unsupported_claim`.

## 2. Agent ownership

| Actor | Input | Trách nhiệm | Output/handoff |
| --- | --- | --- | --- |
| Coordinator | case input (`case_id`, `referenced_order_ids`, `customer_message`, `received_at`) | Chọn order, đọc miền của claim, giao việc theo cây quyết định, ghép output. **Không gọi tool.** | `task_assigned` cho từng agent; output nháp gửi verifier |
| Order/item | `order_id` | `get_order`, `get_order_items`; tính tổng tiền hàng + freight, tổng freight, `shipping_limit_date` muộn nhất | `handoff` `ORDER_<STATUS>` hoặc `ORDER_NOT_FOUND` + 2 ref |
| Payment | `order_id`, tổng tiền hàng | `get_payments`; phát hiện capture trùng, thu thừa, thu thiếu, trả nhiều phần | `handoff` `DUPLICATE_CAPTURE` / `OVERCHARGE` / `UNDERCHARGE` / `VALID_SPLIT` / `SINGLE_CAPTURE_MATCHES` |
| Shipment | `order_id`, bản ghi order, hạn bàn giao | `get_shipment`; tính trễ theo ngày lịch, so giờ bàn giao, phát hiện lệch ngày giao giữa order và shipment | `handoff` `LATE_SELLER_HANDOVER` / `LATE_CARRIER` / `ON_TIME` / `NOT_DELIVERED` |
| Refund | `order_id`, `received_at` | `get_refunds`; phân loại failed / pending (trong hoặc quá SLA) / không có | `handoff` `REFUND_FAILED` / `REFUND_PENDING_*` / `NO_REFUND` |
| Policy | `topic` | `get_policy(topic)` với `refund`, `refund_sla`, `payments`, `late_delivery`, `data_sources` | `policy_decided` + `handoff` mã luật đã áp |
| Verifier | output nháp, sổ ref của case | Kiểm invariant (mục 6). **Không gọi tool.** | `verification_completed` `PASS` hoặc `DOWNGRADED_<LỖI>` |

Quyền gọi tool là cố định: mỗi agent chỉ gọi tool của miền mình (bảng trên). Agent không gọi
`get_seller`, `get_customer`, `get_product` vì không có luật nào trong policy cần đến chúng.

## 3. Giao tiếp giữa các agent

- **Envelope**: mỗi agent trả về `Finding(agent, code, refs, data)`. `code` là decision code
  (ghi vào trace), `refs` là các `evidence_ref` agent đã dùng, `data` là các giá trị đã chuẩn hoá
  (tổng tiền, cờ trễ...). Coordinator chỉ đọc `Finding`, không đọc lại evidence thô.
- **Correlation**: mọi lời gọi tool và mọi trace event đều mang `case_id` của case đang xử lý
  (`CaseContext.cid`); `ResilientGateway` đưa `case_id` vào idempotency key, và CLI gọi
  `forget_case` sau mỗi case, nên evidence không đi chéo case.
- **Điều kiện handoff**: agent luôn handoff sau khi xong tool của mình. Coordinator giao việc
  tiếp theo dựa trên `code`: `ORDER_NOT_FOUND` thì dừng; `ORDER_CANCELED` thì giao refund-agent;
  không có bất thường thanh toán thì giao shipment-agent; có xung đột thì giao policy-agent
  (`data_sources`) trước policy nghiệp vụ.
- **Tránh vòng lặp**: luồng là một DAG cố định, mỗi agent được giao tối đa 1 lần cho mỗi topic.
  Không có vòng hỏi lại, nên số lời gọi mỗi case bị chặn trên (tối đa 6).
- **Timeout**: do `ResilientGateway` lo (`call_timeout` 60 s, 3 lần thử). Agent không tự retry.
- Trace chỉ ghi event và decision code quan sát được, không ghi nội dung suy luận hay dữ liệu cá nhân.

## 4. Evidence lifecycle

1. `EvidenceGateway.call` validate response theo `mcp-evidence-response-v1` (sai contract →
   `ValueError` → `ErrorKind.INVALID_RESPONSE`).
2. `CaseContext.fetch` ghi ref vào hai tập: `received_refs` (ref nhận được trong case này) và
   `consumed_refs`, đồng thời emit `tool_result_consumed` (actor = agent, `tool_name`, `evidence_refs`).
3. Coordinator chỉ đưa vào `evidence_refs` của output những ref **hỗ trợ kết luận**. Ví dụ case
   giao trễ trích order, items, shipment, policy `late_delivery` (+ `data_sources` nếu có xung
   đột), không trích payments. `found=false` vẫn được trích như bằng chứng của sự vắng mặt.
4. Verifier kiểm mọi ref trong output nằm trong `received_refs` và `consumed_refs` của case.
5. Không bao giờ tạo, sửa hay tái dùng ref giữa các case; `CaseContext` được tạo mới cho mỗi case.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 | Có: tối đa 3 lần, exponential backoff + jitter, `call_timeout` 60s (`resilience.py`) | Hết lần retry thì `GatewayError(transient)`, case ra `insufficient_evidence` (`fallback.py`) | `verification_completed`, `FALLBACK_TOOL_TRANSIENT` |
| Not found | Không: cache âm theo idempotency key | `try_call` để agent hạ cấp kết luận, hoặc fallback của CLI | `FALLBACK_TOOL_NOT_FOUND` |
| Response sai evidence contract | Không | Fallback, không dùng dữ liệu đó | `FALLBACK_TOOL_INVALID_RESPONSE` |
| LLM lỗi / timeout / JSON hỏng | Failover qua provider kế tiếp, circuit breaker (`llm_gateway.py`) | Rule fallback bắt buộc | Không trace prompt; ghi `provider` vào attributes nếu cần |
| Source conflict | Không (không phải lỗi tạm thời) | Shipment-agent phát hiện `order.order_delivered_customer_date` ≠ `shipment.delivered_at`; policy-agent gọi `get_policy(data_sources)` và chọn nguồn policy chỉ định (carrier tracking). Output ghi `data_conflicts` (`field=delivery_date`, `sources=[order, shipment]`, `selected_source=shipment`, `resolution_code=CARRIER_TRACKING_AUTHORITATIVE`); confidence hạ từ 0,95 xuống 0,85 | `policy_decided` `CARRIER_TRACKING_AUTHORITATIVE` |
| Invalid specialist result | Không | Verifier hạ cấp: `case_status=needs_investigation`, confidence ≤ 0,4, thêm `ESCALATE_TO_MANUAL_REVIEW`; không "sửa" số liệu cho đẹp. Thu thiếu (capture < tổng tiền) không có luật → `payment_mismatch` / `needs_investigation`, 0 BRL | `verification_completed` `DOWNGRADED_<LỖI>` |

Workflow dùng `gateway.call` (không dùng `try_call`): thiếu bất kỳ evidence bắt buộc nào thì case
không thể kết luận đúng, nên để CLI ghi fallback `insufficient_evidence` thay vì kết luận nửa vời.

Kiểm thử offline: `day24 simulate` và `pytest` (xem `docs/resilience.md`).

## 6. Verification invariants

Verifier (`verifier()` trong `workflow.py`) kiểm trước khi chốt:

| Invariant | Mã khi vi phạm |
| --- | --- |
| Tổng `refund_lines[].amount_brl` = `recommended_refund_brl` (sai số < 0,005) | `REFUND_SUM_MISMATCH` |
| `no_action` thì không hoàn tiền | `NO_ACTION_WITH_REFUND` |
| `action_required` thì có ít nhất một `resolution_action` | `ACTION_REQUIRED_WITHOUT_ACTION` |
| Có ít nhất một `evidence_ref` | `NO_EVIDENCE_CITED` |
| Mọi ref do gateway cấp **trong case này** (evidence ownership) | `REF_NOT_FROM_THIS_CASE` |
| Mọi ref đã có `tool_result_consumed` (claim linkage) | `REF_NOT_CONSUMED` |
| `insufficient_evidence` thì không hoàn tiền và confidence ≤ 0,5 | `INSUFFICIENT_BUT_CONFIDENT` |
| Confidence trong [0, 1] | `CONFIDENCE_OUT_OF_RANGE` |
| `affected_entities.order_ids` nằm trong `referenced_order_ids` (entity scope) | `ORDER_NOT_REFERENCED_BY_CASE` |

Schema output được CLI validate thêm (`contracts.validate_output`). Responsibility / action được
gắn cố định theo `primary_issue` (bảng dưới), nên không thể lệch nhau.

| `primary_issue` | Hoàn tiền | `refund_lines.entity_id` | Bên chịu trách nhiệm | Confidence |
| --- | --- | --- | --- | --- |
| `canceled_order_paid` / `unavailable_order_paid` | toàn bộ tiền đã capture (policy `refund`) | `order_id` | `platform` | 0,95 |
| `late_delivery_seller` / `_logistics` | tổng `freight_value` (policy `late_delivery`) | `order_id` | `seller` (mọi seller của đơn) / `logistics_provider` (`carrier_id`) | 0,95 (0,85 nếu có xung đột) |
| `duplicate_charge` | số tiền của capture trùng (policy `payments`) | `payment_reference` của capture trùng | `payment_provider` | 0,95 |
| `payment_mismatch` | phần chênh lệch (policy `payments`) | `payment_reference` | `platform` | 0,95 |
| `refund_failed` | phát lại toàn bộ refund (policy `refund_sla`) | `refund_id` | `payment_provider` | 0,95 |
| `refund_pending` | 0 (trong SLA 15 ngày) | — | `platform` | 0,95 |
| `valid_split_payment` / `unsupported_claim` | 0 | — | `customer` | 0,8–0,9 |
| `insufficient_evidence` | 0 | — | `unknown` | 0,3 |

Các ô `platform` / `customer` / `payment_reference` cho thu thừa là **quy ước của mình**, vì policy
không nói rõ (ghi trong báo cáo, mục 4).

## 7. Reproducibility

- Python 3.14.7 (yêu cầu ≥ 3.11), cài `pip install -e ".[dev]"` theo `pyproject.toml`; không dùng LLM
  (`LLM_PROVIDER` để trống), nên kết quả tất định với cùng dữ liệu.
- Dữ liệu: `sh scripts/download_data.sh` (bộ case `day26-cases-v2.zip` đã kiểm SHA-256, Olist
  Kaggle; `world.json` đã kiểm mã băm).
- Concurrency: CLI chạy tuần tự 100 case; mỗi case tối đa 6 lời gọi MCP, tổng 434 lời gọi ở
  `fault=0`, khoảng 5–10 giây trên máy local.
- Random: chỉ có jitter của retry (`random.Random()` không seed) và lỗi tiêm của server; hai thứ này
  ảnh hưởng `retries` / `fallback_cases` khi `fault>0`, không ảnh hưởng output ở `fault=0`.
- Lệnh:

  ```sh
  day24 mock-server                 # terminal riêng
  day24 run --note "final" && day24 validate
  day24 package && day24 verify --mssv 2A202603895
  ```

- `MCP_API_KEY` để trong `.env` (không commit), dạng `sk-team-2A202603895_<ngẫu nhiên>`.
