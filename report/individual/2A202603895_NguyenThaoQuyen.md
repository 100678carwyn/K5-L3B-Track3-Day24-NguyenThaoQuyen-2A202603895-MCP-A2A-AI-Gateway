# Báo cáo Day 24 · Track 3 · Nguyễn Thảo Quyên · 2A202603895

Fork: https://github.com/100678carwyn/K5-L3B-Track3-Day24-NguyenThaoQuyen-2A202603895-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `f2b5ec6` (2026-12-10T10:07:23Z, trước lần chạy `fault=0` đầu tiên lúc 10:07:43Z trong `results/runs.csv`).

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Không có lỗi tiêm nên không có retry; `server_calls` = `requests` ≈ 434 (lần chạy dev: 434 request cho 100 case, không có lời gọi trùng nên `cache_hits` = 0). |
| `fault=0.05` | ≈ 23 (khoảng 12–35) | 0 | Mỗi lần gọi lỗi độc lập với xác suất p = 0,05; `RetryPolicy.max_attempts` = 3 nên một request tốn thêm retry với xác suất p + p² ≈ 0,0525 → 434 × 0,0525 ≈ 23 retry. Request chỉ hỏng hẳn khi cả 3 lần đều lỗi: p³ = 0,000125 → kỳ vọng 434 × 0,000125 ≈ 0,05 request hỏng, nên gần như chắc chắn 0 fallback. |
| `fault=0.2` | ≈ 104 (khoảng 80–130) | ≈ 3 (khoảng 1–6) | p + p² = 0,24 → 434 × 0,24 ≈ 104 retry. p³ = 0,008 → ≈ 3,5 request hỏng hẳn; mỗi request hỏng làm `gateway.call` raise `GatewayError`, CLI ghi fallback `insufficient_evidence` cho cả case. Mỗi case ≈ 4,3 request nên P(case fallback) ≈ 1 − 0,992^4,3 ≈ 3,4 % → ≈ 3 case. `requests` sẽ thấp hơn 434 một chút vì case bị fallback dừng giữa chừng. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

- `fault=0`: đúng hoàn toàn (0 retry, 0 fallback, `server_calls` = `requests` = 434).
- `fault=0.05`: dự đoán 23 retry, đo được 28 retry (trong khoảng 12–35 đã nêu); 0 fallback như dự đoán.
  Lệch 5 retry là nhiễu ngẫu nhiên: số retry xấp xỉ phân phối nhị thức với n = 434, p ≈ 0,05,
  độ lệch chuẩn ≈ √(434 × 0,05) ≈ 4,6, nên 28 chỉ cách kỳ vọng khoảng 1 độ lệch chuẩn.
- `fault=0.2`: dự đoán 104 retry, đo được 107 (đúng). Dự đoán ≈ 3 fallback case, đo được **1**
  (`L3A_MOCK_011`). Sai ở mức trên dưới 2 case. Nguyên nhân: số request hỏng hẳn có kỳ vọng
  434 × 0,008 ≈ 3,5 nhưng phân phối Poisson rất rộng ở giá trị nhỏ (P(X ≤ 1) ≈ 14 %). Cơ chế
  vẫn đúng: chỉ request bị lỗi cả 3 lần mới thành fallback. `requests` giảm từ 434 xuống 433
  vì case 011 dừng ở `get_refunds`, không gọi tiếp `get_policy(refund_sla)`.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `c5911a0ebfd5` | 434 | 434 | 0 | 0 | 0 |
| `fault=0.05` | `c5911a0ebfd5` | 434 | 462 | 28 | 0 | 0 |
| `fault=0.2` | `c5911a0ebfd5` | 433 | 540 | 107 | 1 | 1 |

Lần chạy chấm điểm: `final` (server khởi động lại, không `--fault-rate`): 434 `requests`, 434
`server_calls`, 0 `retries`, 0 `fallback_cases`.

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? Ở `fault=0.05`, 28 lần lỗi 503 đều được retry che hết:
  `failures` = 0, `fallback_cases` = 0. Ở `fault=0.2`, 107 retry che được gần hết lỗi nhưng còn 1
  request lỗi cả 3 lần (`failures` = 1, `fallback_cases` = 1/100). Fallback bắt đầu xuất hiện khi
  p³ × `requests` đạt cỡ 1: ở `fault=0.2` giá trị này là 434 × 0,008 ≈ 3,5, còn ở `fault=0.05` chỉ
  là 0,05.
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? `requests` đếm lời
  gọi logic của agent, còn `server_calls` đếm mọi lần gửi tới server, kể cả lần retry. Vì vậy
  `server_calls` = `requests` + `retries`: ở `fault=0.05` là 434 + 28 = 462 (+6,5 %), ở `fault=0.2`
  là 433 + 107 = 540 (+24,7 %). `cache_hits` = 0 ở mọi điều kiện vì workflow không gọi lặp cùng
  `(case_id, tool, args)`, nên idempotency không làm giảm số lời gọi trong bài này.
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case?
  `L3A_MOCK_011`: `get_refunds` lỗi 503 cả 3 lần. Case này ở `fault=0` là `canceled_order_paid`,
  hoàn 35,09 BRL. Ở `fault=0.2` nó thành `insufficient_evidence` / `needs_investigation`,
  confidence 0,2, hoàn 0 BRL, kèm hành động `ESCALATE_TO_MANUAL_REVIEW`. Kết luận sai về nghiệp vụ
  nhưng an toàn: hệ thống không đoán dữ liệu. Vì vậy bài nộp được chấm theo lần chạy `final` với
  server không lỗi.

## 2. Naive so với resilient (`day24 simulate`)

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Naive crash ở 8/11 kịch bản; resilient không crash kịch bản nào (8 OK, 3 FALLBACK).

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó:

- `server_503_twice`: naive crash ngay lần gọi đầu (1 call, `RuntimeError ... 503`). Resilient chạy
  OK với 4 call, 2 retry. Cơ chế: `classify()` thấy marker `"503"` / `"try again"` trong
  `TRANSIENT_MARKERS`, xếp lỗi vào `ErrorKind.TRANSIENT`, và `_call_with_retry` thử lại tối đa
  `RetryPolicy.max_attempts` = 3 lần với exponential backoff + jitter (`RetryPolicy.delay`).
- `duplicate_calls`: naive gửi 5 call tới server, resilient chỉ gửi 2 (3 lời gọi được dedup).
  Cơ chế: `idempotency_key(case_id, tool, args)` + cache `_results` + `_inflight` (lời gọi trùng
  đang chạy song song dùng chung một future). Nhờ vậy server không cấp `evidence_ref` mới cho cùng
  một yêu cầu logic, và audit không bị phình.

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

**`L3A_MOCK_007`**. Lời khách: "I paid for order 17730abf… and never heard back. What happened?"

- order-agent gọi `get_order(order_id=17730abf…)` và nhận `data = {"found": false}`, ref
  `ev_MOCK_bhQQG967NLFha-ODNdNwV_ukOw-6vSFG`.
- Coordinator dừng ở đây, không gọi `get_payments`, `get_shipment`... vì không có đơn để điều tra.
  Không đoán số tiền khách đã trả.
- Kết luận `insufficient_evidence`, `needs_investigation`, confidence 0,3, hoàn 0 BRL, hành động
  `REQUEST_ORDER_DETAILS_FROM_CUSTOMER`. Ref `found=false` được trích dẫn như **bằng chứng của sự
  vắng mặt**. Verifier: `PASS`.
- Vì sao không phải `unsupported_claim`: `unsupported_claim` cần evidence **có** và **nói ngược**
  lời khách (ví dụ đơn giao đúng hạn). Ở đây không có evidence nào về giao dịch: không thể khẳng
  định khách sai, chỉ có thể nói chưa đủ dữ liệu.

### 3.2 Một case có `data_conflicts`

**`L3A_MOCK_022`**. Lời khách: "Order e6b23db7… arrived 11 days late. I want compensation."

- order-agent: `get_order` (`ev_MOCK_nLPOwBx54a_zmvCBS-ark0_2wL43JTVL`) có
  `order_delivered_customer_date` = 2017-05-17 09:30:02, estimated = 2017-05-12;
  `get_order_items` (`ev_MOCK_hduzVqfLKhoAzFKSKapyHt7Nw4Xojf0q`) gồm 2 item,
  `shipping_limit_date` muộn nhất là 2017-04-26 21:01:54, tổng freight = 32,65.
- payment-agent: `get_payments` gồm 1 capture khớp tổng tiền (`SINGLE_CAPTURE_MATCHES`); ref này
  không được trích vì không hỗ trợ kết luận.
- shipment-agent: `get_shipment` (`ev_MOCK_ncBEVXW8aIrrRjCrzqH9-CZ_0haytiSY`) có `delivered_at`
  = 2017-05-18 18:30:02, **lệch** với bản ghi order (05-17). `handed_to_carrier_at` = 2017-05-04
  11:36:47.
- policy-agent: `get_policy(data_sources)` (`ev_MOCK_a0_NSQoge2TtRWsyM80Lxly9F9ka1y0B`) cho biết
  "Carrier tracking (shipment) is authoritative", nên chọn shipment. Ghi `data_conflicts`:
  `field=delivery_date`, `sources=[order, shipment]`, `selected_source=shipment`,
  `resolution_code=CARRIER_TRACKING_AUTHORITATIVE`.
- Tính theo ngày lịch: 05-18 so với 05-12 là trễ **6 ngày**, không phải 11 ngày như khách nói (khách
  phóng đại). Theo cả hai nguồn thì đơn vẫn trễ. Bàn giao 05-04 sau hạn 04-26, nên đây là lỗi seller.
- `get_policy(late_delivery)` (`ev_MOCK_Wu42eNk0CKPshqhLKDMcSHG9xtI-PpXP`): hoàn toàn bộ freight.
  Kết luận `late_delivery_seller`, hoàn 32,65 BRL cho order, bên chịu trách nhiệm là 2 seller của
  đơn. Confidence hạ còn 0,85 (thay vì 0,95) vì có xung đột nguồn.

### 3.3 Một case bạn làm sai hoặc không chắc

**`L3A_MOCK_067`** (không chắc). Lời khách: "Where is the refund for canceled order 7a56ded9…?"

- order-agent: `get_order` (`ev_MOCK_F-gAhndI-6_tMp924xTFO_tmvCPSZm7F`) cho `order_status=canceled`.
- refund-agent: `get_refunds` (`ev_MOCK_LQTRS1k2EuwGzaBjF1NUgL5iW9-rza2o`) có refund
  `rf_…` 167,49 BRL ở trạng thái `failed`, `failure_reason=issuer_declined`.
- policy-agent: `get_policy(refund_sla)` (`ev_MOCK_vb5tpaH75zsotK2t0PuQI-nVXCK6GiAk`): "Re-issue
  the full refund amount; the payment provider failed it."
- Kết luận: `refund_failed`, hoàn lại 167,49 BRL, bên chịu trách nhiệm `payment_provider`,
  confidence 0,95.

Vì sao không chắc: khi khám phá dữ liệu bằng MCP, mình thấy `get_shipment` của đơn này trả
`status=in_transit` (đã bàn giao cho Jadlog 2018-01-29, chưa giao). Đơn "canceled" nhưng hàng vẫn
đang đi là một mâu thuẫn giữa nguồn order và shipment; `L3A_MOCK_040` và `L3A_MOCK_056` cũng vậy.
Workflow hiện tại không gọi `get_shipment` cho đơn đã huỷ, nên không phát hiện và không ghi
`data_conflicts`. Nếu hàng thực sự tới tay khách, hoàn 100 % có thể sai. Policy `data_sources` chỉ
nói về ngày giao, không nói về trạng thái huỷ, nên mình giữ kết luận theo policy refund nhưng
confidence 0,95 là quá cao.

Sẽ sửa: với đơn canceled, gọi thêm `get_shipment`. Nếu shipment còn `in_transit` hoặc
`delivered`, ghi `data_conflicts` (`field=order_status`, `sources=[order, shipment]`,
`selected_source=null`, `resolution_code=NO_POLICY_ESCALATE`) và hạ confidence xuống khoảng 0,7.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Mỗi case chỉ có đúng một bất thường được tiêm (mình đo được 9–10 case cho mỗi loại trong 11 loại), nên luật "bất thường thanh toán ưu tiên trước giao hàng" chưa từng bị thử với đơn vừa trễ vừa thu thừa. Ở dữ liệu thật, một đơn có thể dính nhiều vấn đề, và output chỉ có một `primary_issue` sẽ bỏ sót vấn đề thứ hai. |
| Lời khiếu nại sinh từ mẫu câu | Chỉ có 18 mẫu câu tiếng Anh, nên bộ regex `DELIVERY_WORDS` / `PAYMENT_WORDS` đủ để chọn miền cần xem. Với tin nhắn thật (tiếng Bồ Đào Nha, sai chính tả, nhiều ý), regex này sẽ chọn sai miền. Ví dụ case giao trễ nhưng có trả nhiều phần sẽ bị kết luận `valid_split_payment`. Khi đó cần LLM qua `llm_gateway.py` kèm rule fallback. |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Lỗi tiêm là 503 độc lập giữa các lần gọi, nên retry 3 lần giảm xác suất hỏng từ p xuống p³ (đo được: 1 fallback/100 case ở `fault=0.2`). Lỗi thật thường theo cụm (outage vài phút, rate limit kéo dài), khi đó 3 lần retry trong vài giây sẽ hỏng cùng lúc và số fallback sẽ cao hơn nhiều so với con số đo được. |
| Chấm bằng scorer so với đáp án có sẵn | Đáp án quy định quy ước mà policy không nói rõ: bên chịu trách nhiệm cho đơn huỷ hoặc thu thừa, mã `reason_code`, `entity_id` cho dòng hoàn thu thừa. Mình đã chọn `platform` / `payment_reference` theo suy luận, nên điểm phần này có thể thấp dù kết luận `primary_issue` đúng. Điểm scorer không đo được việc nhân viên CSKH có đồng ý với kết luận hay không. |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

- **Claude Code (Claude Opus 5.5)**: đọc đề, viết script khám phá dữ liệu qua MCP (không đọc file
  của server), viết `solve_case` trong `src/student_agent/workflow.py`. Mình đã đọc lại code và giải thích được từng nhánh quyết định.
- Tài liệu: `README.md`, `docs/GUIDE.md`, `docs/mock-server.md`, `docs/resilience.md`, `RUBRIC.md`,
  `RULES.md`, schema `contracts/schemas/l3a-output-v2.schema.json`, mã nguồn `resilience.py`, `cli.py`.

## 6. Bonus (nếu làm)

Làm cả 2 bài. Code, cách chạy và trả lời câu hỏi thảo luận: [advanced/README.md](../../advanced/README.md).
Test: `pytest -q advanced/tests`, 18 passed (11 MCP Apps, 7 AG-UI).

**Bài 1 · MCP Apps** (`advanced/case_review/`): server `case-review` chỉ đọc `outputs/` và `traces/`.
- `review_case` gắn UI `ui://case-review/review.html` (MIME `text/html;profile=mcp-app`).
- `flag_case` chỉ cho app gọi (`visibility=["app"]`), idempotent, ghi `review/flags.jsonl`.
- `list_cases`, `list_flagged` dành cho model.
- Test bằng client in-process `mcp.Client` kiểm: `_meta.ui` của tool, MIME của resource, phát hiện
  ref không có `tool_result_consumed`, từ chối `../secrets`, `flag_case` hai lần chỉ ghi một dòng.
- Demo trong `examples/basic-host` của repo ext-apps: `flag_case` không hiện trong danh sách tool
  của host (chỉ app gọi được). Duyệt 3 case 007, 022, 067; case 022 và 067 mở từ trong app qua
  `tools/call`. Đánh dấu 067 là `NEEDS_MANUAL_REVIEW` hai lần, `flags.jsonl` chỉ có 1 dòng.

![MCP Apps · basic-host · case 022](../../advanced/screenshots/basic-host-2-case022-conflict.png)
![MCP Apps · basic-host · case 067 đã đánh dấu](../../advanced/screenshots/basic-host-3-case067-flagged.png)

**Bài 2 · AG-UI** (`advanced/agui_app/`): không sửa `solve_case`.
- `ObservingGateway` biến mỗi lời gọi MCP thành `TOOL_CALL_*`; kết quả chỉ chứa `evidence_ref`,
  `domain`, `found`, `retries`.
- `ObservingTrace` ghi trace ra `traces/agui-trace.jsonl` và đẩy `STEP_*` / `STATE_DELTA` lên UI.
- Chat trả lời chỉ từ output của cùng `threadId`.
- Test kiểm thứ tự sự kiện, replay state ra `status="done"`, câu hỏi tiếp theo, `RUN_ERROR` khi
  solver lỗi, retry hiển thị được.
- Demo với `--fault-rate 0.05`, case `L3A_MOCK_022`: `get_policy(late_delivery)` lỗi 503 một lần,
  được retry (6 request, 1 retry) và vẫn hoàn tất `late_delivery_seller`, hoàn 32,65 BRL. Chat trả
  lời đúng số tiền hoàn, 2 seller chịu trách nhiệm và xung đột `delivery_date`.

![AG-UI · timeline và chat](../../advanced/screenshots/agui-1-timeline-chat.png)
