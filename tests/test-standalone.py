#!/usr/bin/env python3
"""Test v4.5.0 standalone: bridge penuh TANPA VS Code.

Mode default hanya os + memory. VS Code opsional murni: config lama yang
sudah punya entry vscode tidak dihapus, toggle popup menambah/mencabut
entry milik kita, entry custom user tidak pernah dihapus diam-diam.

Jalankan: python3 tests/test-standalone.py   (dari folder package)
Tidak butuh websockets/aiohttp: bridge diimpor langsung, websocket palsu.
"""

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PACKAGE_DIR))

import bridge as bridge_mod  # noqa: E402


class FakeWebSocket:
    """Socket palsu: menangkap frame JSON yang bridge kirim."""

    def __init__(self):
        self.sent = []
        self.remote_address = ("127.0.0.1", 0)
        self.request = None

    async def send(self, payload):
        self.sent.append(json.loads(payload))

    async def close(self, code=1000, reason=""):
        pass

    def by_type(self, kind):
        return [m for m in self.sent if m.get("type") == kind]

    def last(self, kind):
        rows = self.by_type(kind)
        return rows[-1] if rows else None


class StandaloneBridgeTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "logs").mkdir()
        self.docs = self.root / "Documents"
        self.docs.mkdir()
        self._saved = {
            name: getattr(bridge_mod, name)
            for name in ("ROOT", "CONFIG_PATH", "AUDIT_PATH", "LOG_PATH")
        }
        bridge_mod.ROOT = self.root
        bridge_mod.CONFIG_PATH = self.root / "config.json"
        bridge_mod.AUDIT_PATH = self.root / "logs" / "audit.jsonl"
        bridge_mod.LOG_PATH = self.root / "logs" / "bridge_debug.log"
        self.bridge = bridge_mod.Bridge()
        self.ws = FakeWebSocket()
        self.bridge.clients.add(self.ws)

    async def asyncTearDown(self):
        await self.bridge.stop_servers()
        for name, value in self._saved.items():
            setattr(bridge_mod, name, value)
        self.tmp.cleanup()

    def write_config(self, servers):
        doc = {
            "mcpServers": servers,
            "osControl": {
                "enabled": True,
                "roots": [str(self.docs)],
                "shellAllow": ["git status"],
                "appAllow": ["notepad"],
                "screenshot": False,
                "input": False,
                "approvalTimeoutSec": 30,
                "alwaysAllow": [],
            },
        }
        bridge_mod.CONFIG_PATH.write_text(json.dumps(doc), encoding="utf-8")
        return doc

    def standalone_servers(self):
        py = sys.executable
        return {
            "os": {"command": py, "args": [str(PACKAGE_DIR / "os_mcp.py")], "env": {}},
            "memory": {"command": py, "args": [str(PACKAGE_DIR / "memory_mcp.py")], "env": {}},
        }

    async def call(self, request):
        await self.bridge._handle_request(self.ws, request)

    async def test_standalone_os_memory_tanpa_vscode(self):
        self.write_config(self.standalone_servers())
        await self.bridge.start_servers()
        status = {s["id"]: s for s in self.bridge._server_status()}
        self.assertNotIn("vscode", status, "mode standalone tanpa server vscode")
        self.assertTrue(status["os"]["alive"], "os hidup tanpa VS Code")
        self.assertEqual(status["os"]["tools"], 18, "18 tool os_* tersedia")
        self.assertTrue(status["memory"]["alive"], "memory hidup tanpa VS Code")
        summary = self.bridge._os_summary()
        self.assertTrue(summary["enabled"])
        self.assertEqual(summary["tools"], 18)

        # Tool tier-0 jalan langsung, tanpa approval, tanpa VS Code.
        await self.call({"type": "call_tool", "id": 1, "name": "os_system_info",
                         "arguments": {}, "server": "os"})
        result = self.ws.last("tool_result")
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.ws.by_type("approval_request"), [])

    async def test_approval_dan_pause_tanpa_vscode(self):
        self.write_config(self.standalone_servers())
        await self.bridge.start_servers()

        # Shell di luar allowlist -> kartu approval; Tolak -> tidak jalan.
        task = asyncio.create_task(self.call({
            "type": "call_tool", "id": 2, "name": "os_shell",
            "arguments": {"argv": ["git", "push", "origin", "main"]},
            "server": "os",
        }))
        for _ in range(100):
            if self.ws.by_type("approval_request"):
                break
            await asyncio.sleep(0.05)
        req = self.ws.last("approval_request")
        self.assertIsNotNone(req, "approval card muncul untuk shell tier-2")
        await self.call({"type": "approval_decision", "id": 3,
                         "approval_id": req["approval"]["id"], "decision": "deny"})
        await task
        result = self.ws.last("tool_result")
        self.assertFalse(result["ok"], "shell ditolak user tidak dijalankan")

        # Pause kill switch: tool os ditolak seketika.
        await self.call({"type": "set_os_paused", "id": 4, "paused": True})
        await self.call({"type": "call_tool", "id": 5, "name": "os_system_info",
                         "arguments": {}, "server": "os"})
        result = self.ws.last("tool_result")
        self.assertFalse(result["ok"], "Pause menolak tool os")
        await self.call({"type": "set_os_paused", "id": 6, "paused": False})

    async def test_config_lama_vscode_tetap_dan_toggle(self):
        servers = self.standalone_servers()
        servers["vscode"] = {
            "command": sys.executable,
            "args": [str(PACKAGE_DIR / "optional" / "vscode_mcp.py")],
            "env": {},
        }
        self.write_config(servers)
        await self.bridge.start_servers()
        self.assertIn("vscode", self.bridge.servers,
                      "config lama dengan vscode tetap jalan (kompatibilitas)")

        # Toggle off: entry milik kita dicabut, os tetap hidup.
        await self.call({"type": "toggle_vscode_server", "id": 7, "enabled": False})
        changed = self.ws.last("server_changed")
        self.assertTrue(changed["ok"], changed)
        doc = json.loads(bridge_mod.CONFIG_PATH.read_text(encoding="utf-8"))
        self.assertNotIn("vscode", doc["mcpServers"])
        self.assertIn("os", doc["mcpServers"])
        self.assertTrue(self.bridge.servers["os"].alive)

        # Toggle on: entry disusun bridge menunjuk optional/vscode_mcp.py.
        # File optional disalin ke root temp supaya path bridge-local ketemu.
        optional = self.root / "optional"
        optional.mkdir(exist_ok=True)
        (optional / "vscode_mcp.py").write_text(
            (PACKAGE_DIR / "optional" / "vscode_mcp.py").read_text(encoding="utf-8"),
            encoding="utf-8")
        await self.call({"type": "toggle_vscode_server", "id": 8, "enabled": True})
        changed = self.ws.last("server_changed")
        self.assertTrue(changed["ok"], changed)
        doc = json.loads(bridge_mod.CONFIG_PATH.read_text(encoding="utf-8"))
        self.assertIn("vscode", doc["mcpServers"])
        self.assertIn("vscode_mcp.py", " ".join(doc["mcpServers"]["vscode"]["args"]))

    async def test_toggle_tidak_menghapus_entry_custom(self):
        servers = self.standalone_servers()
        servers["vscode"] = {"command": "my-own-editor-mcp", "args": ["--serve"], "env": {}}
        self.write_config(servers)
        await self.bridge.start_servers()
        await self.call({"type": "toggle_vscode_server", "id": 9, "enabled": False})
        changed = self.ws.last("server_changed")
        self.assertFalse(changed["ok"], "entry custom tidak dihapus diam-diam")
        doc = json.loads(bridge_mod.CONFIG_PATH.read_text(encoding="utf-8"))
        self.assertEqual(doc["mcpServers"]["vscode"]["command"], "my-own-editor-mcp")


class SetupStandaloneTest(unittest.TestCase):
    def test_setup_tidak_mewajibkan_vscode(self):
        setup = (PACKAGE_DIR / "setup-config.ps1").read_text(encoding="utf-8")
        self.assertNotIn('Id = "vscode"; Name = "vscode_mcp"; Required = $true', setup)
        self.assertIn("EnableVsCode", setup, "VS Code opt-in eksplisit")
        self.assertIn('Id = "os"', setup)
        self.assertNotIn("Open a project in VS Code", setup,
                         "setup tidak menyuruh buka VS Code")

    def test_vscode_mcp_di_optional(self):
        self.assertTrue((PACKAGE_DIR / "optional" / "vscode_mcp.py").exists())
        self.assertFalse((PACKAGE_DIR / "vscode_mcp.py").exists(),
                         "vscode_mcp.py keluar dari paket utama")


if __name__ == "__main__":
    unittest.main(verbosity=2)
