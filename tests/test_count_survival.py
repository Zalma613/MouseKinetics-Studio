"""Count (GEE with offset) and survival (Cox, censored at the cap) models on simulated runs."""
from __future__ import annotations

import random
import unittest
from unittest import mock

try:
    import statsmodels  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False

from mousekinetics.modules.stats import count_survival as cs


class FakeProject:
    pass


def _runs():
    rnd = random.Random(3)
    runs = []
    for a in range(12):
        for t in ("t0", "t1"):
            for _r in range(3):
                steps = rnd.randint(15, 30)
                cad = 6.0
                dur = steps / cad
                lam = steps * (0.04 if a < 6 else 0.14)
                y = sum(1 for _ in range(60) if rnd.random() < lam / 60)
                runs.append({"Egyed_ID": str(a), "Meresi_alkalom": t, "Mancs_Labhiba_Db": float(y),
                             "Teljes_Athaladasi_Ido_mp": dur, "Lepesfrekvencia_Hz": cad})
    return runs


class ExposureTests(unittest.TestCase):
    def test_steps_then_time_then_none(self):
        self.assertEqual(cs.exposure_of({"Lepesek_Db": 24.0, "Teljes_Athaladasi_Ido_mp": 5.0, "Lepesfrekvencia_Hz": 6.0}), (24.0, "steps"))
        self.assertEqual(cs.exposure_of({"Teljes_Athaladasi_Ido_mp": 5.0, "Lepesfrekvencia_Hz": 6.0}), (30.0, "steps_estimated"))
        self.assertEqual(cs.exposure_of({"Teljes_Athaladasi_Ido_mp": 5.0}), (5.0, "time"))
        self.assertEqual(cs.exposure_of({}), (None, ""))


@unittest.skipUnless(HAVE, "statsmodels not installed")
class ModelTests(unittest.TestCase):
    def _levels(self):
        return {str(a): {"Csoport": "A" if a < 6 else "B"} for a in range(12)}

    def test_count_model_uses_offset_and_finds_group_effect(self):
        data = {"runs": _runs(), "hot": []}
        with mock.patch.object(cs, "_load", return_value=data), mock.patch.object(cs, "_levels", return_value=self._levels()):
            r = cs.fit_counts(FakeProject(), ["Csoport"])
        self.assertTrue(r["ready"], r)
        self.assertEqual((r["exposure"], r["model"]), ("steps_estimated", "GEE negative binomial"))
        self.assertIn("offset(log steps_estimated)", r["formula"])
        self.assertIn("GLMM", r["model_note"])
        self.assertIn("becsült", r["exposure_note"])
        group = next(t for t in r["terms"] if t["term"] == "Csoport")
        self.assertLess(group["p_value"], 0.05)
        self.assertEqual(r["n_animals"], 12)

    def test_survival_censors_at_cap_and_counts_dropped_repeats(self):
        rnd = random.Random(5)
        hot = []
        for a in range(12):
            for t in ("t0", "t1"):
                hot.append({"Egyed_ID": str(a), "Meresi_alkalom": t, "Allat_Ideje_mp": rnd.choice([3.0, 5.0, 8.0, 20.0, 25.0])})
        hot.append({"Egyed_ID": "0", "Meresi_alkalom": "t0", "Allat_Ideje_mp": 4.0})  # a repeat: left out, counted
        with mock.patch.object(cs, "_load", return_value={"runs": [], "hot": hot}), \
                mock.patch.object(cs, "_levels", return_value=self._levels()):
            r = cs.fit_survival(FakeProject(), ["Csoport"])
        self.assertTrue(r["ready"], r)
        self.assertEqual(r["dropped_measurements"], 1)
        self.assertEqual(r["n_events"] + r["n_censored"], r["n_obs"])
        self.assertGreater(r["n_censored"], 0)
        self.assertIn("no frailty", r["model"])

    def test_counted_steps_are_the_offset(self):
        runs = _runs()
        for r in runs:  # counted steps differ from the cadence x time estimate
            r["Lepesek_Db"] = float(round(r["Teljes_Athaladasi_Ido_mp"] * 6.0) + 7)
        with mock.patch.object(cs, "_load", return_value={"runs": runs, "hot": []}), \
                mock.patch.object(cs, "_levels", return_value=self._levels()):
            r = cs.fit_counts(FakeProject(), ["Csoport"])
        self.assertEqual(r["exposure"], "steps")
        self.assertIn("offset(log steps)", r["formula"])
        self.assertIn("Lepesek_Db", r["exposure_note"])

    def _hot(self, source, value=20.0, cap=None, n=12):
        rows = []
        for a in range(n):
            for t in ("t0", "t1"):
                row = {"Egyed_ID": str(a), "Meresi_alkalom": t, "Allat_Ideje_mp": 3.0 + (a % 5), "Allat_Ideje_Forras": "HANG_CSIPPANAS"}
                if cap is not None:
                    row["Pontozasi_Plafon_mp"] = cap
                rows.append(row)
        rows[0].update({"Allat_Ideje_mp": value, "Allat_Ideje_Forras": source})
        return rows

    def _survival(self, hot, **kw):
        with mock.patch.object(cs, "_load", return_value={"runs": [], "hot": hot}), mock.patch.object(cs, "_levels", return_value=self._levels()):
            return cs.fit_survival(FakeProject(), ["Csoport"], **kw)

    def test_video_end_row_is_censored_not_an_event(self):
        base = self._survival(self._hot("HANG_CSIPPANAS", 8.0))
        ended = self._survival(self._hot("Videó vége (≥, nincs kivétel)", 8.0))
        self.assertEqual(ended["n_censored"], base["n_censored"] + 1)
        self.assertEqual(ended["n_events"], base["n_events"] - 1)

    def test_cap_comes_from_the_rows_not_from_20_s(self):
        r = self._survival(self._hot("HANG_CSIPPANAS", 25.0, cap=30.0))
        self.assertEqual(r["cap_s"], 30.0)
        self.assertEqual(r["n_censored"], 0)  # 25 s is a real event under a 30 s cap
        r20 = self._survival(self._hot("HANG_CSIPPANAS", 25.0, cap=20.0))
        self.assertEqual(r20["n_censored"], 1)

    def test_mixed_caps_are_refused(self):
        hot = self._hot("HANG_CSIPPANAS", 8.0, cap=30.0)
        hot[3]["Pontozasi_Plafon_mp"] = 20.0
        r = self._survival(hot)
        self.assertFalse(r["ready"])
        self.assertEqual((r["reason"], r["caps"]), ("mixed_caps", [20.0, 30.0]))

    def test_undecided_trials_are_excluded_unless_asked_for(self):
        hot = self._hot("Kivétel (reakció nem detektálva)", 9.0)
        r = self._survival(hot)
        self.assertEqual((r["excluded_undecided"], r["n_obs"]), (1, 23))
        r2 = self._survival(hot, include_undecided=True)
        self.assertEqual((r2["excluded_undecided"], r2["n_obs"]), (0, 24))

    def test_too_few_animals(self):
        data = {"runs": [x for x in _runs() if x["Egyed_ID"] in ("0", "1")], "hot": []}
        with mock.patch.object(cs, "_load", return_value=data), mock.patch.object(cs, "_levels", return_value=self._levels()):
            r = cs.fit_counts(FakeProject(), ["Csoport"])
        self.assertEqual(r["error"], "too_few_data")


class UndecidedHotpadCheckTests(unittest.TestCase):
    def _subs(self, d, sources):
        from pathlib import Path
        subs = []
        for name, src in sources.items():
            folder = Path(d) / f"Egyed_{name}_hotpad"
            folder.mkdir()
            (folder / f"egyed_{name}_hotpad_osszesito.csv").write_text(f"Egyed_ID;Allat_Ideje_Forras\n{name};{src}\n", encoding="utf-8-sig")
            subs.append({"folder": str(folder), "kind": "hotpad", "session": "S1", "animal": name})
        return subs

    def test_error_until_decided_then_ok(self):
        import tempfile

        from mousekinetics.modules.stats import quality_check as qc
        with tempfile.TemporaryDirectory() as d:
            out = qc._check_undecided_hotpad(self._subs(d, {"A": "Kivétel (reakció nem detektálva)", "B": "HANG_CSIPPANAS"}))
            self.assertEqual(out["severity"], "error")
            self.assertEqual(len(out["items"]), 1)
            self.assertEqual(out["goto"], "atnezes")
            self.assertEqual(qc._check_undecided_hotpad([])["severity"], "ok")
        with tempfile.TemporaryDirectory() as d:  # a manual endpoint was chosen: the source text changed
            self.assertEqual(qc._check_undecided_hotpad(self._subs(d, {"A": "ATNEZES_VEGPONT"}))["severity"], "ok")
        with tempfile.TemporaryDirectory() as d:  # explicit setting: only a warning
            self.assertEqual(qc._check_undecided_hotpad(self._subs(d, {"A": "Kivétel (reakció nem detektálva)"}), allowed=True)["severity"], "warn")


class PlanTests(unittest.TestCase):
    def test_undecided_setting_enters_the_plan_hash_only_when_on(self):
        from mousekinetics.modules.stats import stats as st
        base = {"sessions": ["a"], "color": "Csoport", "facet": "", "use_review": True, "covariate": "", "comparisons": []}
        old = st.plan_hash(base)
        self.assertEqual(st.plan_hash({**base, "include_undecided_hotpad": False}), old)
        self.assertNotEqual(st.plan_hash({**base, "include_undecided_hotpad": True}), old)


if __name__ == "__main__":
    unittest.main()
