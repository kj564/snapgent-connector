<div align="center">

# NexusAgent

**Turn Meta AI or Muse (muse.ai) into a fully autonomous VS Code / Roblox Studio agent**

File editing · Terminal access · Git operations · Claude Code compatible

</div>

---

## What it does

NexusAgent is a browser extension + local bridge that gives **Meta AI** (meta.ai) full control of your VS Code workspace — equivalent to Claude Code, Codex, or Cursor.

You describe a task in Meta AI chat. The extension detects your JSON commands, forwards them through the local bridge to the VS Code MCP server, and returns the results. Meta AI acts as a senior developer with direct machine access: it can read files, edit code, run terminal commands, use git, and ship changes.

**No API key. No subscription. No sign-in.** Just Meta AI + VS Code.

---

## Architecture

```
Meta AI (browser) ──plain JSON──▶ NexusAgent extension ──WebSocket──▶ Bridge (local) ──MCP──▶ VS Code
                                 ◀──results───                   ◀──results──◀
```

1. You describe a task in Meta AI
2. Meta AI writes a JSON command in its reply
3. The extension detects it and sends it to the local bridge
4. The bridge routes it to the VS Code MCP server
5. The result goes back into chat — Meta AI keeps working

---

## Capabilities (30 MCP tools)

| Category | Tools |
|---|---|
| **Files** | `read_file`, `write_file`, `edit_file`, `create_file`, `delete_file`, `read_files`, `read_file_lines`, `get_file_info`, `get_file_outline`, `move_file`, `copy_file` |
| **Directories** | `list_dir`, `list_tree`, `find_files`, `create_directory` |
| **Search** | `search_files` (grep with regex), `get_file_outline` |
| **Terminal** | `run_terminal` (ANY shell command), `run_command`, `run_project_script`, `run_tests` |
| **Git** | `git_status`, `git_diff`, `git_log`, `git_branches`, `git_add`, `git_commit` |
| **Workspace** | `get_workspace_info`, `get_project_info` |
| **Multi-edit** | `apply_patch` / `multi_edit` (multiple edits in one call) |

---

## Claude Code Compatibility

- **Skills** loaded from `.claude/skills/`, `claude_skills/`, `.nexusagent/skills/`
- **CLAUDE.md** loaded as project context (same as Claude Code)
- **skill.json** (Claude format) and **SKILL.md** (frontmatter) both supported
- **System prompt** positions the AI as equivalent to Claude Code / Codex / Cursor

---

## Install (Windows)

### Prerequisites

- **Windows 10/11** (64-bit)
- **Python 3.8+** — download from [python.org](https://python.org). During install, tick **"Add Python to PATH"**. Verify: open Command Prompt, type `python --version`.
- **Google Chrome or Microsoft Edge** (Firefox 128+ also works)
- **Visual Studio Code** (or VSCodium / Code - OSS) — download from [code.visualstudio.com](https://code.visualstudio.com)

### Step 1 — Clone the repo

```bat
git clone https://github.com/kj564/snapgent-connector.git
cd snapgent-connector
```

Or download as ZIP: green **Code** button → **Download ZIP** → extract.

### Step 2 — Install Python dependencies

The bridge needs `websockets` and `aiohttp`. `start.bat` auto-installs them on first run, but you can do it manually:

```bat
python -m pip install websockets aiohttp
```

Verify:
```bat
python -c "import websockets, aiohttp; print('OK')"
```

### Step 3 — Open a project in VS Code

Open any folder in VS Code (File → Open Folder). The bridge auto-detects the active workspace. If VS Code is not open or no folder is loaded, the MCP server will refuse to start.

### Step 4 — Run the bridge

Double-click **`start.bat`** in the repo folder. You should see:

```
  Configuring MCP servers...
  vscode MCP configured: python C:\...\vscode_mcp.py
  memory MCP configured: python C:\...\memory_mcp.py
  Open a project in VS Code before starting the agent from the chat bar.

  NexusAgent bridge is running. Keep this window open.
```

Leave this window open. It runs the WebSocket bridge on port 17613.

If you see an error:
- **"vscode_mcp.exe or vscode_mcp.py was not found"** — you're not in the right folder. `cd` into the cloned repo.
- **"Python 3 was not found"** — Python is not in PATH. Reinstall with "Add to PATH" checked.
- **Port 17613 already in use** — a previous bridge is still running. `start.bat` kills it automatically, but if it persists, run `taskkill /F /IM python.exe` (careful: kills all Python processes).

### Step 5 — Load the browser extension

#### Chrome / Edge

1. Open `chrome://extensions` (or `edge://extensions` in Edge)
2. Turn on **Developer mode** (toggle in the top-right corner)
3. Click **Load unpacked**
4. Select the **`snapgent-extension`** folder inside the cloned repo
5. The NexusAgent icon appears in your toolbar

#### Firefox

1. Open `about:debugging`
2. Click **This Firefox** → **Load Temporary Add-on**
3. Select `snapgent-extension/manifest.json`
4. The extension loads temporarily (until Firefox restarts)

### Step 6 — Lock the bridge to your extension (recommended)

This prevents any other web page from connecting to your bridge.

1. In `chrome://extensions`, find NexusAgent
2. Copy the **ID** (a 32-character string like `abcdefghijklmnopabcdefghijklmnop`)
3. Edit `start.bat` in the repo folder
4. Find this line (around line 38):
   ```bat
   REM set "ZS_BRIDGE_EXTENSION_IDS="
   ```
5. Uncomment it and paste your ID:
   ```bat
   set "ZS_BRIDGE_EXTENSION_IDS=abcdefghijklmnopabcdefghijklmnop"
   ```
6. Restart `start.bat` (close the old window, run it again)

**Important:** Set ONLY the ID string. Do NOT include `chrome-extension://` prefix.

The ID changes if you load the extension from a different folder path. If the bar stops connecting after moving the repo, update the ID.

### Step 7 — Open Meta AI

1. Go to [meta.ai](https://www.meta.ai) in Chrome/Edge
2. You should see the **NexusAgent bar** appear at the bottom of the chat (a thin bar with a "Start" button)
3. If you don't see it, reload the page (F5)

### Step 8 — Select the VS Code target

1. In the NexusAgent bar, you'll see a **target dropdown** (defaults to "None")
2. Click it and select **VS Code**
3. The bar should show "Connected" with the number of available tools

### Step 9 — Start the agent

1. Type a message in Meta AI like: **"List the files in my workspace"**
2. Meta AI will write a JSON command in its reply
3. The NexusAgent bar shows a chip with the tool name and a spinner
4. The result is injected back into the chat
5. Meta AI reads the result and continues working

### Step 10 — Verify it works

Try these commands in Meta AI chat:

| Say this | What happens |
|---|---|
| "List the files in my workspace" | Meta AI calls `list_dir` and shows your project files |
| "Read the file src/main.js" | Meta AI calls `read_file` and reads the file |
| "What's the git status?" | Meta AI calls `git_status` and shows uncommitted changes |
| "Create a file called hello.txt with 'Hello World'" | Meta AI calls `create_file` |
| "Run npm --version in the terminal" | Meta AI calls `run_terminal` |

---

### Upgrading from an older release

If you had the old snapgentV3 installed:

1. **Remove the old extension** from `chrome://extensions`
2. **Clean up config.json**: open `config.json` in the repo folder. Remove any entries for `effectcraft`, `figcraft`, `rea`, or `word` from the `mcpServers` block. Keep `vscode`, `memory`, and `roblox` (Roblox Studio target, reactivated 2026-12-15; `setup-config.ps1` re-detects `StudioMCP.exe` on every `start.bat` run).
3. **Load the new `snapgent-extension/` folder** (Step 5 above)
4. **Run `start.bat`** — it reconfigures `config.json` with the new servers

Example clean `config.json`:
```json
{
  "mcpServers": {
    "vscode": {
      "command": "python",
      "args": ["C:\\path\\to\\vscode_mcp.py"],
      "env": {}
    },
    "memory": {
      "command": "python",
      "args": ["C:\\path\\to\\memory_mcp.py"],
      "env": {}
    }
  }
}
```

---

### Troubleshooting

| Problem | Fix |
|---|---|
| **Bar doesn't appear on meta.ai** | Reload the page (F5). Check the extension is enabled in `chrome://extensions`. |
| **"Bridge offline"** | `start.bat` is not running, or Python is not in PATH. Re-run `start.bat`. |
| **"VS Code MCP server offline"** | VS Code is not open, or no folder is opened. Open a folder in VS Code. |
| **Bar shows "None" target** | Click the dropdown and select "VS Code". The agent won't run commands until you pick a target. |
| **Meta AI refuses to write JSON** | The system prompt is injected on the first turn. If Meta AI is confused, start a new chat. The bar shows "Starting Up" during injection. |
| **Extension ID changed** | You moved the repo folder. Get the new ID from `chrome://extensions` and update `start.bat`. |
| **"add_server is disabled"** | This is by design. Edit `config.json` by hand to add MCP servers. |
| **Tool result is truncated** | Results over 12000 chars are cut. Meta AI can use `read_file_lines` with line ranges to read specific sections. |
| **Port 17613 conflict** | Close all `start.bat` windows. Run `taskkill /F /IM python.exe` if needed. Restart. |

---

### How to use memory

The memory server (`memory_mcp.py`) gives Meta AI persistent memory across chat resets. To enable it, add this to a `CLAUDE.md` file in your workspace root:

```markdown
# Agent Memory Rules

At the start of a new chat:
1. Call plan_get to read the current task plan
2. Call memory_recent to see recent memories

Before re-reading files:
3. Call memory_search to check if you already learned something relevant

After each milestone:
4. Call plan_set with: goal, done steps, next step, key file paths
5. Call memory_save (kind='long') for important decisions or facts
```

The memory data is stored in `memory/` (gitignored, user-private). You can browse it as Markdown files:
- `memory/MEMORY.md` — durable knowledge
- `memory/notes/YYYY-MM-DD.md` — daily logs
- `memory/plans/<project>.md` — task plans

---

## System Prompt

The system prompt tells Meta AI it is a fully autonomous agent with:

- Full file system access (read, write, edit, delete)
- Terminal access (any shell command)
- Git operations (status, diff, commit, log, add, branches)
- Search across the codebase
- Multi-file editing
- Workspace awareness

11 agent rules enforce: understand before acting, one command per reply, precise edits, no destructive actions without confirmation, error handling, progress reporting, and task completion.

---

## Meta AI Provider

The `providers/meta.js` provider (905 lines) implements:

- React DOM handling (turn classification, composer, send/stop detection)
- Lexical contenteditable + textarea dual composer support
- Vision support (image attachment via hidden file input)
- Self-healing input lock (MutationObserver re-asserts lock on React re-render)
- Enter key fallback (when send button click fails)
- `hasPendingAttachment()` guard (prevent duplicate image uploads on retry)
- Reasoning/thinking exclusion (chain-of-thought never read as commands)
- Overlay/modal blocking detection
- `promptExtra` for Meta-specific agent rules (Claude Code parity)

---

## Requirements

- Windows 10/11
- Chrome or Edge (or Firefox 128+)
- VS Code (or VSCodium / Code - OSS)
- Python 3.8+ (for the bridge)

---

## Security

The bridge listens on `127.0.0.1:17613` (WebSocket) and `127.0.0.1:17614` (HTTP status).

- **Host guard**: HTTP requests with a `Host` header other than `127.0.0.1`, `localhost`, or `::1` are rejected (anti DNS rebinding).
- **CORS**: `Access-Control-Allow-Origin` reflects the request Origin only when `_origin_allowed()` approves it — never wildcard `*`.
- **Extension ID lock** (optional): set `ZS_BRIDGE_EXTENSION_IDS` to a comma-separated list of extension IDs (the part after `chrome-extension://`, visible in `chrome://extensions` in Developer mode). When set, only those extensions can connect. When empty (default), any extension origin is allowed.

Example:
```
set ZS_BRIDGE_EXTENSION_IDS=abcdefghijklmnopabcdefghijklmnop
```

Do NOT include the `chrome-extension://` scheme prefix — the code compares only the ID portion.

---

## Memory Server

`memory_mcp.py` provides long-term memory via SQLite FTS5 + Markdown mirrors. Six tools:

- `memory_save` — save a fact, decision, or lesson
- `memory_search` — BM25 search before re-reading files
- `memory_recent` — list recent memories (call at chat start)
- `memory_forget` — delete a memory by ID
- `plan_get` — read the current task plan (resume after reset)
- `plan_set` — overwrite the plan after each milestone

Instruct Meta AI via CLAUDE.md: "At the start of a new chat, call plan_get and memory_recent. Before re-reading files, call memory_search. After each milestone, call plan_set and save important decisions with memory_save."

Tests: `python -m unittest discover tests`

---

## License

GPL-3.0-or-later


## Muse provider + Roblox Studio target (2026-12-15)

- **Muse (muse.ai)** is supported alongside Meta AI
  (`snapgent-extension/providers/muse.js`). Open muse.ai as a normal
  Chrome **tab** (not the Muse for Chrome side panel — content scripts do
  not run there), pick a target in the bar, and click Start. The muse.ai
  DOM detection is heuristic and not yet live-verified; run
  `__zsMuseDiag()` in the tab console for a structure-only report if
  sending/reading fails.
- **Roblox Studio** is an optional MCP target next to the default
  Kendali OS target (v4.5.0 standalone; VS Code is optional too). `setup-config.ps1` detects
  `%LOCALAPPDATA%\Roblox\Versions\version-*\StudioMCP.exe` and writes the
  `roblox` entry to `config.json`; in Studio enable
  **Assistant > Manage MCP Servers > Enable Studio as MCP server** and
  open a place, then select the Roblox Studio target in the bar.
  Note: `start.bat` prefers `bridge.exe` when present; the patched
  `bridge.py` (Roblox status probe + security patches) only runs when
  `bridge.exe` is absent/renamed and Python 3 is installed.
- Indonesian install guide: see `PANDUAN-IMI.md`.

## v4.4.0 — OpenClaw-level local OS control via tab (2026-12-15)

Fully local, no relay/daemon/Cloudflare/Tailscale: tab muse.ai/meta.ai +
NexusAgent extension + `bridge.py` on 127.0.0.1. Auto-start on empty chat,
MV3 reconnect hardening, and a new stdlib-only `os_mcp.py` server (18
`os_*` tools: system/processes/apps/clipboard/screenshot/files/shell/
input) gated by tiered approval in the bridge (`os_policy.py`), a
hash-chained audit log, opt-in screenshot/input (default off), and a
Pause kill switch in the popup. Destructive/sensitive actions are never
auto-approved. See `ARSITEKTUR-OPENCLAW-LEVEL.md` and `PANDUAN-IMI.md`.

## v4.5.0 — standalone, no VS Code dependency (2026-12-15)

VS Code is no longer a requirement, the default target, or the UI centre.
Default config is only `os` (18 `os_*` tools) + `memory` (+ `roblox` when
Studio is detected); the bar target defaults to **Kendali OS** and
auto-start waits only for bridge + OS. `vscode_mcp.py` moved to
`optional/` and registers only via the popup Advanced toggle
"VS Code (opsional)" or `setup-config.ps1 -EnableVsCode`. Existing
configs that already contain a `vscode` entry keep working untouched;
custom entries are never removed by the toggle. Approval tiers, audit
log, and Pause from v4.4.0 are unchanged. Standalone proof:
`python3 tests/test-standalone.py`.
