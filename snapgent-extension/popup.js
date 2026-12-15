// SPDX-License-Identifier: GPL-3.0-or-later
const SUPPORTED_HOSTS = [
  "www.meta.ai", "meta.ai", "muse.ai", "www.muse.ai",
];
const DEFAULT_AI_URL = "https://www.meta.ai/";
function escapeHtml(v) {
  return String(v == null ? "" : v).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
// Shared pure logic from core/guard.js (loaded before popup.js):
// validateHttpMcpUrl + HTTP_MCP_PRESETS. Background re-validates on save.
const validateHttpMcpUrl = ZSGuard.validateHttpMcpUrl;
let activePreset = null;

function setTile(key, state, sub) {
  const dot = document.getElementById("dot-" + key);
  const el = document.getElementById("sub-" + key);
  if (dot) dot.className = "dot " + state;
  if (el) { el.textContent = sub; el.title = sub; }
}

function render(s) {
  const list = s.servers || [];
  const byId = Object.fromEntries(list.map((x) => [x.id, x]));
  const extVer = chrome.runtime.getManifest().version;
  document.getElementById("ver").textContent =
    `ext v${extVer}` + (s.bridgeVersion ? ` · bridge v${s.bridgeVersion}` : "");

  setTile("bridge", s.connected ? "ok" : s.reconnecting ? "warn" : "bad",
    s.connected ? `${s.tools || 0} tools total`
      : s.reconnecting && (s.reconnectInMs || 0) <= 6000 ? "menyambung ulang…"
      : "mati — jalankan start.bat");
  const osServer = byId.os;
  const osInfo = s.os || {};
  const osAlive = osServer ? !!osServer.alive : !!osInfo.enabled;
  const osTools = (osServer && osServer.tools != null) ? osServer.tools : (osInfo.tools || 0);
  setTile("os",
    !s.connected ? "bad" : osInfo.paused ? "warn" : osAlive ? "ok" : "warn",
    !s.connected ? "bridge offline"
      : osInfo.paused ? `dijeda · ${osTools} tools`
      : osAlive ? `${osTools} tools`
      : osInfo.enabled === false ? "nonaktif di bridge"
      : "belum siap — cek start.bat");
  // Toggle VS Code opsional (Lanjutan): checked bila servernya terkonfigurasi.
  const vscodeToggle = document.getElementById("vscode-toggle");
  if (vscodeToggle && !vscodeToggleBusy) {
    vscodeToggle.checked = !!byId.vscode;
    vscodeToggle.disabled = !s.connected;
  }
  const roblox = byId.roblox;
  setTile("roblox",
    s.studio ? "ok" : (roblox && roblox.alive) || s.studioApp || s.studioProc ? "warn" : "bad",
    s.studio ? `place terbuka${roblox && roblox.alive ? ` · ${roblox.tools} tools` : ""}`
      : s.studioProc ? "Studio terbuka — enable MCP + buka place"
      : roblox && roblox.alive ? "MCP siap — buka Roblox Studio"
      : "Studio belum terbuka");
  const github = byId.github;
  setTile("github", github && github.alive ? "ok" : github ? "warn" : "",
    github && github.alive ? `${github.tools} tools`
      : github ? "belum connect — klik Test di bawah"
      : "belum ditambah — + Tambah → GitHub");

  renderOs(s);
  const hint = document.getElementById("state-hint");
  hint.textContent = !s.connected
    ? "Bridge offline: kendali OS/Roblox tidak bisa dipakai. Jalankan start.bat. GitHub MCP tetap bisa connect tanpa bridge."
    : !(s.tools > 0)
      ? "Belum ada tools. Pastikan bridge dari start.bat jalan dan kendali OS aktif, atau klik + Tambah → GitHub."
      : "";

  // Render connector list in the connectors section
  const connList = document.getElementById("conn-list");
  if (connList) {
    if (!list.length) {
      connList.innerHTML = '<div class="conn-empty">Belum ada connector. Klik + Tambah, pilih preset GitHub / Localhost / Custom.</div>';
    } else {
      connList.innerHTML = list.map((x) => `
        <div class="conn-row ${x.alive ? "conn-alive" : "conn-down"}">
          <span class="conn-dot ${x.alive ? "ok" : "bad"}"></span>
          <span class="conn-main">
            <span class="conn-name" title="${escapeHtml(x.url || "")}">${escapeHtml(x.id)}</span>
            <span class="conn-tools">${x.alive ? x.tools + " tools" : "down"}${x.hasToken ? " · token tersimpan" : ""}</span>
            ${!x.alive && x.error ? `<div class="conn-err">${escapeHtml(x.error)}</div>` : ""}
          </span>
          ${x.http ? `<button class="conn-test" data-test="${escapeHtml(x.id)}" title="Test / reconnect server ini">Test</button>` : ""}
          ${x.id === "vscode" || x.id === "os" ? "" : `<button class="conn-remove" data-id="${escapeHtml(x.id)}" title="Hapus">✕</button>`}
        </div>
      `).join("");
      connList.querySelectorAll(".conn-test").forEach((btn) => {
        btn.addEventListener("click", () => {
          btn.textContent = "…";
          btn.disabled = true;
          chrome.runtime.sendMessage({ type: "test_server", server_id: btn.dataset.test }, () => {
            setTimeout(refresh, 400);
          });
        });
      });
      connList.querySelectorAll(".conn-remove").forEach((btn) => {
        btn.addEventListener("click", () => {
          const id = btn.dataset.id;
          // os = inti standalone; vscode diatur toggle Lanjutan, bukan ✕ ini.
          if (id === "os" || id === "vscode") return;
          if (!confirm(`Hapus connector "${id}"? Token tersimpannya ikut terhapus.`)) return;
          chrome.runtime.sendMessage({ type: "remove_server", server_id: id }, () => {
            setTimeout(refresh, 1000);
          });
        });
      });
    }
  }
}

function refresh() {
  chrome.runtime.sendMessage({ type: "status" }, (s) => s && render(s));
}

// ── Kendali OS lokal + approval + audit (v4.4.0) ─────────────────────────
let lastStatus = null;
let vscodeToggleBusy = false;
let osConfig = null;        // last get_os_config result (null = not loaded)
let osConfigLoading = false;
let rootsDirty = false;
let approvals = [];
const decidedApprovals = new Set();
let apprTimer = null;
const $ = (id) => document.getElementById(id);
const sendBg = (msg) => new Promise((resolve) => {
  try {
    chrome.runtime.sendMessage(msg, (r) => resolve(
      chrome.runtime.lastError ? { ok: false, error: chrome.runtime.lastError.message } : r));
  } catch (e) { resolve({ ok: false, error: String(e && e.message || e) }); }
});
function osMsg(text, ok) {
  const el = $("os-msg");
  el.textContent = text || "";
  el.style.color = ok ? "var(--ok)" : "var(--bad)";
}
function renderOs(s) {
  lastStatus = s;
  const os = s.os || null;
  const auto = $("auto-start");
  if (typeof s.autoStart === "boolean" && document.activeElement !== auto) auto.checked = s.autoStart;
  const statusEl = $("os-status");
  const pauseBtn = $("os-pause");
  const cfgReady = !!(s.connected && os && os.enabled && osConfig);
  if (!s.connected) {
    statusEl.textContent = s.reconnecting && (s.reconnectInMs || 0) <= 6000
      ? "Bridge menyambung ulang… kontrol OS nonaktif sementara."
      : "Bridge mati — jalankan start.bat. Kontrol OS nonaktif.";
    osConfig = null;
  } else if (!os) {
    statusEl.textContent = "Bridge terhubung, tapi kendali OS belum tersedia (bridge lama?).";
  } else if (!os.enabled) {
    statusEl.textContent = "Kendali OS nonaktif di bridge.";
  } else {
    statusEl.textContent = (os.paused
      ? "Dijeda — kill switch aktif, agent tidak bisa memakai OS."
      : "Aktif — aksi sensitif tetap minta persetujuanmu.")
      + ` ${os.tools || 0} tools · ${os.rootsCount || 0} folder diizinkan.`;
    if (!osConfig && !osConfigLoading) loadOsConfig();
  }
  pauseBtn.disabled = !(s.connected && os && os.enabled);
  pauseBtn.textContent = os && os.paused ? "▶ Lanjutkan kendali OS" : "⏸ Pause kendali OS";
  pauseBtn.classList.toggle("paused", !!(os && os.paused));
  for (const id of ["os-screenshot", "os-input", "os-roots", "os-roots-save"]) $(id).disabled = !cfgReady;
  if (cfgReady) {
    if (document.activeElement !== $("os-screenshot")) $("os-screenshot").checked = !!osConfig.screenshot;
    if (document.activeElement !== $("os-input")) $("os-input").checked = !!osConfig.input;
    if (!rootsDirty && document.activeElement !== $("os-roots"))
      $("os-roots").value = (osConfig.roots || []).join("\n");
  }
}

function renderAlways() {
  const box = $("os-always");
  box.textContent = "";
  const list = (osConfig && osConfig.alwaysAllow) || [];
  if (!list.length) return;
  const label = document.createElement("label");
  label.className = "os-label";
  label.textContent = "Selalu diizinkan (pola approval)";
  box.appendChild(label);
  for (const pattern of list) {
    const row = document.createElement("div");
    row.className = "always-row";
    const text = document.createElement("span");
    text.textContent = pattern;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = "Cabut";
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      const r = await sendBg({ type: "revoke_always_pattern", pattern });
      if (r && r.ok !== false) {
        if (osConfig) osConfig.alwaysAllow = list.filter((x) => x !== pattern);
        renderAlways();
        osMsg("Pola dicabut: " + pattern, true);
      } else {
        btn.disabled = false;
        osMsg("Gagal mencabut pola: " + ((r && r.error) || "bridge tidak menjawab"), false);
      }
    });
    row.appendChild(text);
    row.appendChild(btn);
    box.appendChild(row);
  }
}
async function loadOsConfig() {
  osConfigLoading = true;
  const r = await sendBg({ type: "get_os_config" });
  osConfigLoading = false;
  const cfg = r && (r.config || r.os_config || r.osConfig);
  if (r && r.ok !== false && cfg && typeof cfg === "object") {
    osConfig = {
      screenshot: !!cfg.screenshot, input: !!cfg.input,
      roots: Array.isArray(cfg.roots) ? cfg.roots.filter((x) => typeof x === "string") : [],
      alwaysAllow: Array.isArray(cfg.alwaysAllow) ? cfg.alwaysAllow.filter((x) => typeof x === "string") : [],
    };
    renderAlways();
    rootsDirty = false;
    if (lastStatus) renderOs(lastStatus);
  } else if (lastStatus && lastStatus.connected) {
    osMsg("Config OS belum bisa dimuat: " + ((r && r.error) || "bridge tidak menjawab"), false);
  }
}
async function saveOsConfig(patch, doneText) {
  // Send the full known config so a replace-style bridge cannot drop fields.
  const config = { ...(osConfig || {}), ...patch };
  const r = await sendBg({ type: "set_os_config", config });
  if (r && r.ok !== false) {
    osConfig = { screenshot: !!config.screenshot, input: !!config.input, roots: config.roots || [],
      alwaysAllow: (osConfig && osConfig.alwaysAllow) || [] };
    rootsDirty = false;
    osMsg(doneText, true);
    refresh();
  } else {
    osMsg("Gagal menyimpan: " + ((r && r.error) || "bridge tidak menjawab"), false);
    if (lastStatus) renderOs(lastStatus); // revert toggles to known state
  }
}
// VS Code opsional: background menambah/menghapus server "vscode" di bridge.
// Agent standalone tanpa ini; error ditampilkan dan checkbox dikembalikan.
$("vscode-toggle").addEventListener("change", async (e) => {
  const enabled = e.target.checked;
  vscodeToggleBusy = true;
  e.target.disabled = true;
  const r = await sendBg({ type: "toggle_vscode_server", enabled });
  vscodeToggleBusy = false;
  if (!r || r.ok === false) {
    e.target.checked = !enabled;
    const errText = "Gagal " + (enabled ? "mengaktifkan" : "mematikan") +
      " VS Code (opsional): " + ((r && r.error) || "bridge tidak menjawab");
    osMsg(errText, false);
    const hint = document.getElementById("state-hint");
    if (hint) hint.textContent = errText;
  } else {
    if (typeof r.vscode === "boolean") e.target.checked = r.vscode;
    osMsg(enabled ? "VS Code (opsional) diaktifkan." : "VS Code (opsional) dimatikan.", true);
  }
  refresh();
});
$("auto-start").addEventListener("change", (e) => {
  chrome.storage.local.set({ zsAutoStart: e.target.checked });
});
try {
  chrome.storage.local.get("zsAutoStart", (r) => {
    $("auto-start").checked = !r || r.zsAutoStart !== false;
  });
} catch {}
$("os-pause").addEventListener("click", async (e) => {
  const paused = !(lastStatus && lastStatus.os && lastStatus.os.paused);
  e.target.disabled = true;
  const r = await sendBg({ type: "set_os_paused", paused });
  if (!r || r.ok === false) osMsg("Gagal: " + ((r && r.error) || "bridge tidak menjawab"), false);
  else osMsg(paused ? "Kendali OS dijeda." : "Kendali OS dilanjutkan.", true);
  refresh();
});
$("os-screenshot").addEventListener("change", (e) =>
  saveOsConfig({ screenshot: e.target.checked }, e.target.checked ? "Screenshot diizinkan." : "Screenshot dimatikan."));
$("os-input").addEventListener("change", (e) =>
  saveOsConfig({ input: e.target.checked }, e.target.checked ? "Input klik/ketik diizinkan." : "Input klik/ketik dimatikan."));
$("os-roots").addEventListener("input", () => { rootsDirty = true; });
$("os-roots-save").addEventListener("click", () => {
  const roots = $("os-roots").value.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
  saveOsConfig({ roots }, roots.length ? `${roots.length} folder disimpan.` : "Daftar folder dikosongkan.");
});

// Approval queue: one card at a time, summary persis dari bridge (textContent).
function renderApprovals() {
  const sec = $("approvals");
  const card = $("appr-card");
  const now = Date.now();
  approvals = approvals.filter((a) => {
    const exp = typeof a.expiresAt === "number" ? a.expiresAt
      : a.expiresAt ? Date.parse(a.expiresAt) : NaN;
    return !decidedApprovals.has(a.id) && (!Number.isFinite(exp) || exp > now);
  });
  const head = approvals[0];
  clearInterval(apprTimer); apprTimer = null;
  if (!head) { sec.hidden = true; card.textContent = ""; return; }
  sec.hidden = false;
  card.textContent = "";
  const wrap = document.createElement("div");
  wrap.className = "appr-card";
  const mk = (tag, cls, text) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text != null) el.textContent = text;
    return el;
  };
  const headRow = mk("div", "appr-head");
  headRow.appendChild(mk("span", "appr-title", "Agent minta izin"));
  headRow.appendChild(mk("span",
    "appr-tier" + ((head.tier === "destructive" || head.tier === 3) ? " appr-tier-destructive" : ""),
    typeof head.tier === "number" ? `Tier ${head.tier}` : String(head.tier || "sensitive")));
  if (approvals.length > 1)
    headRow.appendChild(mk("span", "appr-queue", `+${approvals.length - 1} menunggu`));
  wrap.appendChild(headRow);
  wrap.appendChild(mk("div", "appr-tool", head.tool));
  wrap.appendChild(mk("div", "appr-summary", head.summary || head.tool));
  if (head.detail && head.detail !== head.summary)
    wrap.appendChild(mk("div", "appr-detail", head.detail));
  if (head.allowAlways && head.pattern)
    wrap.appendChild(mk("div", "appr-pattern", "Pola: " + head.pattern));
  const meta = mk("div", "appr-meta", "");
  wrap.appendChild(meta);
  const acts = mk("div", "appr-acts");
  const decide = (decision, btn) => {
    if (decidedApprovals.has(head.id)) return;
    decidedApprovals.add(head.id);
    for (const b of acts.querySelectorAll("button")) b.disabled = true;
    btn.textContent = "Mengirim…";
    sendBg({ type: "approval_decision", approval_id: head.id, decision });
    approvals = approvals.filter((a) => a.id !== head.id);
    renderApprovals();
  };
  const once = mk("button", "appr-once", "Izinkan sekali");
  once.type = "button";
  once.addEventListener("click", () => decide("once", once));
  acts.appendChild(once);
  if (head.allowAlways && head.tier !== "destructive" && head.tier !== 3) {
    const always = mk("button", "", "Selalu untuk pola ini");
    always.type = "button";
    always.addEventListener("click", () => decide("always", always));
    acts.appendChild(always);
  }
  const deny = mk("button", "appr-deny", "Tolak");
  deny.type = "button";
  deny.addEventListener("click", () => decide("deny", deny));
  acts.appendChild(deny);
  wrap.appendChild(acts);
  card.appendChild(wrap);
  const tick = () => {
    const exp = typeof head.expiresAt === "number" ? head.expiresAt
      : head.expiresAt ? Date.parse(head.expiresAt) : NaN;
    if (!Number.isFinite(exp)) { meta.textContent = ""; return; }
    const left = Math.max(0, Math.ceil((exp - Date.now()) / 1000));
    meta.textContent = `Kedaluwarsa dalam ${left} dtk`;
    if (left <= 0) renderApprovals();
  };
  tick();
  apprTimer = setInterval(tick, 500);
}
function setApprovals(list) {
  approvals = Array.isArray(list) ? list.filter((a) => a && a.id && a.tool) : [];
  renderApprovals();
}

// Audit terakhir (5 entri) di Lanjutan; dimuat saat dibuka, bukan polling.
async function loadAudit() {
  const head = $("audit-head");
  const list = $("audit-list");
  if (!lastStatus || !lastStatus.connected) {
    head.textContent = "Audit OS terakhir — bridge mati, jalankan start.bat";
    list.textContent = "";
    return;
  }
  head.textContent = "Audit OS terakhir — memuat…";
  const r = await sendBg({ type: "audit_tail", limit: 5 });
  const entries = (r && (r.entries || r.audit || r.tail)) || null;
  if (!r || r.ok === false || !Array.isArray(entries)) {
    head.textContent = "Audit OS terakhir — belum tersedia" +
      (r && r.error ? `: ${r.error}` : "");
    list.textContent = "";
    return;
  }
  const chainOk = r.chainOk != null ? r.chainOk : r.chain_ok;
  head.textContent = "Audit OS terakhir" +
    (chainOk === true ? " · rantai audit utuh ✓" : chainOk === false ? " · rantai audit RUSAK ⚠" : "");
  list.innerHTML = entries.slice(-5).map((e) => {
    const whenRaw = e.ts || e.time || e.at || e.timestamp;
    const when = whenRaw ? new Date(whenRaw) : null;
    const whenText = when && !Number.isNaN(when.getTime())
      ? when.toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" }) : "";
    const what = e.tool || e.action || e.event || "os";
    const verdict = (e.decision || e.result || e.status || "") +
      (typeof e.ok === "boolean" ? (e.ok ? " ✓" : " ✗") : "") +
      (typeof e.tier === "number" ? ` · tier ${e.tier}` : "");
    const summary = String(e.summary || e.detail || "").slice(0, 140);
    return `<div class="audit-row">${whenText ? escapeHtml(whenText) + " · " : ""}` +
      `<b>${escapeHtml(what)}</b>${verdict ? " · " + escapeHtml(verdict) : ""}` +
      `${summary ? `<br>${escapeHtml(summary)}` : ""}</div>`;
  }).join("") || '<div class="audit-row">Belum ada entri audit.</div>';
}
$("advanced").addEventListener("toggle", (e) => { if (e.target.open) loadAudit(); });

document.getElementById("reconnect").addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "reconnect" }, () => setTimeout(refresh, 600));
});
document.getElementById("restart").addEventListener("click", (e) => {
  e.target.textContent = "Restarting…";
  chrome.runtime.sendMessage({ type: "restart_mcp" }, () => {
    e.target.textContent = "⟳ Restart";
    setTimeout(refresh, 600);
  });
});
document.getElementById("resume").addEventListener("click", (e) => {
  const label = e.target.textContent;
  e.target.textContent = "▶ Resuming…";
  chrome.tabs.query({}, (tabs) => {
    const active = tabs.find((t) => t.active && t.url && SUPPORTED_HOSTS.some((h) => t.url.includes(h)));
    const anySupported = active || tabs.find((t) => t.url && SUPPORTED_HOSTS.some((h) => t.url.includes(h)));
    if (!anySupported) { e.target.textContent = label; return; }
    chrome.tabs.sendMessage(anySupported.id, { type: "zs-resume", force: true }, (r) => {
      e.target.textContent = r && r.ok ? "✓ Resumed" : "▶ Resume";
      setTimeout(() => { e.target.textContent = label; }, 1800);
    });
  });
});
document.getElementById("settings").addEventListener("click", () => {
  chrome.tabs.query({}, (tabs) => {
    const active = tabs.find((t) => t.active && t.url && SUPPORTED_HOSTS.some((h) => t.url.includes(h)));
    const anySupported = active || tabs.find((t) => t.url && SUPPORTED_HOSTS.some((h) => t.url.includes(h)));
    if (anySupported) {
      chrome.tabs.sendMessage(anySupported.id, { type: "zs-open-menu" });
      chrome.tabs.update(anySupported.id, { active: true });
    } else {
      chrome.tabs.create({ url: DEFAULT_AI_URL });
    }
  });
});

// ── Add Connector form (presets: GitHub / Localhost / Custom) ──────────
function applyPreset(presetId) {
  const preset = ZSGuard.httpMcpPreset(presetId);
  if (!preset) return;
  activePreset = preset.id;
  document.querySelectorAll(".preset-btn").forEach((b) =>
    b.classList.toggle("active", b.dataset.preset === preset.id));
  document.getElementById("conn-type").value = "http";
  document.getElementById("conn-stdio-fields").style.display = "none";
  document.getElementById("conn-http-fields").style.display = "block";
  if (preset.serverId) document.getElementById("conn-id").value = preset.serverId;
  if (preset.url) document.getElementById("conn-url").value = preset.url;
  document.getElementById("preset-hint").textContent = preset.hint;
  document.getElementById("conn-token-label").textContent = preset.tokenLabel;
  const tokenHint = document.getElementById("conn-token-hint");
  if (preset.id === "github") {
    tokenHint.innerHTML =
      'Buat token di <a href="' + preset.tokenHelpUrl + '" target="_blank" rel="noreferrer">github.com/settings/personal-access-tokens/new</a>' +
      " — fine-grained, scope minimal read-only dulu, expiry pendek. " +
      "Tidak perlu OAuth App, homepage URL, atau callback URL. " +
      "Token hanya disimpan di chrome.storage lokal browser ini dan hanya dikirim ke api.githubcopilot.com.";
  } else {
    tokenHint.textContent =
      "Kosongkan kalau server tidak minta token. Token disimpan lokal di browser ini dan hanya dikirim ke URL server itu.";
  }
  const tokenInput = document.getElementById("conn-token");
  if (preset.id === "github") tokenInput.focus();
}

document.querySelectorAll(".preset-btn").forEach((btn) => {
  btn.addEventListener("click", () => applyPreset(btn.dataset.preset));
});

document.getElementById("add-connector-btn").addEventListener("click", () => {
  const form = document.getElementById("add-connector-form");
  const opening = form.style.display === "none" || !form.style.display;
  form.style.display = opening ? "block" : "none";
  if (opening && !activePreset) applyPreset("github");
});

// Toggle stdio vs http fields
document.getElementById("conn-type").addEventListener("change", (e) => {
  const isHttp = e.target.value === "http";
  document.getElementById("conn-stdio-fields").style.display = isHttp ? "none" : "block";
  document.getElementById("conn-http-fields").style.display = isHttp ? "block" : "none";
});

document.getElementById("conn-add-submit").addEventListener("click", async () => {
  const id = document.getElementById("conn-id").value.trim();
  const type = document.getElementById("conn-type").value;
  const msg = document.getElementById("conn-add-msg");
  const fail = (text) => { msg.textContent = text; msg.style.color = "var(--bad)"; };

  if (!id) return fail("Nama connector wajib diisi.");

  let payload = { type: "add_server", server_id: id, env: {} };

  if (type === "http") {
    const url = document.getElementById("conn-url").value.trim();
    if (!url) return fail("URL server MCP wajib diisi.");
    const checked = validateHttpMcpUrl(url);
    if (!checked.ok) return fail("URL tidak valid: " + checked.error);
    if (checked.remote && chrome.permissions && chrome.permissions.request) {
      // Remote https MCP: ask only for this origin (optional_host_permissions),
      // never a permanent <all_urls> grant.
      const granted = await chrome.permissions.request({ origins: [checked.origin + "/*"] }).catch(() => false);
      if (!granted) {
        return fail("Izin untuk " + checked.origin + " tidak diberikan; connector tidak ditambahkan.");
      }
    }
    payload.transport = "http";
    payload.url = checked.url;
    payload.command = "";
    payload.args = [];
    payload.preset = activePreset;
    payload.token = document.getElementById("conn-token").value.trim();
    if (activePreset === "github" && !payload.token) {
      return fail("Preset GitHub butuh fine-grained PAT. Paste tokennya, lalu Connect.");
    }
    const headersRaw = document.getElementById("conn-headers").value.trim();
    if (headersRaw) {
      try {
        const parsed = JSON.parse(headersRaw);
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("bukan object");
        payload.headers = parsed;
      } catch {
        return fail('Header custom harus JSON object, mis. {"X-Api-Version":"1"}.');
      }
    }
    // Legacy OAuth fields (deprecated; GitHub does not need them).
    const clientId = document.getElementById("conn-client-id").value.trim();
    const clientSecret = document.getElementById("conn-client-secret").value.trim();
    if (clientId || clientSecret) {
      payload.env = { MCP_CLIENT_ID: clientId, MCP_CLIENT_SECRET: clientSecret };
    }
  } else {
    const command = document.getElementById("conn-command").value.trim();
    const args = document.getElementById("conn-args").value.trim();
    if (!command) return fail("Command wajib diisi untuk connector stdio.");
    payload.command = command;
    payload.args = args ? args.split(/\s+/).filter(Boolean) : [];
  }

  msg.textContent = "Menghubungkan…";
  msg.style.color = "var(--muted)";

  chrome.runtime.sendMessage(payload, (response) => {
    // Never keep the pasted token sitting in the form after submit.
    document.getElementById("conn-token").value = "";
    document.getElementById("conn-client-secret").value = "";
    if (chrome.runtime.lastError) {
      return fail("Error: " + chrome.runtime.lastError.message);
    }
    if (response && response.ok) {
      msg.textContent = `Connector "${id}" terhubung!`;
      msg.style.color = "var(--ok)";
      setTimeout(() => {
        document.getElementById("add-connector-form").style.display = "none";
        msg.textContent = "";
        refresh();
      }, 1500);
    } else {
      fail("Belum terhubung: " + (response && response.error ? response.error : "unknown") +
        " Config tersimpan — perbaiki lalu klik Test di daftar connector.");
      refresh();
    }
  });
});

chrome.runtime.onMessage.addListener((msg) => {
  if (msg && msg.type === "zs-status") render(msg);
  if (msg && msg.type === "zs-approvals") setApprovals(msg.approvals || []);
});
refresh();
sendBg({ type: "get_approvals" }).then((r) => { if (r && r.ok) setApprovals(r.approvals || []); });
setInterval(refresh, 10000); // push (zs-status) is primary; this is fallback
