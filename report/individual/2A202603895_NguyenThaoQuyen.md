# Báo cáo Day 24 · Track 3 · Nguyễn Thảo Quyên · 2A202603895

Fork: https://github.com/100678carwyn/K5-L3B-Track3-Day24-NguyenThaoQuyen-2A202603895-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: <điền mã commit>

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Không có lỗi tiêm nên không có retry; `server_calls` = `requests` ≈ 434 (lần chạy dev: 434 request cho 100 case, không có lời gọi trùng nên `cache_hits` = 0). |
| `fault=0.05` | ≈ 23 (khoảng 12–35) | 0 | Mỗi lần gọi lỗi độc lập với xác suất p = 0,05; `RetryPolicy.max_attempts` = 3 nên một request tốn thêm retry với xác suất p + p² ≈ 0,0525 → 434 × 0,0525 ≈ 23 retry. Request chỉ hỏng hẳn khi cả 3 lần đều lỗi: p³ = 0,000125 → kỳ vọng 434 × 0,000125 ≈ 0,05 request hỏng, nên gần như chắc chắn 0 fallback. |
| `fault=0.2` | ≈ 104 (khoảng 80–130) | ≈ 3 (khoảng 1–6) | p + p² = 0,24 → 434 × 0,24 ≈ 104 retry. p³ = 0,008 → ≈ 3,5 request hỏng hẳn; mỗi request hỏng làm `gateway.call` raise `GatewayError`, CLI ghi fallback `insufficient_evidence` cho cả case. Mỗi case ≈ 4,3 request nên P(case fallback) ≈ 1 − 0,992^4,3 ≈ 3,4 % → ≈ 3 case. `requests` sẽ thấp hơn 434 một chút vì case bị fallback dừng giữa chừng. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

<điền đối chiếu>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.05` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.2` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

## 2. Naive so với resilient (`day24 simulate`)

<điền bảng kết quả `day24 simulate`>

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: <điền>

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

<điền case_id và phân tích>

### 3.2 Một case có `data_conflicts`

<điền case_id và phân tích>

### 3.3 Một case bạn làm sai hoặc không chắc

<điền case_id, vì sao sai hoặc không chắc, sẽ sửa thế nào>

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | <điền> |
| Lời khiếu nại sinh từ mẫu câu | <điền> |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | <điền> |
| Chấm bằng scorer so với đáp án có sẵn | <điền> |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

<điền>

## 6. Bonus (nếu làm)

<điền: bài nào, thư mục `advanced/...`, cách chạy, ảnh chụp hoặc GIF, test>
