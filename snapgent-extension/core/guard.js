// SPDX-License-Identifier: GPL-3.0-or-later
// core/guard.js - the two bits of execution policy that used to live inline in
// main.js and therefore had no tests. PURE logic, zero DOM, so this file can be
// loaded and checked by node without a browser.
//
// Why they moved out: both decide whether a tool runs, and both were wrong in a
// way nobody could see by reading the diff (see the review of PR #3):
//
//   1. A retried call could repeat a side effect. A dropped socket reported the
//      same "disconnected" whether the request had never left the extension or
//      had reached the bridge and maybe run. Retrying the second case applies
//      write_file / run_command twice.
//   2. A scroll held nothing - it CANCELLED the command, so a call that became
//      ready exactly as the user scrolled up was dropped and reported to the
//      model as "skipped".
const ZSGuard = (() => {
  "use strict";

  // The bridge reports `sent` on every failure it can identify:
  //   sent: true  - the frame went out; the tool MAY have run.
  //   sent: false - it never left (not connected, or ws.send threw).
  //   undefined   - an older bridge, which never sent this field.
  //
  // Undefined is treated as UNSAFE. An old bridge that did deliver the request
  // is indistinguishable from one that did not, and duplicating a write is worse
  // than telling the user the command may already have run.
  function mayRetryAfterDisconnect(res) {
    return !!(res && res.kind === "disconnected" && res.sent === false);
  }

  // The message the model receives when a command was lost mid-flight. It must
  // NOT invite a blind retry: the tool may have completed, so repeating a
  // destructive command would apply it twice.
  function inFlightFailure(name) {
    return (
      `ERROR: the connection dropped after '${name}' was sent, so it may or may ` +
      "not have run. Do not repeat a destructive command blindly - check the " +
      "current state first."
    );
  }

  // ── Scroll hold ───────────────────────────────────────────────────────────
  // A hold, not a cancel: the command waits for the suppression window to lapse
  // and then proceeds. Returns true when the caller may run, false when the user
  // asked to stop while it was parked.
  //
  // `now` and `sleep` are injected so the wait is testable without real time.
  async function holdUntilScrollLapses(opts) {
    const o = opts || {};
    const isSuppressed = o.isSuppressed || (() => false);
    const isStopped = o.isStopped || (() => false);
    const sleep = o.sleep || ((ms) => new Promise((r) => setTimeout(r, ms)));
    const now = o.now || (() => Date.now());
    const pollMs = o.pollMs == null ? 120 : o.pollMs;
    // Bounded: at most two extra windows, so a pathological scroll loop cannot
    // park a command forever.
    const capMs = o.capMs == null ? 8500 : o.capMs;
    const deadline = now() + capMs;

    while (isSuppressed() && now() < deadline) {
      if (isStopped()) return false;
      await sleep(pollMs);
    }
    return !isStopped();
  }

  // ── Per-element scroll positions ──────────────────────────────────────────
  // The listener is on `document` in the capture phase, so it sees the
  // transcript, the sidebar, code blocks and textareas. One shared "last top"
  // compared values from DIFFERENT elements: sidebar at 900 then transcript at
  // 400 read as an upward move of 500px and held execution for nothing.
  function createScrollTracker(threshold) {
    const min = threshold == null ? 24 : threshold;
    // WeakMap in the page, so a scrollable element that the site removes can be
    // collected instead of being kept alive for the tab's lifetime. A WeakMap
    // only accepts OBJECT keys, so anything else (a string in the tests, or a
    // missing target) falls back to Map - otherwise observe() would throw
    // "Invalid value used as weak map key" and kill the scroll listener.
    const weak = typeof WeakMap === "function";
    // The fallback MUST always exist: a non-object key (a string in the tests,
    // or a missing target) cannot go into a WeakMap, and silently dropping the
    // write would stop the tracker from ever noticing an upward move.
    const fallback = new Map();
    const strong = new WeakMap();
    const isObject = (k) => !!k && (typeof k === "object" || typeof k === "function");
    const useWeak = (k) => weak && isObject(k);
    const store = {
      get: (k) => (useWeak(k) ? strong.get(k) : fallback.get(k)),
      set: (k, v) => {
        if (useWeak(k)) strong.set(k, v);
        else fallback.set(k, v);
      },
      delete: (k) => (useWeak(k) ? strong.delete(k) : fallback.delete(k)),
    };
    const liveKeys = new Set();
    if (!weak) {
      // Without a WeakMap, `last` IS the fallback map; keep them identical.
      store.get = (k) => fallback.get(k);
      store.set = (k, v) => fallback.set(k, v);
      store.delete = (k) => fallback.delete(k);
    }
    return {
      // Returns true when this move counts as an upward scroll.
      observe(key, top) {
        const prev = store.get(key);
        store.set(key, top);
        liveKeys.add(key);
        if (prev == null) return false;
        return top < prev - min;
      },
      forget(key) {
        store.delete(key);
        liveKeys.delete(key);
      },
      size() {
        return liveKeys.size;
      },
    };
  }

  // ── Heartbeat decision ────────────────────────────────────────────────────
  // Should a stale-looking socket be dropped? Time alone is NOT proof: Chrome
  // suspends the MV3 worker and setInterval does not run while suspended, so
  // lastMessageAt is always old right after a wake-up. Only a failed ping may
  // close the socket.
  //
  //   { shouldProbe: true }  - stale, so ask for a pong first
  //   { close: true }        - stale AND the bridge did not answer
  //   { close: false }       - either fresh, or the pong proved it healthy
  function heartbeatDecision(opts) {
    const o = opts || {};
    const now = o.now == null ? Date.now() : o.now;
    const lastMessageAt = o.lastMessageAt || 0;
    const staleMs = o.staleMs == null ? 25000 : o.staleMs;
    const stale = !!lastMessageAt && now - lastMessageAt > staleMs;
    if (!stale) return { shouldProbe: false, close: false };
    // pongAnswered is undefined when the probe has not been made yet.
    if (o.pongAnswered === undefined) return { shouldProbe: true, close: false };
    return { shouldProbe: true, close: !o.pongAnswered };
  }

  // ── Per-call execution memory ───────────────────────────────────────────
  // The turn-level `executed` map keys on a TEXT PREFIX of the reply, so it
  // misses a replayed call whose text changed: the site re-renders the answer
  // once a tool result lands below it, startsWith() no longer holds, and the
  // watchdog (or a stale tab) dispatches the SAME command again - measured live
  // as one identical `list_dir` every 30 s for 20+ minutes while nothing else
  // ran. It also cannot tell one call from another inside a reply that carries
  // several commands.
  //
  // This memory keys on (turn key, tool name, canonical arguments): the same
  // call in the same turn can only ever run once, no matter how the reply text
  // is re-rendered. Different arguments, or the same call in another turn, are
  // still allowed - that is ordinary agent behaviour.
  function createCallMemory(opts) {
    const o = opts || {};
    const limit = o.limit > 0 ? o.limit : 64;
    const map = new Map(); // turnKey -> Set(signature)
    // Order-independent serialisation, so {"a":1,"b":2} and {"b":2,"a":1} are
    // the same call (models reorder keys between retries of one command).
    const canon = (v) => {
      if (v === null || typeof v !== "object") {
        try { return JSON.stringify(v); } catch { return String(v); }
      }
      if (Array.isArray(v)) return "[" + v.map(canon).join(",") + "]";
      const keys = Object.keys(v).sort();
      return "{" + keys.map((k) => JSON.stringify(k) + ":" + canon(v[k])).join(",") + "}";
    };
    const signature = (call) => {
      if (!call || typeof call !== "object") return "";
      const name = String(call.tool || call.command || "");
      const raw = call.arguments != null ? call.arguments : call.params;
      let body;
      try {
        body = typeof raw === "string" ? raw : canon(raw == null ? {} : raw);
      } catch {
        body = String(raw);
      }
      return (name || "?") + "|" + body;
    };
    return {
      signature,
      remember(turnKey, call) {
        const sig = signature(call);
        if (!turnKey || !sig) return;
        let set = map.get(turnKey);
        if (!set) {
          if (map.size >= limit) map.delete(map.keys().next().value);
          set = new Set();
          map.set(turnKey, set);
        }
        set.add(sig);
      },
      has(turnKey, call) {
        const set = map.get(turnKey);
        return !!(set && set.has(signature(call)));
      },
      size() { return map.size; },
      clear() { map.clear(); },
    };
  }

  // A reply produced by the ChatGPT mobile app lands in the page through the
  // server-side conversation sync and never passes through the loop's "wait for
  // the reply I just sent" path. Measured 2026-11-18: such a reply sat in the DOM
  // with a perfectly good {"command":"list_dir"} block and the loop read it as
  // plain text, ended, and resume answered no-command.
  // The decision lives here so it can be tested without a DOM: adopt at most one
  // command per assistant turn, never the turn that was already on screen when
  // adoption started (so enabling the toggle cannot fire an old command), and
  // never a turn whose commands all ran already.
  function createRemoteCommandAdopter(opts) {
    const o = opts || {};
    const limit = o.limit > 0 ? o.limit : 64;
    const seen = new Set();
    let baseline = null;
    const remember = (key) => {
      if (!key) return;
      if (seen.size >= limit) seen.delete(seen.values().next().value);
      seen.add(key);
    };
    return {
      setBaseline(key) { baseline = key || null; },
      baseline() { return baseline; },
      seenBefore(key) { return !!key && seen.has(key); },
      decide(input) {
        const i = input || {};
        if (!i.enabled) return "disabled";
        if (!i.started) return "not-started";
        if (i.busy) return "busy";
        if (i.generating) return "generating";
        if (!i.key) return "no-turn";
        if (baseline === null) { baseline = i.key; return "baseline"; }
        if (i.key === baseline) return "not-new";
        if (seen.has(i.key)) return "seen";
        if (!i.hasSignature) return "no-command";
        if (!i.callCount) return "unparseable";
        if (i.allExecuted) {
          remember(i.key);
          return "already-call";
        }
        remember(i.key);
        return "adopt";
      },
      size() { return seen.size; },
      clear() { seen.clear(); baseline = null; },
    };
  }

  // ── Run stats on a tool chip / the "Agent is working" cover ──────────────
  // The chip already showed the tool name and a spinner, but the question a user
  // actually asks about a run is "what did it do, how many tokens did it get, and
  // how long did it take". Both numbers are derivable from data we already have
  // (result length ≈ chars/4, and a start timestamp), so this stays pure text
  // formatting - no DOM, no extra bridge round-trip.

  // Same compacting as the page's token meter: 0-999 as-is, then 1k/1.1k/99k/1M
  // (one decimal below 10 of the unit, trailing ".0" dropped) so a live number
  // cannot grow into a wide, jumpy string.
  function compactCount(n) {
    const v = Number(n);
    if (!Number.isFinite(v) || v <= 0) return "";
    if (v < 1000) return String(Math.round(v));
    for (const [div, suf] of [[1e9, "B"], [1e6, "M"], [1e3, "k"]]) {
      if (v >= div) {
        const scaled = v / div;
        const rounded = scaled < 10 ? Math.round(scaled * 10) / 10 : Math.round(scaled);
        return rounded + suf;
      }
    }
    return String(Math.round(v));
  }

  // Tokens are an ESTIMATE (no tokenizer in the extension), so they are shown
  // with a leading "~" and must never be presented as billed usage.
  function tokensFromChars(chars) {
    const c = Number(chars);
    if (!Number.isFinite(c) || c <= 0) return 0;
    return Math.floor(c / 4);
  }

  // One detail line: "<what it did> · ~N tok · 1.4s".
  //   arg   - the call's own arguments (already summarised by the caller)
  //   inChars / tokIn   - the streamed command text (what the model sent)
  //   chars   / tokOut  - the tool RESULT (what came back - the useful count)
  //   ms                - measured wall time of the call
  // Returns "" when there is nothing truthful to show, so callers can fall back
  // to the plain summary instead of printing an empty " · · ".
  function formatRunStats(input) {
    const i = input || {};
    const parts = [];
    if (i.arg) {
      const arg = String(i.arg).replace(/\s+/g, " ").trim();
      if (arg) parts.push(arg.length > 60 ? arg.slice(0, 57) + "…" : arg);
    }
    const tokIn = Number(i.tokIn) > 0 ? Number(i.tokIn) : tokensFromChars(i.inChars);
    if (tokIn > 0) parts.push(`in ~${compactCount(tokIn)} tok`);
    const tokOut = Number(i.tokOut) > 0 ? Number(i.tokOut) : tokensFromChars(i.chars);
    if (tokOut > 0) parts.push(`out ~${compactCount(tokOut)} tok`);
    const ms = Number(i.ms);
    if (Number.isFinite(ms) && ms > 0) {
      parts.push(ms < 1000 ? `${Math.round(ms)}ms` : `${(ms / 1000).toFixed(ms < 10000 ? 1 : 0)}s`);
    }
    return parts.join(" · ");
  }

  // ── HTTP MCP URL validation ─────────────────────────────────────────
  // Pure so background, popup and node tests share one rule. HTTP MCP is
  // user-configured: plaintext http is loopback-only (a local dev server),
  // anything remote must be https. Embedded credentials are rejected -
  // isi token di field Token, jangan taruh di URL instead, so secrets never sit in a stored URL.
  function validateHttpMcpUrl(raw) {
    let u;
    try { u = new URL(String(raw || "").trim()); }
    catch { return { ok: false, error: "not a valid URL" }; }
    if (u.protocol !== "http:" && u.protocol !== "https:") {
      return { ok: false, error: `unsupported scheme ${u.protocol} (use http:// or https://)` };
    }
    if (u.username || u.password) {
      return { ok: false, error: "URL must not contain a username/password; isi token di field Token, jangan taruh di URL" };
    }
    const host = u.hostname.toLowerCase();
    const loopback = host === "localhost" || host === "127.0.0.1" || host === "::1" || host === "[::1]";
    if (u.protocol === "http:" && !loopback) {
      return { ok: false, error: "plain http:// is only allowed for localhost/127.0.0.1; use https:// for remote MCP servers" };
    }
    return { ok: true, url: u.href, origin: u.origin, loopback, remote: !loopback };
  }


  // ── HTTP MCP presets + auth headers ─────────────────────────────────
  // One-click presets for the popup. GitHub's remote MCP server uses
  // one-click OAuth only in hosts with a registered GitHub/OAuth app
  // (VS Code etc.); this extension is not registered, so - like Cursor /
  // Claude Code - it authenticates with a fine-grained PAT sent as
  // Authorization: Bearer. The user never needs to create an OAuth App,
  // homepage URL, or callback URL for this.
  const HTTP_MCP_PRESETS = [
    {
      id: "github",
      label: "GitHub",
      serverId: "github",
      url: "https://api.githubcopilot.com/mcp/",
      auth: "bearer",
      tokenLabel: "Fine-grained PAT GitHub",
      tokenHelpUrl: "https://github.com/settings/personal-access-tokens/new",
      hint: "Cukup paste fine-grained PAT. Tidak perlu bikin OAuth App, homepage URL, atau callback URL.",
    },
    {
      id: "localhost",
      label: "Localhost HTTP MCP",
      serverId: "local-mcp",
      url: "http://127.0.0.1:3000/mcp",
      auth: "optional-bearer",
      tokenLabel: "Token (kalau server lokalmu memintanya)",
      tokenHelpUrl: null,
      hint: "Ganti port/path sesuai server MCP lokalmu, mis. http://127.0.0.1:3000/mcp.",
    },
    {
      id: "custom",
      label: "Custom",
      serverId: "",
      url: "",
      auth: "optional-bearer",
      tokenLabel: "Token Bearer (kalau server memintanya)",
      tokenHelpUrl: null,
      hint: "URL https untuk server remote; http hanya untuk localhost/127.0.0.1.",
    },
  ];

  function httpMcpPreset(id) {
    return HTTP_MCP_PRESETS.find((p) => p.id === id) || null;
  }

  // Token may live in config.token (new) or legacy env keys. Never return
  // it from any status/log path - only buildHttpMcpHeaders may read it.
  function httpMcpToken(config) {
    const c = config || {};
    const env = c.env || {};
    const t = c.token || env.MCP_BEARER_TOKEN || env.MCP_TOKEN || "";
    return typeof t === "string" ? t.trim() : "";
  }

  function hasHttpMcpToken(config) {
    return !!httpMcpToken(config);
  }

  const FORBIDDEN_CUSTOM_HEADERS = new Set([
    "authorization", "cookie", "host", "content-length", "content-type",
    "accept", "origin", "referer",
  ]);

  // Build request headers for one HTTP MCP server. Bearer token wins over
  // legacy OAuth client id/secret (Basic). Custom headers are capped and
  // cannot override auth/framing headers.
  function base64Encode(str) {
    const chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let out = "";
    for (let i = 0; i < str.length; i += 3) {
      const a = str.charCodeAt(i) & 0xff;
      const b = i + 1 < str.length ? str.charCodeAt(i + 1) & 0xff : 0;
      const c = i + 2 < str.length ? str.charCodeAt(i + 2) & 0xff : 0;
      out += chars[a >> 2] + chars[((a & 3) << 4) | (b >> 4)];
      out += i + 1 < str.length ? chars[((b & 15) << 2) | (c >> 6)] : "=";
      out += i + 2 < str.length ? chars[c & 63] : "=";
    }
    return out;
  }

  function buildHttpMcpHeaders(config) {
    const c = config || {};
    const env = c.env || {};
    const headers = {
      "Content-Type": "application/json",
      // Streamable HTTP MCP servers may answer JSON or SSE; offer both.
      "Accept": "application/json, text/event-stream",
    };
    const custom = c.headers && typeof c.headers === "object" ? c.headers : {};
    let added = 0;
    for (const [name, value] of Object.entries(custom)) {
      if (added >= 8) break;
      const key = String(name || "").trim();
      if (!/^[A-Za-z0-9-]{1,64}$/.test(key)) continue;
      if (FORBIDDEN_CUSTOM_HEADERS.has(key.toLowerCase())) continue;
      const v = String(value == null ? "" : value).trim();
      if (!v || v.length > 512 || /[\r\n]/.test(v)) continue;
      headers[key] = v;
      added++;
    }
    const token = httpMcpToken(c);
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    } else if (env.MCP_CLIENT_ID && env.MCP_CLIENT_SECRET) {
      // Legacy config kept working. btoa exists in workers/browsers;
      // fall back to a tiny encoder so node tests share this exact code.
      const raw = `${env.MCP_CLIENT_ID}:${env.MCP_CLIENT_SECRET}`;
      const cred = typeof btoa === "function" ? btoa(raw) : base64Encode(raw);
      headers["Authorization"] = `Basic ${cred}`;
    }
    return headers;
  }

  // Strip any secret value out of text destined for logs/status/UI.
  function redactSecrets(text, config) {
    let out = String(text == null ? "" : text);
    const c = config || {};
    const env = c.env || {};
    for (const secret of [httpMcpToken(c), env.MCP_CLIENT_SECRET]) {
      if (secret && secret.length >= 4) out = out.split(secret).join("[redacted]");
    }
    return out.replace(/Bearer\s+[A-Za-z0-9._~+/=-]{8,}/g, "Bearer [redacted]");
  }

  // Turn an HTTP status / network failure into an actionable Indonesian
  // message. Distinguishes auth problems (fix the token) from a dead
  // server / CORS / CSP / missing host permission (fix the server/URL).
  function describeHttpMcpError(input) {
    const i = input || {};
    const status = Number(i.status) || 0;
    const detail = i.detail ? `: ${String(i.detail).slice(0, 200)}` : "";
    if (status === 401) {
      return "401 Unauthorized — token ditolak. Cek token/PAT masih berlaku (belum expired/dicabut) dan ter-copy utuh, lalu Test lagi" + detail;
    }
    if (status === 403) {
      return "403 Forbidden — token diterima tapi izin/scope kurang, atau server menolak origin ini. Tambahkan scope minimal yang dibutuhkan (untuk GitHub: repository permissions read-only dulu), lalu Test lagi" + detail;
    }
    if (status === 404) {
      return "404 Not Found — URL MCP kemungkinan salah path. Cek URL persisnya (GitHub: https://api.githubcopilot.com/mcp/)" + detail;
    }
    if (status === 429) {
      return "429 Too Many Requests — kena rate limit. Tunggu sebentar, lalu Test lagi" + detail;
    }
    if (status >= 500) {
      return `${status} — server MCP-nya error di sisi server. Coba lagi nanti; tokenmu kemungkinan bukan masalahnya` + detail;
    }
    if (status > 0) {
      return `HTTP ${status} dari server MCP` + detail;
    }
    const msg = String(i.message || i.detail || "");
    if (/timed out|timeout|abort/i.test(msg)) {
      return "Timeout — server MCP tidak menjawab. Kalau localhost, pastikan servernya jalan dan port-nya benar";
    }
    if (/failed to fetch|network|cors|csp|content security|blocked/i.test(msg)) {
      return "Tidak bisa connect (network/CORS/CSP/izin host). Kalau localhost: server mungkin mati atau port salah. Kalau remote https: pastikan izin host untuk origin itu sudah kamu setujui di popup";
    }
    return msg || "Gagal connect ke server MCP";
  }

  return {
    validateHttpMcpUrl,
    HTTP_MCP_PRESETS,
    httpMcpPreset,
    hasHttpMcpToken,
    buildHttpMcpHeaders,
    redactSecrets,
    describeHttpMcpError,
    mayRetryAfterDisconnect,
    formatRunStats,
    compactCount,
    tokensFromChars,
    createCallMemory,
    createRemoteCommandAdopter,
    inFlightFailure,
    holdUntilScrollLapses,
    createScrollTracker,
    heartbeatDecision,
  };
})();
