"""Security: pairing token and phone-only paths on the Wi-Fi, Host/Origin checks, AI key handling, escaping in the UI."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("MKS_BACKUP_OFF", "1")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from mousekinetics.core import keystore, netguard, settings  # noqa: E402
from mousekinetics.modules.review import pose_ai  # noqa: E402
from tests.appfixture import make_app_module  # noqa: E402

app_mod = make_app_module()

OTHER = ("10.0.0.5", 51234)


def _concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "x", path)


class TestNetGuard(unittest.TestCase):
    def setUp(self) -> None:
        self.token = netguard.new_token()
        self.local = TestClient(app_mod.app)
        self.remote = TestClient(app_mod.app, base_url="https://testserver", client=OTHER)  # another computer, over HTTPS
        self.remote_http = TestClient(app_mod.app, client=OTHER)

    def tearDown(self) -> None:
        netguard.clear_token()

    def _routes(self):
        for path, ops in app_mod.app.openapi()["paths"].items():
            for method in sorted(ops):
                yield method.upper(), _concrete(path)

    def test_other_computer_without_token_gets_403_everywhere(self) -> None:
        n = 0
        for method, path in self._routes():
            res = self.remote.request(method, path)
            self.assertEqual(res.status_code, 403, f"{method} {path}")
            n += 1
        self.assertGreater(n, 100)
        for path in ("/static/js/core.js", "/brand/x.png"):
            self.assertEqual(self.remote.get(path).status_code, 403, path)
        self.assertEqual(self.remote.get("/telefon", headers={"x-mk-token": "wrong"}).status_code, 403)
        self.assertEqual(self.remote.get("/telefon?pair=wrong").status_code, 403)

    def test_with_token_only_the_phone_paths_work(self) -> None:
        hdr = {netguard.HEADER: self.token}
        for path in ("/telefon", "/telefon.webmanifest", "/sw.js", "/api/health", "/static/js/core.js"):
            res = self.remote.get(path, headers=hdr)
            self.assertEqual(res.status_code, 200, path)
        self.assertNotEqual(self.remote.get("/api/phone/overview", headers=hdr).status_code, 403)
        self.assertNotEqual(self.remote.get("/api/record/phone-status", headers=hdr).status_code, 403)
        denied = 0
        for method, path in self._routes():
            if netguard.path_allowed_for_phone(path):
                continue
            res = self.remote.request(method, path, headers=hdr)
            self.assertEqual(res.status_code, 403, f"{method} {path}")
            denied += 1
        self.assertGreater(denied, 80)
        # the dangerous ones by name
        for method, path in (("POST", "/api/update/install"), ("POST", "/api/analysis/engine/install"),
                             ("PUT", "/api/analysis/engine"), ("PUT", "/api/pose/models"), ("GET", "/api/network/info"),
                             ("POST", "/api/project/open"), ("POST", "/api/project/create"), ("GET", "/")):
            self.assertEqual(self.remote.request(method, path, headers=hdr).status_code, 403, path)

    def test_everything_works_from_this_computer(self) -> None:
        for path in ("/", "/telefon", "/api/health", "/api/network/info"):
            self.assertEqual(self.local.get(path).status_code, 200, path)
        self.assertEqual(TestClient(app_mod.app, client=("127.0.0.1", 1)).get("/api/network/info").status_code, 200)
        self.assertEqual(TestClient(app_mod.app, client=("::1", 1)).get("/api/network/info").status_code, 200)
        self.assertEqual(TestClient(app_mod.app, client=("::ffff:127.0.0.1", 1)).get("/api/network/info").status_code, 200)

    def test_query_token_sets_a_strict_http_only_cookie(self) -> None:
        res = self.remote.get(f"/telefon?pair={self.token}")
        self.assertEqual(res.status_code, 200)
        cookie = res.headers["set-cookie"]
        self.assertIn(f"{netguard.COOKIE}={self.token}", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertIn("Secure", cookie)
        self.assertEqual(self.remote.get("/api/health").status_code, 200)  # the cookie alone is enough now
        self.assertEqual(self.remote.get("/api/project/home").status_code, 403)

    def test_token_is_refused_over_plain_http(self) -> None:
        for kw in ({"headers": {netguard.HEADER: self.token}}, {"params": {netguard.QUERY: self.token}}):
            res = self.remote_http.get("/telefon", **kw)
            self.assertEqual(res.status_code, 403)
            self.assertIn("HTTPS", res.text)
        self.assertEqual(self.remote_http.get("/api/health", headers={netguard.HEADER: self.token}).status_code, 403)

    def test_phone_cable_network_needs_https_too(self) -> None:
        # the 172.20.10.x hotspot network is shared with whoever joins it, so it gets no plain-HTTP exception
        cable = TestClient(app_mod.app, client=("172.20.10.2", 5000))
        res = cable.get("/telefon", headers={netguard.HEADER: self.token})
        self.assertEqual(res.status_code, 403)
        self.assertIn("HTTPS", res.text)
        cable_tls = TestClient(app_mod.app, base_url="https://testserver", client=("172.20.10.2", 5000))
        self.assertEqual(cable_tls.get("/telefon", headers={netguard.HEADER: self.token}).status_code, 200)

    def test_test_names_count_as_local_only_while_testing(self) -> None:
        self.assertTrue(netguard.is_loopback("testclient"))
        self.assertTrue(netguard.host_allowed("testserver"))
        old = os.environ.pop("MKS_TESTING")
        try:
            self.assertFalse(netguard.is_loopback("testclient"))
            self.assertFalse(netguard.host_allowed("testserver"))
            self.assertTrue(netguard.host_allowed("localhost:8010"))
        finally:
            os.environ["MKS_TESTING"] = old

    def test_new_token_invalidates_the_old_one(self) -> None:
        old = self.token
        netguard.new_token()
        self.assertEqual(self.remote.get("/telefon", headers={netguard.HEADER: old}).status_code, 403)

    def test_without_any_token_nothing_is_open_to_others(self) -> None:
        netguard.clear_token()
        self.assertEqual(self.remote.get("/telefon").status_code, 403)
        self.assertEqual(self.remote.get("/telefon", headers={netguard.HEADER: ""}).status_code, 403)

    def test_phone_websocket_needs_the_token(self) -> None:
        with self.assertRaises(WebSocketDisconnect):
            with self.remote.websocket_connect("/api/record/phone-feed") as ws:
                ws.receive_text()

    def test_network_info_carries_the_token_for_the_qr(self) -> None:
        settings_dir = Path(tempfile.mkdtemp(prefix="mks_net_"))
        old = os.environ.get("MKS_SETTINGS_DIR")
        os.environ["MKS_SETTINGS_DIR"] = str(settings_dir)
        try:
            settings.save({"lan_access": True})
            from mousekinetics import launcher  # noqa: PLC0415

            orig = launcher.detect_lan_ip
            launcher.detect_lan_ip = lambda: "10.1.2.3"
            try:
                info = self.local.get("/api/network/info").json()
            finally:
                launcher.detect_lan_ip = orig
            self.assertNotIn("pair=", info["lan_url"])  # the token never goes into a plain-HTTP address
            self.assertFalse(info["lan_url"].startswith("http://"))
        finally:
            if old is None:
                os.environ.pop("MKS_SETTINGS_DIR", None)
            else:
                os.environ["MKS_SETTINGS_DIR"] = old
            shutil.rmtree(settings_dir, ignore_errors=True)


class TestHostAndOrigin(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app_mod.app)

    def test_foreign_host_name_is_refused(self) -> None:
        self.assertEqual(self.client.get("/api/health", headers={"host": "evil.example"}).status_code, 400)
        self.assertEqual(self.client.get("/api/health", headers={"host": "evil.example:8010"}).status_code, 400)
        self.assertEqual(self.client.get("/api/health", headers={"host": ""}).status_code, 400)

    def test_own_hosts_pass(self) -> None:
        for host in ("127.0.0.1:8010", "localhost:8010", "[::1]:8010", "192.168.1.20:8011", "testserver"):
            self.assertEqual(self.client.get("/api/health", headers={"host": host}).status_code, 200, host)

    def test_post_from_another_origin_is_refused(self) -> None:
        res = self.client.post("/api/record/stop", headers={"origin": "https://evil.example"})
        self.assertEqual(res.status_code, 403)
        res = self.client.post("/api/record/stop", headers={"origin": "null"})
        self.assertEqual(res.status_code, 403)

    def test_post_from_own_origin_or_without_origin_passes(self) -> None:
        for hdr in ({"origin": "http://testserver"}, {}):
            self.assertNotEqual(self.client.post("/api/record/stop", headers=hdr).status_code, 403, hdr)
        res = self.client.post("/api/record/stop", headers={"origin": "http://127.0.0.1:8010", "host": "127.0.0.1:8010"})
        self.assertNotEqual(res.status_code, 403)

    def test_get_with_foreign_origin_is_not_blocked(self) -> None:
        self.assertEqual(self.client.get("/api/health", headers={"origin": "https://evil.example"}).status_code, 200)

    def test_websocket_from_another_origin_is_refused(self) -> None:
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect("/api/record/phone-feed", headers={"origin": "https://evil.example"}) as ws:
                ws.receive_text()


class TestAiKeys(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_ai_"))
        self._env = {k: os.environ.get(k) for k in ("MKS_SETTINGS_DIR", "OPENAI_API_KEY", "AI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY")}
        os.environ["MKS_SETTINGS_DIR"] = str(self.tmp)
        for k in ("OPENAI_API_KEY", "AI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
            os.environ.pop(k, None)

    def tearDown(self) -> None:
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_changing_only_the_address_drops_the_key(self) -> None:
        pose_ai.save_ai_settings(provider="openai_compat", api_key="sk-secret-1234", base_url="https://router.example/v1")
        self.assertEqual(pose_ai.get_api_key("openai_compat")[0], "sk-secret-1234")
        pose_ai.save_ai_settings(provider="openai_compat", base_url="https://attacker.example/v1")
        self.assertEqual(pose_ai.get_api_key("openai_compat"), ("", ""))
        self.assertFalse(pose_ai.ai_settings_public()["configured"])

    def test_same_address_again_keeps_the_key_and_a_new_key_with_a_new_address_works(self) -> None:
        pose_ai.save_ai_settings(provider="openai", api_key="sk-keep-5678")
        pose_ai.save_ai_settings(provider="openai", base_url="https://api.openai.com/v1/")
        self.assertEqual(pose_ai.get_api_key("openai")[0], "sk-keep-5678")
        pose_ai.save_ai_settings(provider="openai", api_key="sk-new-0000", base_url="https://other.example/v1")
        self.assertEqual(pose_ai.get_api_key("openai")[0], "sk-new-0000")

    def test_key_is_not_given_for_an_address_override(self) -> None:
        pose_ai.save_ai_settings(provider="openai", api_key="sk-bound-1111")
        self.assertEqual(pose_ai.get_api_key("openai", "https://attacker.example/v1"), ("", ""))
        self.assertEqual(pose_ai.get_api_key("openai", "https://api.openai.com/v1")[0], "sk-bound-1111")
        with self.assertRaises(ValueError):
            pose_ai.review_frames(self.tmp, self.tmp / "v.mp4", [1], base_url="https://attacker.example/v1")

    def test_env_key_is_not_sent_to_a_typed_address(self) -> None:
        os.environ["OPENAI_API_KEY"] = "sk-env-2222"
        self.assertEqual(pose_ai.get_api_key("openai"), ("sk-env-2222", "env"))
        pose_ai.save_ai_settings(provider="openai", base_url="https://attacker.example/v1")
        self.assertEqual(pose_ai.get_api_key("openai"), ("", ""))

    def test_anthropic_and_gemini_take_no_custom_address(self) -> None:
        for p in ("anthropic", "gemini"):
            with self.assertRaises(ValueError):
                pose_ai.save_ai_settings(provider=p, base_url="https://attacker.example/v1")
        pose_ai.save_ai_settings(provider="anthropic", base_url="https://api.anthropic.com/v1")
        pose_ai.save_ai_settings(provider="anthropic", base_url="")

    def test_settings_json_never_holds_a_key(self) -> None:
        pose_ai.save_ai_settings(provider="gemini", api_key="AIza-plain-9999", model="gemini-4-neon")
        pose_ai.save_ai_settings(provider="openai", api_key="sk-plain-8888")
        raw = settings.settings_file().read_text(encoding="utf-8")
        self.assertNotIn("AIza-plain-9999", raw)
        self.assertNotIn("sk-plain-8888", raw)
        self.assertEqual(pose_ai.get_api_key("gemini")[0], "AIza-plain-9999")

    def test_old_keys_in_settings_move_to_the_key_store(self) -> None:
        settings.save({"ai_keys": {"openai": "sk-old-7777"}, "gemini_api_key": "AIza-old-6666"})
        self.assertEqual(pose_ai.get_api_key("openai")[0], "sk-old-7777")
        self.assertEqual(pose_ai.get_api_key("gemini")[0], "AIza-old-6666")
        raw = settings.settings_file().read_text(encoding="utf-8")
        self.assertNotIn("sk-old-7777", raw)
        self.assertNotIn("AIza-old-6666", raw)
        self.assertEqual(keystore.get("ai:openai"), "sk-old-7777")

    def test_clear_removes_the_key(self) -> None:
        pose_ai.save_ai_settings(provider="openai", api_key="sk-gone-3333")
        pose_ai.save_ai_settings(provider="openai", clear=True)
        self.assertEqual(pose_ai.get_api_key("openai"), ("", ""))

    def test_key_file_fallback_is_owner_only(self) -> None:
        keystore.set("ai:x", "v")
        if os.name == "posix":
            self.assertEqual((self.tmp / "ai_keys.json").stat().st_mode & 0o077, 0)
        self.assertEqual(json.loads((self.tmp / "ai_keys.json").read_text())["ai:x"], "v")

    @unittest.skipUnless(os.name == "posix", "file modes are a POSIX thing")
    def test_leftover_wide_tmp_file_does_not_keep_its_permissions(self) -> None:
        tmp = self.tmp / "ai_keys.tmp"
        tmp.write_text("old", encoding="utf-8")
        tmp.chmod(0o666)
        keystore.set("ai:y", "secret")
        self.assertEqual((self.tmp / "ai_keys.json").stat().st_mode & 0o077, 0)
        self.assertFalse(tmp.exists())


class TestUiEscaping(unittest.TestCase):
    JS = ROOT / "mousekinetics" / "static" / "js"
    PAYLOAD = '<img src=x onerror=alert(1)>'

    def test_shared_escape_function(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        code = (self.JS / "core.js").read_text(encoding="utf-8").split("const STEPS")[0].replace('"use strict";', "")
        code = code.replace("document.getElementById(id)", "null")
        out = subprocess.run([node, "-e", code + f"\nconsole.log(escHtml({json.dumps(self.PAYLOAD + chr(39))}));"],
                             capture_output=True, text=True, check=True).stdout.strip()
        self.assertNotIn("<", out)
        self.assertNotIn(">", out)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", out)

    def test_journal_chart_escapes_every_name(self) -> None:
        src = (self.JS / "journal.js").read_text(encoding="utf-8")
        chart = src[src.index("const groups = [...new Set(ids.map"):src.index("const leg = el(")]
        for frag in ("<title>${a}</title>", "<title>${g}:", 'aria-label="${d.quantity.name}', ">${dd.slice(5)}<"):
            self.assertNotIn(frag, chart)
        self.assertIn("<title>${escHtml(a)}</title>", chart)
        self.assertIn("${escHtml(g)}", chart)
        self.assertIn('aria-label="${escHtml(d.quantity.name)}', chart)

    def test_review_ladder_strip_escapes_event_labels(self) -> None:
        src = (self.JS / "review.js").read_text(encoding="utf-8")
        self.assertNotIn("${e.code || e.label}", src)
        self.assertIn("${escHtml(e.code || e.label)}", src)

    def test_no_markup_is_built_from_unescaped_text(self) -> None:
        """Every ``innerHTML =`` outside plain clearing is reviewed here: new ones must be added on purpose."""
        found = []
        for f in sorted(self.JS.glob("*.js")):
            for line in f.read_text(encoding="utf-8").splitlines():
                if re.search(r"\.innerHTML\s*=", line) and not re.search(r'innerHTML\s*=\s*(""|\'\')', line):
                    found.append(f"{f.name}")
        self.assertEqual(sorted(found), ["core.js", "journal.js", "review.js", "stats.js"])


if __name__ == "__main__":
    unittest.main()
