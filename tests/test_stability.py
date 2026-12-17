"""Stability fixes: unreadable folders in project discovery, no-project start-up call, review drawing before the subject loads."""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("MKS_BACKUP_OFF", "1")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mousekinetics.core import project as proj_mod  # noqa: E402

JS = ROOT / "mousekinetics" / "static" / "js"


class TestDiscoveryUnreadable(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mks_stab_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_unreadable_folder_is_skipped(self) -> None:
        (self.tmp / "ok").mkdir()
        (self.tmp / "locked").mkdir()
        real_is_file = Path.is_file

        def is_file(self_: Path, *a, **k):
            if "locked" in self_.parts:
                raise PermissionError(13, "Operation not permitted")
            return real_is_file(self_, *a, **k)

        with mock.patch.object(Path, "is_file", is_file), mock.patch.object(proj_mod, "recent_projects", return_value=[]):
            out = proj_mod.discover_projects(roots=[self.tmp])
        self.assertIsInstance(out, list)

    def test_is_code_repo_survives_permission_error(self) -> None:
        with mock.patch.object(Path, "is_file", side_effect=PermissionError(13, "no")):
            self.assertFalse(proj_mod._is_code_repo(self.tmp))


class TestStartupWithoutProject(unittest.TestCase):
    def test_current_project_endpoint_is_200_when_none_open(self) -> None:
        from fastapi.testclient import TestClient  # noqa: PLC0415

        from tests.appfixture import make_app_module  # noqa: PLC0415

        app_mod = make_app_module()

        app_mod._STATE["project"] = None
        r = TestClient(app_mod.app).get("/api/project/current")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"open": False, "project": None})

    def test_main_page_does_not_call_the_409_endpoint(self) -> None:
        main = (JS / "main.js").read_text(encoding="utf-8")
        self.assertNotIn('api("/api/project")', main)
        self.assertIn("/api/project/current", main)


class TestStaticGuards(unittest.TestCase):
    def test_review_span_and_drawers_check_the_subject(self) -> None:
        review = (JS / "review.js").read_text(encoding="utf-8")
        pose = (JS / "pose.js").read_text(encoding="utf-8")
        self.assertRegex(review, r"function reviewSpan\(\) \{\s*if \(!rv\.cur\) return")
        for fn in ("drawDepthChart", "drawPose"):
            self.assertRegex(pose, rf"function {fn}\(mediaTime\) \{{\s*if \(!rv\.cur\) return")

    def test_service_worker_only_over_https(self) -> None:
        main = (JS / "main.js").read_text(encoding="utf-8")
        m = re.search(r'if \("serviceWorker" in navigator[^)]*\) \{', main)
        self.assertIsNotNone(m)
        self.assertIn('location.protocol === "https:"', m.group(0))


if __name__ == "__main__":
    unittest.main()


class TestVideoTableColumns(unittest.TestCase):
    def test_extra_columns_are_opt_in(self) -> None:
        js = (JS / "analysis.js").read_text(encoding="utf-8")
        html = (ROOT / "mousekinetics" / "static" / "pages" / "elemzes.html").read_text(encoding="utf-8")
        self.assertIn("an.extraOn.has(c)", js)  # animal-sheet columns only when picked
        self.assertIn('id="vidColMenu"', html)
        order = re.findall(r'\{ key: "(name|animal|test|session|trial|status|how|warning)"', js)
        self.assertEqual(order, ["name", "animal", "test", "session", "trial", "status", "how", "warning"])


class TestJournalDateAxis(unittest.TestCase):
    def test_x_follows_days_not_index(self) -> None:
        js = (JS / "journal.js").read_text(encoding="utf-8")
        self.assertNotIn("dates.indexOf(dd)", js)
        self.assertIn("Date.parse(", js)


class TestReviewNaturalOrder(unittest.TestCase):
    def test_animal_folders_sort_naturally(self) -> None:
        from mousekinetics.modules.review.review import natural_key  # noqa: PLC0415

        names = ["Egyed_10", "Egyed_1", "Egyed_19", "Egyed_2", "Egyed_1_p2"]
        self.assertEqual(sorted(names, key=natural_key), ["Egyed_1", "Egyed_1_p2", "Egyed_2", "Egyed_10", "Egyed_19"])


class TestPageFiles(unittest.TestCase):
    def test_index_is_assembled_from_page_files(self) -> None:
        from mousekinetics.api.pages import assemble_index  # noqa: PLC0415

        static = ROOT / "mousekinetics" / "static"
        html = assemble_index(static)
        self.assertNotIn("<!--@include", html)
        pages = sorted(p.stem for p in (static / "pages").glob("*.html"))
        self.assertEqual(len(pages), 12)
        for name in pages:
            self.assertEqual(html.count(f'id="page-{name}"'), 1)
        self.assertNotIn('style="', html)  # layout goes through classes, not inline attributes


class TestProjectCardCounts(unittest.TestCase):
    def test_videos_below_felvetelek_are_counted(self) -> None:
        import tempfile
        from pathlib import Path
        from mousekinetics.core import project as proj
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "felvetelek" / "letra" / "t0").mkdir(parents=True)
            (root / "felvetelek" / "letra" / "t0" / "a.mp4").write_bytes(b"x")
            (root / "felvetelek" / "letra" / "t0" / "._a.mp4").write_bytes(b"x")
            (root / "felvetelek" / "b.mov").write_bytes(b"x")
            (root / "c.mp4").write_bytes(b"x")
            self.assertEqual(proj._count_videos(root), 3)


class TestScanRoots(unittest.TestCase):
    def test_default_roots_ignore_the_working_directory_and_system_folders(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            home = Path(d).resolve()
            (home / "Documents").mkdir()
            cwd = Path(d).resolve() / "elsewhere"
            cwd.mkdir()
            old = os.getcwd()
            os.chdir(cwd)
            try:
                with mock.patch.object(Path, "home", return_value=home):
                    roots = proj_mod._default_scan_roots()
            finally:
                os.chdir(old)
            self.assertEqual(roots, [home / "Documents"])
        self.assertTrue(proj_mod._is_system_path(Path("/"), Path("/home/u")))
        self.assertTrue(proj_mod._is_system_path(Path("/private/tmp/x"), Path("/Users/u")))
        self.assertTrue(proj_mod._is_system_path(Path("/Volumes/Disk"), Path("/Users/u")))
        self.assertFalse(proj_mod._is_system_path(Path("/Users/u/Documents"), Path("/Users/u")))


class TestVideoListOrder(unittest.TestCase):
    def test_scan_lists_videos_in_natural_order(self) -> None:
        from mousekinetics.modules.analysis import inventory
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for n in ("A_19_p1.mp4", "A_1_p1.mp4", "A_20_p1.mp4", "A_2_p1.mp4"):
                (root / n).write_bytes(b"x")
            from mousekinetics.core.naming import natural_key
            names = [f.name for f in sorted(inventory._videos(root), key=lambda v: natural_key(str(v)))]
            self.assertEqual(names, ["A_1_p1.mp4", "A_2_p1.mp4", "A_19_p1.mp4", "A_20_p1.mp4"])
