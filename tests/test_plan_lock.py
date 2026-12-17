"""Locking the analysis plan: the settings freeze, the lock is audited, results say whether they came from the plan."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from mousekinetics.core.project import create_project
from mousekinetics.modules.stats import stats as st


class PlanLockTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.p = create_project(Path(self._tmp.name) / "p", "P", "EX", ["letra"], [{"name": "t0"}])
        (self.p.folder / "allatok.csv").write_text("Egyed_ID;Csoport;Bevon\n1;A;igen\n2;B;igen\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def _settings(self, **kw):
        s = st.load_settings(self.p)
        s.update(kw)
        return s

    def test_lock_freezes_settings_and_is_audited(self):
        st.save_settings(self.p, self._settings(use_review=True))
        lock = st.lock_plan(self.p)
        self.assertTrue(lock["at"] and lock["hash"])
        with self.assertRaises(st.PlanLocked):
            st.save_settings(self.p, self._settings(use_review=False))
        # saving the same plan again is fine and keeps the lock
        out = st.save_settings(self.p, self._settings(use_review=True))
        self.assertEqual(out["locked"]["hash"], lock["hash"])
        text = (self.p.folder / "jegyzokonyv.jsonl").read_text(encoding="utf-8")
        self.assertIn("statisztika_terv_zarolas", text)

    def test_unlock_needs_reason(self):
        st.save_settings(self.p, self._settings())
        st.lock_plan(self.p)
        with self.assertRaises(ValueError):
            st.unlock_plan(self.p, " ")
        st.unlock_plan(self.p, "typo in the factor")
        self.assertNotIn("locked", st.load_settings(self.p))
        st.save_settings(self.p, self._settings(use_review=False))

    def test_plan_state_of_a_run(self):
        s = st.save_settings(self.p, self._settings())
        self.assertEqual(st.plan_state(self.p, s)["state"], "none")
        st.lock_plan(self.p)
        self.assertEqual(st.plan_state(self.p, s)["state"], "locked")
        other = dict(s, use_review=not s["use_review"])
        self.assertEqual(st.plan_state(self.p, other)["state"], "deviates")


if __name__ == "__main__":
    unittest.main()
