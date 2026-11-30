#!/usr/bin/env python3
"""NexusAgent memory MCP server (stdio, newline-delimited JSON-RPC, no dependencies).

Gives the agent memory that survives chat resets and small context windows:
  - SQLite FTS5 (BM25) index for retrieval
  - human-readable Markdown mirrors: MEMORY.md and notes/YYYY-MM-DD.md
  - a per-project PLAN.md the agent can re-read after a reset
"""

import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "nexus-memory", "version": "1.0.0"}

if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parent
MEMORY_DIR = Path(os.environ.get("NEXUS_MEMORY_DIR") or (ROOT / "memory")).expanduser()
DB_PATH = MEMORY_DIR / "memory.db"
LONG_PATH = MEMORY_DIR / "MEMORY.md"
NOTES_DIR = MEMORY_DIR / "notes"
PLANS_DIR = MEMORY_DIR / "plans"

MAX_TEXT = 8000
MAX_PLAN = 20000
MAX_RESULTS = 20
SNIPPET = 600

_state = {"conn": None, "fts": False}


def db() -> sqlite3.Connection:
    if _state["conn"] is None:
        for folder in (MEMORY_DIR, NOTES_DIR, PLANS_DIR):
            folder.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(DB_PATH))
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE IF NOT EXISTS memories ("
            "id INTEGER PRIMARY KEY, ts REAL NOT NULL, kind TEXT NOT NULL, "
            "project TEXT NOT NULL DEFAULT '', text TEXT NOT NULL)"
        )
        try:
            conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5("
                "text, content='memories', content_rowid='id')"
            )
            _state["fts"] = True
        except sqlite3.OperationalError:
            _state["fts"] = False
        conn.commit()
        _state["conn"] = conn
    return _state["conn"]


def _project(value) -> str:
    if not value:
        return ""
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(value).strip())[:64].strip("-.")


def _limit(value, default: int) -> int:
    try:
        return max(1, min(int(value), MAX_RESULTS))
    except (TypeError, ValueError):
        return default


def _fts_query(query: str) -> str:
    tokens = re.findall(r"\w+", query, flags=re.UNICODE)[:12]
    return " OR ".join(f'"{t}"*' if len(t) >= 3 else f'"{t}"' for t in tokens)


def _fmt(row) -> str:
    when = datetime.fromtimestamp(row["ts"]).strftime("%Y-%m-%d %H:%M")
    tag = row["kind"] + (f"/{row['project']}" if row["project"] else "")
    text = row["text"]
    if len(text) > SNIPPET:
        text = text[:SNIPPET] + "…"
    return f"#{row['id']} {when} [{tag}] {text}"


def memory_save(args: dict) -> str:
    text = str(args.get("text", "")).strip()
    if not text:
        raise ValueError("text is required")
    if len(text) > MAX_TEXT:
        raise ValueError(f"text too long (max {MAX_TEXT} chars); summarise it first")
    kind = args.get("kind", "note")
    if kind not in ("note", "long"):
        raise ValueError("kind must be 'note' (daily) or 'long' (durable)")
    project = _project(args.get("project"))
    now = time.time()
    conn = db()
    cursor = conn.execute(
        "INSERT INTO memories (ts, kind, project, text) VALUES (?, ?, ?, ?)",
        (now, kind, project, text),
    )
    row_id = cursor.lastrowid
    if _state["fts"]:
        conn.execute("INSERT INTO memories_fts (rowid, text) VALUES (?, ?)", (row_id, text))
    conn.commit()
    moment = datetime.fromtimestamp(now)
    path = LONG_PATH if kind == "long" else NOTES_DIR / (moment.strftime("%Y-%m-%d") + ".md")
    tag = f" [{project}]" if project else ""
    body = text.replace("\n", "\n  ")
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(f"- ({moment.strftime('%Y-%m-%d %H:%M')}){tag} {body}\n")
    return f"Saved memory #{row_id} ({kind})."


def memory_search(args: dict) -> str:
    query = str(args.get("query", "")).strip()
    if not query:
        raise ValueError("query is required")
    limit = _limit(args.get("limit"), 8)
    project = _project(args.get("project"))
    conn = db()
    rows = []
    if _state["fts"]:
        match = _fts_query(query)
        if match:
            sql = (
                "SELECT m.* FROM memories_fts JOIN memories m ON m.id = memories_fts.rowid "
                "WHERE memories_fts MATCH ?"
            )
            params = [match]
            if project:
                sql += " AND m.project = ?"
                params.append(project)
            sql += " ORDER BY bm25(memories_fts) LIMIT ?"
            params.append(limit)
            rows = conn.execute(sql, params).fetchall()
    else:
        tokens = re.findall(r"\w+", query, flags=re.UNICODE)[:8]
        if tokens:
            sql = "SELECT * FROM memories WHERE (" + " OR ".join("text LIKE ?" for _ in tokens) + ")"
            params = [f"%{t}%" for t in tokens]
            if project:
                sql += " AND project = ?"
                params.append(project)
            sql += " ORDER BY ts DESC LIMIT ?"
            params.append(limit)
            rows = conn.execute(sql, params).fetchall()
    return "\n".join(_fmt(r) for r in rows) if rows else "No matching memories."


def memory_recent(args: dict) -> str:
    limit = _limit(args.get("limit"), 10)
    project = _project(args.get("project"))
    sql, params = "SELECT * FROM memories", []
    if project:
        sql += " WHERE project = ?"
        params.append(project)
    sql += " ORDER BY ts DESC LIMIT ?"
    params.append(limit)
    rows = db().execute(sql, params).fetchall()
    return "\n".join(_fmt(r) for r in rows) if rows else "No memories yet."


def memory_forget(args: dict) -> str:
    try:
        row_id = int(args.get("id"))
    except (TypeError, ValueError):
        raise ValueError("id must be an integer")
    conn = db()
    row = conn.execute("SELECT text FROM memories WHERE id = ?", (row_id,)).fetchone()
    if not row:
        raise ValueError(f"No memory with id {row_id}")
    if _state["fts"]:
        conn.execute(
            "INSERT INTO memories_fts (memories_fts, rowid, text) VALUES ('delete', ?, ?)",
            (row_id, row["text"]),
        )
    conn.execute("DELETE FROM memories WHERE id = ?", (row_id,))
    conn.commit()
    return f"Forgot memory #{row_id} (Markdown mirror files are not rewritten)."


def _plan_path(project) -> Path:
    db()  # make sure folders exist
    return PLANS_DIR / f"{_project(project) or 'default'}.md"


def plan_get(args: dict) -> str:
    path = _plan_path(args.get("project"))
    if not path.exists():
        return "(no plan yet)"
    return path.read_text(encoding="utf-8")


def plan_set(args: dict) -> str:
    content = str(args.get("content", ""))
    if not content.strip():
        raise ValueError("content is required")
    if len(content) > MAX_PLAN:
        raise ValueError(f"plan too long (max {MAX_PLAN} chars)")
    path = _plan_path(args.get("project"))
    temp = path.with_suffix(".md.tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)
    return f"Plan saved ({len(content)} chars)."


TOOLS = {
    "memory_save": (
        memory_save,
        "Save a fact, decision or lesson to long-term memory. kind='long' for durable "
        "knowledge (MEMORY.md), 'note' for today's log. Keep entries short and specific.",
        {"text": {"type": "string"}, "kind": {"type": "string", "enum": ["note", "long"]},
         "project": {"type": "string"}},
        ["text"],
    ),
    "memory_search": (
        memory_search,
        "Search memory (BM25). Use this BEFORE re-reading files or asking the user again.",
        {"query": {"type": "string"}, "project": {"type": "string"}, "limit": {"type": "integer"}},
        ["query"],
    ),
    "memory_recent": (
        memory_recent,
        "List the most recent memories. Call this at the start of a fresh chat.",
        {"limit": {"type": "integer"}, "project": {"type": "string"}},
        [],
    ),
    "memory_forget": (
        memory_forget,
        "Delete a memory by id (from memory_search / memory_recent).",
        {"id": {"type": "integer"}},
        ["id"],
    ),
    "plan_get": (
        plan_get,
        "Read the current task plan. Call at the start of every fresh chat to resume work.",
        {"project": {"type": "string"}},
        [],
    ),
    "plan_set": (
        plan_set,
        "Overwrite the task plan: goal, done steps, next step, key file paths. "
        "Update it after each milestone so a new chat can continue seamlessly.",
        {"content": {"type": "string"}, "project": {"type": "string"}},
        ["content"],
    ),
}


def _tool_list() -> list:
    return [
        {
            "name": name,
            "description": description,
            "inputSchema": {"type": "object", "properties": props, "required": required},
        }
        for name, (_, description, props, required) in TOOLS.items()
    ]


def _ok(msg_id, result):
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _err(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def handle(msg: dict):
    method, msg_id = msg.get("method"), msg.get("id")
    params = msg.get("params") or {}
    if msg_id is None:
        return None  # notifications get no reply
    if method == "initialize":
        return _ok(msg_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        })
    if method == "ping":
        return _ok(msg_id, {})
    if method == "tools/list":
        return _ok(msg_id, {"tools": _tool_list()})
    if method == "tools/call":
        entry = TOOLS.get(params.get("name"))
        if not entry:
            return _err(msg_id, -32602, f"Unknown tool: {params.get('name')}")
        try:
            text = entry[0](params.get("arguments") or {})
            return _ok(msg_id, {"content": [{"type": "text", "text": text}]})
        except (ValueError, sqlite3.Error, OSError) as error:
            return _ok(msg_id, {"content": [{"type": "text", "text": str(error)}], "isError": True})
    return _err(msg_id, -32601, f"Method not found: {method}")


def main() -> None:
    try:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    except Exception:
        pass
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(msg, dict):
            continue
        reply = handle(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False, separators=(",", ":")) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
