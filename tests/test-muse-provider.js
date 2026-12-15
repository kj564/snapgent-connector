// SPDX-License-Identifier: GPL-3.0-or-later
// Smoke test for providers/muse.js + registration + Roblox reactivation.
// Run: node tests/test-muse-provider.js   (from repo root)
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const root = path.join(__dirname, "..");
const read = (p) => fs.readFileSync(path.join(root, p), "utf8");

// 1) Provider loads against a minimal DOM stub and exposes the interface.
const sandbox = {
  console,
  setTimeout,
  location: { pathname: "/", origin: "https://muse.ai" },
  innerHeight: 900,
  Node: { DOCUMENT_POSITION_FOLLOWING: 4 },
  document: {
    querySelectorAll: () => [],
    querySelector: () => null,
    addEventListener: () => {},
    createRange: () => null,
    execCommand: () => false,
  },
};
sandbox.window = sandbox;
sandbox.window.getSelection = () => null;
vm.createContext(sandbox);
vm.runInContext(read("snapgent-extension/providers/muse.js") + "\n;this.__ZSProvider = ZSProvider;", sandbox);
const P = sandbox.__ZSProvider;
assert(P, "ZSProvider exported");
assert.strictEqual(P.id, "muse");
assert.strictEqual(P.displayName, "Muse");
assert.strictEqual(P.supportsVision, false, "vision gated until live-verified");
for (const key of [
  "init", "allItems", "isUserItem", "isAssistantItem", "itemText",
  "classifyText", "assistantCount", "userCount", "lastAssistant",
  "lastAssistantId", "readAssistant", "streamLen", "snapshot", "getEditor",
  "editorText", "chatIsEmpty", "isFreshChat", "composerFrame", "barAnchor",
  "coverTarget", "setInputLock", "typeAndSend", "stopGeneration",
  "isGenerating", "isBusyNow", "isHardGenerating", "enforceComposer",
  "ensureComposerReady", "modeWarning", "captchaPresent", "overlayBlocking",
  "turnHalted", "findContinueBtn", "clickContinueBtn", "scanError",
  "isTooLongMsg", "isBusyMsg", "attachImages", "clearAttachments",
  "conversationKey", "installSendHooks", "findToolBlockSpot", "diagnose",
]) {
  assert.strictEqual(typeof P[key], "function", `ZSProvider.${key} is a function`);
}
assert.strictEqual(P.assistantCount(), 0);
assert.strictEqual(P.chatIsEmpty(), true);
assert.deepStrictEqual(P.readAssistant().present, false);
assert.strictEqual(typeof sandbox.window.__zsMuseDiag, "function", "diag hook installed");

// 2) Registration: manifest + background + popup all know muse.ai.
const manifest = JSON.parse(read("snapgent-extension/manifest.json"));
assert(manifest.host_permissions.includes("https://muse.ai/*"));
const museScript = manifest.content_scripts.find((cs) =>
  cs.matches.includes("https://muse.ai/*"));
assert(museScript, "muse.ai content script registered");
assert(museScript.js.includes("providers/muse.js"));
assert(museScript.js.indexOf("providers/muse.js") < museScript.js.indexOf("core/main.js"),
  "provider loads before core/main.js");
assert(manifest.content_scripts.some((cs) => cs.matches.includes("https://www.meta.ai/*")),
  "meta.ai provider kept");
assert(read("snapgent-extension/background.js").includes('"https://muse.ai/*"'),
  "background PROVIDER_URLS includes muse.ai");
assert(read("snapgent-extension/popup.js").includes('"muse.ai"'),
  "popup SUPPORTED_HOSTS includes muse.ai");

// 3) Roblox target reactivated in setup + bridge; VS Code optional (v4.5.0).
const setup = read("setup-config.ps1");
assert(setup.includes("StudioMCP.exe"), "setup detects StudioMCP.exe");
assert(setup.includes("Roblox"), "setup mentions Roblox");
assert(setup.includes("EnableVsCode"), "vscode opt-in only, not a default target");
assert(setup.includes("memory_mcp"), "memory target kept");
const bridge = read("bridge.py");
assert(!bridge.includes("Roblox Studio support removed"), "studio stub removed");
assert(bridge.includes("get_studio_state"), "bridge probes get_studio_state");
assert(bridge.includes("_process_running"), "bridge process probe present");
assert(bridge.includes("EXTENSION_ORIGIN_SCHEMES"), "origin gate kept");
assert(!bridge.includes("muse.ai"), "bridge origin policy not loosened for muse.ai");


// 4) v4.1.1 regression pins: Chrome MV3 manifest + HTTP MCP CSP/validation.
// User hit: "'background.scripts' requires manifest version of 2 or lower"
// and CSP blocking fetch to https://localhost:3000/mcp.
assert.strictEqual(manifest.manifest_version, 3);
assert.strictEqual(manifest.version, "4.5.0");
assert(manifest.background && manifest.background.service_worker === "background.js",
  "MV3 service_worker kept");
assert(!("scripts" in manifest.background),
  "background.scripts removed (Chrome MV3 rejects it)");
assert(!("browser_specific_settings" in manifest),
  "Chrome manifest carries no gecko settings (see manifest.firefox.json)");
const ffManifest = JSON.parse(read("snapgent-extension/manifest.firefox.json"));
assert(ffManifest.background.scripts.includes("background.js"),
  "Firefox manifest separate, with background.scripts");
const csp = manifest.content_security_policy.extension_pages;
for (const src of [
  "ws://127.0.0.1:*", "http://127.0.0.1:*", "https://127.0.0.1:*",
  "ws://localhost:*", "http://localhost:*", "https://localhost:*",
  "https:", "wss:",
]) {
  assert(csp.includes(src), `CSP connect-src allows ${src}`);
}
assert(csp.includes("script-src 'self'"), "CSP script-src stays self");
for (const hp of ["https://127.0.0.1/*", "https://localhost/*"]) {
  assert(manifest.host_permissions.includes(hp), `host_permissions includes ${hp}`);
}
assert(!manifest.host_permissions.includes("<all_urls>"),
  "no permanent <all_urls> host permission");
assert.deepStrictEqual(manifest.optional_host_permissions, ["https://*/*"],
  "remote https MCP is optional-host-permission only");

// URL validation is pure logic in guard.js, shared by background + tests.
const guardSandbox = { console, URL };
guardSandbox.window = guardSandbox;
vm.createContext(guardSandbox);
vm.runInContext(read("snapgent-extension/core/guard.js") + "\n;this.__ZSGuard = ZSGuard;", guardSandbox);
const validate = guardSandbox.__ZSGuard.validateHttpMcpUrl;
assert.strictEqual(typeof validate, "function", "ZSGuard.validateHttpMcpUrl exported");
assert(validate("https://localhost:3000/mcp").ok, "https localhost MCP allowed (user case)");
assert(validate("http://127.0.0.1:3000/mcp").ok, "http loopback MCP allowed");
assert(validate("https://mcp.example.com/mcp").ok, "https remote MCP allowed");
assert(!validate("http://mcp.example.com/mcp").ok, "plain http remote MCP rejected");
assert(!validate("ftp://localhost/mcp").ok, "non-http scheme rejected");
assert(!validate("https://user:pass@localhost:3000/mcp").ok, "embedded credentials rejected");
assert(!validate("not a url").ok, "garbage URL rejected");
assert(!validate("").ok, "empty URL rejected");

const bg = read("snapgent-extension/background.js");
assert(bg.includes("validateHttpMcpUrl"), "background validates HTTP MCP URLs");
assert(bg.includes("logHttpFailureOnce"), "background logs HTTP MCP failure once");
assert(bg.includes("storedSaved[msg.server_id]"),
  "remove_server clears storage-only stale HTTP configs");
const popup = read("snapgent-extension/popup.js");
assert(popup.includes("chrome.permissions.request"),
  "popup requests optional host permission for remote https MCP");
assert(!popup.includes("!s.connected || !list.length"),
  "popup lists connectors (removable) even when bridge offline");


// 5) v4.2.0: MCP connect presets + Bearer auth + error translation.
// GitHub remote MCP: no OAuth App/homepage/callback for this extension;
// fine-grained PAT as Authorization: Bearer (like Cursor/Claude Code).
const G = guardSandbox.__ZSGuard;
const gh = G.httpMcpPreset("github");
assert(gh, "github preset exists");
assert.strictEqual(gh.url, "https://api.githubcopilot.com/mcp/");
assert.strictEqual(gh.auth, "bearer");
assert.strictEqual(gh.tokenHelpUrl, "https://github.com/settings/personal-access-tokens/new");
assert(G.validateHttpMcpUrl(gh.url).ok, "github preset URL passes validation");
assert.strictEqual(G.httpMcpPreset("localhost").url, "http://127.0.0.1:3000/mcp");
assert(G.httpMcpPreset("custom"), "custom preset exists");

const FAKE = "github_pat_FAKEFAKEFAKE1234567890";
const headers = G.buildHttpMcpHeaders({ token: FAKE });
assert.strictEqual(headers.Authorization, `Bearer ${FAKE}`, "Bearer header built from token");
assert(headers.Accept.includes("text/event-stream"), "Accept offers SSE (streamable HTTP)");
assert.strictEqual(G.hasHttpMcpToken({ token: FAKE }), true);
assert.strictEqual(G.hasHttpMcpToken({}), false);
// Legacy OAuth Basic still works when no token; token wins when both set.
const basic = G.buildHttpMcpHeaders({ env: { MCP_CLIENT_ID: "id", MCP_CLIENT_SECRET: "secret" } });
assert(basic.Authorization.startsWith("Basic "), "legacy Basic auth kept");
const both = G.buildHttpMcpHeaders({ token: FAKE, env: { MCP_CLIENT_ID: "id", MCP_CLIENT_SECRET: "secret" } });
assert.strictEqual(both.Authorization, `Bearer ${FAKE}`, "Bearer wins over legacy Basic");
// Custom headers: allowed subset only, cannot override Authorization.
const custom = G.buildHttpMcpHeaders({ token: FAKE, headers: {
  "X-Api-Version": "1", Authorization: "Bearer evil", Cookie: "x=1", "Bad Header": "x",
} });
assert.strictEqual(custom["X-Api-Version"], "1");
assert.strictEqual(custom.Authorization, `Bearer ${FAKE}`, "custom header cannot override auth");
assert(!("Cookie" in custom), "Cookie custom header rejected");
// Redaction: token never survives into log/status text.
const redacted = G.redactSecrets(`failed with Bearer ${FAKE} and ${FAKE}`, { token: FAKE });
assert(!redacted.includes(FAKE), "redactSecrets strips token");
assert(redacted.includes("[redacted]"));
// Error translation distinguishes auth vs dead server.
assert(G.describeHttpMcpError({ status: 401 }).includes("token ditolak"));
assert(G.describeHttpMcpError({ status: 403 }).includes("scope"));
assert(G.describeHttpMcpError({ status: 404 }).includes("api.githubcopilot.com"));
assert(G.describeHttpMcpError({ message: "Failed to fetch" }).includes("server mungkin mati"));
assert(G.describeHttpMcpError({ message: "timed out" }).includes("Timeout"));

// Background wiring pins.
assert(bg.includes("Promise.allSettled"), "initAllHttpServers is parallel");
assert(bg.includes('"test_server"'), "per-server Test/Reconnect message");
assert(bg.includes("buildHttpMcpHeaders"), "background builds Bearer headers via guard");
assert(bg.includes("hasToken"), "status exposes hasToken boolean only");
assert(!/log\([^)]*token/i.test(bg), "background never logs token");
assert(bg.includes("text/event-stream"), "background parses SSE MCP responses");
assert(bg.includes("Mcp-Session-Id"), "background keeps MCP session id");
// Popup wiring pins.
const popupHtml = read("snapgent-extension/popup.html");
for (const preset of ["github", "localhost", "custom"]) {
  assert(popupHtml.includes(`data-preset="${preset}"`), `popup preset button ${preset}`);
}
assert(popupHtml.includes('id="conn-token"'), "popup token field");
assert(popupHtml.includes('type="password" id="conn-token"'), "token field masked");
assert(popupHtml.includes("tidak</b> butuh ini"), "OAuth fields deprecated with explanation");
assert(popup.includes("applyPreset"), "popup applies presets");
assert(popup.includes("personal-access-tokens"), "popup links PAT creation");
assert(popup.includes("test_server"), "popup Test button wired");
assert(popup.includes('document.getElementById("conn-token").value = ""'),
  "popup clears token field after submit");
// Skill shipped in package.
const skill = read("skills/snapgent-mcp-connect/SKILL.md");
assert(skill.includes("name: snapgent-mcp-connect"), "skill frontmatter name");
assert(skill.includes("api.githubcopilot.com/mcp/"), "skill documents GitHub preset");
assert(skill.includes("homepage"), "skill explains no OAuth homepage needed");


// 6) v4.3.0: UI redesign pins + bridge hardening (REA/audit driven).
assert(popupHtml.includes('id="dot-github"'), "popup status tile GitHub");
assert(popupHtml.includes('id="dot-roblox"'), "popup status tile Roblox");
assert(popupHtml.includes("Lanjutan"), "popup advanced section hidden by default");
assert(popup.includes("setTile"), "popup renders status tiles");
const overlay = read("snapgent-extension/overlay.css");
assert(overlay.includes("v4.3.0 UI refresh"), "overlay bar refresh layer");
assert(!bridge.includes("class MCPHttpServer"),
  "bridge HTTP client removed (extension owns HTTP MCP; no SSRF surface)");
assert(bridge.includes('PROTECTED_SERVER_IDS'),
  "builtin servers protected from overwrite/remove");
assert(bridge.includes("_studio_cache"), "studio_status cached");
assert(bridge.includes("do not retry a"), "timeout message warns against blind retry");
assert(bridge.includes("max_size=16 * 1024 * 1024"), "WS frame cap lowered");
const vscode = read("optional/vscode_mcp.py");
assert(vscode.includes("_active_folder_cached"), "vscode root probe cached");
assert(!vscode.includes('_tool("run_command"'), "run_command not advertised");
assert(!vscode.includes("structuredContent"), "no duplicated result payload");
assert(vscode.includes("max(1, min(300,"), "run_terminal timeout clamped");

// 7) v4.4.0: local-tab OpenClaw-level (auto-start, OS control, approval).
assert(manifest.permissions.includes("alarms"), "alarms permission for MV3 wake reconnect");
assert(bg.includes("zsAutoStart"), "background auto-start setting");
assert(bg.includes("approval_request"), "background approval queue");
assert(bg.includes("revoke_always_pattern"), "background forwards always-pattern revoke");
assert(bg.includes("chrome.alarms"), "background alarm wake reconnect");
const main = read("snapgent-extension/core/main.js");
assert(main.includes("maybeAutoStart"), "main auto-start on empty chat");
assert(main.includes("approval_decision"), "main approval card decision");
assert(main.includes("os_"), "main routes os tools beside selected target");
assert(popupHtml.includes('id="auto-start"'), "popup auto-start toggle");
assert(popupHtml.includes('id="os-pause"'), "popup Pause kill switch");
assert(popupHtml.includes('id="os-always"'), "popup always-pattern list");
assert(popup.includes("revoke_always_pattern"), "popup revoke always pattern");
assert(bridge.includes("PROTECTED_SERVER_IDS") && bridge.includes('"os"'),
  "os server protected");
assert(bridge.includes("approval_request") && bridge.includes("plan_hash"),
  "bridge canonical-plan approval");
assert(bridge.includes("audit.jsonl") || bridge.includes("AUDIT_PATH"),
  "bridge hash-chained audit");
assert(bridge.includes("revoke_always_pattern"), "bridge revoke always pattern");
const setup44 = read("setup-config.ps1");
assert(setup44.includes("os_mcp"), "setup registers os_mcp");
assert(setup44.includes("osControl"), "setup creates osControl defaults");
const startBat = read("start.bat");
assert(startBat.indexOf("bridge.py") < startBat.indexOf("run_exe") ||
  startBat.includes("Python"), "start.bat prefers bridge.py over old exe");
for (const f of ["os_policy.py", "os_mcp.py", "tests/test-os-control.py"]) {
  assert(fs.existsSync(path.join(root, f)), `${f} shipped`);
}
const arch = read("ARSITEKTUR-OPENCLAW-LEVEL.md");
assert(arch.includes("lokal-tab") || arch.includes("Lokal-Tab"), "architecture local-tab");
assert(arch.includes("a35f273"), "architecture cites studied OpenClaw commit");

// 8) v4.5.0 standalone: no VS Code dependency anywhere on the default path.
assert(!setup.includes('Id = "vscode"; Name = "vscode_mcp"; Required = $true'),
  "setup does not require vscode");
assert(setup.includes('Id = "os"'), "setup registers os as the standalone core");
assert(!setup.includes("Open a project in VS Code"), "setup never tells user to open VS Code");
assert(!fs.existsSync(path.join(root, "vscode_mcp.py")), "vscode_mcp.py out of main package");
assert(fs.existsSync(path.join(root, "optional/vscode_mcp.py")), "vscode_mcp.py in optional/");
assert(fs.existsSync(path.join(root, "optional/README.md")), "optional README explains VS Code opt-in");
assert(fs.existsSync(path.join(root, "tests/test-standalone.py")), "standalone E2E test shipped");
assert(main.includes('let selectedTargetId = "os"'), "default target is OS control");
assert(!main.includes('{ id: "vscode", name: "VS Code" },\n        { id: "roblox"'),
  "bar target list does not hardcode VS Code");
assert(main.includes("Kendali OS"), "bar names the OS target");
assert(popupHtml.includes('id="dot-os"'), "popup tile is Kendali OS");
assert(!popupHtml.includes('id="dot-vscode"'), "popup has no VS Code tile");
assert(popupHtml.includes('id="vscode-toggle"'), "popup advanced VS Code opt-in toggle");
assert(popup.includes("toggle_vscode_server"), "popup toggle wired");
assert(bg.includes("toggle_vscode_server"), "background forwards VS Code toggle");
assert(bridge.includes("toggle_vscode_server"), "bridge owns the fixed VS Code toggle entry");
assert(!popup.includes("buka folder project di VS Code"), "popup never tells user to open VS Code");
const configJs = read("snapgent-extension/core/config.js");
assert(configJs.includes('targetServer = "os"'), "system prompt defaults to OS target");
assert(!configJs.includes('targetName = "VS Code"'), "system prompt does not assume VS Code");
assert(!manifest.description.includes("VS Code / Roblox Studio agent"),
  "manifest description is standalone-first");
const panduan = read("PANDUAN-IMI.md");
assert(panduan.includes("v4.5.0") && panduan.includes("standalone"),
  "guide documents standalone mode");
assert(!panduan.includes("Cara pakai — target VS Code (default)"),
  "guide no longer presents VS Code as default");

console.log("test-muse-provider: all assertions passed");
