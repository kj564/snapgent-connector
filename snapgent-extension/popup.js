// SPDX-License-Identifier: GPL-3.0-or-later
const SUPPORTED_HOSTS = [
  "www.meta.ai", "meta.ai", "muse.ai", "www.muse.ai",
];
const DEFAULT_AI_URL = "https://www.meta.ai/";
function escapeHtml(v) {
  return String(v == null ? "" : v).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
// Same rule as core/guard.js validateHttpMcpUrl (popup cannot load guard
// without another script tag; background re-validates before saving).
function validateHttpMcpUrl(raw) {
  let u;
  try { u = new URL(String(raw || "").trim()); }
  catch { return { ok: false, error: "not a valid URL" }; }
  if (u.protocol !== "http:" && u.protocol !== "https:") {
    return { ok: false, error: `unsupported scheme ${u.protocol} (use http:// or https://)` };
  }
  if (u.username || u.password) {
    return { ok: false, error: "URL must not contain a username/password; use the OAuth fields" };
  }
  const host = u.hostname.toLowerCase();
  const loopback = host === "localhost" || host === "127.0.0.1" || host === "::1" || host === "[::1]";
  if (u.protocol === "http:" && !loopback) {
    return { ok: false, error: "plain http:// is only allowed for localhost/127.0.0.1; use https:// for remote MCP servers" };
  }
  return { ok: true, url: u.href, origin: u.origin, loopback, remote: !loopback };
}

function render(s) {
  const state = document.getElementById("state");
  const tools = document.getElementById("tools");
  const servers = document.getElementById("servers");
  const list = s.servers || [];
  const up = list.filter((x) => x.alive).length;
  const mcpOk = s.connected && (s.mcpAlive || up > 0 || s.tools > 0);
  const ok = mcpOk;
  const dot = document.getElementById("dot");
  dot.className = "dot " + (!s.connected ? "bad" : ok ? "ok" : "warn");
  state.textContent = s.connected
    ? (ok ? "Connected" : "No MCP server")
    : "Bridge offline";
  const ver = document.getElementById("ver");
  const extVer = chrome.runtime.getManifest().version;
  ver.textContent = !s.connected ? `ext v${extVer}`
    : s.bridgeVersion ? `ext v${extVer} · bridge v${s.bridgeVersion}`
    : `ext v${extVer} · bridge old`;
  tools.textContent = s.connected ? `${s.tools || 0} tools` : "Run start.bat";
  servers.textContent = s.connected
    ? list.map((x) => `${x.alive ? "●" : "○"} ${x.id} (${x.alive ? x.tools + " tools" : "down"})`).join("\n")
    : "";

  // Render connector list in the connectors section
  const connList = document.getElementById("conn-list");
  if (connList) {
    if (!list.length) {
      connList.innerHTML = '<div class="conn-empty">No connectors. Run start.bat first.</div>';
    } else {
      connList.innerHTML = list.map((x) => `
        <div class="conn-row ${x.alive ? "conn-alive" : "conn-down"}">
          <span class="conn-dot ${x.alive ? "ok" : "bad"}"></span>
          <span class="conn-name" title="${escapeHtml(x.url || "")}">${escapeHtml(x.id)}</span>
          <span class="conn-tools" title="${escapeHtml(x.error || "")}">${x.alive ? x.tools + " tools" : "down"}</span>
          <button class="conn-remove" data-id="${escapeHtml(x.id)}" title="Remove">✕</button>
        </div>
      `).join("");
      // Wire remove buttons
      connList.querySelectorAll(".conn-remove").forEach((btn) => {
        btn.addEventListener("click", () => {
          const id = btn.dataset.id;
          if (id === "vscode") return; // can't remove vscode
          if (!confirm(`Remove connector "${id}"?`)) return;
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

// ── Add Connector form ──────────────────────────────────────────────────
document.getElementById("add-connector-btn").addEventListener("click", () => {
  const form = document.getElementById("add-connector-form");
  form.style.display = form.style.display === "none" ? "block" : "none";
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

  if (!id) {
    msg.textContent = "ID is required.";
    msg.style.color = "var(--bad)";
    return;
  }

  let payload = { type: "add_server", server_id: id, env: {} };

  if (type === "http") {
    const url = document.getElementById("conn-url").value.trim();
    if (!url) {
      msg.textContent = "Server URL is required.";
      msg.style.color = "var(--bad)";
      return;
    }
    const checked = validateHttpMcpUrl(url);
    if (!checked.ok) {
      msg.textContent = "Invalid URL: " + checked.error;
      msg.style.color = "var(--bad)";
      return;
    }
    if (checked.remote && chrome.permissions && chrome.permissions.request) {
      // Remote https MCP: ask only for this origin (optional_host_permissions),
      // never a permanent <all_urls> grant.
      const granted = await chrome.permissions.request({ origins: [checked.origin + "/*"] }).catch(() => false);
      if (!granted) {
        msg.textContent = "Permission for " + checked.origin + " was not granted; connector not added.";
        msg.style.color = "var(--bad)";
        return;
      }
    }
    payload.transport = "http";
    payload.url = checked.url;
    payload.command = "";
    payload.args = [];
    // OAuth fields (optional)
    const clientId = document.getElementById("conn-client-id").value.trim();
    const clientSecret = document.getElementById("conn-client-secret").value.trim();
    if (clientId || clientSecret) {
      payload.env = { MCP_CLIENT_ID: clientId, MCP_CLIENT_SECRET: clientSecret };
    }
  } else {
    const command = document.getElementById("conn-command").value.trim();
    const args = document.getElementById("conn-args").value.trim();
    if (!command) {
      msg.textContent = "Command is required for stdio connector.";
      msg.style.color = "var(--bad)";
      return;
    }
    payload.command = command;
    payload.args = args ? args.split(/\s+/).filter(Boolean) : [];
  }

  msg.textContent = "Adding...";
  msg.style.color = "var(--muted)";

  chrome.runtime.sendMessage(payload, (response) => {
    if (chrome.runtime.lastError) {
      msg.textContent = "Error: " + chrome.runtime.lastError.message;
      msg.style.color = "var(--bad)";
      return;
    }
    if (response && response.ok) {
      msg.textContent = `Connector "${id}" added!`;
      msg.style.color = "var(--ok)";
      document.getElementById("conn-id").value = "";
      document.getElementById("conn-url").value = "";
      document.getElementById("conn-command").value = "";
      document.getElementById("conn-args").value = "";
      setTimeout(() => {
        document.getElementById("add-connector-form").style.display = "none";
        msg.textContent = "";
        refresh();
      }, 1500);
    } else {
      msg.textContent = "Failed: " + (response && response.error ? response.error : "unknown");
      msg.style.color = "var(--bad)";
    }
  });
});

chrome.runtime.onMessage.addListener((msg) => {
  if (msg && msg.type === "zs-status") render(msg);
});
refresh();
setInterval(refresh, 2000);
