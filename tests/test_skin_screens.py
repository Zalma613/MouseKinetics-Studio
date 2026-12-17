"""Every skin x theme x accent still draws the main pages (needs node and the playwright package; skipped without them)."""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _playwright_path() -> str:
    node = shutil.which("node")
    if not node:
        return ""
    probe = subprocess.run([node, "-e", "console.log(require.resolve('playwright'))"], capture_output=True, text=True,
                           env={**os.environ, "NODE_PATH": _node_root(node)}, check=False)
    return _node_root(node) if probe.returncode == 0 else ""


def _node_root(node: str) -> str:
    npm = shutil.which("npm")
    if not npm:
        return os.environ.get("NODE_PATH", "")
    r = subprocess.run([npm, "root", "-g"], capture_output=True, text=True, check=False)
    return r.stdout.strip() or os.environ.get("NODE_PATH", "")


class TestSkinScreens(unittest.TestCase):
    def test_all_skins_draw(self) -> None:
        node_path = _playwright_path()
        if not node_path:
            self.skipTest("node with playwright is not installed")
        import uvicorn
        os.environ["MKS_BACKUP_OFF"] = "1"
        from tests.appfixture import make_app_module
        app = make_app_module().app
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
        t = threading.Thread(target=server.run, daemon=True)
        t.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                threading.Event().wait(0.1)
            port = server.servers[0].sockets[0].getsockname()[1]
            r = subprocess.run(["node", str(ROOT / "tools" / "skin_screens.js"), f"http://127.0.0.1:{port}"],
                               capture_output=True, text=True, timeout=600, check=False,
                               env={**os.environ, "NODE_PATH": node_path})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        finally:
            server.should_exit = True
            t.join(timeout=10)


if __name__ == "__main__":
    unittest.main()
