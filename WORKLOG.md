# Nhật ký thực hiện · Day 24 · Track 3

Nguyễn Thảo Quyên · 2A202603895 · ngày 10/12/2026.

Tài liệu ghi lại các bước đã làm để hoàn thành bài lab, theo đúng thứ tự thời gian, kèm kết quả kiểm tra.
Thiết kế chi tiết nằm ở [ARCHITECTURE.md](ARCHITECTURE.md), báo cáo được chấm điểm nằm ở
[report/individual/2A202603895_NguyenThaoQuyen.md](report/individual/2A202603895_NguyenThaoQuyen.md).

## Tóm tắt kết quả

| Hạng mục | Kết quả |
|---|---|
| `pytest -q` | 65 passed |
| `day24 run --note "final"` (server không lỗi) | 100 case, 434 request, 0 retry, **0 fallback** |
| `day24 validate` | 100 output, 1517 trace event đúng schema |
| `day24 verify --mssv 2A202603895` | **9/9 PASS** |
| Phân bố `primary_issue` | 10 `canceled_order_paid`, 9 case cho mỗi loại trong 10 loại còn lại |
| Thí nghiệm độ bền | `fault=0`: 0 retry / 0 fallback · `fault=0.05`: 28 / 0 · `fault=0.2`: 107 / 1 |

## Bước 1 · Kiểm tra đề và tên repo

- Đọc `README.md`, `SUBMISSION.md`, `RUBRIC.md`, `RULES.md`, `CHECKPOINTS.md`, `docs/GUIDE.md`,
  `docs/mock-server.md`.
- Phát hiện **tên repo trên GitHub bị thừa dấu `-` ở đầu**:
  `-K5-L3B-Track3-Day24-NguyenThaoQuyen-2A202603895-MCP-A2A-AI-Gateway`. Tên đúng theo
  `SUBMISSION.md` là `K5-L3B-Track3-Day24-NguyenThaoQuyen-2A202603895-MCP-A2A-AI-Gateway`.
  Báo cáo đã ghi URL theo tên đúng. **Cần đổi tên trên GitHub** (Settings → Repository name), rồi
  chạy `git remote set-url origin <URL mới>`.

## Bước 2 · Cài đặt môi trường và dữ liệu

```sh
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -e ".[dev]"
cp .env.example .env            # MCP_API_KEY=sk-team-2A202603895_<16 ký tự hex ngẫu nhiên>
sh scripts/download_data.sh     # dùng token Kaggle đã có trong ~/.kaggle
```

Kết quả: `OK: mock-data/world.json (91 Olist orders, 100 cases, matches the course data)`,
`OK: l3a / olist-v2 / 100 cases`; `pytest -q` có 65 passed.

## Bước 3 · Khám phá dữ liệu qua MCP

- Bật `day24 mock-server`, viết một script tạm (ngoài repo) gọi `get_order`, `get_order_items`,
  `get_payments`, `get_shipment`, `get_refunds` cho 100 case và `get_policy` cho 5 topic.
  **Mọi dữ liệu đều lấy qua MCP**, không đọc `world.json`.
- Nhận xét chính:
  - Lời khách có 18 mẫu câu và thường không khớp với dữ liệu (ví dụ "charged twice" nhưng thực ra
    là trả nhiều phần hợp lệ). Vì vậy phải **phân loại theo evidence**.
  - 9 đơn trả `found=false`, dẫn tới `insufficient_evidence`.
  - Có 6 case mà ngày giao ở bản ghi order lệch với shipment: 021, 022, 046, 063, 092, 094.
  - Policy cho sẵn luật về số tiền hoàn: hoàn toàn bộ tiền đã capture, hoàn freight, hoàn phần
    capture trùng, hoàn phần chênh lệch, phát lại refund lỗi. Khi có xung đột, carrier tracking
    được ưu tiên.

## Bước 4 · Viết `solve_case` (multi-agent)

File [src/student_agent/workflow.py](src/student_agent/workflow.py):

- **Coordinator** đọc claim bằng regex, giao việc theo cây quyết định dựa trên dữ liệu.
- **order-agent**, **payment-agent**, **shipment-agent**, **refund-agent** và **policy-agent**:
  mỗi agent chỉ gọi tool của miền mình, trả `Finding(code, refs, data)`.
- **verifier** kiểm 9 invariant: tổng tiền hoàn, ref thuộc case, ref đã consumed, confidence,
  scope của order... Nếu sai thì hạ cấp về `needs_investigation`.
- Trace ghi đủ chuỗi `task_assigned` → `tool_result_consumed` → `handoff` → `policy_decided` →
  `verification_completed`.

Chạy `day24 run --note "dev"` hai lần (lần 2 sau khi sửa: ghi mọi seller vào
`responsible_parties` khi seller bàn giao trễ). Kết quả: 0 fallback, `validate` PASS. Đã đối chiếu
output với lời khách và evidence.

## Bước 5 · Dự đoán và thí nghiệm độ bền

1. Viết mục 0 (dự đoán) trong báo cáo, dựa trên công thức retry ≈ requests × (p + p²) và
   fallback ≈ requests × p³. Commit `f2b5ec6` lúc 10:07:23Z, **trước** lần chạy thí nghiệm đầu tiên
   (10:07:43Z).
2. Với mỗi F ∈ {0; 0,05; 0,2}: khởi động lại `day24 mock-server --fault-rate F`, rồi chạy
   `day24 run --note "fault=F"`.

| note | requests | server_calls | retries | failures | fallback_cases |
|---|---|---|---|---|---|
| fault=0 | 434 | 434 | 0 | 0 | 0 |
| fault=0.05 | 434 | 462 | 28 | 0 | 0 |
| fault=0.2 | 433 | 540 | 107 | 1 | 1 (`L3A_MOCK_011`) |

Dự đoán đúng về retry (23 và 104 so với đo được 28 và 107). Số fallback ở `fault=0.2` đo được 1,
thấp hơn dự đoán ≈ 3; phần giải thích nằm trong báo cáo.

3. Chạy `day24 simulate`: naive crash ở 8/11 kịch bản, resilient không crash kịch bản nào.

## Bước 6 · Lần chạy cuối, tài liệu, đóng gói

- Khởi động lại server không lỗi, chạy `day24 run --note "final"`: 0 fallback.
- Điền [ARCHITECTURE.md](ARCHITECTURE.md) (7 mục, không còn `TODO`) và báo cáo cá nhân
  (mục 0–5, phân tích 3 case khó: 007, 022, 067).
- `day24 package` tạo `submission/submission.zip`; `day24 verify --mssv 2A202603895` cho 9/9 PASS.

## Bước 7 · Commit và push

Các file được commit: `src/student_agent/workflow.py`, `ARCHITECTURE.md`, `results/runs.csv`,
`submission/submission.zip`, `report/individual/2A202603895_NguyenThaoQuyen.md`, `WORKLOG.md`.
`.env`, `inputs/`, `outputs/`, `traces/`, `mock-data/` không được commit (`.gitignore`).

## Việc bạn cần tự làm

1. **Đổi tên repo trên GitHub**, bỏ dấu `-` ở đầu, rồi cập nhật remote:
   `git remote set-url origin https://github.com/100678carwyn/K5-L3B-Track3-Day24-NguyenThaoQuyen-2A202603895-MCP-A2A-AI-Gateway.git`.
2. Kiểm repo đang để **Public** và mở được trong cửa sổ ẩn danh.
3. **Nộp link repo trên LMS** trước 23:59 ngày 10/12/2026.
4. Đọc lại `workflow.py` để trả lời được câu hỏi của coach, ví dụ "dòng nào quyết định
   `primary_issue`": hàm `solve_case`, các nhánh 3a–4.

## Điểm còn chưa chắc

- `responsible_parties` cho đơn huỷ, đơn hết hàng và thu thừa (đang chọn `platform`), và
  `entity_id` cho dòng hoàn thu thừa (đang chọn `payment_reference`): policy không nói rõ.
- Đơn canceled nhưng shipment vẫn `in_transit` (040, 056, 067): workflow không gọi `get_shipment`
  cho đơn huỷ, nên chưa ghi `data_conflicts` cho các case này (báo cáo mục 3.3).
