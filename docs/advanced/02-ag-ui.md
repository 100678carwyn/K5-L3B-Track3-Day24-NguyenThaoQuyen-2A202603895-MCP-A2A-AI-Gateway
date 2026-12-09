# Bài tập nâng cao 2: AG-UI, đưa tiến trình agent lên giao diện theo thời gian thực

> Không tính vào điểm competition L3A. Cần `solve_case` chạy được với mock server
> ([docs/mock-server.md](../mock-server.md)).

## Bối cảnh

**AG-UI** (Agent–User Interaction protocol, <https://docs.ag-ui.com>) chuẩn hoá cách backend agent
stream sự kiện tới frontend:

- client `POST` một `RunAgentInput` (`threadId`, `runId`, `messages`, `state`, `tools`, `context`,
  `forwardedProps`);
- server trả về **SSE** gồm các event `RUN_STARTED`, `TEXT_MESSAGE_*`, `TOOL_CALL_*`, `STEP_*`,
  `STATE_SNAPSHOT` / `STATE_DELTA` (JSON Patch), `RUN_FINISHED` hoặc `RUN_ERROR`.

MCP nối agent với **dữ liệu**; AG-UI nối agent với **người dùng**.

```bash
pip install -e ".[dev,advanced]"     # ag-ui-protocol (Python SDK: ag_ui.core, ag_ui.encoder)
```

## Mục tiêu

Một web app gồm **hai khung**:

1. **Timeline điều tra.** Người dùng chọn hoặc gõ `case_id`, backend chạy `solve_case` của
   chính bạn và stream:
   - mỗi lời gọi MCP thành `TOOL_CALL_START` → `TOOL_CALL_ARGS` → `TOOL_CALL_END` →
     `TOOL_CALL_RESULT`;
   - mỗi `task_assigned` / `handoff` trong trace thành `STEP_STARTED` / `STEP_FINISHED`;
   - mỗi trace event thành `STATE_DELTA` (`add /timeline/-`);
   - output cuối thành `STATE_DELTA` (`replace /output`) và một tin nhắn tóm tắt.
2. **Chat.** Sau khi điều tra xong, người dùng hỏi tiếp, ví dụ "hoàn bao nhiêu?", "ai chịu trách
   nhiệm?", "bằng chứng nào?". Agent trả lời **chỉ từ output đã có**. Nếu dùng LLM thì phải đi qua
   `llm_gateway.py`, kèm rule fallback.

## Gợi ý kiến trúc: không sửa `solve_case`

Bọc gateway và trace writer bằng các lớp quan sát:

```python
class ObservingGateway:          # cùng interface call()/try_call() với ResilientGateway
    async def call(self, tool_name, *, case_id, **args):
        # put TOOL_CALL_START / ARGS / END vào queue
        evidence = await self._inner.call(tool_name, case_id=case_id, **args)
        # put TOOL_CALL_RESULT, chỉ gồm {evidence_ref, domain, found}, KHÔNG gửi toàn bộ data
        return evidence

class ObservingTrace:            # vẫn ghi trace như cũ, rồi đẩy STEP_* / STATE_DELTA vào queue
    def emit(self, **kwargs): ...
```

Chạy `solve_case(case, ObservingGateway(...), ObservingTrace(...))` trong một `asyncio.Task`.
Generator SSE đọc queue và `yield EventEncoder().encode(event)`.

## Ràng buộc

- Thứ tự event: `RUN_STARTED` đầu tiên. Kết thúc bằng **hoặc** `RUN_FINISHED` **hoặc**
  `RUN_ERROR` (sau `RUN_ERROR` không gửi gì nữa).
  - `TEXT_MESSAGE_START` → `CONTENT`+ → `END`, cùng `messageId`.
  - Mỗi `toolCallId` có đủ `START`, `ARGS`, `END`, `RESULT`.
  - `STEP_STARTED` và `STEP_FINISHED` khớp `stepName`.
- Không stream prompt, chain-of-thought, API key hay toàn bộ dữ liệu khách hàng ra frontend.
- `solve_case` lỗi (kể cả `NotImplementedError`) phải thành `RUN_ERROR` có thông báo rõ, không
  làm treo stream.
- Trace của demo ghi ra file riêng (ví dụ `traces/agui-trace.jsonl`), không trộn vào trace nộp bài.
- Frontend tự parse SSE từ `fetch` (`ReadableStream`) và tự áp dụng JSON Patch. Không bắt buộc
  dùng React hay CopilotKit.

## Tiêu chí hoàn thành

- [ ] Test: một lần điều tra trên mock tuân thủ toàn bộ quy tắc thứ tự ở trên.
- [ ] Test: áp dụng tuần tự `STATE_SNAPSHOT` + mọi `STATE_DELTA` thì thu được `status="done"`,
      `output.case_id` đúng, và timeline có đủ 5 loại event bắt buộc của workflow.
- [ ] Test: câu hỏi tiếp theo trong cùng `threadId` được trả lời từ output vừa có.
- [ ] Test: solver ném lỗi thì stream kết thúc bằng `RUN_ERROR`.
- [ ] Demo: chạy mock server với `--fault-rate 0.05`; UI thấy tool call bị retry mà vẫn hoàn tất.

## Câu hỏi thảo luận

1. Vì sao `TOOL_CALL_RESULT` chỉ nên mang tóm tắt (`evidence_ref`, `domain`) thay vì toàn bộ dữ liệu?
2. `STATE_SNAPSHOT` so với `STATE_DELTA`: khi nào nên gửi lại snapshot?
3. Nếu người dùng đóng tab giữa chừng, backend nên làm gì với lần điều tra đang chạy?
