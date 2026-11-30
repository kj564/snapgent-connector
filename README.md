<div align="center">

# NexusAgent

**Turn Meta AI into a fully autonomous VS Code agent**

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

1. Download the latest release
2. Run `start.bat` — starts the local bridge + MCP server
3. Load `snapgent-extension/` folder in Chrome/Edge (`chrome://extensions` → Developer mode → Load unpacked)
4. Open [meta.ai](https://www.meta.ai) in your browser
5. Pick a VS Code target in the NexusAgent bar
6. Start chatting — Meta AI now has full computer access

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
