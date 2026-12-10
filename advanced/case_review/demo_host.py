# ruff: noqa: E501  (embedded HTML/JS page)
"""Minimal MCP Apps host for the demo (stand-in for ext-apps ``examples/basic-host``).

It plays the host side of the protocol: renders ``ui://case-review/review.html`` in a sandboxed
iframe, answers ``ui/initialize``, pushes ``tool-input`` / ``tool-result`` for ``review_case``,
forwards the view's ``tools/call`` to the MCP server, and resizes the iframe on ``size-changed``.
The browser talks to this host over ``POST /rpc``; the host talks MCP to ``case-review`` through
an in-process ``mcp.Client``.

    python advanced/case_review/demo_host.py --root .   # then open http://127.0.0.1:8030/
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mcp import Client  # noqa: E402
from starlette.applications import Starlette  # noqa: E402
from starlette.requests import Request  # noqa: E402
from starlette.responses import HTMLResponse, JSONResponse  # noqa: E402
from starlette.routing import Route  # noqa: E402

from case_review.server import UI_URI, build_server  # noqa: E402

HOST_HTML = """<!DOCTYPE html>
<html lang="vi"><head><meta charset="utf-8"><title>MCP Apps demo host</title>
<style>
 body{margin:0;font:14px system-ui,sans-serif;background:#eef1f6;color:#1d2433}
 header{padding:10px 16px;background:#1a3355;color:#fff;display:flex;gap:10px;align-items:center}
 header b{margin-right:auto} select,button{font:inherit;padding:4px 8px;border-radius:6px;border:1px solid #98a2b3}
 .wrap{padding:16px;max-width:1000px;margin:auto}
 .bubble{background:#fff;border-radius:10px;padding:10px 14px;margin-bottom:10px;box-shadow:0 1px 2px #0002}
 .bubble code{font-size:12px}
 iframe{width:100%;border:1px solid #d0d5dd;border-radius:10px;background:#fff;height:300px}
 #log{font:11px ui-monospace,monospace;color:#667085;white-space:pre-wrap;max-height:120px;overflow:auto}
</style></head><body>
<header><b>MCP Apps demo host · case-review</b>
 <select id="cs"></select><button id="go">review_case</button></header>
<div class="wrap">
 <div class="bubble">Model gọi tool <code id="call">review_case</code>; host hiển thị UI <code>__UI__</code> trong iframe sandbox.</div>
 <iframe id="app" sandbox="allow-scripts" title="case review app"></iframe>
 <div class="bubble"><div id="log"></div></div>
</div>
<script>
const frame = document.getElementById("app"); let ready = false; let pendingCall = null;
const log = (t) => { const l = document.getElementById("log"); l.textContent += t + "\\n"; l.scrollTop = l.scrollHeight; };
async function rpc(method, params) {
  const r = await fetch("/rpc", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({method, params})});
  return r.json();
}
const toView = (m) => frame.contentWindow.postMessage(m, "*");
window.addEventListener("message", async (ev) => {
  if (ev.source !== frame.contentWindow) return;
  const m = ev.data; if (!m || m.jsonrpc !== "2.0") return;
  log("view → host: " + m.method);
  if (m.method === "ui/initialize") {
    toView({jsonrpc: "2.0", id: m.id, result: {protocolVersion: m.params.protocolVersion,
      hostInfo: {name: "demo-host", version: "1.0.0"}, hostCapabilities: {serverTools: {}},
      hostContext: {theme: "light", displayMode: "inline"}}});
  } else if (m.method === "ui/notifications/initialized") {
    ready = true; if (pendingCall) { const c = pendingCall; pendingCall = null; pushToolCall(c); }
  } else if (m.method === "tools/call") {
    const res = await rpc("tools/call", m.params);
    toView({jsonrpc: "2.0", id: m.id, result: res});
  } else if (m.method === "ui/notifications/size-changed") {
    frame.style.height = Math.max(200, m.params.height + 2) + "px";
  } else if (m.id !== undefined) {
    toView({jsonrpc: "2.0", id: m.id, error: {code: -32601, message: "not supported by demo host"}});
  }
});
async function pushToolCall(caseId) {
  if (!ready) { pendingCall = caseId; return; }
  const args = {case_id: caseId};
  toView({jsonrpc: "2.0", method: "ui/notifications/tool-input", params: {arguments: args}});
  const res = await rpc("tools/call", {name: "review_case", arguments: args});
  toView({jsonrpc: "2.0", method: "ui/notifications/tool-result", params: res});
  log("host → view: tool-result " + caseId);
}
(async () => {
  const res = await rpc("resources/read", {uri: "__UI__"});
  frame.srcdoc = res.text;
  const cases = await rpc("tools/call", {name: "list_cases", arguments: {}});
  const sel = document.getElementById("cs");
  for (const c of cases.structuredContent.cases) { const o = document.createElement("option"); o.value = c.case_id; o.textContent = c.case_id + " · " + c.primary_issue; sel.appendChild(o); }
  sel.value = new URLSearchParams(location.search).get("case") || "L3A_MOCK_022";
  document.getElementById("go").onclick = () => pushToolCall(sel.value);
  pushToolCall(sel.value);
})();
</script></body></html>
""".replace("__UI__", UI_URI)


def build_host(root: Path) -> Starlette:
    server = build_server(root)

    async def index(_: Request) -> HTMLResponse:
        return HTMLResponse(HOST_HTML)

    async def rpc(request: Request) -> JSONResponse:
        body = await request.json()
        method, params = body.get("method"), body.get("params") or {}
        async with Client(server) as client:
            if method == "resources/read" and params.get("uri") == UI_URI:
                result = await client.read_resource(UI_URI)
                return JSONResponse(
                    {"text": result.contents[0].text, "mimeType": result.contents[0].mime_type}
                )
            if method == "tools/call":
                result = await client.call_tool(params["name"], params.get("arguments") or {})
                return JSONResponse(
                    json.loads(result.model_dump_json(by_alias=True, exclude_none=True))
                )
        return JSONResponse({"error": f"unsupported method {method}"}, status_code=400)

    return Starlette(routes=[Route("/", index), Route("/rpc", rpc, methods=["POST"])])


def main() -> None:
    parser = argparse.ArgumentParser(description="MCP Apps demo host for case-review")
    parser.add_argument("--root", default=".")
    parser.add_argument("--port", type=int, default=8030)
    args = parser.parse_args()
    import uvicorn

    print(f"Demo host: http://127.0.0.1:{args.port}/")
    uvicorn.run(build_host(Path(args.root)), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
