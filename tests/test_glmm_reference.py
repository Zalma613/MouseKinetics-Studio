"""The bundled engine's mixed models against glmmTMB 1.1.14 (references in tests/glmm_reference/), and the type I error
of the animal x time interaction test: these tests live here too, so they run after every engine sync."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from mousekinetics.modules.stats.count_survival import engine

REF_DIR = Path(__file__).with_name("glmm_reference")
SIMPLE = json.loads((REF_DIR / "glmm_reference.json").read_text(encoding="utf-8"))["sets"]
INTER = json.loads((REF_DIR / "glmm_interaction_reference.json").read_text(encoding="utf-8"))["sets"]
METRIC = {"col": "y", "family": "nb", "offset_col": "steps"}


class FitAgainstGlmmTmbTests(unittest.TestCase):
    def test_coefficients_se_sigma_alpha(self) -> None:
        se = engine()
        for name, r in SIMPLE.items():
            with self.subTest(name):
                d, ref, fam = r["data"], r["reference"], r["family"]
                X = np.column_stack([np.ones(len(d["y"])), d["x1"], d["x2"]])
                fit = se.fit_glmm(np.array(d["y"], float), X, np.array(d["g"]), fam,
                                  None if fam == "binomial" else np.log(np.array(d["steps"], float)),
                                  np.array(d["n"], float) if fam == "binomial" else None)
                self.assertTrue(fit["converged"])
                np.testing.assert_allclose(fit["beta"], ref["beta"], rtol=0.02, atol=0.01)
                np.testing.assert_allclose(np.sqrt(np.diag(fit["cov"])), ref["se"], rtol=0.05)
                self.assertAlmostEqual(fit["sigma"], ref["sigma"], delta=max(0.03 * ref["sigma"], 0.01))
                if ref["alpha"] is not None:
                    self.assertAlmostEqual(fit["alpha"], ref["alpha"], delta=0.03 * ref["alpha"])
                self.assertAlmostEqual(fit["llf"], ref["loglik"], delta=0.15)


class InteractionAgainstGlmmTmbTests(unittest.TestCase):
    def test_lr_and_chi2_p_match(self) -> None:
        se = engine()
        for name, r in INTER.items():
            with self.subTest(name):
                g = se.glmm_interaction_test(pd.DataFrame(r["data"]), METRIC, False)
                ref = r["reference"]
                self.assertAlmostEqual(g["lr"], ref["lr"], delta=0.05 + 0.005 * ref["lr"])
                self.assertAlmostEqual(g["p_chi2"], ref["p_chi2"], delta=0.03 * ref["p_chi2"] + 0.005)

    def test_small_sample_p_keeps_glmmtmb_decision(self) -> None:
        se = engine()
        for name, r in INTER.items():
            with self.subTest(name):
                g = se.glmm_interaction_test(pd.DataFrame(r["data"]), METRIC, False)
                ref = r["reference"]
                self.assertGreaterEqual(g["p"], g["p_chi2"])
                self.assertEqual(g["p"] < 0.05, ref["p_boot"] < 0.05)
                if ref["p_boot"] < 0.05:
                    self.assertLess(g["p"], 0.01)


class TypeOneErrorTests(unittest.TestCase):
    def test_animals_with_their_own_time_effects_and_no_group_effect(self) -> None:
        """Run-level rows gave about 47% false positives here; the animal x time rows keep it near 5% (full run: 7.3%)."""
        se = engine()
        rng = np.random.default_rng(1)
        n_sim, rej = 120, 0
        for _ in range(n_sim):
            rows = []
            for grp in (0, 1):
                for a in range(8):
                    ia = rng.normal(0, 0.4)
                    for ti in range(3):
                        at = rng.normal(0, 0.6)
                        for _r in range(5):
                            st = int(rng.integers(20, 35))
                            rows.append({"Egyed_ID": f"{grp}-{a}", "ti": ti, "f": grp,
                                         "Hib": rng.poisson(rng.gamma(4.0, st * 0.1 * np.exp(ia + at) / 4.0)), "Lep": st})
            g = se.glmm_interaction_test(pd.DataFrame(rows), {"col": "Hib", "family": "nb", "offset_col": "Lep"}, False)
            rej += g["p"] < 0.05
        self.assertLessEqual(rej / n_sim, 0.13)


if __name__ == "__main__":
    unittest.main()
