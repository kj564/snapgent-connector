// SPDX-License-Identifier: GPL-3.0-or-later
// background.js - service worker.
// Owns ONE resilient WebSocket to the local bridge (ws://127.0.0.1:PORT).
// Keeping the socket here (not in the content script) avoids https→ws mixed
// content issues and centralises reconnect / timeout logic.
//
// Contract with content.js: every sendMessage ALWAYS gets a response object,
// even when the bridge is offline. The agentic loop must never hang waiting.

// Shared execution policy, so the heartbeat runs the SAME rule the tests pin.
// core/guard.js is plain top-level script (no modules), so importing it here
// defines the identical `ZSGuard` binding in the worker global scope that the
// content scripts get from manifest.json. Without this the worker carried an
// inline copy of the rule while the tests covered the guard.js one - the very
// "tested logic is not the running logic" mistake the retry path already had.
//
// `importScripts` only exists in the worker; node-based tests inject ZSGuard
// themselves (see test-background.js), so the absence of it is not an error.
if (typeof importScripts === "function" && typeof ZSGuard === "undefined") {
  try { importScripts("core/guard.js"); } catch (e) { console.warn("guard.js not loaded:", e); }
}

const PORT = 17613;
const URLS = [`ws://127.0.0.1:${PORT}`, `ws://localhost:${PORT}`];
let currentUrlIndex = 0;

// Chat sites where a NexusAgent provider content script runs. Status pushes go
// to every tab matching these. Add the new provider's URL pattern here (and in
// manifest.json content_scripts + host_permissions) when integrating another AI.
const PROVIDER_URLS = ["https://www.meta.ai/*", "https://meta.ai/*", "https://muse.ai/*", "https://www.muse.ai/*"];

const RECONNECT_MIN = 1000;
const RECONNECT_MAX = 15000; // backoff cap; jitter added per attempt (scheduleReconnect)
const HEARTBEAT_MS = 10000;
// If no message (incl. pong) arrives within this window while we believe we're
// connected, the socket is half-open: force a reconnect instead of letting
// pending requests slowly time out. Kept at 60s so a very large frame in flight
// (big project data) does not delay the pong past the limit and cause a false
// reconnect. Must stay below the bridge ping_timeout (90s).
const STALE_SOCKET_MS = 60000;
const REQUEST_TIMEOUT_DEFAULT = 130000; // a bit above the 120s tool timeout
// Cheap probe types (liveness pings, status reads) must not inherit the full
// tool budget: a local bridge answers in single-digit milliseconds, so waiting
// two minutes for a ping only delays the "offline" report the UI needs.
//
// MEASURED on a live bridge (v3.9.4, port 17613, 16 Nov 2026), including the
// worst case of a target server that is NOT connected:
//
//   ping              0.4 ms     list_tools                   2.3 ms (0.8 ms again)
//   get_tools         0.4 ms     get_tools(roblox, offline)   0.3 ms
//   capabilities      0.3 ms     studio_status               46.3 ms (0.2 ms again)
//   list_mcp_servers  0.8 ms     get_servers                  0.5 ms
//
// The slowest observed answer is one cold studio_status at 46 ms - three orders
// of magnitude below the 6000 ms cap. A false timeout therefore needs a bridge
// that is genuinely stuck, which is exactly what the cap is meant to surface.
const FAST_TIMEOUT = 6000;
// Probes the bridge answers instantly (single-digit ms on a healthy local
// socket). They must not inherit the full tool budget, otherwise the loop sits
// waiting two minutes just to learn the bridge is offline.
const FAST_TYPES = new Set([
  "ping", "studio_status", "list_mcp_servers", "get_servers",
  "list_tools", "get_tools", "capabilities", "get_os_config",
]);
// How long to wait for a socket that is not open before declaring it offline.
// The reconnect ceiling is 2s and connecting to a LOCAL socket takes a few ms,
// so a healthy bridge reconnects well inside this window; waiting longer is
// exactly the "bridge is unreachable" delay users complained about.
//
// DELIBERATELY shorter than the 4314 ms measured for a socket that was MID-
// RECONNECT: the first probe is expected to lose that race, and runTool's
// preflight allows one more attempt.
//
// Be precise about what the two attempts cover. The 8000 ms in the preflight is
// only the RACE timeout around bg({type:"ping"}); the second ping still waits at
// most CONNECT_WAIT_MS (2.5 s) for the socket itself. So the two attempts spend
// roughly 2 x 2.5 s = 5 s waiting on the connection, which is what makes the
// measured 4.3 s case land on the retry. Without the retry, blocking the FIRST
// attempt for 4.3 s would tax every ordinary cold start to cover a case the
// second attempt already handles.
const CONNECT_WAIT_MS = 2500;

let ws = null;
let connected = false;
let reconnectDelay = RECONNECT_MIN;
let reconnectTimer = null;
let reconnecting = false;   // a reconnect attempt is scheduled / in flight
let reconnectInMs = 0;      // scheduled delay of the next attempt (stable, dedupe-safe)
// Local-OS control state reported by the bridge ({paused,enabled,screenshot,
// input,rootsCount,tools}); null = old bridge / not connected.
let osStatus = null;
// Auto-start setting (chrome.storage.local "zsAutoStart", default ON). The
// popup writes it; storage.onChanged below keeps this copy + status in sync.
let autoStart = true;
try {
  chrome.storage.local.get("zsAutoStart", (r) => {
    autoStart = !r || r.zsAutoStart !== false;
    broadcastStatus();
  });
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "local" && changes.zsAutoStart) {
      autoStart = changes.zsAutoStart.newValue !== false;
      broadcastStatus();
    }
  });
} catch {}
// Pending OS approvals from the bridge, keyed by approval id. Only the
// extension UI (bar/popup) may decide them - never page postMessage.
const pendingApprovals = new Map(); // id -> {approval, timer}
let heartbeatTimer = null;
let lastMessageAt = 0; // timestamp of the last frame received from the bridge
let nextId = 1;
const pending = new Map(); // id -> {resolve, timer}
let toolsCache = [];
let mcpAlive = false;
let serversCache = [];
let bridgeVersion = null;
// true/false = a PLACE is loaded and usable in Roblox Studio; null = unknown.
// The MCP process stays alive when Studio is closed or its MCP option is off,
// so this is probed separately (bridge "studio_status").
let studioConnected = null;
// true/false = a Roblox Studio app is connected to the MCP server at all; null =
// unknown. studioApp=true with studioConnected=false means "Studio open but no
// place"; studioApp=false means "Studio closed OR its MCP option disabled".
let studioApp = null;
// true/false = a Roblox Studio WINDOW/PROCESS exists on this machine (checked
// bridge-side via tasklist); null = unknown/old bridge. Distinguishes the two
// studioApp=false sub-cases the UI must word differently: Studio genuinely not
// launched ("open Roblox Studio") vs Studio OPEN but its MCP plugin never
// registered with the bridge - the documented fix for the latter is opening
// Assistant Settings > MCP Servers inside Studio (validated live 3x), which
// "open Roblox Studio" wording completely fails to convey.
let studioProc = null;

// ── HTTP MCP servers (handled directly by extension, bypass bridge) ──────
// bridge.exe doesn't support HTTP transport. So the extension's service worker
// handles HTTP MCP servers directly via fetch(). This works with bridge.exe
// (no Python needed) and with bridge.py.
let httpServers = {}; // { id: { url, env, tools, alive, nextId, error } }
const httpFailureLogged = new Set(); // id|url|error already logged once
let initHttpPromise = null;

function validateHttpMcpUrl(raw) {
  if (typeof ZSGuard !== "undefined" && ZSGuard.validateHttpMcpUrl) {
    return ZSGuard.validateHttpMcpUrl(raw);
  }
  return { ok: false, error: "URL validator unavailable (core/guard.js not loaded)" };
}
function logHttpFailureOnce(serverId, url, message) {
  const key = `${serverId}|${url}|${message}`;
  if (httpFailureLogged.has(key)) return;
  httpFailureLogged.add(key);
  log(`[http-mcp] ${serverId} (${url}) not connected: ${message}. ` +
      `Fix the URL, start that server, or remove this connector in the NexusAgent popup (\u2715) - it is kept in storage until you remove it.`);
}

async function httpMcpRequest(serverId, method, params, timeout = 30000) {
  const srv = httpServers[serverId];
  if (!srv) throw new Error(`Unknown HTTP server: ${serverId}`);
  const checked = validateHttpMcpUrl(srv.url);
  if (!checked.ok) throw new Error(`Invalid HTTP MCP URL for ${serverId}: ${checked.error}`);
  const isNotification = method.startsWith("notifications/");
  const payload = { jsonrpc: "2.0", method, params };
  if (!isNotification) payload.id = srv.nextId++;
  // Bearer token (GitHub preset / custom) or legacy OAuth Basic, built by
  // guard.js. The token is only ever sent to this server's own URL and is
  // never logged or included in status.
  const headers = (typeof ZSGuard !== "undefined" && ZSGuard.buildHttpMcpHeaders)
    ? ZSGuard.buildHttpMcpHeaders(srv)
    : { "Content-Type": "application/json", "Accept": "application/json, text/event-stream" };
  if (srv.sessionId) headers["Mcp-Session-Id"] = srv.sessionId;
  if (srv.protocolVersion) headers["MCP-Protocol-Version"] = srv.protocolVersion;
  const redact = (s) => (typeof ZSGuard !== "undefined" && ZSGuard.redactSecrets)
    ? ZSGuard.redactSecrets(s, srv) : String(s);
  const describe = (input) => (typeof ZSGuard !== "undefined" && ZSGuard.describeHttpMcpError)
    ? ZSGuard.describeHttpMcpError(input) : (input.message || `HTTP ${input.status}`);
  let resp;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout);
  try {
    resp = await fetch(srv.url, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      signal: ctrl.signal,
    });
  } catch (e) {
    throw new Error(describe({ message: e && e.name === "AbortError"
      ? `HTTP MCP request timed out (${timeout}ms)` : `Failed to fetch ${srv.url}: ${e.message || e}` }));
  } finally {
    clearTimeout(timer);
  }
  const sessionId = resp.headers && resp.headers.get
    ? resp.headers.get("mcp-session-id") : null;
  if (sessionId) srv.sessionId = sessionId;
  if (isNotification) {
    if (resp.ok || resp.status === 202) return {};
    throw new Error(describe({ status: resp.status }));
  }
  const text = await resp.text().catch(() => "");
  if (!resp.ok) {
    throw new Error(describe({ status: resp.status, detail: redact(text).slice(0, 200) }));
  }
  // Streamable HTTP servers answer either plain JSON or an SSE stream
  // whose data: lines carry JSON-RPC messages; take the one with our id.
  let body = null;
  const contentType = (resp.headers && resp.headers.get
    ? resp.headers.get("content-type") : "") || "";
  if (contentType.includes("text/event-stream") || /^\s*(event|data):/m.test(text)) {
    for (const line of text.split(/\r?\n/)) {
      if (!line.startsWith("data:")) continue;
      try {
        const msg = JSON.parse(line.slice(5).trim());
        if (msg && (msg.id === payload.id || body === null)) body = msg;
        if (body && body.id === payload.id) break;
      } catch { /* keep scanning */ }
    }
  } else if (text.trim()) {
    try { body = JSON.parse(text); } catch { body = null; }
  }
  if (!body) throw new Error(describe({ message: `Respons server MCP tidak bisa dibaca (bukan JSON/SSE JSON-RPC): ${redact(text).slice(0, 120)}` }));
  if (body.error) {
    throw new Error(redact(body.error.message || JSON.stringify(body.error)));
  }
  return body.result || {};
}

async function initHttpServer(serverId, config) {
  const checked = validateHttpMcpUrl(config && config.url);
  if (!checked.ok) {
    httpServers[serverId] = { url: (config && config.url) || "", env: (config && config.env) || {},
      token: (config && config.token) || "", headers: (config && config.headers) || {},
      preset: (config && config.preset) || null,
      tools: [], alive: false, nextId: 1, error: checked.error, sessionId: null, protocolVersion: null };
    logHttpFailureOnce(serverId, httpServers[serverId].url, checked.error);
    return false;
  }
  httpServers[serverId] = { url: checked.url, env: config.env || {}, token: config.token || "",
    headers: config.headers || {}, preset: config.preset || null,
    tools: [], alive: false, nextId: 1, error: null, sessionId: null, protocolVersion: null };
  try {
    const result = await httpMcpRequest(serverId, "initialize", {
      protocolVersion: "2024-11-05",
      capabilities: {},
      clientInfo: { name: "nexusagent-ext", version: "4.4.0" },
    }, 10000);
    if (result && result.protocolVersion) {
      httpServers[serverId].protocolVersion = result.protocolVersion;
    }
    await httpMcpRequest(serverId, "notifications/initialized", {}, 5000);
    const toolsResult = await httpMcpRequest(serverId, "tools/list", {}, 10000);
    httpServers[serverId].tools = toolsResult.tools || [];
    httpServers[serverId].alive = true;
    httpServers[serverId].error = null;
    for (const k of [...httpFailureLogged]) if (k.startsWith(serverId + "|")) httpFailureLogged.delete(k);
    log(`[http-mcp] ${serverId} connected: ${httpServers[serverId].tools.length} tools`);
    return true;
  } catch (e) {
    httpServers[serverId].alive = false;
    httpServers[serverId].error = e.message || String(e);
    logHttpFailureOnce(serverId, httpServers[serverId].url, httpServers[serverId].error);
    return false;
  }
}

function initAllHttpServers() {
  if (initHttpPromise) return initHttpPromise;
  initHttpPromise = (async () => {
    const data = await chrome.storage.local.get("httpMcpServers");
    const saved = data.httpMcpServers || {};
    // Parallel: one dead/slow server must not delay the others.
    const entries = Object.entries(saved)
      .filter(([, config]) => config.transport === "http" && config.url);
    await Promise.allSettled(entries.map(([id, config]) => initHttpServer(id, config)));
    broadcastStatus();
  })().finally(() => { initHttpPromise = null; });
  return initHttpPromise;
}

function getHttpTools() {
  const tools = [];
  for (const [id, srv] of Object.entries(httpServers)) {
    if (srv.alive) {
      for (const tool of srv.tools) {
        tools.push({ ...tool, server: id, _http: true });
      }
    }
  }
  return tools;
}

function getHttpServersStatus() {
  return Object.entries(httpServers).map(([id, srv]) => ({
    id, alive: srv.alive, tools: srv.alive ? srv.tools.length : 0,
    http: true, url: srv.url, error: srv.error || null,
    preset: srv.preset || null,
    hasToken: !!(typeof ZSGuard !== "undefined" && ZSGuard.hasHttpMcpToken
      ? ZSGuard.hasHttpMcpToken(srv) : srv.token),
  }));
}

// Check if a tool name belongs to an HTTP server
function findHttpTool(toolName, serverId) {
  for (const [id, srv] of Object.entries(httpServers)) {
    if (srv.alive && srv.tools.some(t => t.name === toolName)) {
      if (!serverId || serverId === id) return id;
    }
  }
  return null;
}

function log(...a) {
  console.log("[zs-bg]", ...a);
}

// ── WebSocket lifecycle ─────────────────────────────────────────────────
function connect(force) {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
    return;
  }
  // A scheduled backoff attempt is already coming: routine status polls must
  // not preempt it (that would defeat the backoff every 5s). Real demand
  // (tool call, manual Reconnect, alarm after worker suspension) forces.
  if (reconnectTimer && !force) return;
  clearTimeout(reconnectTimer);
  reconnectTimer = null;
  reconnecting = true;
  reconnectInMs = 0;
  const targetUrl = URLS[currentUrlIndex % URLS.length];
  try {
    ws = new WebSocket(targetUrl);
  } catch (e) {
    log("WebSocket ctor failed for " + targetUrl, e);
    currentUrlIndex++;
    scheduleReconnect();
    return;
  }

  ws.onopen = () => {
    connected = true;
    reconnecting = false;
    reconnectInMs = 0;
    reconnectDelay = RECONNECT_MIN;
    lastMessageAt = Date.now();
    log("connected to bridge at " + targetUrl);
    startHeartbeat();
    broadcastStatus();
  };

  ws.onmessage = (ev) => {
    lastMessageAt = Date.now();
    let msg;
    try {
      msg = JSON.parse(ev.data);
    } catch {
      return;
    }
    handleBridgeMessage(msg);
  };

  ws.onclose = () => {
    connected = false;
    mcpAlive = false;
    studioConnected = null;
    studioApp = null;
    studioProc = null;
    serversCache = [];
    bridgeVersion = null;
    osStatus = null;
    stopHeartbeat();
    failAllPending("bridge connection closed");
    // Approvals die with the socket: the bridge expires them on its side, so
    // clear the cards instead of letting the user approve into the void.
    clearApprovals();
    currentUrlIndex++;
    scheduleReconnect(); // also broadcasts the new status
  };

  ws.onerror = (e) => {
    log("WebSocket error on " + targetUrl, e);
    try { ws.close(); } catch {}
  };
}

function scheduleReconnect() {
  clearTimeout(reconnectTimer);
  // Exponential backoff with +-25% jitter so several tabs/workers waking at
  // once do not hammer the bridge in lockstep.
  const delay = Math.round(reconnectDelay * (0.75 + Math.random() * 0.5));
  reconnecting = true;
  reconnectInMs = delay;
  reconnectTimer = setTimeout(() => { reconnectTimer = null; connect(true); }, delay);
  reconnectDelay = Math.min(reconnectDelay * 1.7, RECONNECT_MAX);
  broadcastStatus();
}

// MV3 workers get suspended and setTimeout dies with them; a 1-minute alarm
// is the wake-up that retries connect() even with no tab activity. This is
// the only use of the "alarms" permission.
function ensureWakeAlarm() {
  try {
    if (chrome.alarms) chrome.alarms.create("zs-bridge-wake", { periodInMinutes: 1 });
  } catch {}
}
try {
  if (chrome.alarms && chrome.alarms.onAlarm) {
    chrome.alarms.onAlarm.addListener((alarm) => {
      if (alarm && alarm.name === "zs-bridge-wake" && !connected) connect();
    });
  }
} catch {}

function startHeartbeat() {
  stopHeartbeat();
  heartbeatTimer = setInterval(async () => {
    if (connected) {
      // Half-open socket: the WS still reports OPEN but nothing comes through.
      //
      // STALENESS IS PROVED, NOT GUESSED. Chrome suspends an idle MV3 service
      // worker and setInterval does not run while suspended, so on wake-up
      // lastMessageAt is ALWAYS older than STALE_SOCKET_MS. Closing on elapsed
      // time alone therefore killed a perfectly healthy socket, onclose
      // reconnected, the worker idled again and the cycle repeated (measured:
      // 203 connect/disconnect events in a day while a manual ping answered in
      // 1 ms). So ask the bridge for a real pong and close only when it does
      // not answer.
      //
      // The decision itself lives in ZSGuard.heartbeatDecision (imported at the
      // top of this file) so the tested rule is the rule that runs.
      const decision = ZSGuard.heartbeatDecision({
        now: Date.now(),
        lastMessageAt,
        staleMs: STALE_SOCKET_MS,
      });
      if (decision.shouldProbe) {
        const pong = await send({ type: "ping" }, 4000).catch(() => null);
        const answered = !!(pong && pong.ok);
        const final = ZSGuard.heartbeatDecision({
          now: Date.now(),
          lastMessageAt,
          staleMs: STALE_SOCKET_MS,
          pongAnswered: answered,
        });
        if (connected && final.close) {
          log("socket stale after failed ping, forcing reconnect");
          try { ws.close(); } catch {}
        } else {
          // The bridge answered, so the socket is healthy: the gap was the
          // suspended worker, not a dead half-open socket.
          lastMessageAt = Date.now();
        }
        return;
      }
      // Keeps the MV3 service worker alive AND detects a half-open socket.
      send({ type: "ping" }).catch(() => {});
      refreshStudioStatus();
    }
  }, HEARTBEAT_MS);
}

function stopHeartbeat() {
  clearInterval(heartbeatTimer);
  heartbeatTimer = null;
}

// Resolve once the socket is OPEN, or false after `timeout` ms.
function waitForConnection(timeout = 8000) {
  return new Promise((resolve) => {
    if (connected && ws && ws.readyState === WebSocket.OPEN) return resolve(true);
    connect(true); // nudge a (re)connection - important after a worker wake-up
    const t0 = Date.now();
    const iv = setInterval(() => {
      if (connected && ws && ws.readyState === WebSocket.OPEN) {
        clearInterval(iv);
        resolve(true);
      } else if (Date.now() - t0 > timeout) {
        clearInterval(iv);
        resolve(false);
      }
    }, 100);
  });
}

// ── request/response over the socket ────────────────────────────────────
async function send(obj, timeout = REQUEST_TIMEOUT_DEFAULT) {
  // The MV3 service worker can be suspended; the first message after a wake-up
  // arrives before the socket has re-opened. Wait for it instead of failing -
  // otherwise Kimi wrongly hears "bridge offline". Probe types fail fast so the
  // loop learns "offline" quickly instead of staring at a spinner; a real tool
  // run still waits the longer budget.
  const fast = FAST_TYPES.has(obj && obj.type);
  if (!connected || !ws || ws.readyState !== WebSocket.OPEN) {
    await waitForConnection(fast ? CONNECT_WAIT_MS : 8000);
  }
  return new Promise((resolve) => {
    if (!connected || !ws || ws.readyState !== WebSocket.OPEN) {
      resolve({ ok: false, kind: "disconnected", sent: false, error: "bridge not connected" });
      return;
    }
    const id = nextId++;
    const payload = { ...obj, id };
    // A probe the bridge answers in milliseconds must not inherit the full tool
    // budget; otherwise "offline" takes two minutes to surface.
    const effectiveTimeout = fast ? Math.min(timeout, FAST_TIMEOUT) : timeout;
    const timer = setTimeout(() => {
      if (pending.has(id)) {
        pending.delete(id);
        resolve({ ok: false, kind: "timeout", error: "bridge did not respond in time" });
      }
    }, effectiveTimeout);
    pending.set(id, { resolve, timer, sent: false });
    try {
      ws.send(JSON.stringify(payload));
      // Past this line the bridge may already have executed the request. A
      // caller that retries has to know the difference: retrying a write_file
      // or a git_commit that did land would apply it twice.
      const entry = pending.get(id);
      if (entry) entry.sent = true;
    } catch (e) {
      clearTimeout(timer);
      pending.delete(id);
      resolve({ ok: false, kind: "disconnected", sent: false, error: String(e) });
    }
  });
}

// ── fire-and-forget progress frames ─────────────────────────────────────
// A progress frame is advisory: it carries no result and the bridge answers it with
// silence (no id, no reply). It must therefore NEVER register a pending request -
// doing that would fabricate a "timeout" a minute later for something that worked.
function pushFrame(frame) {
  if (!connected || !ws || ws.readyState !== WebSocket.OPEN) return false;
  try {
    ws.send(JSON.stringify({ type: "stream", frame }));
    return true;
  } catch (e) {
    return false;
  }
}

// Ask the bridge whether a Roblox Studio instance is actually connected to the
// MCP server. Broadcasts only on change so the UI updates promptly but quietly.
let studioProbing = false;
async function refreshStudioStatus() {
  if (studioProbing || !connected) return;
  studioProbing = true;
  try {
    const r = await send({ type: "studio_status" }, 12000);
    const v = r && r.ok && typeof r.studio === "boolean" ? r.studio : null;
    if (v !== studioConnected) {
      studioConnected = v;
      broadcastStatus();
    }
  } finally {
    studioProbing = false;
  }
}

function sanitizeOs(os) {
  if (!os || typeof os !== "object") return null;
  return {
    paused: !!os.paused, enabled: os.enabled !== false,
    screenshot: !!os.screenshot, input: !!os.input,
    rootsCount: Number(os.rootsCount) || 0, tools: Number(os.tools) || 0,
  };
}

function handleBridgeMessage(msg) {
  if (msg.os && typeof msg.os === "object") osStatus = sanitizeOs(msg.os);
  if ("studio" in msg && (typeof msg.studio === "boolean" || msg.studio === null)) {
    studioConnected = msg.studio;
  }
  if ("studio_app" in msg && (typeof msg.studio_app === "boolean" || msg.studio_app === null)) {
    studioApp = msg.studio_app;
  }
  if ("studio_proc" in msg && (typeof msg.studio_proc === "boolean" || msg.studio_proc === null)) {
    studioProc = msg.studio_proc;
  }
  if (msg.type === "studio_status") {
    resolvePending(msg.id, { ok: true, studio: studioConnected });
    broadcastStatus();
    return;
  }
  if (msg.type === "connected") {
    bridgeVersion = typeof msg.bridge_version === "string" ? msg.bridge_version : null;
    mcpAlive = !!msg.mcp_alive;
    if (Array.isArray(msg.tools)) toolsCache = msg.tools;
    if (Array.isArray(msg.servers)) serversCache = msg.servers;
    broadcastStatus();
    return;
  }
  if (msg.type === "pong") {
    resolvePending(msg.id, { ok: true });
    return;
  }
  if (msg.type === "tools") {
    if (Array.isArray(msg.tools)) toolsCache = msg.tools;
    if (Array.isArray(msg.servers)) serversCache = msg.servers;
    mcpAlive = !!msg.mcp_alive;
    resolvePending(msg.id, { ok: true, tools: toolsCache });
    broadcastStatus();
    return;
  }
  if (msg.type === "tool_result") {
    resolvePending(msg.id, msg.ok
      ? { ok: true, text: msg.text, images: msg.images || [] }
      : { ok: false, kind: msg.kind, error: msg.error });
    return;
  }
  if (msg.type === "mcp_status") {
    mcpAlive = !!msg.alive;
    if (Array.isArray(msg.tools)) toolsCache = msg.tools;
    if (Array.isArray(msg.servers)) serversCache = msg.servers;
    resolvePending(msg.id, { ok: !!msg.ok, alive: msg.alive, error: msg.error });
    broadcastStatus();
    return;
  }
  if (msg.type === "server_changed") {
    // The bridge acks, then restarts itself to reload config.json. The socket
    // will drop right after this - the content script shows a spinner until the
    // reconnect lands and a fresh status arrives.
    // `vscode` (v4.5.0 toggle) is the optional VS Code server's resulting
    // on/off state when the bridge reports one; absent on older acks.
    resolvePending(msg.id, { ok: !!msg.ok, error: msg.error, restarting: !!msg.restarting,
      vscode: typeof msg.vscode === "boolean" ? msg.vscode : undefined });
    return;
  }
  if (msg.type === "error") {
    resolvePending(msg.id, { ok: false, error: msg.error });
    return;
  }
  if (msg.type === "approval_request" && msg.approval) {
    addApproval(msg.approval);
    return;
  }
  if (msg.type === "approval_decision_result") {
    resolvePending(msg.id, { ok: msg.ok !== false, error: msg.error || null });
    return;
  }
  if (msg.type === "approval_cancelled" || msg.type === "approval_expired") {
    removeApproval(msg.approval_id || (msg.approval && msg.approval.id));
    return;
  }
  // Generic reply (get_os_config / set_os_config / set_os_paused / audit_tail
  // and anything newer): resolve whoever is waiting on this id.
  if (msg.id != null && pending.has(msg.id)) {
    resolvePending(msg.id, { ...msg, ok: msg.ok !== false });
  }
}

// ── OS approvals ─────────────────────────────────────────────────────────
function approvalsList() {
  return [...pendingApprovals.values()].map((e) => e.approval);
}
let lastApprovalsJson = "[]";
function broadcastApprovals() {
  const approvals = approvalsList();
  const json = JSON.stringify(approvals);
  if (json === lastApprovalsJson) return; // only on change
  lastApprovalsJson = json;
  const frame = { type: "zs-approvals", approvals };
  try { chrome.runtime.sendMessage(frame).catch(() => {}); } catch {}
  try {
    if (chrome.tabs && chrome.tabs.query) {
      chrome.tabs.query({ url: PROVIDER_URLS }, (tabs) => {
        if (!tabs || (chrome.runtime && chrome.runtime.lastError)) return;
        for (const t of tabs) {
          try { chrome.tabs.sendMessage(t.id, frame).catch(() => {}); } catch {}
        }
      });
    }
  } catch {}
}
function addApproval(raw) {
  if (!raw || typeof raw.id !== "string" || !raw.id || typeof raw.tool !== "string") return;
  // Whitelist fields: never relay arbitrary bridge payload into the UI.
  const approval = {
    id: raw.id, tool: raw.tool, server: "os",
    tier: (typeof raw.tier === "number" || typeof raw.tier === "string") ? raw.tier : "sensitive",
    summary: typeof raw.summary === "string" ? raw.summary : raw.tool,
    detail: typeof raw.detail === "string" ? raw.detail : "",
    pattern: typeof raw.pattern === "string" ? raw.pattern : "",
    // Destructive actions never get an "always" option, whatever the bridge says.
    allowAlways: !!raw.allowAlways && raw.tier !== "destructive" && raw.tier !== 3,
    expiresAt: raw.expiresAt != null ? raw.expiresAt : null,
  };
  const old = pendingApprovals.get(approval.id);
  if (old) clearTimeout(old.timer);
  const expMs = typeof approval.expiresAt === "number" ? approval.expiresAt
    : approval.expiresAt ? Date.parse(approval.expiresAt) : NaN;
  // Local cleanup mirrors the bridge expiry (default 2 min if unstated) so a
  // card can never outlive the decision window it advertises.
  const ttl = Number.isFinite(expMs) ? expMs - Date.now() : 120000;
  const timer = setTimeout(() => removeApproval(approval.id),
    Math.max(0, Math.min(ttl, 600000)));
  pendingApprovals.set(approval.id, { approval, timer });
  broadcastApprovals();
  broadcastStatus(); // pending count changed
}
function removeApproval(id) {
  const entry = id && pendingApprovals.get(id);
  if (!entry) return false;
  clearTimeout(entry.timer);
  pendingApprovals.delete(id);
  broadcastApprovals();
  broadcastStatus();
  return true;
}
function clearApprovals() {
  if (!pendingApprovals.size) return;
  for (const e of pendingApprovals.values()) clearTimeout(e.timer);
  pendingApprovals.clear();
  broadcastApprovals();
}

function resolvePending(id, value) {
  const p = pending.get(id);
  if (!p) return;
  clearTimeout(p.timer);
  pending.delete(id);
  p.resolve(value);
}

function failAllPending(reason) {
  for (const [, p] of pending) {
    clearTimeout(p.timer);
    // `sent` tells the caller whether the frame left the extension. A request
    // still waiting on waitForConnection never reached the bridge, so it is
    // safe to re-send; one that had gone out may already have run.
    p.resolve({ ok: false, kind: "disconnected", sent: !!p.sent, error: reason });
  }
  pending.clear();
}

// ── status push to any open DeepSeek tab + popup ─────────────────────────
function statusObj() {
  // Merge bridge servers + HTTP servers
  const allServers = [...(serversCache || []), ...getHttpServersStatus()];
  const allTools = toolsCache.length + getHttpTools().length;
  return { type: "zs-status", connected, mcpAlive, bridgeVersion, studio: studioConnected, studioApp, studioProc, tools: allTools, servers: allServers,
    reconnecting: !connected && reconnecting, reconnectInMs: connected ? 0 : reconnectInMs,
    os: osStatus, approvals: pendingApprovals.size, autoStart };
}

let lastBroadcastJson = "";
function broadcastStatus() {
  // Compute once, skip entirely when nothing changed (heartbeat/studio
  // probes used to broadcast + tabs.query every 10s regardless).
  const status = statusObj();
  const json = JSON.stringify(status);
  if (json === lastBroadcastJson) return;
  lastBroadcastJson = json;
  try {
    chrome.runtime.sendMessage(status).catch(() => {});
  } catch {}
  try {
    if (chrome.tabs && chrome.tabs.query) {
      chrome.tabs.query({ url: PROVIDER_URLS }, (tabs) => {
        if (!tabs || (chrome.runtime && chrome.runtime.lastError)) return;
        for (const t of tabs) {
          try {
            chrome.tabs.sendMessage(t.id, status).catch(() => {});
          } catch {}
        }
      });
    }
  } catch {}
}

// ── messages from content.js / popup.js ─────────────────────────────────
chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "status") {
    if (!connected) connect(); // self-heal after a worker wake-up
    sendResponse(statusObj());
    return false; // synchronous response
  }
  (async () => {
    switch (msg && msg.type) {
      // Liveness probe for the content script. Without this case a
      // bg({type:"ping"}) falls through to `default:` and answers
      // {ok:false, error:"unknown message"} - which any caller reads as "the
      // bridge is down" even though it is perfectly healthy (measured: ping
      // 1 ms, 28 tools listed). Keeping the case here makes the answer
      // truthful: ok only when the bridge actually returned a pong.
      case "ping":
        send({ type: "ping" }, FAST_TIMEOUT).then((r) => {
          sendResponse(r && r.ok
            ? { ok: true }
            : { ok: false, kind: (r && r.kind) || "no_pong", error: (r && r.error) || "bridge did not answer the ping" });
        }).catch((e) => {
          sendResponse({ ok: false, kind: "error", error: String(e) });
        });
        break;
      case "list_tools": {
        const r = await send({ type: "list_tools" }, 10000);
        const bridgeTools = (r.ok ? r.tools : toolsCache) || [];
        // Merge bridge tools + HTTP MCP tools
        const allTools = [...bridgeTools, ...getHttpTools()];
        sendResponse({ ok: allTools.length > 0, tools: allTools });
        break;
      }
      case "call_tool": {
        // Check if this tool belongs to an HTTP MCP server
        const httpServerId = findHttpTool(msg.name, msg.server);
        if (httpServerId) {
          // Handle via HTTP directly (bypass bridge)
          try {
            const timeout = (msg.timeout || 120000) + 10000;
            const result = await httpMcpRequest(httpServerId, "tools/call", {
              name: msg.name, arguments: msg.arguments,
            }, Math.min(timeout, 300000));
            const text = (result.content || []).map(c => c.text || "").join("\n");
            sendResponse({ ok: true, text });
          } catch (e) {
            sendResponse({ ok: false, error: e.message || String(e) });
          }
          break;
        }
        // Normal: forward to bridge (stdio servers)
        const timeout = (msg.timeout || 120000) + 10000;
        const r = await send(
          { type: "call_tool", name: msg.name, arguments: msg.arguments, timeout: msg.timeout, server: msg.server, turn: msg.turn },
          timeout
        );
        sendResponse(r);
        break;
      }
      case "stream":
        // Loading/progress frame from the page. Answer immediately with whether it
        // went out; the caller uses it for UI only and never treats it as a result.
        sendResponse({ ok: pushFrame(msg.frame || {}) });
        break;
      case "restart_mcp": {
        const r = await send({ type: "restart_mcp" }, 30000);
        sendResponse(r);
        break;
      }
      case "add_server": {
        if (msg.transport === "http" && msg.url) {
          const checked = validateHttpMcpUrl(msg.url);
          if (!checked.ok) {
            sendResponse({ ok: false, error: `Invalid HTTP MCP URL: ${checked.error}` });
            break;
          }
          msg.url = checked.url;
          // HTTP server: store in chrome.storage, init directly (no bridge needed)
          const data = await chrome.storage.local.get("httpMcpServers");
          const saved = data.httpMcpServers || {};
          saved[msg.server_id] = { transport: "http", url: msg.url, env: msg.env || {},
            token: typeof msg.token === "string" ? msg.token.trim() : "",
            headers: (msg.headers && typeof msg.headers === "object") ? msg.headers : {},
            preset: msg.preset || null };
          await chrome.storage.local.set({ httpMcpServers: saved });
          const ok = await initHttpServer(msg.server_id, saved[msg.server_id]);
          sendResponse({ ok, error: ok ? null : ((httpServers[msg.server_id] && httpServers[msg.server_id].error) || "Failed to connect to HTTP MCP server") + " (saved; remove it in the popup if it is stale)" });
        } else {
          // stdio server: forward to bridge
          const r = await send({
            type: "add_server", server_id: msg.server_id,
            command: msg.command, args: msg.args, env: msg.env,
            transport: msg.transport, url: msg.url,
          }, 15000);
          sendResponse(r);
        }
        break;
      }
      case "remove_server": {
        // HTTP server in memory OR only in storage (stale config that
        // never initialised): either way the popup \u2715 must clear it.
        const storedData = await chrome.storage.local.get("httpMcpServers");
        const storedSaved = storedData.httpMcpServers || {};
        if (httpServers[msg.server_id] || storedSaved[msg.server_id]) {
          delete httpServers[msg.server_id];
          for (const k of [...httpFailureLogged]) if (k.startsWith(msg.server_id + "|")) httpFailureLogged.delete(k);
          delete storedSaved[msg.server_id];
          await chrome.storage.local.set({ httpMcpServers: storedSaved });
          sendResponse({ ok: true });
          broadcastStatus();
        } else {
          const r = await send({ type: "remove_server", server_id: msg.server_id }, 15000);
          sendResponse(r);
        }
        break;
      }
      case "toggle_vscode_server": {
        // v4.5.0 standalone: VS Code is purely optional. Only the boolean
        // crosses to the bridge - it composes the fixed optional entry
        // itself, so this toggle can never smuggle a command/args/env the
        // way a generic add_server could. 60s because a real change
        // restarts every MCP server before the bridge acks. Nothing here
        // is logged (and no token exists in this message to log).
        if (typeof msg.enabled !== "boolean") {
          sendResponse({ ok: false, error: "toggle_vscode_server membutuhkan enabled: true atau false." });
          break;
        }
        const r = await send({ type: "toggle_vscode_server", enabled: msg.enabled }, 60000);
        sendResponse(r);
        break;
      }
      case "get_antislop": {
        // Lazy-load the 99KB opt-in antislop bundle only when a tab asks;
        // served by the worker so it is never web-accessible to pages.
        try {
          const resp = await fetch(chrome.runtime.getURL("core/antislop-data.js"));
          const text = await resp.text();
          const data = JSON.parse(text.slice(text.indexOf("{"), text.lastIndexOf("}") + 1));
          sendResponse({ ok: true, data });
        } catch (e) {
          sendResponse({ ok: false, error: String(e && e.message || e) });
        }
        break;
      }
      case "test_server": {
        // Test/Reconnect one HTTP MCP server from its saved config.
        const data = await chrome.storage.local.get("httpMcpServers");
        const saved = data.httpMcpServers || {};
        const config = saved[msg.server_id];
        if (!config) {
          sendResponse({ ok: false, error: "Server ini bukan HTTP MCP tersimpan (mungkin stdio/bridge)." });
          break;
        }
        const ok = await initHttpServer(msg.server_id, config);
        broadcastStatus();
        sendResponse({ ok, error: ok ? null
          : ((httpServers[msg.server_id] && httpServers[msg.server_id].error) || "Gagal connect"),
          tools: ok ? httpServers[msg.server_id].tools.length : 0 });
        break;
      }
      case "approval_decision": {
        // Only extension pages/content scripts reach this listener; page
        // postMessage never does, so a website cannot approve its own action.
        const decision = msg.decision;
        if (!["once", "always", "deny"].includes(decision)) {
          sendResponse({ ok: false, error: "invalid decision" });
          break;
        }
        const entry = pendingApprovals.get(msg.approval_id);
        if (!entry) {
          sendResponse({ ok: false, error: "approval unknown or expired" });
          break;
        }
        if (decision === "always" && !entry.approval.allowAlways) {
          sendResponse({ ok: false, error: "always not allowed for this approval" });
          break;
        }
        // Remove BEFORE forwarding: a double click / second tab cannot decide twice.
        removeApproval(msg.approval_id);
        const r = await send(
          { type: "approval_decision", approval_id: msg.approval_id, decision }, 10000);
        sendResponse(r);
        break;
      }
      case "get_approvals":
        // Late-joining tab/popup: broadcasts only fire on change.
        sendResponse({ ok: true, approvals: approvalsList() });
        break;
      case "set_os_paused": {
        const r = await send({ type: "set_os_paused", paused: !!msg.paused }, 15000);
        if (r && r.ok && osStatus) { osStatus = { ...osStatus, paused: !!msg.paused }; broadcastStatus(); }
        sendResponse(r);
        break;
      }
      case "get_os_config": {
        const r = await send({ type: "get_os_config" }, 10000);
        sendResponse(r);
        break;
      }
      case "set_os_config": {
        const config = (msg.config && typeof msg.config === "object" && !Array.isArray(msg.config))
          ? msg.config : {};
        const r = await send({ type: "set_os_config", config }, 15000);
        sendResponse(r);
        break;
      }
      case "revoke_always_pattern": {
        const r = await send({ type: "revoke_always_pattern",
          pattern: typeof msg.pattern === "string" ? msg.pattern : "" }, 15000);
        sendResponse(r);
        break;
      }
      case "audit_tail": {
        const limit = Math.max(1, Math.min(50, Number(msg.limit) || 5));
        const r = await send({ type: "audit_tail", limit }, 15000);
        sendResponse(r);
        break;
      }
      case "reconnect":
        reconnectDelay = RECONNECT_MIN;
        connect(true);
        initAllHttpServers();
        sendResponse({ ok: true });
        break;
      default:
        sendResponse({ ok: false, error: "unknown message" });
    }
  })();
  return true; // async sendResponse
});

// Wake/keepalive hooks.
chrome.runtime.onStartup.addListener(() => { ensureWakeAlarm(); connect(); initAllHttpServers(); });
chrome.runtime.onInstalled.addListener(() => { ensureWakeAlarm(); connect(); initAllHttpServers(); });

ensureWakeAlarm();
connect();
initAllHttpServers();
