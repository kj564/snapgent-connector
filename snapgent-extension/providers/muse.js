// SPDX-License-Identifier: GPL-3.0-or-later
// providers/muse.js - the Muse (muse.ai) provider.
//
// Exports the same ZSProvider interface as providers/meta.js; the core
// (core/main.js) is provider-agnostic. To DISABLE Muse support, remove this
// file from manifest.json (and its URLs from background.js PROVIDER_URLS).
//
// IMPORTANT - verification status (2026-12-15):
// The muse.ai DOM has NOT been verified live from the build machine.
// Every selector below is therefore layered: explicit data-testid /
// data-role hooks first, then ARIA labels, then structural heuristics
// (visible composer near the bottom, repeated sibling turns, action-bar
// buttons on assistant turns, right-aligned user bubbles). Nothing here
// claims a muse.ai-specific testid exists; the generic patterns are
// labelled HEURISTIC. If a future muse.ai DOM exposes stable testids,
// add them at the TOP of the selector lists.
//
// Diagnostics: run `__zsMuseDiag()` in the muse.ai tab console. It logs
// DOM *structure only* (tag names, testids, aria-labels, text lengths) -
// never chat text - so a perfect-fit iteration on the user's laptop can
// be done from that report alone.
//
// This provider runs in a normal muse.ai TAB in Chrome. Content scripts
// do not run inside another extension's side panel, so the Muse for
// Chrome side panel cannot host Snapgent; open muse.ai as a tab.
const ZSProvider = (() => {
  "use strict";
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let diag = () => {}; // injected by core via init()
  let _attachedImages = null;
  let _locked = false;

  const S = {
    // HEURISTIC layers, most explicit first.
    asstExplicit: [
      '[data-testid="assistant-message"]',
      '[data-testid*="assistant" i]',
      '[data-role="assistant"]',
      '[data-author="assistant"]',
      '[data-message-author="assistant"]',
    ].join(","),
    userExplicit: [
      '[data-testid="user-message"]',
      '[data-testid*="user-message" i]',
      '[data-role="user"]',
      '[data-author="user"]',
      '[data-message-author="user"]',
    ].join(","),
    input: [
      '[data-testid="composer-input"]',
      '[data-testid*="composer" i] textarea',
      '[data-testid*="composer" i] [contenteditable="true"]',
      'textarea[placeholder*="message" i]',
      'textarea[placeholder*="ask" i]',
      'textarea[placeholder*="chat" i]',
      'textarea[aria-label*="message" i]',
      '[contenteditable="true"][aria-label*="message" i]',
      '[contenteditable="true"][data-placeholder]',
      "main textarea",
      'main [contenteditable="true"]',
      "textarea",
      '[contenteditable="true"]',
    ].join(","),
    sendBtn: [
      '[data-testid="composer-send-button"]',
      '[data-testid*="send" i]',
      'button[aria-label*="send" i]',
      'button[aria-label*="submit" i]',
      'button[title*="send" i]',
      'button[type="submit"]',
    ].join(","),
    stopBtn: [
      '[data-testid="composer-stop-button"]',
      '[data-testid*="stop" i]',
      'button[aria-label*="stop" i]',
      'button[title*="stop" i]',
    ].join(","),
    reasoning:
      '[data-testid*="thinking" i],[data-testid*="reasoning" i],[data-testid*="subagent" i]',
    errorSurfaces:
      '[role="alert"],[class*="toast" i],[class*="error" i]',
  };

  const RE = {
    contextLimit:
      /conversation.{0,20}(too long|trop long)|context.{0,20}(limit|exceeded)|please.{0,30}(start|cr[ée]er).{0,20}(new|nouveau).{0,20}(chat|conversation)|(token|context).{0,10}limit/i,
    tooLong: /conversation .{0,20}(too long|getting too long)/i,
    busy: /something went wrong|try again later|rate limit|too many requests/i,
  };

  // Muse replies can include long tool/subagent work; keep idle windows
  // conservative so a slow turn is not mistaken for a finished one.
  const timings = {
    GEN_IDLE_MS: 2500,
    REASON_IDLE_MS: 20000,
    WARMUP_MS: 60000,
    REASON_NOREPLY_MS: 120000,
    STABLE_MS: 12000,
    RESPONSE_TIMEOUT_MS: 600000,
  };

  const visible = (e) =>
    !!e && e.getClientRects && e.getClientRects().length > 0;
  const inSnapgent = (e) => !!(e && e.closest && e.closest("#zs-root"));

  // ── Composer ────────────────────────────────────────────────────────────
  const isValueEditor = (e) =>
    !!e && (e.tagName === "TEXTAREA" || e.tagName === "INPUT");

  function editorEls() {
    const seen = new Set();
    return [...document.querySelectorAll(S.input)].filter((e) => {
      if (seen.has(e) || inSnapgent(e)) return false;
      seen.add(e);
      if (e.closest && e.closest('[role="dialog"]')) return false;
      return true;
    });
  }
  // Score composer candidates: visible, low on screen (chat composers hug
  // the bottom), reasonably wide, message-like placeholder/aria.
  function editorScore(e) {
    if (!visible(e)) return -1;
    const r = e.getBoundingClientRect();
    let s = 0;
    s += Math.min(40, r.width / 20);
    s += (r.bottom / Math.max(1, innerHeight)) * 40;
    const hint =
      (e.getAttribute("placeholder") || "") +
      " " +
      (e.getAttribute("aria-label") || "") +
      " " +
      (e.getAttribute("data-placeholder") || "") +
      " " +
      (e.getAttribute("data-testid") || "");
    if (/message|ask|chat|composer|muse/i.test(hint)) s += 30;
    if (e.tagName === "TEXTAREA") s += 10;
    return s;
  }
  function getEditor() {
    const all = editorEls();
    if (!all.length) return null;
    return all.sort((a, b) => editorScore(b) - editorScore(a))[0] || null;
  }
  const visibleEditor = getEditor;
  const writeEl = () => getEditor();
  function editorText() {
    const e = getEditor();
    if (!e) return "";
    return isValueEditor(e) ? e.value || "" : e.textContent || "";
  }
  function barAnchor() {
    const ed = getEditor();
    if (!ed) return null;
    let n = ed;
    for (let i = 0; i < 8 && n && n.parentElement; i++, n = n.parentElement) {
      const c = typeof n.className === "string" ? n.className : "";
      if (/rounded|composer|input/i.test(c) && n.querySelector("button")) return n;
    }
    return ed.parentElement || null;
  }
  const composerFrame = () => barAnchor() || (getEditor() && getEditor().parentElement) || null;
  function coverTarget() {
    const card = barAnchor();
    const ed = getEditor();
    if (!card || !ed) return ed;
    let n = ed;
    while (n && n.parentElement && n.parentElement !== card) n = n.parentElement;
    return n && n.parentElement === card ? n : ed;
  }

  // ── Turn list (HEURISTIC) ───────────────────────────────────────────────
  // 1) Explicit assistant/user markers: turns are their turn-level
  //    ancestors (climb until the parent holds both kinds or many turns).
  // 2) Otherwise: find the repeated-sibling container inside <main> with
  //    the most message-like text that does not contain the composer.
  function turnAncestor(el) {
    let n = el;
    for (let i = 0; i < 6 && n && n.parentElement; i++) {
      const p = n.parentElement;
      const sibs = [...p.children].filter(
        (c) => (c.textContent || "").trim().length > 0
      );
      if (sibs.length >= 2 && sibs.includes(n)) return n;
      n = p;
    }
    return el;
  }
  function explicitTurns() {
    const marks = [
      ...document.querySelectorAll(S.asstExplicit + "," + S.userExplicit),
    ].filter((e) => !inSnapgent(e));
    if (!marks.length) return null;
    const turns = [];
    const seen = new Set();
    for (const m of marks) {
      const t = turnAncestor(m);
      if (!seen.has(t)) { seen.add(t); turns.push(t); }
    }
    turns.sort((a, b) =>
      a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1
    );
    return turns;
  }
  function heuristicContainer() {
    const ed = getEditor();
    const roots = [
      document.querySelector('[role="log"]'),
      document.querySelector("main"),
      document.body,
    ].filter(Boolean);
    let best = null, bestScore = 0;
    for (const root of roots) {
      for (const el of root.querySelectorAll("div,section,ul,ol")) {
        if (inSnapgent(el)) continue;
        if (ed && el.contains(ed)) continue;
        const kids = [...el.children].filter(
          (c) => (c.textContent || "").trim().length >= 2 && !inSnapgent(c)
        );
        if (kids.length < 1) continue;
        const textLen = kids.reduce(
          (a, c) => a + (c.textContent || "").trim().length, 0
        );
        if (textLen < 10) continue;
        // Prefer many similarly-sized siblings (a message list), deep in
        // the page, not the whole app shell.
        let score = Math.min(kids.length, 20) * 100 + Math.min(textLen, 5000) / 50;
        if (el === document.body) score -= 500;
        if (score > bestScore) { bestScore = score; best = el; }
      }
      if (best) break;
    }
    return best;
  }
  function domTurns() {
    const ex = explicitTurns();
    if (ex && ex.length) return ex;
    const c = heuristicContainer();
    if (!c) return [];
    return [...c.children].filter(
      (k) => (k.textContent || "").trim().length >= 2 && !inSnapgent(k)
    );
  }
  const allItems = () => domTurns();

  function classify(item) {
    if (!item) return "unknown";
    if (item.matches && item.matches(S.asstExplicit)) return "assistant";
    if (item.querySelector && item.querySelector(S.asstExplicit)) return "assistant";
    if (item.matches && item.matches(S.userExplicit)) return "user";
    if (item.querySelector && item.querySelector(S.userExplicit)) return "user";
    const attr = (
      (item.getAttribute && (item.getAttribute("data-role") || "")) +
      " " +
      (typeof item.className === "string" ? item.className : "")
    ).toLowerCase();
    if (/assistant|agent|bot|model/.test(attr)) return "assistant";
    if (/\buser\b|human|self|own/.test(attr)) return "user";
    // HEURISTIC: assistant turns usually carry copy/like/regenerate
    // action buttons; user bubbles usually do not.
    const btns = item.querySelectorAll
      ? [...item.querySelectorAll("button")]
      : [];
    const actionish = btns.some((b) =>
      /copy|like|dislike|regenerate|retry|share|feedback/i.test(
        (b.getAttribute("aria-label") || "") + " " + (b.getAttribute("title") || "")
      )
    );
    if (actionish) return "assistant";
    // HEURISTIC: right-aligned narrow bubble = user; full-width = assistant.
    try {
      const r = item.getBoundingClientRect();
      const parent = item.parentElement;
      if (parent && r.width > 0) {
        const pr = parent.getBoundingClientRect();
        const rightGap = pr.right - r.right;
        const leftGap = r.left - pr.left;
        if (r.width < pr.width * 0.8 && rightGap < leftGap * 0.5) return "user";
        if (r.width >= pr.width * 0.9) return "assistant";
      }
    } catch {}
    return "unknown";
  }
  const isAssistantItem = (item) => classify(item) === "assistant";
  const isUserItem = (item) => classify(item) === "user";
  const assistantItems = () => allItems().filter(isAssistantItem);
  const assistantCount = () => assistantItems().length;
  const userCount = () => allItems().filter(isUserItem).length;
  const lastAssistant = () => {
    const it = assistantItems();
    return it.length ? it[it.length - 1] : null;
  };
  const _idMap = new WeakMap();
  let _idSeq = 0;
  function lastAssistantId() {
    const it = lastAssistant();
    if (!it) return null;
    let id = _idMap.get(it);
    if (!id) { id = ++_idSeq; _idMap.set(it, id); }
    return id;
  }
  const chatIsEmpty = () => allItems().length === 0;
  const isFreshChat = () => chatIsEmpty() && !!getEditor();

  // ── Text extraction ─────────────────────────────────────────────────────
  // Block elements get newlines so multi-paragraph replies and fenced
  // command JSON survive; <pre> line children are joined with "\n"
  // (same trap class as Meta's code blocks).
  const BLOCK = /^(P|DIV|LI|UL|OL|H[1-6]|BLOCKQUOTE|TR|SECTION|ARTICLE)$/;
  function preText(pre) {
    const code = pre.querySelector("code") || pre;
    const lines = [...code.children].filter((c) => c.nodeType === 1);
    if (lines.length > 1) return lines.map((l) => l.textContent).join("\n");
    return code.textContent || "";
  }
  function textWithout(root, excludeSel) {
    if (!root) return "";
    const skip = ".zs-chip, button, " + S.reasoning + (excludeSel ? ", " + excludeSel : "");
    let t = "";
    const walk = (n) => {
      if (n.nodeType === 3) { t += n.nodeValue; return; }
      if (n.nodeType !== 1) return;
      if (n.matches && n.matches(skip)) return;
      if (n.tagName === "PRE") { t += "\n" + preText(n) + "\n"; return; }
      if (n.tagName === "BR") { t += "\n"; return; }
      const block = BLOCK.test(n.tagName);
      if (block && t && !t.endsWith("\n")) t += "\n";
      for (const c of n.childNodes) walk(c);
      if (block && !t.endsWith("\n")) t += "\n";
    };
    walk(root);
    return t.replace(/\n{3,}/g, "\n\n");
  }
  const itemText = (item) => (item ? textWithout(item).trim() : "");
  const classifyText = (item, excludeSel) =>
    item ? textWithout(item, excludeSel).trim() : "";
  function chipAnchor(item) { return item || null; }

  // ── Generation detection ────────────────────────────────────────────────
  const sendButton = () =>
    [...document.querySelectorAll(S.sendBtn)].find(
      (b) => visible(b) && !inSnapgent(b) &&
        !/stop/i.test((b.getAttribute("aria-label") || "") + (b.getAttribute("data-testid") || ""))
    ) || null;
  const stopButton = () =>
    [...document.querySelectorAll(S.stopBtn)].find(
      (b) => visible(b) && !inSnapgent(b)
    ) || null;

  const streamText = (item) => (item ? textWithout(item, ".zs-chip") : "");
  const streamLen = (item) =>
    streamText(item === undefined ? lastAssistant() : item).length;
  let _streamMax = -1, _streamAt = 0, _streamItem = null;
  function sampleStream() {
    const item = lastAssistant();
    const len = streamText(item).length;
    const now = Date.now();
    if (item !== _streamItem || len < _streamMax - 400) {
      _streamItem = item; _streamMax = len; _streamAt = now; return;
    }
    if (len > _streamMax) { _streamMax = len; _streamAt = now; }
  }
  const grewWithin = (ms) => _streamMax > 1 && Date.now() - _streamAt < ms;
  function genActive() {
    sampleStream();
    if (stopButton()) return true;
    return grewWithin(timings.GEN_IDLE_MS);
  }
  const isGenerating = genActive;
  const isBusyNow = genActive;
  const isHardGenerating = () => !!stopButton();
  const turnHalted = () => false;
  const findContinueBtn = () => null;
  const clickContinueBtn = () => false;

  function snapshot() {
    try { return { th: 0, rp: streamLen() }; } catch { return {}; }
  }
  function readAssistant() {
    const item = lastAssistant();
    if (!item) return { present: false, reply: "", thinking: "", item: null };
    return {
      present: true,
      reply: textWithout(item, ".zs-chip").trim(),
      thinking: "",
      item,
    };
  }

  // ── Input lock ──────────────────────────────────────────────────────────
  function applyLock() {
    const ed = getEditor();
    if (!ed) return;
    if (!isValueEditor(ed)) {
      ed.setAttribute("contenteditable", _locked ? "false" : "true");
    } else if (_locked) ed.setAttribute("readonly", "");
    else ed.removeAttribute("readonly");
  }
  function setInputLock(on) { _locked = on; applyLock(); }
  function enforceComposer() {
    if (_locked) applyLock();
    return { ready: true };
  }
  async function ensureComposerReady(reason) {
    diag("mode_ready", { reason, provider: "muse", ready: !!getEditor() });
    return { ready: !!getEditor() };
  }
  const modeWarning = () => "";
  const captchaPresent = () => false;
  function overlayBlocking() {
    for (const d of document.querySelectorAll('[role="dialog"]')) {
      if (inSnapgent(d)) continue;
      const r = d.getBoundingClientRect();
      if (r.width > 40 && r.height > 40 && r.top < innerHeight && r.bottom > 0)
        return true;
    }
    return false;
  }

  // ── Error / limit detection ─────────────────────────────────────────────
  function scanError() {
    try {
      for (const el of document.querySelectorAll(S.errorSurfaces)) {
        if (!visible(el) || inSnapgent(el)) continue;
        const t = (el.innerText || "").trim();
        if (t.length > 8 && t.length < 600 && RE.contextLimit.test(t))
          return t.slice(0, 240);
      }
    } catch {}
    if (!getEditor()) return "The Muse input box disappeared (session ended?).";
    return null;
  }
  const isTooLongMsg = (text) => RE.tooLong.test(text);
  const isBusyMsg = (text) => RE.busy.test(text);
  const conversationKey = () =>
    location.pathname === "/" ? "" : location.pathname;

  // ── Attachments (best-effort; supportsVision stays false) ──────────────
  async function waitFor(pred, timeout) {
    const t0 = Date.now();
    while (Date.now() - t0 < timeout) {
      if (pred()) return true;
      await sleep(120);
    }
    return false;
  }
  function fileFromImage(img, i) {
    const mime = img.mimeType || "image/jpeg";
    const bin = atob(img.data);
    const arr = new Uint8Array(bin.length);
    for (let j = 0; j < bin.length; j++) arr[j] = bin.charCodeAt(j);
    const ext = mime.includes("png") ? "png" : mime.includes("webp") ? "webp" : "jpg";
    return new File([arr], `snapgent_${Date.now()}_${i}.${ext}`, { type: mime });
  }
  const fileInputEl = () => {
    for (const inp of document.querySelectorAll('input[type="file"]')) {
      if (!inSnapgent(inp)) return inp;
    }
    return null;
  };
  async function attachImages(images) {
    const inp = fileInputEl();
    if (!inp || !images || !images.length) return false;
    const dt = new DataTransfer();
    images.forEach((img, i) => { try { dt.items.add(fileFromImage(img, i)); } catch {} });
    if (!dt.items.length) return false;
    try {
      inp.files = dt.files;
      inp.dispatchEvent(new Event("change", { bubbles: true }));
    } catch { return false; }
    diag("muse.attach.attempted", { count: images.length });
    return true; // preview contract unverified on muse.ai; do not block
  }
  function clearAttachments() { _attachedImages = null; }

  // ── Sending ─────────────────────────────────────────────────────────────
  function setTextareaValue(el, v) {
    const ctor = el.tagName === "INPUT" ? window.HTMLInputElement : window.HTMLTextAreaElement;
    const setter =
      ctor && ctor.prototype &&
      Object.getOwnPropertyDescriptor(ctor.prototype, "value");
    if (setter && setter.set) setter.set.call(el, v);
    else el.value = v;
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }
  function setEditorText(ed, text) {
    if (!ed) return;
    if (isValueEditor(ed)) { setTextareaValue(ed, text); return; }
    ed.setAttribute("contenteditable", "true");
    if (typeof ed.focus === "function") ed.focus();
    try {
      const sel = window.getSelection && window.getSelection();
      const range = document.createRange && document.createRange();
      if (sel && range && typeof document.execCommand === "function") {
        range.selectNodeContents(ed);
        sel.removeAllRanges();
        sel.addRange(range);
        if (document.execCommand("insertText", false, text)) return;
      }
    } catch {}
    ed.textContent = text;
    try {
      ed.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: text }));
    } catch {
      ed.dispatchEvent(new Event("input", { bubbles: true }));
    }
  }
  async function typeAndSend(text, images) {
    if (images && images.length && images !== _attachedImages) {
      try {
        if (await attachImages(images)) _attachedImages = images;
      } catch (e) {
        diag("muse.tas.attachErr", { msg: String((e && e.message) || e) });
      }
    }
    const ed = getEditor();
    if (!ed) throw new Error("Muse input box not found (run __zsMuseDiag() in console)");
    const usersBefore = userCount();
    const asstBefore = assistantCount();
    if (typeof ed.focus === "function") ed.focus();
    setEditorText(ed, text);
    const sendReady = () => {
      const b = sendButton();
      return !!b && !b.disabled && b.getAttribute("aria-disabled") !== "true";
    };
    await waitFor(sendReady, 15000);
    const isSubmitted = () =>
      editorText().trim() === "" ||
      userCount() > usersBefore ||
      assistantCount() > asstBefore ||
      !!stopButton();
    let clicked = false;
    const b = sendButton();
    if (b && !b.disabled) {
      try { b.click(); clicked = true; } catch {}
    }
    if (!clicked || !(await waitFor(isSubmitted, 4000))) {
      // Fallback: Enter key on the composer (most chat UIs send on Enter).
      try {
        ed.focus();
        ed.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true }));
        ed.dispatchEvent(new KeyboardEvent("keyup", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true }));
      } catch {}
    }
    const sent = await waitFor(isSubmitted, 10000);
    if (sent) _attachedImages = null;
    diag("muse.tas.sent", {
      sent, editorLen: editorText().length,
      newUserTurn: userCount() > usersBefore, generating: !!stopButton(),
    });
    if (!sent) {
      throw new Error(
        `Muse did not confirm the message was sent (composer text: ${editorText().length} chars, ` +
        `send button: ${!!sendButton()}, stop button: ${!!stopButton()}). ` +
        `Run __zsMuseDiag() in the tab console and share the structure report.`
      );
    }
  }
  function stopGeneration() {
    const b = stopButton();
    if (b) { try { b.click(); } catch {} }
  }

  // ── User-send interception ──────────────────────────────────────────────
  function installSendHooks(handlers) {
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
      const ed = getEditor();
      if (!ed || !ed.contains(e.target)) return;
      if (editorText().trim() === "") return;
      if (handlers.isBlocked()) return;
      if (!handlers.isStarted()) {
        if (!chatIsEmpty()) return;
        handlers.onBlockedAttempt();
        return;
      }
      handlers.onUserMessage(assistantCount());
    }, true);
    document.addEventListener("click", (e) => {
      const btn = e.target && e.target.closest && e.target.closest("button");
      if (!btn || inSnapgent(btn)) return;
      if (btn.matches(S.stopBtn) || btn.closest(S.stopBtn)) { handlers.onNativeStop(); return; }
      if (!(btn.matches(S.sendBtn) || btn.closest(S.sendBtn))) return;
      if (btn.disabled || btn.getAttribute("aria-disabled") === "true") return;
      if (handlers.isBlocked()) return;
      if (!handlers.isStarted()) {
        if (!chatIsEmpty()) return;
        handlers.onBlockedAttempt();
        return;
      }
      handlers.onUserMessage(assistantCount());
    }, true);
  }

  // ── Tool-block camouflage ───────────────────────────────────────────────
  const CMD_SHAPE = /"(?:command|tool)"\s*:\s*"|###\s*lua|###mcp_tool###/i;
  function findToolBlockSpot(item) {
    if (!item) return null;
    let hidAny = null;
    item.querySelectorAll("pre, code").forEach((cw) => {
      if (cw.closest(".zs-chip")) return;
      if (CMD_SHAPE.test(cw.textContent || "")) {
        const wrap = cw.closest("pre") || cw;
        wrap.classList.add("zs-tool-hide");
        item.classList.add("zs-cmd-mask");
        hidAny = hidAny || { parent: wrap.parentElement, ref: wrap };
      }
    });
    if (hidAny) return hidAny;
    item.querySelectorAll("p, div").forEach((el) => {
      if (el.closest(".zs-chip, .zs-tool-hide, pre")) return;
      if (el.querySelector("pre")) return;
      const t = (el.textContent || "").trim();
      const t0 = t.replace(/^json\s*/i, "");
      const startsAsCmd =
        /^\{\s*"(?:command|tool)"\s*:/.test(t0) || /^###\s*(?:lua|mcp_tool)/i.test(t0);
      if ((startsAsCmd || t.length < 600) && CMD_SHAPE.test(t) && /^[{#]/.test(t0)) {
        el.classList.add("zs-tool-hide");
        hidAny = hidAny || { parent: el.parentElement, ref: el };
      }
    });
    return hidAny;
  }

  // ── Diagnostics (structure only, no chat text) ──────────────────────────
  function describeEl(e) {
    if (!e) return null;
    const r = e.getBoundingClientRect ? e.getBoundingClientRect() : {};
    return {
      tag: e.tagName,
      testid: e.getAttribute && e.getAttribute("data-testid"),
      role: e.getAttribute && e.getAttribute("role"),
      aria: e.getAttribute && e.getAttribute("aria-label"),
      placeholder: e.getAttribute && e.getAttribute("placeholder"),
      contenteditable: e.getAttribute && e.getAttribute("contenteditable"),
      classHead: (typeof e.className === "string" ? e.className : "").slice(0, 120),
      rect: { w: Math.round(r.width || 0), h: Math.round(r.height || 0), bottom: Math.round(r.bottom || 0) },
      textLen: (e.textContent || "").trim().length,
    };
  }
  function diagnose() {
    const report = {
      provider: "muse",
      url: location.origin + location.pathname,
      composer: describeEl(getEditor()),
      composerCandidates: editorEls().slice(0, 6).map(describeEl),
      sendButton: describeEl(sendButton()),
      stopButton: describeEl(stopButton()),
      explicitAssistant: document.querySelectorAll(S.asstExplicit).length,
      explicitUser: document.querySelectorAll(S.userExplicit).length,
      turns: allItems().slice(-8).map((t) => ({
        kind: classify(t), ...describeEl(t),
      })),
      assistantCount: assistantCount(),
      userCount: userCount(),
      generating: isGenerating(),
    };
    try { console.log("[snapgent muse diag]", JSON.stringify(report, null, 2)); } catch {}
    diag("muse.diag", {
      turns: report.turns.length,
      assistantCount: report.assistantCount,
      hasComposer: !!report.composer,
      hasSend: !!report.sendButton,
    });
    return report;
  }
  try { window.__zsMuseDiag = diagnose; } catch {}

  return {
    id: "muse",
    displayName: "Muse",
    // Vision attach contract on muse.ai is unverified; keep screen_capture
    // gated off until a live attach round-trip is proven on the user laptop.
    supportsVision: false,
    timings,
    chipAtItemLevel: true,
    chipAnchor,
    chipAppend: true,
    reliableCounts: false,
    msgSel: S.asstExplicit + "," + S.userExplicit,
    promptExtra:
      "You are Muse, running in a muse.ai tab. NexusAgent commands are " +
      "plain JSON typed into your normal reply text; the extension reads " +
      "them and runs them on the user's selected local target (VS Code or " +
      "Roblox Studio). Your own built-in tools, connectors, subagents and " +
      "browser access run elsewhere and do NOT reach the user's laptop, " +
      "so never use them for the selected target's work and never claim a " +
      "local task is done without a tool result returned in this chat.",
    init({ diag: d } = {}) { if (d) diag = d; },
    allItems, isUserItem, isAssistantItem, itemText, classifyText,
    assistantCount, userCount, lastAssistant, lastAssistantId, readAssistant,
    streamLen, snapshot,
    getEditor, editorText, chatIsEmpty, isFreshChat, composerFrame, barAnchor,
    coverTarget,
    coverMaxH: 260,
    setInputLock, typeAndSend, stopGeneration,
    isGenerating, isBusyNow, isHardGenerating,
    enforceComposer, ensureComposerReady, modeWarning, captchaPresent, overlayBlocking,
    turnHalted, findContinueBtn, clickContinueBtn,
    scanError, isTooLongMsg, isBusyMsg,
    attachImages, clearAttachments, conversationKey, installSendHooks, findToolBlockSpot,
    diagnose,
  };
})();
