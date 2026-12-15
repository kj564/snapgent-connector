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

// 3) Roblox target reactivated in setup + bridge, VS Code kept.
const setup = read("setup-config.ps1");
assert(setup.includes("StudioMCP.exe"), "setup detects StudioMCP.exe");
assert(setup.includes("Roblox"), "setup mentions Roblox");
assert(setup.includes('"vscode"') || setup.includes("vscode_mcp"), "vscode target kept");
assert(setup.includes("memory_mcp"), "memory target kept");
const bridge = read("bridge.py");
assert(!bridge.includes("Roblox Studio support removed"), "studio stub removed");
assert(bridge.includes("get_studio_state"), "bridge probes get_studio_state");
assert(bridge.includes("_process_running"), "bridge process probe present");
assert(bridge.includes("EXTENSION_ORIGIN_SCHEMES"), "origin gate kept");
assert(!bridge.includes("muse.ai"), "bridge origin policy not loosened for muse.ai");

console.log("test-muse-provider: all assertions passed");
