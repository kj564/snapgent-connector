#!/usr/bin/env python3
"""Cross-platform local WebSocket bridge for Snapgent MCP servers."""

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import websockets
except ImportError:
    websockets = None


if getattr(sys, "frozen", False):
    # PyInstaller build: config.json and logs live next to the .exe, not in the temp extraction dir.
    ROOT = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
LOG_PATH = ROOT / "logs" / "bridge_debug.log"
HOSTS = ["127.0.0.1", "::1"]
STREAM_HOST = "127.0.0.1"
PORT = int(os.environ.get("ZS_BRIDGE_PORT", "17613"))
# Live progress channel: GET /events (SSE) + GET /status on a plain HTTP port next to
# the websocket, so any consumer (curl, browser, an API wrapper) can watch what the
# bridge is doing while a tool call is still running instead of waiting for the result.
STREAM_PORT = int(os.environ.get("ZS_BRIDGE_STREAM_PORT", str(PORT + 1)))
STREAM_BACKLOG = 200

# WebSocket origin policy. A browser always sends an Origin header on the handshake, so
# without a check any page the user has open could connect to ws://127.0.0.1:PORT and
# run MCP tools, including local OS control (the standalone default since v4.5.0) and,
# only if the user explicitly enabled it, the optional VS Code server. Only
# extension origins are accepted. Requests without an Origin (CLI clients, tests,
# native apps) are allowed because they are not cross-site browser requests.
EXTENSION_ORIGIN_SCHEMES = ("chrome-extension", "moz-extension", "safari-web-extension")
EXTRA_ORIGINS = tuple(
    origin.strip().lower()
    for origin in os.environ.get("ZS_BRIDGE_EXTRA_ORIGINS", "").split(",")
    if origin.strip()
)
EXTENSION_IDS = tuple(
    i.strip().lower()
    for i in os.environ.get("ZS_BRIDGE_EXTENSION_IDS", "").split(",")
    if i.strip()
)


def _origin_allowed(origin: Optional[str]) -> bool:
    if origin is None:
        return True
    candidate = origin.strip().lower()
    if not candidate:
        return True
    if candidate in EXTRA_ORIGINS:
        return True
    scheme, separator, rest = candidate.partition("://")
    if not (separator and rest and scheme in EXTENSION_ORIGIN_SCHEMES):
        return False
    if EXTENSION_IDS:
        return rest.rstrip("/") in EXTENSION_IDS
    return True


def _websocket_origin(websocket: Any) -> Optional[str]:
    request = getattr(websocket, "request", None)
    headers = getattr(request, "headers", None)
    if headers is None:
        return None
    try:
        return headers.get("Origin")
    except Exception:
        return None


def _build_origin_gate() -> Optional[Any]:
    """Reject foreign origins during the handshake, across websockets API versions.

    websockets >= 14 serves with ``process_request(connection, request)`` and expects a
    Response from ``connection.respond()``; older releases call ``process_request(path,
    request_headers)`` and expect a ``(status, headers, body)`` tuple.
    """
    if websockets is None:
        return None
    serve = getattr(websockets, "serve", None)
    modern = str(getattr(serve, "__module__", "")).startswith("websockets.asyncio")

    if modern:
        async def process_request(connection: Any, request: Any) -> Any:
            origin = request.headers.get("Origin")
            if _origin_allowed(origin):
                return None
            log(f"rejected websocket origin={origin!r}")
            return connection.respond(403, "Origin not allowed.\n")
        return process_request

    async def process_request_legacy(path: Any, request_headers: Any) -> Any:
        origin = request_headers.get("Origin")
        if _origin_allowed(origin):
            return None
        log(f"rejected websocket origin={origin!r}")
        return (403, [], b"Origin not allowed.\n")
    return process_request_legacy


# Self-contained live view served at "/" on the stream port. Kept as one small
# string so the bridge still has no template/build dependency: it renders the
# SAME frames /events already streams (event, tool, ms, chars/tok) plus a
# /status poll for the "running now" elapsed time.
INDEX_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>snapgentV3 bridge · live</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
 :root{color-scheme:dark}
 body{margin:0;background:#0d0f12;color:#e6e6ea;font:13px/1.45 ui-sans-serif,"Segoe UI",sans-serif}
 header{display:flex;align-items:center;gap:12px;padding:14px 18px;border-bottom:1px solid #23262d;position:sticky;top:0;background:#0d0f12}
 h1{font-size:14px;margin:0;font-weight:700;letter-spacing:.2px}
 .dot{width:8px;height:8px;border-radius:50%;background:#5cbf9a;box-shadow:0 0 8px #5cbf9a}
 .dot.busy{background:#eab308;box-shadow:0 0 8px #eab308}
 .muted{color:#8a8f9a}
 .mono{font-variant-numeric:tabular-nums;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
 #now{padding:12px 18px;border-bottom:1px solid #23262d}
 #now .row{display:flex;justify-content:space-between;gap:12px;padding:3px 0}
 table{width:100%;border-collapse:collapse}
 th,td{text-align:left;padding:6px 18px;border-bottom:1px solid #171a1f;white-space:nowrap}
 th{color:#8a8f9a;font-weight:600;font-size:11px;text-transform:uppercase;letter-spacing:.6px}
 tr.start td:nth-child(2){color:#fde68a}
 tr.end td:nth-child(2){color:#5cbf9a}
 tr.end.bad td:nth-child(2){color:#ef6b6b}
 td.cmd{max-width:46vw;overflow:hidden;text-overflow:ellipsis}
</style></head><body>
<header><span class="dot" id="dot"></span><h1>snapgentV3 bridge</h1>
 <span class="muted mono" id="meta">connecting…</span></header>
<div id="now"><div class="row muted"><span>running now</span><span class="mono" id="queue">0</span></div><div id="busy"></div></div>
<table><thead><tr><th>time</th><th>event</th><th>tool</th><th>ms</th><th>tok</th><th>detail</th></tr></thead>
<tbody id="rows"></tbody></table>
<script>
const rows=document.getElementById('rows'), dot=document.getElementById('dot'),
      meta=document.getElementById('meta'), busy=document.getElementById('busy'),
      queue=document.getElementById('queue');
const esc=(s)=>String(s==null?'':s).replace(/[&<>"]/g,(c)=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function add(f){
  const tr=document.createElement('tr');
  const bad=f.ok===false||f.error;
  tr.className=(f.event==='tool_start'?'start':f.event==='tool_end'?'end':'')+(bad?' bad':'');
  const t=new Date((f.at||Date.now()/1000)*1000).toLocaleTimeString();
  const detail=f.error||f.detail||f.phase||f.server||(f.chars!=null?f.chars+' chars':'');
  tr.innerHTML='<td class="mono muted">'+t+'</td><td>'+esc(f.event)+'</td><td class="cmd">'+esc(f.tool||'')+
    '</td><td class="mono">'+(f.ms!=null?esc(f.ms):'')+'</td><td class="mono">'+(f.tok!=null?esc(f.tok):'')+
    '</td><td class="cmd muted">'+esc(detail)+'</td>';
  rows.prepend(tr);
  while(rows.children.length>200) rows.lastChild.remove();
}
async function poll(){
  try{
    const s=await (await fetch('/status',{cache:'no-store'})).json();
    meta.textContent='v'+(s.version||'?')+' · seq '+s.seq+' · '+s.subscribers+' subscriber(s)';
    queue.textContent=s.queue;
    dot.className='dot'+(s.queue?' busy':'');
    busy.innerHTML=(s.busy||[]).map(b=>'<div class="row"><span>'+esc(b.tool||'?')+
      '</span><span class="mono">'+(((b.elapsed_ms||0)/1000).toFixed(1))+'s</span></div>').join('')
      ||'<div class="row muted"><span>idle</span><span></span></div>';
  }catch(e){ meta.textContent='bridge unreachable'; dot.className='dot busy'; }
}
const es=new EventSource('/events');
es.onmessage=()=>{};
['tool_start','tool_end','tool_loading','stream','stall'].forEach(n=>es.addEventListener(n,e=>{
  try{ add(Object.assign({event:n},JSON.parse(e.data))); }catch(_){}
}));
poll(); setInterval(poll,1000);
</script></body></html>"""
MCP_PROTOCOL_VERSION = "2024-11-05"
BRIDGE_VERSION = "3.11.0+muse-os-standalone"  # package v4.5.0: standalone, VS Code optional

# --- OS control (v4.4.0; standalone default since v4.5.0) --------------------
# The "os" MCP server (os_mcp.py) gives the agent local OS control through the
# extension tab only: no relay, no daemon, no cloud. This bridge is the policy
# gate in front of it - os_policy.classify() decides auto / approval / deny per
# call, approval is answered by the user in the extension that owns the
# websocket, and every decision lands in a hash-chained audit log. If
# os_policy is missing or broken the gate fails CLOSED: os tools are refused,
# never waved through.
# "vscode" stays protected even though it is optional since v4.5.0: the
# generic add_server/remove_server path must never overwrite or delete it.
# The only runtime switch is toggle_vscode_server, where the bridge itself
# composes the fixed entry (see _toggle_vscode_server).
PROTECTED_SERVER_IDS = ("roblox", "vscode", "memory", "os")
VSCODE_SERVER_ID = "vscode"
OS_SERVER_ID = "os"
AUDIT_PATH = ROOT / "logs" / "audit.jsonl"
AUDIT_GENESIS_PREV = "0" * 64
APPROVAL_TIMEOUT_DEFAULT = 120
APPROVAL_TIMEOUT_MIN = 15
APPROVAL_TIMEOUT_MAX = 600

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
try:
    import os_policy
except Exception as _os_policy_exc:  # missing/broken policy -> gate denies os tools
    os_policy = None
    _OS_POLICY_IMPORT_ERROR = f"{type(_os_policy_exc).__name__}: {_os_policy_exc}"
else:
    _OS_POLICY_IMPORT_ERROR = None
MAX_LOG_CHARS = 1000
MAX_CONCURRENT_REQUESTS = 32
BIG_PAYLOAD_THREAD_BYTES = 256 * 1024
# Transport-level replay guard. Two live extension instances can share this bridge
# (the daily Chrome and the CDP test Chrome both load the same unpacked folder), and
# a stale instance keeps re-sending one identical call - measured: the same
# `list_dir` every 30-40 s for over an hour because that process still runs the old
# bundle in memory. Re-running it cannot yield new information, so an identical call
# that arrives AGAIN right after itself is answered from the previous result.
# Deliberately narrow: only a consecutive repeat (list_dir -> write_file -> list_dir
# is never suppressed) and only within this window.
DUPLICATE_CALL_TTL = 300.0

# A caller that sends no turn id cannot be answered from the long cache: a repeat
# may be deliberate new work, and only the caller knows. But a byte-identical call
# that arrives seconds apart is a re-render replay, not a new request: the page
# re-dispatches the same DOM chip, and an extension that predates the turn threading
# (or the workspace probe, which never carries a turn) re-sends the identical call
# over and over. Running that again multiplies turns in a long chat and is one of
# the ways such a chat hits provider rate limits, so a turnless repeat is answered
# from the previous result - but only inside this short window. After it, the call
# is real work again, which keeps an intentional repeat honest.
TURNLESS_REPLAY_TTL = 5.0

LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    filename=str(LOG_PATH),
    level=logging.INFO,
    format="%(asctime)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


def log(message: str) -> None:
    logging.info(message)
    print(message, flush=True)


def _json_line(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


# Defence in depth for the audit log / approval detail: os_policy.redact_args
# is the primary redactor, but a token that slips through it must still never
# reach disk or the approval card.
_SECRET_PATTERNS = (
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-+/=]{8,}"), r"\1 [teredaksi]"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|password|passwd|secret|token)"
            r"\s*[:=]\s*\S+"
        ),
        r"\1=[teredaksi]",
    ),
    (re.compile(r"\b(?:sk|ghp|gho|github_pat|xox[baprs])[-_][A-Za-z0-9_\-]{8,}\b"), "[teredaksi]"),
)


def _scrub_text(text: str) -> str:
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _cap_for_audit(value: Any, depth: int = 0) -> Any:
    """Bounded, JSON-safe copy of redacted args for the audit log.

    Caps string length / container size so clipboard text, typed text or a
    screenshot payload can never bloat (or leak through) the log even if the
    redactor missed it.
    """
    if isinstance(value, str):
        scrubbed = _scrub_text(value)
        if len(scrubbed) <= 500:
            return scrubbed
        return scrubbed[:200] + f"...[terpotong, {len(scrubbed)} karakter]"
    if isinstance(value, dict):
        if depth > 4:
            return "[terlalu dalam]"
        return {
            str(key)[:100]: _cap_for_audit(item, depth + 1)
            for key, item in list(value.items())[:50]
        }
    if isinstance(value, (list, tuple)):
        if depth > 4:
            return "[terlalu dalam]"
        return [_cap_for_audit(item, depth + 1) for item in list(value)[:50]]
    if isinstance(value, bool) or value is None or isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else str(value)
    return str(value)[:200]


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _clamp_approval_timeout(value: Any) -> float:
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return float(APPROVAL_TIMEOUT_DEFAULT)
    if seconds != seconds or seconds in (float("inf"), float("-inf")):
        return float(APPROVAL_TIMEOUT_DEFAULT)
    return max(float(APPROVAL_TIMEOUT_MIN), min(float(APPROVAL_TIMEOUT_MAX), seconds))


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    """Write JSON via a temp file + replace so a crash never truncates config."""
    temp_path = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        if path.exists():
            # Last-known-good copy before any config mutation (OpenClaw
            # config discipline): a bad patch never destroys the only copy.
            backup = path.with_name(path.name + ".bak")
            backup.write_bytes(path.read_bytes())
        with temp_path.open("w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def _read_config_document() -> Dict[str, Any]:
    if not CONFIG_PATH.exists():
        return {}
    try:
        document = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Could not read {CONFIG_PATH.name}: {error}") from error
    if not isinstance(document, dict):
        raise RuntimeError(f"{CONFIG_PATH.name} must contain a JSON object.")
    return document


def _normalize_os_config(raw: Any) -> Dict[str, Any]:
    """Coerce an osControl mapping (or a whole config document) to the wire shape."""
    config: Dict[str, Any] = {}
    if isinstance(raw, dict):
        nested = raw.get("osControl")
        config = nested if isinstance(nested, dict) else raw

    def _str_list(key: str) -> List[str]:
        value = config.get(key)
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        return [item for item in value if isinstance(item, str)]

    timeout = _clamp_approval_timeout(config.get("approvalTimeoutSec", APPROVAL_TIMEOUT_DEFAULT))
    return {
        # Only an explicit false disables OS control; a missing key means the
        # setup defaults apply and the approval gate is the protection.
        "enabled": config.get("enabled") is not False,
        "roots": _str_list("roots"),
        "shellAllow": _str_list("shellAllow"),
        "appAllow": _str_list("appAllow"),
        "screenshot": config.get("screenshot") is True,
        "input": config.get("input") is True,
        "approvalTimeoutSec": int(timeout) if float(timeout).is_integer() else timeout,
        "alwaysAllow": _str_list("alwaysAllow"),
    }


class MCPServer:
    def __init__(self, server_id: str, config: Dict[str, Any]) -> None:
        self.server_id = server_id
        self.config = config
        self.process: Optional[asyncio.subprocess.Process] = None
        self.tools: List[Dict[str, Any]] = []
        self._next_id = 1
        self._pending: Dict[int, asyncio.Future] = {}
        self._write_lock = asyncio.Lock()
        self._reader_task: Optional[asyncio.Task] = None
        self._stderr_task: Optional[asyncio.Task] = None
        self._start_lock = asyncio.Lock()
        self.error: Optional[str] = None
        self.ready = False

    @property
    def alive(self) -> bool:
        reader_dead = bool(self._reader_task and self._reader_task.done())
        return bool(self.process and self.process.returncode is None and not reader_dead)

    async def start(self) -> bool:
        async with self._start_lock:
            if self.alive and self.ready:
                return True
            await self.stop()
            command = self.config.get("command")
            args = self.config.get("args", [])
            if not isinstance(command, str) or not command.strip():
                self.error = "MCP server command is missing."
                log(f"[{self.server_id}] {self.error}")
                return False
            if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
                self.error = "MCP server args must be an array of strings."
                log(f"[{self.server_id}] {self.error}")
                return False

            env = os.environ.copy()
            server_env = self.config.get("env", {})
            if not isinstance(server_env, dict):
                self.error = "MCP server env must be an object."
                log(f"[{self.server_id}] {self.error}")
                return False
            env.update({str(key): str(value) for key, value in server_env.items()})
            try:
                self.process = await asyncio.create_subprocess_exec(
                    command,
                    *args,
                    cwd=str(ROOT),
                    env=env,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    limit=128 * 1024 * 1024,
                )
            except (OSError, ValueError) as error:
                self.error = str(error)
                log(f"[{self.server_id}] failed to launch: {self.error}")
                return False

            self.tools = []
            self.error = None
            self._reader_task = asyncio.create_task(self._read_stdout())
            self._stderr_task = asyncio.create_task(self._read_stderr())
            try:
                await self._request(
                    "initialize",
                    {
                        "protocolVersion": MCP_PROTOCOL_VERSION,
                        "capabilities": {},
                        "clientInfo": {"name": "snapgent-bridge", "version": BRIDGE_VERSION},
                    },
                    timeout=12,
                )
                await self._notify("notifications/initialized")
                result = await self._request("tools/list", {}, timeout=20)
                raw_tools = result.get("tools", []) if isinstance(result, dict) else []
                if not isinstance(raw_tools, list):
                    raise RuntimeError("MCP tools/list returned an invalid tool list.")
                self.tools = [
                    tool for tool in raw_tools
                    if isinstance(tool, dict) and isinstance(tool.get("name"), str)
                ]
                self.ready = True
                log(f"[{self.server_id}] MCP server up ({len(self.tools)} tools advertised)")
                return True
            except (asyncio.TimeoutError, RuntimeError, OSError, ValueError) as error:
                self.error = str(error)
                log(f"[{self.server_id}] MCP startup failed: {self.error}")
                await self.stop()
                return False

    async def stop(self) -> None:
        process = self.process
        self.process = None
        self.tools = []
        self.ready = False
        for task in (self._reader_task, self._stderr_task):
            if task and not task.done():
                task.cancel()
        tasks = [task for task in (self._reader_task, self._stderr_task) if task]
        self._reader_task = None
        self._stderr_task = None
        for future in self._pending.values():
            if not future.done():
                future.set_exception(RuntimeError(f"{self.server_id} MCP server stopped."))
        self._pending.clear()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if not process or process.returncode is not None:
            return
        if process.stdin:
            try:
                process.stdin.close()
            except (BrokenPipeError, OSError):
                pass
        try:
            await asyncio.wait_for(process.wait(), timeout=2)
        except asyncio.TimeoutError:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=2)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()

    async def _send(self, payload: Dict[str, Any]) -> None:
        process = self.process
        if not process or process.returncode is not None or not process.stdin:
            raise RuntimeError(f"{self.server_id} MCP server is offline.")
        data = (_json_line(payload) + "\n").encode("utf-8")
        async with self._write_lock:
            process.stdin.write(data)
            await process.stdin.drain()

    async def _request(
        self, method: str, params: Dict[str, Any], timeout: float = 30
    ) -> Any:
        request_id = self._next_id
        self._next_id += 1
        future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        try:
            await self._send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": method,
                    "params": params,
                }
            )
            response = await asyncio.wait_for(future, timeout=timeout)
        finally:
            self._pending.pop(request_id, None)
        if "error" in response:
            detail = response["error"]
            if isinstance(detail, dict):
                raise RuntimeError(str(detail.get("message") or detail))
            raise RuntimeError(str(detail))
        return response.get("result")

    async def _notify(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        await self._send(
            {
                "jsonrpc": "2.0",
                "method": method,
                "params": params or {},
            }
        )

    async def call_tool(
        self, tool_name: str, arguments: Dict[str, Any], timeout: float
    ) -> Dict[str, Any]:
        if not self.alive:
            raise RuntimeError(self.error or f"{self.server_id} MCP server is offline.")
        result = await self._request(
            "tools/call",
            {"name": tool_name, "arguments": arguments},
            timeout=timeout,
        )
        return result if isinstance(result, dict) else {"content": [{"text": str(result)}]}

    async def _read_stdout(self) -> None:
        process = self.process
        if not process or not process.stdout:
            return
        try:
            while True:
                try:
                    line = await process.stdout.readline()
                except ValueError:
                    # Response line exceeded the stream limit. Discard the rest of it,
                    # fail waiting requests with a clear error, and keep the server alive.
                    log(f"[{self.server_id}] MCP response exceeded the buffer limit; discarding it.")
                    while True:
                        chunk = await process.stdout.read(1024 * 1024)
                        if not chunk or b"\n" in chunk:
                            break
                    for future in list(self._pending.values()):
                        if not future.done():
                            future.set_exception(
                                RuntimeError(
                                    f"{self.server_id} MCP response was too large (over 128 MB). "
                                    "Request a smaller range or fewer items."
                                )
                            )
                    continue
                if not line:
                    break
                try:
                    if len(line) > BIG_PAYLOAD_THREAD_BYTES:
                        message = await asyncio.to_thread(lambda raw=line: json.loads(raw.decode("utf-8")))
                    else:
                        message = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    log(f"[{self.server_id}] ignored non-JSON MCP stdout.")
                    continue
                request_id = message.get("id")
                if isinstance(request_id, int):
                    future = self._pending.get(request_id)
                    if future and not future.done():
                        future.set_result(message)
        except asyncio.CancelledError:
            raise
        except (ValueError, asyncio.LimitOverrunError) as error:
            log(f"[{self.server_id}] MCP stdout read failed: {error}")
        finally:
            if self.process is process and process.returncode is None:
                log(f"[{self.server_id}] MCP stdout closed.")
                for future in self._pending.values():
                    if not future.done():
                        future.set_exception(RuntimeError(f"{self.server_id} MCP server disconnected."))

    async def _read_stderr(self) -> None:
        process = self.process
        if not process or not process.stderr:
            return
        try:
            while True:
                line = await process.stderr.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if text:
                    log(f"[{self.server_id}] stderr: {text[:MAX_LOG_CHARS]}")
        except asyncio.CancelledError:
            raise


class EventHub:
    """Fan-out of bridge progress frames to HTTP (SSE) and websocket consumers.

    Nothing here changes the tool result path: a frame is advisory only, so a slow or
    absent subscriber can never block or fail a tool call.
    """

    def __init__(self, backlog: int = STREAM_BACKLOG) -> None:
        self._backlog = backlog
        self._recent: List[Dict[str, Any]] = []
        self._subs: set = set()
        self._seq = 0
        self._busy: Dict[str, Dict[str, Any]] = {}

    def snapshot(self) -> Dict[str, Any]:
        # elapsed_ms is computed HERE, not stored: a consumer polling /status gets
        # a live "how long has this been running" number without doing clock math
        # against a `started` epoch it may render in another timezone.
        now = time.time()
        busy = []
        for entry in self._busy.values():
            row = dict(entry)
            started = row.get("started")
            if isinstance(started, (int, float)):
                row["elapsed_ms"] = int((now - started) * 1000)
            busy.append(row)
        return {
            "seq": self._seq,
            "queue": len(self._busy),
            "busy": busy,
            "subscribers": len(self._subs),
        }

    def publish(self, event: str, **payload: Any) -> Dict[str, Any]:
        self._seq += 1
        frame = {"seq": self._seq, "at": time.time(), "event": event, **payload}
        self._recent.append(frame)
        if len(self._recent) > self._backlog:
            del self._recent[: len(self._recent) - self._backlog]
        for queue in list(self._subs):
            try:
                queue.put_nowait(frame)
            except asyncio.QueueFull:
                # A stalled reader loses frames; it must never stall the bridge.
                pass
        return frame

    def begin(self, call_id: Any, tool: Optional[str], **extra: Any) -> Dict[str, Any]:
        entry = {"id": call_id, "tool": tool, "started": time.time(), **extra}
        self._busy[str(call_id)] = entry
        return self.publish("tool_start", **entry)

    def end(self, call_id: Any, ok: bool = True, **extra: Any) -> Dict[str, Any]:
        entry = self._busy.pop(str(call_id), {})
        started = entry.get("started", time.time())
        # Tokens are an ESTIMATE of the result text (chars/4): the bridge has no
        # tokenizer and the number is informational, not billed usage.
        chars = extra.get("chars")
        if isinstance(chars, int) and chars >= 0 and "tok" not in extra:
            extra["tok"] = chars // 4
        frame = {
            "id": call_id,
            "tool": entry.get("tool"),
            "ok": bool(ok),
            "ms": int((time.time() - started) * 1000),
            **extra,
        }
        return self.publish("tool_end", **frame)

    def busy_for(self, call_id: Any) -> Optional[Dict[str, Any]]:
        return self._busy.get(str(call_id))

    @contextlib.asynccontextmanager
    async def subscribe(self, since: int = 0):
        queue: asyncio.Queue = asyncio.Queue(maxsize=1024)
        for frame in self._recent:
            if frame["seq"] > since:
                try:
                    queue.put_nowait(frame)
                except asyncio.QueueFull:
                    break
        self._subs.add(queue)
        try:
            yield queue
        finally:
            self._subs.discard(queue)


class Bridge:
    def __init__(self) -> None:
        self.servers: Dict[str, MCPServer] = {}
        self.clients = set()
        self._client_lock = asyncio.Lock()
        self._catalog: List[Dict[str, Any]] = []
        self._studio_cache: Tuple[float, Tuple[Optional[bool], Optional[bool], Optional[bool]]] = (0.0, (None, None, None))
        self._studio_lock = asyncio.Lock()
        self.hub = EventHub()
        # Replay guard state, keyed by a monotonic per-connection token instead of
        # id(websocket): the interpreter reuses an object id after a disconnect, and
        # an entry keyed by it would answer a later, unrelated connection.
        self._last_calls: Dict[int, Dict[str, Any]] = {}
        self._client_tokens: Dict[int, int] = {}
        self._next_client_token = 0
        # OS control gate state. os_paused is the user's kill switch: while it
        # is on, every os_* tool is refused before dispatch.
        self.os_paused = False
        self._pending_approvals: Dict[str, Dict[str, Any]] = {}
        self._audit_lock = asyncio.Lock()
        self._config_lock = asyncio.Lock()
        self._audit_seq: Optional[int] = None
        self._audit_prev: Optional[str] = None
        self._os_config_cache: Optional[Tuple[Tuple[int, int], Dict[str, Any]]] = None

    def load_config(self) -> Dict[str, Dict[str, Any]]:
        if not CONFIG_PATH.exists():
            return {}
        try:
            config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(f"Could not read {CONFIG_PATH.name}: {error}") from error
        servers = config.get("mcpServers") if isinstance(config, dict) else None
        if not isinstance(servers, dict):
            raise RuntimeError(f"{CONFIG_PATH.name} must contain an object named mcpServers.")
        return {
            server_id: value
            for server_id, value in servers.items()
            if isinstance(server_id, str)
            and isinstance(value, dict)
            and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", server_id)
        }

    async def start_servers(self) -> None:
        config = self.load_config()
        # HTTP MCP is handled by the extension (preset GitHub/Localhost/
        # Custom), never by the bridge: a bridge-side HTTP client was an
        # ungated SSRF surface duplicating the extension implementation.
        for server_id, server_config in config.items():
            if server_config.get("transport") == "http":
                log(f"[{server_id}] HTTP MCP entry in config.json ignored - "
                    "add it in the NexusAgent popup instead")
        self.servers = {
            server_id: MCPServer(server_id, server_config)
            for server_id, server_config in config.items()
            if server_config.get("transport") != "http"
        }
        async def _start_one(server: MCPServer) -> None:
            try:
                await server.start()
            except Exception as error:
                server.error = str(error)
                log(f"[{server.server_id}] unexpected startup error: {error}")
            # Publish each server as soon as it is ready so slow ones do not block the rest.
            self._rebuild_catalog()
            await self.broadcast(self._connected_message())

        await asyncio.gather(*(_start_one(server) for server in self.servers.values()))
        self._rebuild_catalog()
        self._log_health()

    async def stop_servers(self) -> None:
        await asyncio.gather(*(server.stop() for server in self.servers.values()))
        self.servers.clear()
        self._catalog = []

    def _rebuild_catalog(self) -> None:
        entries = []
        for server in self.servers.values():
            if server.alive:
                entries.extend((server.server_id, tool) for tool in server.tools)
        name_counts: Dict[str, int] = {}
        for _, tool in entries:
            name_counts[tool["name"]] = name_counts.get(tool["name"], 0) + 1
        self._catalog = []
        for server_id, tool in entries:
            bare_name = tool["name"]
            name = f"{server_id}/{bare_name}" if name_counts[bare_name] > 1 else bare_name
            self._catalog.append(
                {
                    "name": name,
                    "server": server_id,
                    "description": tool.get("description", ""),
                    "inputSchema": tool.get("inputSchema", {"type": "object", "properties": {}}),
                }
            )

    def _server_status(self) -> List[Dict[str, Any]]:
        return [
            {
                "id": server.server_id,
                "alive": server.alive,
                "tools": len(server.tools) if server.alive else 0,
            }
            for server in self.servers.values()
        ]

    def _log_health(self) -> None:
        ids = ", ".join(self.servers) or "none"
        active = ", ".join(server.server_id for server in self.servers.values() if server.alive) or "none"
        log(f"configured {len(self.servers)} MCP server(s): {ids}  (active: {active})")
        total = len(self._catalog)
        log(f"ready {total} tools available ({len(self.servers)} MCP server(s))")

    def _connected_message(self) -> Dict[str, Any]:
        return {
            "type": "connected",
            "bridge_version": BRIDGE_VERSION,
            "mcp_alive": any(server.alive for server in self.servers.values()),
            "tools": self._catalog,
            "servers": self._server_status(),
            "os": self._os_summary(),
        }

    # --- OS control: config --------------------------------------------------

    def _load_os_config_fresh(self, strict: bool = False) -> Dict[str, Any]:
        """Read osControl fresh from disk via os_policy (the policy owner).

        strict=True is the gate path: a missing/broken policy or unreadable
        config raises so the caller can fail closed. Non-strict (status / UI)
        falls back to reading config.json directly, then to disabled defaults.
        """
        if os_policy is not None:
            try:
                return _normalize_os_config(os_policy.load_os_config(str(ROOT)))
            except Exception as error:
                if strict:
                    raise RuntimeError(f"os_policy.load_os_config failed: {error}") from error
                log(f"os config load failed, falling back to config.json: {error}")
        elif strict:
            raise RuntimeError(f"os_policy unavailable: {_OS_POLICY_IMPORT_ERROR}")
        try:
            return _normalize_os_config(_read_config_document())
        except RuntimeError as error:
            log(f"os config unreadable: {error}")
            disabled = _normalize_os_config({})
            disabled["enabled"] = False
            return disabled

    def _load_os_config_cached(self) -> Dict[str, Any]:
        """Summary-path config, cached on config.json (mtime, size)."""
        try:
            stat = CONFIG_PATH.stat()
            stamp = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            stamp = (0, 0)
        cached = self._os_config_cache
        if cached is not None and cached[0] == stamp:
            return cached[1]
        config = self._load_os_config_fresh()
        self._os_config_cache = (stamp, config)
        return config

    def _os_summary(self) -> Dict[str, Any]:
        """Broadcast-safe OS state: counts and flags, never the roots list."""
        config = self._load_os_config_cached()
        os_server = self.servers.get(OS_SERVER_ID)
        return {
            "paused": self.os_paused,
            "enabled": bool(config["enabled"]),
            "screenshot": bool(config["screenshot"]),
            "input": bool(config["input"]),
            "rootsCount": len(config["roots"]),
            "tools": len(os_server.tools) if os_server and os_server.alive else 0,
        }

    def _os_config_wire(self, config: Dict[str, Any]) -> Dict[str, Any]:
        return {**config, "paused": self.os_paused}

    async def _update_os_control(self, mutator: Any) -> List[str]:
        """Apply mutator(osControl dict) -> changed keys, atomically.

        The whole config document round-trips, so mcpServers and any other
        user fields are preserved exactly; only osControl keys the mutator
        touches can change.
        """
        async with self._config_lock:
            document = _read_config_document()
            if "mcpServers" not in document:
                # Keep the document loadable by load_config() even when an OS
                # config write is the very first thing to create config.json.
                document["mcpServers"] = {}
            os_control = document.get("osControl")
            if not isinstance(os_control, dict):
                os_control = {}
                document["osControl"] = os_control
            changed = mutator(os_control)
            if changed:
                _atomic_write_json(CONFIG_PATH, document)
                self._os_config_cache = None
            return list(changed or [])

    async def _persist_always_allow(self, pattern: str) -> None:
        def _mutate(os_control: Dict[str, Any]) -> List[str]:
            current = os_control.get("alwaysAllow")
            entries = [item for item in current if isinstance(item, str)] if isinstance(current, list) else []
            if pattern in entries:
                return []
            if len(entries) >= 500:
                raise RuntimeError("osControl.alwaysAllow is full (500 patterns).")
            entries.append(pattern)
            os_control["alwaysAllow"] = entries
            return ["alwaysAllow"]

        await self._update_os_control(_mutate)

    # --- OS control: audit log (append-only, hash-chained) -------------------

    def _init_audit_chain_locked(self) -> None:
        """Recover (seq, prev hash) from the last parseable audit line."""
        self._audit_seq = 0
        self._audit_prev = AUDIT_GENESIS_PREV
        try:
            if not AUDIT_PATH.exists() or AUDIT_PATH.stat().st_size == 0:
                return
            with AUDIT_PATH.open("rb") as handle:
                handle.seek(max(0, AUDIT_PATH.stat().st_size - 1024 * 1024))
                tail = handle.read().decode("utf-8", errors="replace")
        except OSError as error:
            log(f"audit log unreadable, starting a new chain segment: {error}")
            return
        for line in reversed([item for item in tail.splitlines() if item.strip()]):
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict) and isinstance(entry.get("seq"), int) and isinstance(entry.get("hash"), str):
                self._audit_seq = entry["seq"]
                self._audit_prev = entry["hash"]
                return
        log("audit log has no parseable tail entry; starting a new chain segment")

    async def _audit(
        self,
        *,
        tool: str,
        server: str,
        tier: Optional[int],
        decision: str,
        ok: bool,
        ms: float,
        args: Any,
    ) -> None:
        """Append one hash-chained entry: hash = sha256(prev + canonical(entry)).

        Args must already be redacted (os_policy.redact_args); _cap_for_audit
        bounds and scrubs them again. A failed audit write is logged loudly
        but never turns a completed tool call into a fake failure.
        """
        try:
            async with self._audit_lock:
                if self._audit_seq is None:
                    self._init_audit_chain_locked()
                seq = int(self._audit_seq or 0) + 1
                prev = self._audit_prev or AUDIT_GENESIS_PREV
                entry: Dict[str, Any] = {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "seq": seq,
                    "tool": tool,
                    "server": server,
                    "tier": tier,
                    "decision": decision,
                    "ok": bool(ok),
                    "ms": int(max(0.0, ms)),
                    "args": _cap_for_audit(args),
                    "prev": prev,
                }
                entry["hash"] = hashlib.sha256(
                    (prev + _canonical_json(entry)).encode("utf-8")
                ).hexdigest()
                AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
                with AUDIT_PATH.open("a", encoding="utf-8") as handle:
                    handle.write(_json_line(entry) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                self._audit_seq = seq
                self._audit_prev = entry["hash"]
        except Exception as error:
            log(f"audit log write failed: {type(error).__name__}: {error}")

    def _read_audit_tail(self, limit: int) -> Tuple[List[Dict[str, Any]], bool]:
        """Latest `limit` entries (oldest first) + whether the chain verifies."""
        if not AUDIT_PATH.exists():
            return [], True
        try:
            size = AUDIT_PATH.stat().st_size
            offset = max(0, size - 4 * 1024 * 1024)
            with AUDIT_PATH.open("rb") as handle:
                handle.seek(offset)
                text = handle.read().decode("utf-8", errors="replace")
        except OSError:
            return [], False
        lines = [line for line in text.splitlines() if line.strip()]
        if offset > 0 and lines:
            lines = lines[1:]  # first line is a partial read
        entries: List[Dict[str, Any]] = []
        chain_ok = True
        for line in lines[-limit:]:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                chain_ok = False
                continue
            if not isinstance(entry, dict):
                chain_ok = False
                continue
            entries.append(entry)
        previous_hash: Optional[str] = None
        for entry in entries:
            stored = entry.get("hash")
            core = {key: value for key, value in entry.items() if key != "hash"}
            recomputed = hashlib.sha256(
                (str(entry.get("prev", "")) + _canonical_json(core)).encode("utf-8")
            ).hexdigest()
            if stored != recomputed:
                chain_ok = False
            if previous_hash is not None and entry.get("prev") != previous_hash:
                chain_ok = False
            previous_hash = stored if isinstance(stored, str) else None
        if offset == 0 and entries and entries[0].get("prev") != AUDIT_GENESIS_PREV:
            chain_ok = False
        return entries, chain_ok

    # --- OS control: redaction / classification helpers ----------------------

    def _redact_args_safe(self, tool: str, arguments: Dict[str, Any]) -> Any:
        if os_policy is not None:
            try:
                return os_policy.redact_args(tool, arguments)
            except Exception as error:
                log(f"os_policy.redact_args failed for {tool}: {error}")
        # Fail-safe: keys only, never values, when the redactor is unavailable.
        return {str(key): "[teredaksi]" for key in arguments}

    def _classify_os(self, tool: str, arguments: Dict[str, Any], config: Dict[str, Any]) -> Dict[str, Any]:
        if os_policy is None:
            raise RuntimeError(f"os_policy unavailable: {_OS_POLICY_IMPORT_ERROR}")
        result = os_policy.classify(tool, arguments, config)
        if not isinstance(result, dict):
            raise RuntimeError("os_policy.classify returned an invalid result.")
        action = result.get("action")
        if action not in ("auto", "approval", "deny"):
            raise RuntimeError(f"os_policy.classify returned an invalid action: {action!r}")
        tier = result.get("tier")
        return {
            "tier": tier if isinstance(tier, int) and not isinstance(tier, bool) and tier >= 0 else 2,
            "action": action,
            "pattern": result.get("pattern") if isinstance(result.get("pattern"), str) and result.get("pattern") else None,
            "allowAlways": result.get("allowAlways") is True,
            "summary": _scrub_text(str(result.get("summary") or f"Jalankan tool {tool}"))[:300],
            "reason": _scrub_text(str(result.get("reason") or ""))[:500],
        }

    async def _os_deny(
        self,
        websocket: Any,
        request_id: Any,
        tool: str,
        tier: Optional[int],
        decision: str,
        kind: str,
        message: str,
        args_redacted: Any,
        started: float,
    ) -> None:
        """Audit a refused os call and answer the agent in Indonesian."""
        await self._audit(
            tool=tool,
            server=OS_SERVER_ID,
            tier=tier,
            decision=decision,
            ok=False,
            ms=(time.monotonic() - started) * 1000,
            args=args_redacted,
        )
        await self._send_client(
            websocket,
            {"type": "tool_result", "id": request_id, "ok": False, "kind": kind, "error": message},
        )
        log(f"<- {tool} OS GATE {decision}: {message[:160]}")

    async def _os_gate(
        self,
        websocket: Any,
        request_id: Any,
        tool: str,
        arguments: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """Policy gate for one os_* call, run BEFORE dispatch and replay cache.

        Returns None when the call was refused (error already sent + audited),
        else {decision, tier, args_redacted, cacheable}. cacheable is only
        true for auto tier 0/1: an approval-gated (tier >= 2) result is never
        stored in or answered from the replay cache, so a repeated call always
        needs a fresh decision. The caller audits the execution outcome.
        """
        started = time.monotonic()
        args_redacted = self._redact_args_safe(tool, arguments)
        try:
            config = self._load_os_config_fresh(strict=True)
            classification = self._classify_os(tool, arguments, config)
        except Exception as error:
            # Fail closed: no policy, no OS control.
            if self.os_paused:
                await self._os_deny(
                    websocket, request_id, tool, None, "paused", "os_paused",
                    f"Kendali OS sedang dijeda (paused) oleh pengguna. Tool {tool} tidak "
                    "dijalankan. Jangan coba lagi sampai pengguna melanjutkan kendali OS "
                    "dari extension.",
                    args_redacted, started,
                )
            else:
                await self._os_deny(
                    websocket, request_id, tool, None, "error", "os_denied",
                    f"Kebijakan kendali OS tidak tersedia atau rusak ({error}), jadi tool "
                    f"{tool} ditolak demi keamanan (fail-closed) dan tidak dijalankan. "
                    "Jangan ulangi; laporkan ke pengguna.",
                    args_redacted, started,
                )
            return None
        tier = classification["tier"]
        if self.os_paused:
            await self._os_deny(
                websocket, request_id, tool, tier, "paused", "os_paused",
                f"Kendali OS sedang dijeda (paused) oleh pengguna. Tool {tool} tidak "
                "dijalankan. Jangan coba lagi sampai pengguna melanjutkan kendali OS "
                "dari extension.",
                args_redacted, started,
            )
            return None
        if not config["enabled"]:
            await self._os_deny(
                websocket, request_id, tool, tier, "deny", "os_denied",
                f"Kendali OS nonaktif di config (osControl.enabled=false). Tool {tool} "
                "tidak dijalankan. Pengguna dapat mengaktifkannya dari extension.",
                args_redacted, started,
            )
            return None
        action = classification["action"]
        if action == "deny":
            reason = classification["reason"]
            await self._os_deny(
                websocket, request_id, tool, tier, "deny", "os_denied",
                f"Tool {tool} ditolak oleh kebijakan keamanan OS"
                + (f": {reason}" if reason else "")
                + ". Tool tidak dijalankan. Jangan ulangi dengan cara lain untuk "
                "mengakali penolakan ini.",
                args_redacted, started,
            )
            return None
        if action == "auto":
            return {
                "decision": "auto",
                "tier": tier,
                "args_redacted": args_redacted,
                "cacheable": tier <= 1,
            }

        # action == "approval": ask the user in the extension that owns this
        # websocket. The id is cryptographic-random and the decision is only
        # accepted from that same socket (see _handle_approval_decision), so a
        # web page cannot forge an approval: it cannot even open the socket
        # (origin gate), let alone guess the id or impersonate the owner.
        timeout_seconds = _clamp_approval_timeout(config.get("approvalTimeoutSec"))
        approval_id = secrets.token_urlsafe(32)
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        expires_at = time.time() + timeout_seconds
        detail_parts = []
        if classification["reason"]:
            detail_parts.append(classification["reason"])
        detail_parts.append(
            _scrub_text(json.dumps(_cap_for_audit(args_redacted), ensure_ascii=False))[:1500]
        )
        # Canonical plan (OpenClaw exec-approval discipline): the exact
        # tool+args+tier+pattern the card shows is hashed and stored; the
        # executed call is this stored request, and a fresh classification
        # that no longer matches the plan voids the approval below.
        plan_hash = hashlib.sha256(json.dumps(
            {"tool": tool, "args": arguments, "tier": tier,
             "pattern": classification["pattern"]},
            sort_keys=True, ensure_ascii=False, default=str,
        ).encode("utf-8")).hexdigest()
        self._pending_approvals[approval_id] = {
            "plan_hash": plan_hash,
            "future": future,
            "websocket": websocket,
            "tool": tool,
            "args_redacted": args_redacted,
            "pattern": classification["pattern"],
            "allowAlways": classification["allowAlways"],
            "tier": tier,
            "expires": expires_at,
        }
        await self._send_client(
            websocket,
            {
                "type": "approval_request",
                "approval": {
                    "id": approval_id,
                    "tool": tool,
                    "server": OS_SERVER_ID,
                    "tier": tier,
                    "summary": classification["summary"],
                    "detail": "\n".join(detail_parts),
                    "pattern": classification["pattern"],
                    "allowAlways": classification["allowAlways"],
                    "planHash": plan_hash[:16],
                    # Epoch milliseconds (JS Date.now() convention).
                    "expiresAt": int(expires_at * 1000),
                    "expiresInSec": int(timeout_seconds),
                },
            },
        )
        log(f"approval requested for {tool} tier={tier} timeout={int(timeout_seconds)}s")
        try:
            outcome = await asyncio.wait_for(future, timeout=timeout_seconds)
        except asyncio.TimeoutError:
            self._pending_approvals.pop(approval_id, None)
            await self._os_deny(
                websocket, request_id, tool, tier, "timeout", "approval_timeout",
                f"Persetujuan untuk tool {tool} kedaluwarsa tanpa keputusan pengguna. "
                "Tool tidak dijalankan. Jangan ulangi otomatis; tanyakan pengguna bila "
                "masih diperlukan.",
                args_redacted, started,
            )
            return None
        except asyncio.CancelledError:
            self._pending_approvals.pop(approval_id, None)
            await self._audit(
                tool=tool, server=OS_SERVER_ID, tier=tier, decision="error", ok=False,
                ms=(time.monotonic() - started) * 1000, args=args_redacted,
            )
            raise
        self._pending_approvals.pop(approval_id, None)
        decision = outcome.get("decision") if isinstance(outcome, dict) else None
        source = outcome.get("source") if isinstance(outcome, dict) else None
        if decision not in ("once", "always"):
            if source == "paused":
                await self._os_deny(
                    websocket, request_id, tool, tier, "paused", "os_paused",
                    f"Kendali OS dijeda (paused) oleh pengguna saat menunggu persetujuan. "
                    f"Tool {tool} tidak dijalankan.",
                    args_redacted, started,
                )
            elif source == "disconnect":
                await self._os_deny(
                    websocket, request_id, tool, tier, "deny", "approval_denied",
                    f"Koneksi extension terputus saat menunggu persetujuan untuk tool "
                    f"{tool}. Tool tidak dijalankan.",
                    args_redacted, started,
                )
            elif source == "timeout":
                await self._os_deny(
                    websocket, request_id, tool, tier, "timeout", "approval_timeout",
                    f"Persetujuan untuk tool {tool} sudah kedaluwarsa. Tool tidak "
                    "dijalankan. Jangan ulangi otomatis.",
                    args_redacted, started,
                )
            else:
                await self._os_deny(
                    websocket, request_id, tool, tier, "deny", "approval_denied",
                    f"Pengguna menolak persetujuan untuk tool {tool}. Tool tidak "
                    "dijalankan. Jangan ulangi permintaan yang sama; tanyakan pengguna "
                    "bila perlu.",
                    args_redacted, started,
                )
            return None
        if decision == "always":
            pattern = classification["pattern"]
            if classification["allowAlways"] and isinstance(pattern, str) and pattern:
                try:
                    await self._persist_always_allow(pattern)
                except Exception as error:
                    # The user approved this call either way; only the
                    # remembering failed. Proceed once, say so in the log.
                    log(f"could not persist alwaysAllow pattern {pattern!r}: {error}")
            else:
                decision = "once"
        # The world may have changed while the user decided: the kill switch,
        # a disabled config, or a fresh deny classification all win over an
        # approval granted for the old state.
        if self.os_paused:
            await self._os_deny(
                websocket, request_id, tool, tier, "paused", "os_paused",
                f"Kendali OS dijeda (paused) oleh pengguna. Tool {tool} tidak "
                "dijalankan meskipun sempat disetujui.",
                args_redacted, started,
            )
            return None
        if getattr(websocket, "close_code", None) is not None:
            await self._os_deny(
                websocket, request_id, tool, tier, "deny", "approval_denied",
                f"Koneksi extension sudah tertutup. Tool {tool} tidak dijalankan.",
                args_redacted, started,
            )
            return None
        try:
            fresh_config = self._load_os_config_fresh(strict=True)
            fresh = self._classify_os(tool, arguments, fresh_config)
        except Exception as error:
            await self._os_deny(
                websocket, request_id, tool, tier, "error", "os_denied",
                f"Kebijakan kendali OS berubah/rusak saat menunggu persetujuan "
                f"({error}). Tool {tool} tidak dijalankan demi keamanan.",
                args_redacted, started,
            )
            return None
        if fresh["tier"] != tier or fresh["pattern"] != classification["pattern"]:
            await self._os_deny(
                websocket, request_id, tool, tier, "deny", "os_denied",
                f"Rencana aksi tool {tool} berubah saat menunggu persetujuan, "
                "jadi persetujuan lama hangus. Tool tidak dijalankan; minta "
                "persetujuan baru untuk rencana yang baru.",
                args_redacted, started,
            )
            return None
        if not fresh_config["enabled"] or fresh["action"] == "deny":
            reason = fresh["reason"]
            await self._os_deny(
                websocket, request_id, tool, tier, "deny", "os_denied",
                f"Kebijakan kendali OS kini menolak tool {tool}"
                + (f": {reason}" if reason else "")
                + ". Tool tidak dijalankan.",
                args_redacted, started,
            )
            return None
        return {
            "decision": decision,
            "tier": tier,
            "args_redacted": args_redacted,
            "cacheable": False,
        }

    async def _handle_approval_decision(self, websocket: Any, request: Dict[str, Any]) -> None:
        request_id = request.get("id")
        approval_id = request.get("approval_id")
        decision = request.get("decision")
        entry = self._pending_approvals.get(approval_id) if isinstance(approval_id, str) else None
        if entry is None or decision not in ("once", "always", "deny"):
            await self._send_client(
                websocket,
                {
                    "type": "approval_decision_result",
                    "id": request_id,
                    "ok": False,
                    "error": "Persetujuan tidak ditemukan, sudah diputuskan, atau keputusan tidak valid.",
                },
            )
            return
        if entry.get("websocket") is not websocket:
            # Only the socket that received the approval_request may answer it.
            log("approval decision rejected: not the owning websocket")
            await self._send_client(
                websocket,
                {
                    "type": "approval_decision_result",
                    "id": request_id,
                    "ok": False,
                    "error": "Persetujuan ini milik koneksi extension lain.",
                },
            )
            return
        if time.time() > float(entry.get("expires") or 0):
            self._pending_approvals.pop(approval_id, None)
            future = entry.get("future")
            if future is not None and not future.done():
                future.set_result({"decision": "deny", "source": "timeout"})
            await self._send_client(
                websocket,
                {
                    "type": "approval_decision_result",
                    "id": request_id,
                    "ok": False,
                    "error": "Persetujuan sudah kedaluwarsa.",
                },
            )
            return
        if decision == "always" and not entry.get("allowAlways"):
            # Stay pending: the user can still choose once/deny.
            await self._send_client(
                websocket,
                {
                    "type": "approval_decision_result",
                    "id": request_id,
                    "ok": False,
                    "error": "Tool ini tidak boleh diizinkan permanen (allowAlways=false).",
                },
            )
            return
        self._pending_approvals.pop(approval_id, None)
        future = entry.get("future")
        if future is not None and not future.done():
            future.set_result({"decision": decision, "source": "user"})
        await self._send_client(
            websocket,
            {
                "type": "approval_decision_result",
                "id": request_id,
                "ok": True,
                "approval_id": approval_id,
                "decision": decision,
            },
        )


    async def _handle_revoke_always(self, websocket: Any, request: Dict[str, Any]) -> None:
        """Revoke one alwaysAllow pattern from the extension UI (audited)."""
        request_id = request.get("id")
        pattern = request.get("pattern")
        if not isinstance(pattern, str) or not pattern or len(pattern) > 500:
            await self._send_client(websocket, {
                "type": "os_config", "id": request_id, "ok": False,
                "error": "pattern tidak valid.",
                "config": self._os_config_wire(self._load_os_config_fresh()),
            })
            return
        def _mutate(os_control: Dict[str, Any]) -> List[str]:
            current = os_control.get("alwaysAllow")
            entries = [i for i in current if isinstance(i, str)] if isinstance(current, list) else []
            if pattern not in entries:
                return []
            os_control["alwaysAllow"] = [i for i in entries if i != pattern]
            return ["alwaysAllow"]
        try:
            changed = await self._update_os_control(_mutate)
        except (OSError, RuntimeError) as error:
            await self._send_client(websocket, {
                "type": "os_config", "id": request_id, "ok": False,
                "error": f"Gagal mencabut pola: {error}",
                "config": self._os_config_wire(self._load_os_config_fresh()),
            })
            return
        if changed:
            await self._audit(
                tool="os_config", server=OS_SERVER_ID, tier=2, decision="once",
                ok=True, ms=0, args={"revokedAlways": pattern[:200]},
            )
        await self._send_client(websocket, {
            "type": "os_config", "id": request_id, "ok": True,
            "config": self._os_config_wire(self._load_os_config_fresh()),
        })

    async def _handle_set_os_paused(self, websocket: Any, request: Dict[str, Any]) -> None:
        request_id = request.get("id")
        paused = request.get("paused")
        if not isinstance(paused, bool):
            await self._send_client(
                websocket,
                {
                    "type": "os_paused",
                    "id": request_id,
                    "ok": False,
                    "paused": self.os_paused,
                    "error": "paused harus boolean.",
                },
            )
            return
        changed = paused != self.os_paused
        self.os_paused = paused
        if paused:
            # Kill switch: approvals still waiting are denied right now, not
            # left for a decision the user may no longer mean.
            for approval_id, entry in list(self._pending_approvals.items()):
                self._pending_approvals.pop(approval_id, None)
                future = entry.get("future")
                if future is not None and not future.done():
                    future.set_result({"decision": "deny", "source": "paused"})
        if changed:
            await self._audit(
                tool="os_paused",
                server=OS_SERVER_ID,
                tier=0 if paused else 2,
                decision="paused" if paused else "once",
                ok=True,
                ms=0,
                args={"paused": paused},
            )
        log(f"os control {'paused' if paused else 'resumed'} by extension")
        await self._send_client(
            websocket,
            {"type": "os_paused", "id": request_id, "ok": True, "paused": self.os_paused},
        )
        await self.broadcast(self._connected_message())

    async def _handle_set_os_config(self, websocket: Any, request: Dict[str, Any]) -> None:
        request_id = request.get("id")
        incoming = request.get("config")
        allowed_keys = ("roots", "shellAllow", "appAllow", "screenshot", "input", "enabled")

        async def _reject(message: str) -> None:
            await self._send_client(
                websocket,
                {
                    "type": "os_config",
                    "id": request_id,
                    "ok": False,
                    "error": message,
                    "config": self._os_config_wire(self._load_os_config_fresh()),
                },
            )

        if not isinstance(incoming, dict):
            await _reject("config harus berupa objek.")
            return
        unknown = [key for key in incoming if key not in allowed_keys]
        if unknown:
            await _reject(f"Kunci config tidak dikenal/tidak boleh diubah dari sini: {', '.join(map(str, unknown))}")
            return
        updates: Dict[str, Any] = {}
        for key in ("roots", "shellAllow", "appAllow"):
            if key not in incoming:
                continue
            value = incoming[key]
            limit = 20 if key == "roots" else 100
            max_len = 500 if key == "roots" else 200
            if not isinstance(value, list) or len(value) > limit:
                await _reject(f"{key} harus array berisi maksimal {limit} entri.")
                return
            cleaned: List[str] = []
            for item in value:
                if not isinstance(item, str) or not item.strip() or len(item) > max_len or "\x00" in item:
                    await _reject(f"Entri {key} harus string 1-{max_len} karakter.")
                    return
                entry = item.strip()
                if key == "roots" and not (
                    re.match(r"^[A-Za-z]:[\\/]", entry)
                    or entry.startswith("\\\\")
                    or entry.startswith("/")
                ):
                    await _reject(f"roots harus path absolut: {entry}")
                    return
                if key in ("shellAllow", "appAllow") and re.search(r"[;&|<>`$\n\r]", entry):
                    await _reject(f"Entri {key} mengandung karakter shell terlarang: {entry}")
                    return
                if entry not in cleaned:
                    cleaned.append(entry)
            updates[key] = cleaned
        for key in ("screenshot", "input", "enabled"):
            if key not in incoming:
                continue
            if not isinstance(incoming[key], bool):
                await _reject(f"{key} harus boolean.")
                return
            updates[key] = incoming[key]

        def _mutate(os_control: Dict[str, Any]) -> List[str]:
            changed = []
            for key, value in updates.items():
                if os_control.get(key) != value:
                    os_control[key] = value
                    changed.append(key)
            return changed

        try:
            changed = await self._update_os_control(_mutate)
        except (OSError, RuntimeError) as error:
            await _reject(f"Gagal menyimpan config: {error}")
            return
        if changed:
            await self._audit(
                tool="os_config",
                server=OS_SERVER_ID,
                tier=2,
                decision="once",
                ok=True,
                ms=0,
                # Keys and counts only: root paths stay out of the audit log.
                args={
                    "changed": changed,
                    "counts": {
                        key: len(updates[key])
                        for key in changed
                        if isinstance(updates.get(key), list)
                    },
                },
            )
            log(f"os config updated from extension: {', '.join(changed)}")
        await self._send_client(
            websocket,
            {
                "type": "os_config",
                "id": request_id,
                "ok": True,
                "config": self._os_config_wire(self._load_os_config_fresh()),
            },
        )
        if changed:
            await self.broadcast(self._connected_message())

    async def broadcast(self, message: Dict[str, Any]) -> None:
        async with self._client_lock:
            clients = list(self.clients)
        if not clients:
            return
        await asyncio.gather(
            *(self._send_client(client, message) for client in clients),
            return_exceptions=True,
        )

    async def _send_client(self, client: Any, message: Dict[str, Any]) -> None:
        try:
            text = message.get("text") if isinstance(message, dict) else None
            heavy = bool(
                isinstance(message, dict)
                and (
                    (isinstance(text, str) and len(text) > BIG_PAYLOAD_THREAD_BYTES)
                    or message.get("images")
                )
            )
            payload = await asyncio.to_thread(_json_line, message) if heavy else _json_line(message)
            await client.send(payload)
        except Exception as error:
            log(f"send to client failed: {type(error).__name__}: {str(error)[:200]}")

    async def handle_client(self, websocket: Any, _path: Optional[str] = None) -> None:
        origin = _websocket_origin(websocket)
        if not _origin_allowed(origin):
            # Defence in depth: even if a server was started without the handshake gate,
            # a page origin never reaches the request loop that can run tools.
            log(f"rejected websocket origin={origin!r} peer={getattr(websocket, 'remote_address', None)}")
            try:
                await websocket.close(code=1008, reason="Origin not allowed")
            except Exception:
                pass
            return
        async with self._client_lock:
            self.clients.add(websocket)
        try:
            _hdr = {}
            _req = getattr(websocket, "request", None)
            if _req is not None and getattr(_req, "headers", None) is not None:
                _hdr = {k: _req.headers.get(k) for k in ("Origin", "User-Agent", "Sec-WebSocket-Protocol")}
            _peer = getattr(websocket, "remote_address", None)
        except Exception:
            _hdr, _peer = {}, None
        log(f"extension connected path={_path!r} peer={_peer} nclients={len(self.clients)} hdr={_hdr}")
        await self._send_client(websocket, self._connected_message())
        pending: set = set()
        limiter = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)

        async def _run(request: Dict[str, Any]) -> None:
            # Approval decisions and the OS kill switch must never queue behind
            # tool calls that are themselves waiting for approval: with the
            # limiter full of waiting calls, the decision that would free one
            # could otherwise deadlock until every approval timed out.
            if request.get("type") in ("approval_decision", "set_os_paused"):
                try:
                    await self._handle_request(websocket, request)
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    log(f"request handler error: {error}")
                return
            async with limiter:
                try:
                    await self._handle_request(websocket, request)
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    log(f"request handler error: {error}")
                    await self._send_client(
                        websocket,
                        {
                            "type": "tool_result",
                            "id": request.get("id"),
                            "ok": False,
                            "kind": "tool_error",
                            "error": f"Bridge error: {error}",
                        },
                    )

        try:
            async for raw in websocket:
                try:
                    if len(raw) > BIG_PAYLOAD_THREAD_BYTES:
                        request = await asyncio.to_thread(json.loads, raw)
                    else:
                        request = json.loads(raw)
                except (TypeError, json.JSONDecodeError):
                    await self._send_client(websocket, {"type": "error", "error": "Invalid JSON request."})
                    continue
                if not isinstance(request, dict):
                    await self._send_client(websocket, {"type": "error", "error": "Request must be a JSON object."})
                    continue
                task = asyncio.create_task(_run(request))
                pending.add(task)
                task.add_done_callback(pending.discard)
        finally:
            for task in list(pending):
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            async with self._client_lock:
                self.clients.discard(websocket)
            self._forget_client(websocket)
            log("extension disconnected")

    def _client_token(self, websocket: Any) -> int:
        """Stable id for one live connection, used to key the replay cache.

        `id(websocket)` alone is not safe across connections: CPython reuses an
        object id once the socket is gone, so an entry left behind by a previous
        connection could answer a new one. A monotonic token, discarded in
        `_forget_client`, cannot outlive its socket.
        """
        key = id(websocket)
        token = self._client_tokens.get(key)
        if token is None:
            self._next_client_token += 1
            token = self._next_client_token
            self._client_tokens[key] = token
        return token

    def _forget_client(self, websocket: Any) -> None:
        """Drop every piece of per-connection state when the socket closes."""
        key = id(websocket)
        token = self._client_tokens.pop(key, None)
        if token is not None:
            self._last_calls.pop(token, None)
        # An approval belongs to the socket that asked for it: when that
        # socket goes away the pending approval is denied, never left to be
        # answered by whoever connects next.
        for approval_id, entry in list(self._pending_approvals.items()):
            if entry.get("websocket") is websocket:
                self._pending_approvals.pop(approval_id, None)
                future = entry.get("future")
                if future is not None and not future.done():
                    future.set_result({"decision": "deny", "source": "disconnect"})

    async def _handle_request(self, websocket: Any, request: Dict[str, Any]) -> None:
        request_id = request.get("id")
        kind = request.get("type")
        if kind == "call_tool":
            try:
                peer = getattr(websocket, "remote_address", None)
            except Exception:
                peer = None
            log(f"[call] conn={id(websocket) % 100000} peer={peer} keys={sorted(request.keys())}")
        if kind == "ping":
            await self._send_client(websocket, {"type": "pong", "id": request_id})
        elif kind == "studio_status":
            studio, studio_app, studio_proc = await self._studio_status()
            await self._send_client(
                websocket,
                {
                    "type": "studio_status",
                    "id": request_id,
                    "studio": studio,
                    "studio_app": studio_app,
                    "studio_proc": studio_proc,
                },
            )
        elif kind == "list_tools":
            await self._send_client(
                websocket,
                {
                    **self._connected_message(),
                    "type": "tools",
                    "id": request_id,
                },
            )
        elif kind == "call_tool":
            await self._call_tool(websocket, request)
        elif kind == "restart_mcp":
            try:
                await self.stop_servers()
                await self.start_servers()
                response = {
                    "type": "mcp_status",
                    "id": request_id,
                    "ok": True,
                    "alive": any(server.alive for server in self.servers.values()),
                    "tools": self._catalog,
                    "servers": self._server_status(),
                    "os": self._os_summary(),
                }
            except (OSError, RuntimeError) as error:
                response = {"type": "mcp_status", "id": request_id, "ok": False, "alive": False, "error": str(error)}
            await self._send_client(websocket, response)
            await self.broadcast(self._connected_message())
        elif kind == "approval_decision":
            await self._handle_approval_decision(websocket, request)
        elif kind == "set_os_paused":
            await self._handle_set_os_paused(websocket, request)
        elif kind == "get_os_config":
            await self._send_client(
                websocket,
                {
                    "type": "os_config",
                    "id": request_id,
                    "ok": True,
                    "config": self._os_config_wire(self._load_os_config_fresh()),
                },
            )
        elif kind == "revoke_always_pattern":
            await self._handle_revoke_always(websocket, request)
        elif kind == "set_os_config":
            await self._handle_set_os_config(websocket, request)
        elif kind == "audit_tail":
            limit = request.get("limit", 50)
            if isinstance(limit, bool) or not isinstance(limit, int):
                limit = 50
            limit = max(1, min(limit, 200))
            entries, chain_ok = await asyncio.to_thread(self._read_audit_tail, limit)
            await self._send_client(
                websocket,
                {
                    "type": "audit_tail",
                    "id": request_id,
                    "ok": True,
                    "entries": entries,
                    "chainOk": chain_ok,
                },
            )
        elif kind == "toggle_vscode_server":
            await self._toggle_vscode_server(websocket, request)
        elif kind == "add_server":
            await self._change_server(websocket, request, remove=False)
        elif kind == "remove_server":
            await self._change_server(websocket, request, remove=True)
        elif kind in ("stream", "progress"):
            # Fire-and-forget progress frame (from the extension or any client): relay it
            # to every websocket client and to the HTTP /events subscribers. No reply is
            # sent - the sender already moved on, and a reply would look like a result.
            nested = request.get("frame")
            payload = {k: v for k, v in request.items() if k not in ("type", "frame", "id")}
            if isinstance(nested, dict):
                payload.update(nested)
            event = payload.pop("event", None) or ("stream" if kind == "stream" else "progress")
            self.hub.publish(str(event), **payload)
        elif kind == "stream_status":
            await self._send_client(
                websocket,
                {"type": "stream_status", "id": request_id, **self.hub.snapshot()},
            )
        else:
            await self._send_client(
                websocket,
                {"type": "error", "id": request_id, "error": f"Unknown bridge request: {kind}"},
            )

    def _replay_lookup(
        self, client_key: int, sig: Optional[str], replay_ttl: float, request: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """Cached response for a consecutive identical call, or None."""
        if request.get("force") is True or not sig:
            return None
        last = self._last_calls.get(client_key)
        if (
            last
            and last.get("sig") == sig
            and time.time() - last.get("at", 0) <= replay_ttl
        ):
            cached = dict(last.get("response") or {})
            return cached or None
        return None

    async def _call_tool(self, websocket: Any, request: Dict[str, Any]) -> None:
        request_id = request.get("id")
        name = request.get("name")
        arguments = request.get("arguments") or {}
        timeout = request.get("timeout", 120000)
        if not isinstance(name, str) or not isinstance(arguments, dict):
            await self._send_client(
                websocket,
                {"type": "tool_result", "id": request_id, "ok": False, "error": "Invalid tool call."},
            )
            return
        try:
            timeout_seconds = max(1.0, min(float(timeout) / 1000, 300.0))
        except (TypeError, ValueError):
            timeout_seconds = 120.0
        # Replay guard (see DUPLICATE_CALL_TTL): a re-rendered turn re-sends the
        # call it already ran, so the bridge answers that exact call from the result
        # it just produced instead of running it again.
        #
        # Deduplication is scoped to ONE logical call. The extension states which
        # turn the call belongs to ("turn": "<conversation>|<turn>"), so an identical
        # call in a later turn carries a different turn id and really runs - a
        # legitimate repeat is never answered from a stale result. A caller that
        # sends no turn id is honoured only inside TURNLESS_REPLAY_TTL: a byte-identical
        # call seconds apart is a re-render replay, while the same call later is real
        # work. A caller that really wants the work redone sends "force": true, and
        # two sockets are never answered from each other's results.
        #
        # OS tools are the exception that proves the rule: the policy gate runs
        # BEFORE the replay cache, and only auto tier 0/1 results may be cached
        # or answered from cache. A tier >= 2 call (approval or always-allowed)
        # always executes fresh after a fresh decision - a cached result must
        # never answer a new OS action without new approval.
        turn = request.get("turn")
        if isinstance(turn, str):
            turn = turn.strip() or None
        else:
            turn = None
        try:
            if turn:
                sig = json.dumps({"n": name, "a": arguments, "t": turn}, sort_keys=True, ensure_ascii=False)
                replay_ttl = DUPLICATE_CALL_TTL
            else:
                # Turnless: identity is the bare call, honoured only for a few
                # seconds (see TURNLESS_REPLAY_TTL) so a re-render replay is not
                # turned into a second real execution.
                sig = json.dumps({"n": name, "a": arguments}, sort_keys=True, ensure_ascii=False)
                replay_ttl = TURNLESS_REPLAY_TTL
        except (TypeError, ValueError):
            sig = None
            replay_ttl = DUPLICATE_CALL_TTL
        client_key = self._client_token(websocket)
        now = time.time()
        for stale_key in [k for k, v in self._last_calls.items() if now - v.get("at", 0) > DUPLICATE_CALL_TTL]:
            self._last_calls.pop(stale_key, None)
        server, tool_name = self._resolve_tool(name)
        # Isolation: the extension states which server is selected. The bridge refuses to
        # run a tool that belongs to any other server (requests without the field keep
        # the old behaviour). The "os" server is exempt: os_* tools may run whatever
        # target is selected, because OS control is a bridge-level capability gated
        # by policy + approval, not a per-target tool. The exemption is one-way -
        # selecting "os" does not unlock vscode/roblox/memory tools.
        allowed = request.get("server")
        if isinstance(allowed, str) and allowed and server is None and "/" not in name:
            allowed_server = self.servers.get(allowed)
            if allowed_server and allowed_server.alive and any(t["name"] == name for t in allowed_server.tools):
                server, tool_name = allowed_server, name
        if server is None:
            if name.startswith("os_") or name.startswith("os/"):
                # An os_* attempt against a missing/offline os server is still
                # an OS-control attempt: audit it, then refuse.
                bare_name = name.split("/", 1)[-1]
                await self._audit(
                    tool=bare_name,
                    server=OS_SERVER_ID,
                    tier=None,
                    decision="error",
                    ok=False,
                    ms=0,
                    args=self._redact_args_safe(bare_name, arguments),
                )
            self._last_calls.pop(client_key, None)
            await self._send_client(
                websocket,
                {
                    "type": "tool_result",
                    "id": request_id,
                    "ok": False,
                    "kind": "unknown_tool",
                    "error": f"Unknown or unavailable MCP tool: {name}",
                },
            )
            return
        if server.server_id == OS_SERVER_ID:
            gate = await self._os_gate(websocket, request_id, tool_name, arguments)
            if gate is None:
                # A refused OS call still breaks the replay chain.
                self._last_calls.pop(client_key, None)
                return
            if gate["cacheable"]:
                cached = self._replay_lookup(client_key, sig, replay_ttl, request)
                if cached is not None:
                    cached["id"] = request_id
                    cached["duplicate"] = True
                    await self._audit(
                        tool=tool_name,
                        server=OS_SERVER_ID,
                        tier=gate["tier"],
                        decision="auto",
                        ok=True,
                        ms=0,
                        args=gate["args_redacted"],
                    )
                    await self._send_client(websocket, cached)
                    log(f"<- {name} (repeated identical call - answered from the previous result)")
                    return
            # Executing for real breaks the previous chain; _dispatch_tool
            # re-stores this call only when it is cacheable (auto tier 0/1).
            self._last_calls.pop(client_key, None)
            started = time.monotonic()
            try:
                ok = await self._dispatch_tool(
                    websocket, request_id, name, server, tool_name, arguments,
                    timeout_seconds, sig, client_key, cache_result=gate["cacheable"],
                )
            except asyncio.CancelledError:
                await self._audit(
                    tool=tool_name,
                    server=OS_SERVER_ID,
                    tier=gate["tier"],
                    decision=gate["decision"],
                    ok=False,
                    ms=(time.monotonic() - started) * 1000,
                    args=gate["args_redacted"],
                )
                raise
            await self._audit(
                tool=tool_name,
                server=OS_SERVER_ID,
                tier=gate["tier"],
                decision=gate["decision"],
                ok=ok,
                ms=(time.monotonic() - started) * 1000,
                args=gate["args_redacted"],
            )
            return
        if isinstance(allowed, str) and allowed and server.server_id != allowed:
            self._last_calls.pop(client_key, None)
            await self._send_client(
                websocket,
                {
                    "type": "tool_result",
                    "id": request_id,
                    "ok": False,
                    "kind": "unknown_tool",
                    "error": f"MCP tool not available for the selected server: {name}",
                },
            )
            return
        cached = self._replay_lookup(client_key, sig, replay_ttl, request)
        if cached is not None:
            cached["id"] = request_id
            cached["duplicate"] = True
            await self._send_client(websocket, cached)
            log(f"<- {name} (repeated identical call - answered from the previous result)")
            return
        # Any different call breaks the chain, so an ordinary repeat after real work
        # still runs for real.
        self._last_calls.pop(client_key, None)
        await self._dispatch_tool(
            websocket, request_id, name, server, tool_name, arguments,
            timeout_seconds, sig, client_key, cache_result=True,
        )

    async def _dispatch_tool(
        self,
        websocket: Any,
        request_id: Any,
        name: str,
        server: MCPServer,
        tool_name: str,
        arguments: Dict[str, Any],
        timeout_seconds: float,
        sig: Optional[str],
        client_key: int,
        cache_result: bool,
    ) -> bool:
        """Run one resolved tool call and send its tool_result. Returns ok."""
        call_id = request_id if request_id is not None else f"{tool_name}-{int(time.time() * 1000)}"
        self.hub.begin(call_id, name, server=server.server_id)
        # Every begun call must be finalised exactly once. A websocket drop cancels
        # the pending request task, which surfaces here as CancelledError and is not
        # an ordinary failure: without this `finally` the busy entry outlived its
        # socket and /status kept reporting a tool that was no longer running.
        # `hub.end` pops the entry, so one terminal `tool_end` is published per call
        # no matter which way the work below ends.
        end_ok = False
        end_extra: Dict[str, Any] = {}
        try:
            result = await server.call_tool(tool_name, arguments, timeout_seconds)
            text_parts = []
            images = []
            for item in result.get("content", []):
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "text" and isinstance(item.get("text"), str):
                    text_parts.append(item["text"])
                elif item.get("type") == "image" and isinstance(item.get("data"), str):
                    images.append(
                        {
                            "data": item["data"],
                            "mimeType": item.get("mimeType", "image/png"),
                        }
                    )
            structured = result.get("structuredContent")
            if not text_parts and structured is not None:
                text_parts.append(json.dumps(structured, ensure_ascii=False))
            text = "\n".join(text_parts)
            if result.get("isError"):
                await self._send_client(
                    websocket,
                    {"type": "tool_result", "id": request_id, "ok": False, "error": text or "MCP tool failed."},
                )
            else:
                response = {"type": "tool_result", "id": request_id, "ok": True, "text": text, "images": images}
                await self._send_client(websocket, response)
                if sig and cache_result:
                    self._last_calls[client_key] = {
                        "sig": sig,
                        "at": time.time(),
                        "response": {"type": "tool_result", "ok": True, "text": text, "images": images},
                    }
            end_ok = not result.get("isError")
            end_extra = {"chars": len(text)}
            if server.server_id == OS_SERVER_ID:
                # OS results can be clipboard text, typed text or file content:
                # never write them to the bridge log, only their size.
                log(f"<- {name} ({len(text)} chars, {len(images)} image(s))")
            else:
                log(f"<- {name} ({text[:120].replace(chr(10), ' ')})")
        except (asyncio.TimeoutError, RuntimeError, OSError, ValueError) as error:
            message = str(error)
            if isinstance(error, asyncio.TimeoutError) and not message:
                message = (
                    f"Tool '{name}' timed out in the bridge. The work may "
                    "still be running in the MCP server - do not retry a "
                    "side-effecting command blindly; check state first."
                )
            end_extra = {"error": message[:200]}
            await self._send_client(
                websocket,
                {
                    "type": "tool_result",
                    "id": request_id,
                    "ok": False,
                    "kind": "timeout" if isinstance(error, asyncio.TimeoutError) else "tool_error",
                    "error": message,
                },
            )
            log(f"<- {name} ERROR: {message[:MAX_LOG_CHARS]}")
        except asyncio.CancelledError:
            # The client went away mid-call, so there is nobody to answer, but the
            # busy entry must not survive the socket. The `finally` below clears it;
            # cancellation itself is re-raised (see handle_client).
            end_extra = {"error": "cancelled"}
            raise
        except Exception as error:
            # An unexpected bug in a provider must not leave the queue stuck either.
            message = f"{type(error).__name__}: {error}"
            end_extra = {"error": message[:200]}
            await self._send_client(
                websocket,
                {
                    "type": "tool_result",
                    "id": request_id,
                    "ok": False,
                    "kind": "tool_error",
                    "error": f"Bridge error: {message}",
                },
            )
            log(f"<- {name} UNEXPECTED: {message[:MAX_LOG_CHARS]}")
        finally:
            self.hub.end(call_id, ok=end_ok, **end_extra)
        return end_ok

    def _resolve_tool(self, name: str) -> Tuple[Optional[MCPServer], str]:
        if "/" in name:
            server_id, bare_name = name.split("/", 1)
            server = self.servers.get(server_id)
            if server and server.alive and any(tool["name"] == bare_name for tool in server.tools):
                return server, bare_name
        matches = [
            (server, tool)
            for server in self.servers.values()
            if server.alive
            for tool in server.tools
            if tool["name"] == name
        ]
        if len(matches) == 1:
            return matches[0][0], name
        return None, name

    async def _studio_status(self) -> Tuple[Optional[bool], Optional[bool], Optional[bool]]:
        """Cached (8s) + singleflight wrapper around _probe_studio_status.

        The extension heartbeat asks every 10s per client; without this
        each ask spawned tasklist + a get_studio_state tool call.
        """
        cached_at, cached = self._studio_cache
        if time.time() - cached_at < 8:
            return cached
        async with self._studio_lock:
            cached_at, cached = self._studio_cache
            if time.time() - cached_at < 8:
                return cached
            result = await self._probe_studio_status()
            self._studio_cache = (time.time(), result)
            return result

    async def _probe_studio_status(self) -> Tuple[Optional[bool], Optional[bool], Optional[bool]]:
        """Probe Roblox Studio: OS process + get_studio_state tool.

        Returns (studio, studio_app, studio_proc). None = unknown (server
        not configured/alive or tool absent); False = Studio closed, no
        place open, or its MCP server disabled; True = place usable.
        Restored 2026-12-15 at the user's request (target reactivated);
        probe shape follows upstream herdodp/snapgent-connector.
        """
        studio_server = self.servers.get("roblox")
        studio_proc = await _process_running(
            "RobloxStudioBeta.exe" if os.name == "nt" else "RobloxStudio"
        )
        if not studio_server or not studio_server.alive:
            return None, None, studio_proc
        if not any(tool["name"] == "get_studio_state" for tool in studio_server.tools):
            return None, None, studio_proc
        try:
            result = await studio_server.call_tool("get_studio_state", {}, 8)
        except (asyncio.TimeoutError, RuntimeError, OSError, ValueError):
            return False, studio_proc, studio_proc
        text = " ".join(
            item.get("text", "")
            for item in result.get("content", [])
            if isinstance(item, dict) and isinstance(item.get("text"), str)
        )
        if result.get("isError") or re.search(
            r"Unable to find an active Studio instance|previously active Studio has disconnected",
            text,
            re.IGNORECASE,
        ):
            return False, studio_proc, studio_proc
        return True, True, studio_proc

    @staticmethod
    def _is_owned_vscode_entry(entry: Any) -> bool:
        """True only for a vscode entry Snapgent itself would have written.

        Owned = args mention vscode_mcp.py (optional/ or old root layout, any
        Python command) or the command basename is vscode_mcp.exe (old
        release). Anything else is a custom user entry the toggle must never
        overwrite or delete.
        """
        if not isinstance(entry, dict):
            return False
        command = entry.get("command")
        if isinstance(command, str):
            basename = re.split(r"[\\/]", command.strip())[-1].lower()
            if basename == "vscode_mcp.exe":
                return True
        args = entry.get("args")
        return isinstance(args, list) and any(
            isinstance(arg, str) and "vscode_mcp.py" in arg.lower() for arg in args
        )

    async def _toggle_vscode_server(
        self, websocket: Any, request: Dict[str, Any]
    ) -> None:
        """Enable/disable the OPTIONAL VS Code server (v4.5.0 standalone).

        The extension only sends {enabled: bool}; the bridge composes the
        fixed entry itself (sys.executable + optional/vscode_mcp.py, old
        root vscode_mcp.py as fallback), so this can never become a generic
        add_server: no caller-supplied command/args/env is accepted, and
        "vscode" stays in PROTECTED_SERVER_IDS for the generic path.
        Disabling removes the entry only when it is ours; a custom user
        entry is refused with a manual-edit message and left untouched.
        """
        request_id = request.get("id")
        enabled = request.get("enabled")
        # Best-known current state for error replies; refined from config
        # once it has been read.
        vscode_state = VSCODE_SERVER_ID in self.servers
        if not isinstance(enabled, bool):
            await self._send_client(
                websocket,
                {
                    "type": "server_changed",
                    "id": request_id,
                    "ok": False,
                    "vscode": vscode_state,
                    "error": "toggle_vscode_server membutuhkan enabled: true atau false.",
                },
            )
            return
        changed = False
        try:
            async with self._config_lock:
                config = _read_config_document()
                servers = config.setdefault("mcpServers", {})
                if not isinstance(servers, dict):
                    raise RuntimeError("mcpServers must be a JSON object.")
                existing = servers.get(VSCODE_SERVER_ID)
                vscode_state = existing is not None
                if enabled:
                    if existing is not None and not self._is_owned_vscode_entry(existing):
                        raise RuntimeError(
                            "Entry 'vscode' di config.json adalah custom (bukan buatan "
                            "Snapgent), jadi tidak ditimpa. Edit config.json manual "
                            "untuk mengubahnya."
                        )
                    script = next(
                        (
                            candidate
                            for candidate in (
                                ROOT / "optional" / "vscode_mcp.py",
                                ROOT / "vscode_mcp.py",
                            )
                            if candidate.is_file()
                        ),
                        None,
                    )
                    if script is None:
                        raise RuntimeError(
                            "optional/vscode_mcp.py tidak ditemukan (juga tidak ada "
                            "vscode_mcp.py di root paket), jadi server VS Code opsional "
                            "tidak bisa diaktifkan. Download ulang paket v4.5.0 lengkap, "
                            "atau biarkan nonaktif - kendali OS berjalan penuh tanpa VS Code."
                        )
                    # Preserve env from our own previous entry (e.g. a pinned
                    # ZS_WORKSPACE); command/args are always the fixed pair.
                    env = existing.get("env") if isinstance(existing, dict) else None
                    entry = {
                        "command": sys.executable,
                        "args": [str(script)],
                        "env": dict(env) if isinstance(env, dict) else {},
                    }
                    if existing != entry:
                        servers[VSCODE_SERVER_ID] = entry
                        changed = True
                else:
                    if existing is None:
                        changed = False  # already off: idempotent no-op
                    elif not self._is_owned_vscode_entry(existing):
                        raise RuntimeError(
                            "Entry 'vscode' di config.json adalah custom (bukan buatan "
                            "Snapgent), jadi tidak dihapus. Edit config.json manual "
                            "untuk menonaktifkannya."
                        )
                    else:
                        del servers[VSCODE_SERVER_ID]
                        changed = True
                if changed:
                    _atomic_write_json(CONFIG_PATH, config)
                    self._os_config_cache = None
        except (OSError, RuntimeError) as error:
            await self._send_client(
                websocket,
                {
                    "type": "server_changed",
                    "id": request_id,
                    "ok": False,
                    "vscode": vscode_state,
                    "error": str(error),
                },
            )
            return
        vscode_state = enabled
        if changed:
            try:
                await self.stop_servers()
                await self.start_servers()
            except (OSError, RuntimeError) as error:
                await self.broadcast(self._connected_message())
                await self._send_client(
                    websocket,
                    {
                        "type": "server_changed",
                        "id": request_id,
                        "ok": False,
                        "vscode": vscode_state,
                        "error": f"Config tersimpan, tetapi restart server gagal: {error}",
                    },
                )
                return
        log(
            f"[vscode] optional VS Code server "
            f"{'enabled' if enabled else 'disabled'} via toggle (changed={changed})"
        )
        await self.broadcast(self._connected_message())
        await self._send_client(
            websocket,
            {
                "type": "server_changed",
                "id": request_id,
                "ok": True,
                "vscode": vscode_state,
                "restarting": False,
            },
        )

    async def _change_server(
        self, websocket: Any, request: Dict[str, Any], remove: bool
    ) -> None:
        request_id = request.get("id")
        server_id = request.get("server_id")
        if (
            not isinstance(server_id, str)
            or server_id in PROTECTED_SERVER_IDS
            or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", server_id)
        ):
            await self._send_client(
                websocket,
                {"type": "server_changed", "id": request_id, "ok": False, "error": "Invalid or protected MCP server id."},
            )
            return
        try:
            config = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.exists() else {}
            servers = config.setdefault("mcpServers", {})
            if not isinstance(servers, dict):
                raise RuntimeError("mcpServers must be a JSON object.")
            if remove:
                servers.pop(server_id, None)
            else:
                env = request.get("env", {})
                if not isinstance(env, dict) or not all(isinstance(k, str) for k in env):
                    raise RuntimeError("MCP server env must be an object.")

                transport = request.get("transport", "")
                if transport == "http":
                    raise RuntimeError(
                        "HTTP MCP servers are added in the NexusAgent popup "
                        "(preset GitHub/Localhost/Custom), not via the bridge."
                    )
                else:
                    # ── stdio transport: requires command ────────────────────
                    command = request.get("command", "")
                    args = request.get("args", [])
                    if not isinstance(command, str) or not command.strip():
                        raise RuntimeError("MCP server command is required (for stdio). For HTTP servers, select 'HTTP' type and provide a URL.")
                    if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
                        raise RuntimeError("MCP server args must be an array of strings.")
                    # add_server is disabled by default for stdio (code execution risk).
                    ALLOW_ADD_SERVER = os.environ.get("ZS_BRIDGE_ALLOW_ADD_SERVER") == "1"
                    if not ALLOW_ADD_SERVER:
                        raise RuntimeError(
                            "add_server for stdio is disabled for security. Edit config.json "
                            "by hand, or set ZS_BRIDGE_ALLOW_ADD_SERVER=1. "
                            "For HTTP servers, use the NexusAgent popup preset instead."
                        )
                    servers[server_id] = {"command": command, "args": args, "env": env}
            temp_path = CONFIG_PATH.with_suffix(".json.tmp")
            temp_path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            temp_path.replace(CONFIG_PATH)
            await self.stop_servers()
            await self.start_servers()
            await self._send_client(
                websocket,
                {"type": "server_changed", "id": request_id, "ok": True, "restarting": False},
            )
            await self.broadcast(self._connected_message())
        except (OSError, json.JSONDecodeError, RuntimeError) as error:
            await self._send_client(
                websocket,
                {"type": "server_changed", "id": request_id, "ok": False, "error": str(error)},
            )



def subprocess_run(command, timeout=5):
    """Run a short OS probe command, return stdout ('' on any failure)."""
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, check=False,
        )
        return done.stdout or ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


async def _process_running(image_name: str) -> Optional[bool]:
    """True/False if a process image is running, None if the probe failed."""
    def probe() -> Optional[bool]:
        if os.name == "nt":
            out = subprocess_run(["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/NH"])
            if not out:
                return None
            return image_name.lower() in out.lower()
        out = subprocess_run(["pgrep", "-f", image_name])
        return bool(out.strip())
    try:
        return await asyncio.to_thread(probe)
    except Exception:
        return None

def _build_stream_app(hub: "EventHub", bridge: Optional["Bridge"] = None) -> Any:
    """Build the progress app without binding a port.

    Kept apart from ``_start_stream_server`` so a test can inspect the route table
    of the real app. The channel is deliberately read-only: no route accepts a
    frame, so a web page open in the same browser cannot inject into the live
    view through a plain POST that skips the CORS preflight.

    Security: host guard middleware rejects any request whose Host header is not
    127.0.0.1 / localhost / ::1 (anti DNS rebinding). CORS reflects the request
    Origin only when _origin_allowed approves it, never wildcard.
    """
    from aiohttp import web
    from urllib.parse import urlsplit

    @web.middleware
    async def host_guard(request: Any, handler: Any) -> Any:
        hostname = urlsplit("//" + (request.host or "")).hostname
        if hostname not in ("127.0.0.1", "localhost", "::1"):
            return web.Response(status=403, text="Host not allowed.\n")
        return await handler(request)

    async def events(request: Any) -> Any:
        try:
            since = int(request.query.get("since", "0"))
        except (TypeError, ValueError):
            since = 0
        origin = request.headers.get("Origin")
        cors_headers = {}
        if origin and _origin_allowed(origin):
            cors_headers = {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}
        response = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
                **cors_headers,
            },
        )
        await response.prepare(request)
        async with hub.subscribe(since) as queue:
            await response.write(b": connected\n\n")
            while True:
                try:
                    frame = await asyncio.wait_for(queue.get(), timeout=15)
                except asyncio.TimeoutError:
                    await response.write(b": ping\n\n")
                    continue
                except asyncio.CancelledError:
                    raise
                body = json.dumps(frame, ensure_ascii=False)
                chunk = f"id: {frame['seq']}\nevent: {frame['event']}\ndata: {body}\n\n"
                await response.write(chunk.encode("utf-8"))
        return response

    async def status(request: Any) -> Any:
        origin = request.headers.get("Origin")
        headers = {}
        if origin and _origin_allowed(origin):
            headers = {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}
        payload = {"version": BRIDGE_VERSION, **hub.snapshot()}
        if bridge is not None:
            payload["os"] = bridge._os_summary()
        return web.json_response(payload, headers=headers)

    async def index(request: Any) -> Any:
        return web.Response(text=INDEX_HTML, content_type="text/html")

    app = web.Application(middlewares=[host_guard])
    app.router.add_get("/", index)
    app.router.add_get("/events", events)
    app.router.add_get("/stream", events)
    app.router.add_get("/status", status)
    return app


async def _start_stream_server(hub: "EventHub", bridge: Optional["Bridge"] = None) -> Any:
    """Plain HTTP side channel so progress can be watched while a call is still running.

    GET /events (SSE, also /stream) replays the recent backlog then streams live frames;
    GET /status gives a one-shot snapshot; GET / serves the one-page live view. Every
    write is advisory - a dead reader can never fail a tool call.
    """
    from aiohttp import web

    runner = web.AppRunner(_build_stream_app(hub, bridge), access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, STREAM_HOST, STREAM_PORT)
    await site.start()
    log(f"progress channel: http://{STREAM_HOST}:{STREAM_PORT}/ (live view), /events (SSE), /status")
    return runner


async def _serve_bridge(bridge_instance: "Bridge", port: int = PORT) -> Any:
    """Start the extension WebSocket server with the origin gate already attached."""
    gate = _build_origin_gate()
    options = dict(
        process_request=gate,
        max_size=16 * 1024 * 1024,
        max_queue=256,
        ping_interval=20,
        ping_timeout=90,
    )
    try:
        return await websockets.serve(bridge_instance.handle_client, HOSTS, port, **options)
    except Exception:
        return await websockets.serve(bridge_instance.handle_client, "127.0.0.1", port, **options)


async def run() -> None:
    if websockets is None:
        raise RuntimeError(
            "The 'websockets' package is required. Install it with "
            f"'{sys.executable} -m pip install websockets'."
        )
    bridge = Bridge()
    server = await _serve_bridge(bridge)
    listening_msg = f"listening on ws://127.0.0.1:{PORT}"
    try:
        opened = {sock.getsockname()[0] for sock in (server.sockets or [])}
        if "::1" in opened or "::" in opened:
            listening_msg = f"listening on ws://127.0.0.1:{PORT} and ws://[::1]:{PORT}"
    except Exception:
        pass
    log(f"snapgent bridge v{BRIDGE_VERSION}")
    log(f"{listening_msg} - load the extension and open a supported AI chat")
    stream_runner = None
    try:
        stream_runner = await _start_stream_server(bridge.hub, bridge)
    except Exception as error:  # never let the side channel stop the bridge
        log(f"progress channel disabled: {type(error).__name__}: {error}")
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()
    async def _startup_then_monitor() -> None:
        # Servers start in parallel after the websocket is already listening;
        # the monitor only begins once the initial startup has finished.
        try:
            await bridge.start_servers()
        except RuntimeError as error:
            log(f"config error: {error}")
        await _monitor_servers(bridge)

    monitor_task = asyncio.create_task(_startup_then_monitor())
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except (NotImplementedError, RuntimeError):
            pass
    try:
        await stop_event.wait()
    finally:
        monitor_task.cancel()
        await asyncio.gather(monitor_task, return_exceptions=True)
        if stream_runner is not None:
            await stream_runner.cleanup()
        server.close()
        await server.wait_closed()
        await bridge.stop_servers()
        log("bridge stopped")


async def _monitor_servers(bridge: Bridge) -> None:
    failures: Dict[str, int] = {}
    next_try: Dict[str, float] = {}

    def _state() -> Tuple[Tuple[str, bool], ...]:
        return tuple(sorted((s.server_id, s.alive) for s in bridge.servers.values()))

    last_state = _state()
    while True:
        await asyncio.sleep(5)
        for server in list(bridge.servers.values()):
            sid = server.server_id
            if server.alive:
                failures.pop(sid, None)
                next_try.pop(sid, None)
                continue
            if time.monotonic() < next_try.get(sid, 0.0):
                continue
            count = failures.get(sid, 0)
            if count < 3 or count % 20 == 0:
                log(f"[{sid}] MCP server disconnected; restarting (attempt {count + 1}).")
            try:
                ok = await server.start()
            except Exception as error:
                server.error = str(error)
                log(f"[{sid}] unexpected restart error: {error}")
                ok = False
            if ok:
                failures.pop(sid, None)
                next_try.pop(sid, None)
            else:
                failures[sid] = count + 1
                delay = min(300.0, 5.0 * (2 ** min(count, 6)))
                next_try[sid] = time.monotonic() + delay
        state = _state()
        if state != last_state:
            last_state = state
            bridge._rebuild_catalog()
            bridge._log_health()
            await bridge.broadcast(bridge._connected_message())


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except (OSError, RuntimeError, ValueError) as error:
        log(f"FATAL: {error}")
        raise SystemExit(1)
