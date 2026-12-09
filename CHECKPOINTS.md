# Checkpoint Day 26 · K5 L3 · Track 3 (3 giờ, ca sáng 12/12/2026)

Mọi lệnh chạy từ thư mục gốc fork, trong `.venv`. Lệnh chi tiết ở [README](README.md).

## 0:00–0:15 · Cài đặt và dữ liệu

- Tạo `.venv`, cài `pip install -e ".[dev]"`, chép `.env.example` thành `.env`, sửa `MCP_API_KEY`.
- `sh scripts/download_data.sh` (Windows: `scripts\download_data.ps1`) báo
  `OK: l3a / mock-olist-v1 / 100 cases`.
- `pytest -q` PASS. `day09 mock-server` chạy ở terminal riêng; `day09 mcp-tools` liệt kê 9 tool.
- `day09 run` báo `NotImplementedError`: đúng trạng thái của bản đề.

## 0:15–0:30 · Hiểu dữ liệu

- Gọi thử `get_order`, `get_payments`, `get_shipment` cho `L3A_MOCK_001` (viết vài dòng trong
  `workflow.py` rồi in ra).
- Đọc `contracts/schemas/l3a-output-v2.schema.json`: biết các field bắt buộc và 11 giá trị
  `primary_issue`.
- Nói được vì sao entity `found=false` vẫn là evidence.

## 0:30–1:15 · Order và payment agent

- `solve_case` trả output đúng schema cho mọi case (có thể còn sai nghiệp vụ). `day09 validate` PASS.
- Xử lý được nhóm thanh toán: `duplicate_charge`, `payment_mismatch`, `valid_split_payment`,
  `canceled_order_paid`, `unavailable_order_paid`.
- Trace có `task_assigned`, `tool_result_consumed`, `handoff` cho order-agent và payment-agent.

## 1:15–2:00 · Shipment, refund, policy, verifier

- Xử lý `late_delivery_seller`, `late_delivery_logistics`, `refund_pending`, `refund_failed`,
  `unsupported_claim`, `insufficient_evidence`.
- Verifier kiểm tổng refund, ref được trích dẫn, confidence; ghi `verification_completed`.
- `day09 run --note "fault=0"` không còn fallback.

## 2:00–2:30 · Thí nghiệm độ bền

- Đã commit dự đoán (mục 0 báo cáo) **trước** khi chạy.
- 3 lần chạy `fault=0`, `fault=0.05`, `fault=0.2` có trong `results/runs.csv`.
- Đã chạy `day09 simulate` và chép bảng vào báo cáo.

## 2:30–3:00 · Báo cáo và nộp

- `ARCHITECTURE.md` không còn `TODO`. Báo cáo `report/individual/<MSSV>_<HoTen>.md` không còn
  `<điền ...>`.
- Khởi động lại `day09 mock-server` không lỗi, chạy `day09 run --note "final"`: bài được chấm
  theo output của lần chạy cuối.
- `day09 package` rồi `day09 verify --mssv <MSSV>`: mọi mục PASS.
- Push, kiểm fork bằng cửa sổ ẩn danh, nộp link trên LMS trước **23:59 ngày 12/12/2026**.

Bài nâng cao (MCP Apps, AG-UI) làm sau buổi, trong cùng hạn nộp.
