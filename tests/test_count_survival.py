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
        self.assertEqual(cs.exposure_of({"Teljes_Athaladasi_Ido_mp": 5.0, "Lepesfrekvencia_Hz": 6.0}), (30.0, "steps"))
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
        self.assertEqual((r["exposure"], r["model"]), ("steps", "GEE negative binomial"))
        self.assertIn("offset(log steps)", r["formula"])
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

    def test_too_few_animals(self):
        data = {"runs": [x for x in _runs() if x["Egyed_ID"] in ("0", "1")], "hot": []}
        with mock.patch.object(cs, "_load", return_value=data), mock.patch.object(cs, "_levels", return_value=self._levels()):
            r = cs.fit_counts(FakeProject(), ["Csoport"])
        self.assertEqual(r["error"], "too_few_data")


if __name__ == "__main__":
    unittest.main()
