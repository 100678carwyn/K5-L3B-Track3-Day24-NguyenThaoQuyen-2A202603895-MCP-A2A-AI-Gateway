# Nộp bài Day 26 · K5 L3 · Track 3

Bài nộp cá nhân. Hạn **23:59 ngày 12/12/2026 (UTC+7)**, trừ khi Key Coach thông báo mốc khác.

## Tên repo

`K5-L3-Track3-DAY26-HoVaTen-MSSV`: họ tên không dấu, viết liền, MSSV của bạn. Ví dụ
`K5-L3-Track3-DAY26-NguyenVanAn-2A20260001`. Fork phải ở chế độ **Public**.

## Tệp nộp

| Tệp | Nội dung |
|---|---|
| `src/student_agent/workflow.py` | Code `solve_case` và các module bạn thêm |
| `ARCHITECTURE.md` | Mô tả thiết kế, không còn `TODO` |
| `results/runs.csv` | Do `day26 run` sinh ra: số đo mọi lần chạy, ít nhất 3 điều kiện |
| `submission/submission.zip` | Do `day26 package` sinh ra: `manifest.json`, `trace.jsonl`, `audit.jsonl`, `outputs/` |
| `report/individual/<MSSV>_<HoTen>.md` | Báo cáo theo [mẫu](report/individual/TEMPLATE.md) |
| Bonus (nếu làm) | Code bài nâng cao trong `advanced/`, có README ngắn cách chạy |

**Không commit**: `.env`, `.venv/`, `inputs/`, `outputs/`, `traces/`, `mock-data/`, `case-set.json`.
`.gitignore` đã chặn các mục này.

## Kiểm tra trước khi nộp

```sh
pytest -q
day26 mock-server                 # terminal riêng, KHÔNG --fault-rate
day26 run --note "final"          # bài được chấm theo output của lần chạy cuối
day26 package
day26 verify --mssv <MSSV>
```

`day26 verify` in `[PASS]` hoặc `[FAIL]` cho 9 mục: key, dữ liệu, output và trace, provenance của
evidence, không đọc file của server, số lần chạy thí nghiệm, ZIP nộp bài, báo cáo, ARCHITECTURE.md.
Sửa hết mục FAIL trước khi nộp.

## Đẩy repo

Thay `2A20260001_NguyenVanAn.md` bằng tên báo cáo của bạn:

```sh
git add -- src/student_agent/ ARCHITECTURE.md results/runs.csv submission/submission.zip \
    report/individual/2A20260001_NguyenVanAn.md
git diff --cached --name-only      # kiểm lại: không có .env
git commit -m "Nộp bài Day 26 Track 3"
git push
```

## Nộp link trên LMS

1. Mở trang chính của fork trong **cửa sổ ẩn danh** để chắc ai cũng xem được.
2. Nộp URL trang đó (`https://github.com/TAI_KHOAN/K5-L3-Track3-DAY26-HoVaTen-MSSV`) vào bài nộp
   Day 26 trên LMS.

Commit sau hạn nộp không được tính. Coach chấm theo commit cuối cùng trước hạn.
