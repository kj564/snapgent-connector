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

  setTile("bridge", s.connected ? "ok" : "bad",
    s.connected ? `${s.tools || 0} tools total` : "offline — jalankan start.bat");
  const vscode = byId.vscode;
  setTile("vscode", vscode && vscode.alive ? "ok" : s.connected ? "warn" : "bad",
    vscode && vscode.alive ? `${vscode.tools} tools`
      : s.connected ? "buka folder project di VS Code" : "bridge offline");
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

  const hint = document.getElementById("state-hint");
  hint.textContent = !s.connected
    ? "Bridge offline: VS Code/Roblox tidak bisa dipakai. GitHub MCP tetap bisa connect tanpa bridge."
    : !(s.tools > 0)
      ? "Belum ada tools. Buka folder di VS Code, atau tambah preset GitHub."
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
          <button class="conn-remove" data-id="${escapeHtml(x.id)}" title="Hapus">✕</button>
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
          if (id === "vscode") return; // can't remove vscode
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
});
refresh();
setInterval(refresh, 10000); // push (zs-status) is primary; this is fallback
