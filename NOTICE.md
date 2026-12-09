# Nguồn và giấy phép

## Dữ liệu

| Thành phần | Nguồn | Ghi chú |
|---|---|---|
| Đơn hàng, item, thanh toán, khách, seller, sản phẩm | [Brazilian E-Commerce Public Dataset by Olist](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce), giấy phép **CC BY-NC-SA 4.0** | Học viên tự tải từ Kaggle; repo không phát hành lại file Olist. Chỉ dùng cho mục đích học tập, phi thương mại. |
| Refund, shipment, carrier, chính sách, xung đột nguồn, lời khiếu nại | Viết riêng cho bài lab | Không có trong Olist; được sinh có seed cố định |
| Gói `day26-cases-v2.zip` (case, lời khiếu nại, `supplement.json`) | Releases của repo này | Không chứa đáp án, không chứa dòng dữ liệu Olist; kiểm bằng SHA-256 trong `scripts/download_data.sh` |

Phát hành lại dữ liệu này phải giữ ghi công Olist và cùng giấy phép CC BY-NC-SA 4.0.

## Thư viện

| Thư viện | Giấy phép | Dùng cho |
|---|---|---|
| [`mcp`](https://github.com/modelcontextprotocol/python-sdk) (Model Context Protocol Python SDK) | MIT | MCP client, Evidence Gateway, MCP Apps (`mcp.server.apps`) |
| [`ag-ui-protocol`](https://github.com/ag-ui-protocol/ag-ui) | MIT | Bài nâng cao AG-UI |
| `jsonschema`, `python-dotenv`, `uvicorn`, `starlette` | MIT / BSD | Kiểm schema, cấu hình, server HTTP |
| `anthropic` (tuỳ chọn, nhóm `llm`) | MIT | Provider của LLM gateway |

## Đặc tả

- Model Context Protocol: <https://modelcontextprotocol.io>.
- MCP Apps (extension `io.modelcontextprotocol/ui`): <https://github.com/modelcontextprotocol/ext-apps>.
- AG-UI: <https://docs.ag-ui.com>.

Danh sách bài đọc: [docs/READING.md](docs/READING.md).
