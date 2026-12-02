import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent / "memory_mcp.py"


class Client:
    def __init__(self, memory_dir: str) -> None:
        env = dict(os.environ, NEXUS_MEMORY_DIR=memory_dir, PYTHONIOENCODING="utf-8")
        self.proc = subprocess.Popen(
            [sys.executable, str(SERVER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            env=env, text=True, encoding="utf-8",
        )
        self.n = 0

    def call(self, method, params=None):
        self.n += 1
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method,
                                          "params": params or {}}) + "\n")
        self.proc.stdin.flush()
        return json.loads(self.proc.stdout.readline())

    def tool(self, name, **arguments):
        return self.call("tools/call", {"name": name, "arguments": arguments})["result"]

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=5)


class MemoryServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.client = Client(self.tmp.name)

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def text(self, result):
        return result["content"][0]["text"]

    def test_initialize_and_tools(self):
        self.assertEqual(self.client.call("initialize")["result"]["serverInfo"]["name"], "nexus-memory")
        names = {t["name"] for t in self.client.call("tools/list")["result"]["tools"]}
        self.assertTrue({"memory_save", "memory_search", "plan_get", "plan_set"} <= names)

    def test_save_and_search(self):
        self.client.tool("memory_save", text="Bridge listens on port 17613", kind="long")
        self.client.tool("memory_save", text="Gunakan Python 3.11 untuk tes")
        found = self.text(self.client.tool("memory_search", query="port bridge"))
        self.assertIn("17613", found)
        self.assertIn("Python", self.text(self.client.tool("memory_search", query="python")))
        self.assertIn("No matching", self.text(self.client.tool("memory_search", query="zzzzzz")))

    def test_search_survives_special_characters(self):
        self.client.tool("memory_save", text="rule: never run rm -rf")
        result = self.client.tool("memory_search", query='rm -rf "; DROP TABLE (x)')
        self.assertFalse(result.get("isError"))

    def test_forget(self):
        self.client.tool("memory_save", text="temporary secret fact")
        self.client.tool("memory_forget", id=1)
        self.assertIn("No matching", self.text(self.client.tool("memory_search", query="temporary")))

    def test_plan_roundtrip(self):
        self.assertIn("no plan", self.text(self.client.tool("plan_get")))
        self.client.tool("plan_set", content="# Goal\n- step 1", project="demo")
        self.assertIn("step 1", self.text(self.client.tool("plan_get", project="demo")))

    def test_validation_errors(self):
        self.assertTrue(self.client.tool("memory_save", text="")["isError"])
        self.assertTrue(self.client.tool("memory_save", text="x", kind="bogus")["isError"])


if __name__ == "__main__":
    unittest.main()
