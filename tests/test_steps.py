"""Step counting and the fault rate per step (modules/review/steps.py, kinematics.step_metrics)."""

from __future__ import annotations

import unittest

from mousekinetics.modules.review import kinematics, steps

HZ = 60.0


def gait(n_steps: int, stance_s: float = 0.12, swing_s: float = 0.08, advance: float = 30.0, x0: float = 100.0,
         t0: float = 0.0, depth: float = 0.0) -> list[tuple[float, float, float]]:
    """(t, x_mm, depth_mm) at 60 Hz: the paw stands still, then swings ``advance`` mm forward, ``n_steps`` times."""
    out = []
    t, x = t0, x0
    ns, nw = int(stance_s * HZ), int(swing_s * HZ)
    for _ in range(n_steps + 1):
        for _ in range(ns):
            out.append((t, x, depth))
            t += 1 / HZ
        for k in range(1, nw + 1):
            out.append((t, x + advance * k / nw, -3.0))  # a little above the rung while swinging
            t += 1 / HZ
        x += advance
    return out


class TestStances(unittest.TestCase):
    def test_steady_gait_gives_one_step_per_cycle(self) -> None:
        stances = steps.detect_stances(gait(6))
        sts = steps.build_steps(stances, 1.0)
        self.assertEqual(len(sts), 6)
        for s in sts:
            self.assertAlmostEqual(s["advance_mm"], 30.0, delta=4.0)

    def test_a_standing_paw_is_no_step_and_a_tiny_shuffle_neither(self) -> None:
        still = [(i / HZ, 100.0, 0.0) for i in range(60)]
        self.assertEqual(steps.build_steps(steps.detect_stances(still), 1.0), [])
        shuffle = gait(4, advance=5.0)
        self.assertEqual(steps.build_steps(steps.detect_stances(shuffle), 1.0), [])

    def test_a_lifted_paw_is_not_in_stance(self) -> None:
        hover = [(i / HZ, 100.0, -12.0) for i in range(30)]  # slow but well above the rung
        self.assertEqual(steps.detect_stances(hover), [])

    def test_backwards_walking_counts_with_the_direction(self) -> None:
        back = [(t, 400.0 - (x - 100.0), d) for t, x, d in gait(5)]
        self.assertEqual(len(steps.build_steps(steps.detect_stances(back), -1.0)), 5)
        self.assertEqual(len(steps.build_steps(steps.detect_stances(back), 1.0)), 0)


class TestFaultRate(unittest.TestCase):
    def test_fault_marks_only_the_step_of_its_limb(self) -> None:
        fore = steps.build_steps(steps.detect_stances(gait(6)), 1.0)
        hind = steps.build_steps(steps.detect_stances(gait(6, t0=0.05)), 1.0)
        t_fault = (fore[2]["t0"] + fore[2]["t1"]) / 2
        left = steps.mark_faults({"FOREPAW": fore, "HINDPAW": hind}, [(t_fault, "FOREPAW")])
        self.assertEqual(left, 0)
        self.assertEqual(sum(s["faulty"] for s in fore), 1)
        self.assertEqual(sum(s["faulty"] for s in hind), 0)
        sm = steps.summarize({"FOREPAW": fore, "HINDPAW": hind})
        self.assertEqual(sm["Lepesek_Db"], 12.0)
        self.assertEqual(sm["Hibas_Lepes_Db"], 1.0)
        self.assertAlmostEqual(sm["Hibaarany_pct"], 8.3, places=1)
        self.assertAlmostEqual(sm["Hibaarany_pct_Mellso"], 16.7, places=1)

    def test_the_same_faults_over_twice_the_steps_halve_the_rate(self) -> None:
        # same 2 faults, but twice the steps: the plain count is equal, the rate halves
        a = steps.build_steps(steps.detect_stances(gait(6)), 1.0)
        b = steps.build_steps(steps.detect_stances(gait(12)), 1.0)
        for lst in (a, b):
            steps.mark_faults({"FOREPAW": lst}, [((lst[1]["t0"] + lst[1]["t1"]) / 2, "FOREPAW"),
                                                (lst[3]["t0"] + 0.01, "FOREPAW")])
        self.assertEqual(sum(x["faulty"] for x in a), 2)
        self.assertEqual(sum(x["faulty"] for x in b), 2)
        self.assertAlmostEqual(steps.rate_pct(len(b), 2), steps.rate_pct(len(a), 2) / 2, delta=0.1)

    def test_unassigned_fault_is_counted_and_unknown_limb_goes_to_the_nearest_step(self) -> None:
        fore = steps.build_steps(steps.detect_stances(gait(3)), 1.0)
        self.assertEqual(steps.mark_faults({"FOREPAW": fore, "HINDPAW": []}, [(99.0, "FOREPAW")]), 1)
        self.assertEqual(steps.mark_faults({"FOREPAW": fore, "HINDPAW": []}, [(fore[0]["t0"] + 0.01, "PAW")]), 0)
        self.assertTrue(fore[0]["faulty"])


def frames_for(fore: list[tuple[float, float, float]], hind: list[tuple[float, float, float]]) -> list[list[float]]:
    """Pose frames [t, (x, y, conf) * 9..]: paws at index 3 (fore) and 6 (hind); mm calibration = identity."""
    n = min(len(fore), len(hind))
    out = []
    for i in range(n):
        f = [fore[i][0]] + [0.0, 0.0, 0.9] * 10
        f[1 + 3 * 3: 1 + 3 * 3 + 3] = [fore[i][1], fore[i][2], 0.9]
        f[1 + 3 * 6: 1 + 3 * 6 + 3] = [hind[i][1], hind[i][2], 0.9]
        out.append(f)
    return out


class TestStepMetrics(unittest.TestCase):
    CAL = {"H_img_to_mm": [[1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]]}

    def test_counts_rows_and_rate_from_a_pose_track(self) -> None:
        fore = gait(8)
        hind = gait(8, t0=0.0, x0=40.0)
        frames = frames_for(fore, hind)
        idx = list(range(len(frames)))
        t_fault = (frames[30][0])
        rows: list[dict] = []
        m = kinematics.step_metrics(frames, idx, self.CAL, 0, [(t_fault, "FOREPAW")], run=1, rows=rows)
        self.assertGreaterEqual(m["Lepesek_Db_Mellso"], 7)
        self.assertGreaterEqual(m["Lepesek_Db_Hatso"], 7)
        self.assertEqual(m["Hibas_Lepes_Db"], 1.0)
        self.assertEqual({r["limb"] for r in rows}, {"FOREPAW", "HINDPAW"})
        self.assertTrue(all(r["run"] == 1 for r in rows))
        self.assertEqual(sum(r["faulty"] for r in rows), 1)

    def test_without_mm_calibration_the_run_has_no_step_columns(self) -> None:
        frames = frames_for(gait(4), gait(4))
        m = kinematics._ladder_run_metrics(frames, list(range(len(frames))), None, 0, 0.0, False)
        self.assertNotIn("Lepesek_Db", m)

    def test_csv_roundtrip(self) -> None:
        import tempfile
        from pathlib import Path

        rows = [{"run": 1, "limb": "FOREPAW", "t0": 1.0, "t1": 1.2, "from_mm": 10.0, "to_mm": 40.0, "advance_mm": 30.0,
                 "depth_mm": None, "faulty": True}]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "egyed_A1_lepesek.csv"
            steps.write_csv(p, rows)
            text = p.read_text(encoding="utf-8-sig")
        self.assertIn("Futas;Vegtag;Kezdet_mp", text)
        self.assertIn("1;FOREPAW;1.000;1.200;10.0;40.0;30.0;;igen", text)


class TestUnassignedFaults(unittest.TestCase):
    CAL = {"H_img_to_mm": [[1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]]}

    def test_a_fault_between_two_placements_counts_as_a_faulty_step(self) -> None:
        # two walks with a 1 s gap (the animal stumbled and the chain of placements broke): a fault in the middle of the gap
        a, b = gait(4), gait(4, t0=gait(4)[-1][0] + 1.0, x0=300.0)
        frames = frames_for(a + b, a + b)
        gap_t = a[-1][0] + 0.5
        probe = kinematics.step_metrics(frames, list(range(len(frames))), self.CAL, 0, [], run=1, rows=[])
        base_steps, base_faulty = probe["Lepesek_Db"], probe["Hibas_Lepes_Db"]
        self.assertEqual(base_faulty, 0.0)
        rows: list[dict] = []
        m = kinematics.step_metrics(frames, list(range(len(frames))), self.CAL, 0, [(gap_t, "FOREPAW")], run=1, rows=rows)
        self.assertEqual(m["Lepeshez_Nem_Rendelt_Hiba_Db"], 1.0)
        self.assertEqual(m["Lepeshez_Nem_Rendelt_Hiba_Db_Mellso"], 1.0)
        self.assertEqual(m["Lepeshez_Nem_Rendelt_Hiba_Db_Hatso"], 0.0)
        self.assertEqual(m["Lepesek_Db"], base_steps + 1)
        self.assertEqual(m["Hibas_Lepes_Db"], 1.0)
        orphan_rows = [r for r in rows if r.get("unassigned")]
        self.assertEqual(len(orphan_rows), 1)
        self.assertEqual(orphan_rows[0]["score"], 0)

    def test_unknown_limb_counts_in_the_totals_only(self) -> None:
        pools = {"FOREPAW": steps.build_steps(steps.detect_stances(gait(3)), 1.0), "HINDPAW": []}
        left: list = []
        steps.mark_faults(pools, [(99.0, "PAW")], unassigned_out=left)
        steps.add_unassigned_steps(pools, left)
        steps.score_steps(pools)
        sm = steps.summarize(pools)
        self.assertEqual(sm["Lepeshez_Nem_Rendelt_Hiba_Db"], 1.0)
        self.assertEqual(sm["Lepeshez_Nem_Rendelt_Hiba_Db_Mellso"], 0.0)
        self.assertEqual(sm["Lepesek_Db"], 4.0)
        self.assertEqual(sm["Hibas_Lepes_Db"], 1.0)

    def test_csv_row_without_placement(self) -> None:
        import tempfile
        from pathlib import Path

        rows = [{"run": 2, "limb": "FOREPAW", "t0": 3.0, "t1": 3.0, "from_mm": None, "to_mm": None, "advance_mm": None,
                 "depth_mm": None, "faulty": True, "unassigned": True, "score": 0}]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x_lepesek.csv"
            steps.write_csv(p, rows)
            text = p.read_text(encoding="utf-8-sig")
        self.assertIn("2;FOREPAW;3.000;3.000;;;;;igen;0;teljes kihagyás / testleesés / nem rendelhető", text)

    def test_quality_check_warns_when_many_faults_fit_no_step(self) -> None:
        import tempfile
        from pathlib import Path

        from mousekinetics.modules.stats import quality_check as qc

        def rows(n_orphan: int, n_placed: int) -> list[dict]:
            base = {"run": 1, "limb": "FOREPAW", "t0": 1.0, "t1": 1.2, "from_mm": 1.0, "to_mm": 2.0, "advance_mm": 1.0,
                    "depth_mm": None, "faulty": True, "score": 2}
            return [{**base, "unassigned": True, "score": 0}] * n_orphan + [base] * n_placed

        with tempfile.TemporaryDirectory() as d:
            for name, o, p in (("A", 4, 6), ("B", 2, 8)):
                (Path(d) / name).mkdir()
                steps.write_csv(Path(d) / name / f"egyed_{name}_lepesek.csv", rows(o, p))
            subs = [{"folder": str(Path(d) / n), "session": "S", "animal": n} for n in "AB"]
            out = qc._check_unassigned_faults(subs)
        self.assertEqual(out["severity"], "warn")
        self.assertEqual(len(out["items"]), 1)
        self.assertIn("A", out["items"][0])


if __name__ == "__main__":
    unittest.main()


class StepScoreTest(unittest.TestCase):
    def test_categories(self):
        base = {"faulty": False, "depth_mm": 2.0, "replaced": 0}
        self.assertEqual(steps.score_step(base), 6)
        self.assertEqual(steps.score_step({**base, "replaced": 1}), 4)
        self.assertEqual(steps.score_step({**base, "faulty": True}), 2)
        self.assertEqual(steps.score_step({**base, "faulty": True, "depth_mm": 20.0}), 1)
        # a fault outweighs a correction; unknown depth cannot make a deep slip
        self.assertEqual(steps.score_step({**base, "faulty": True, "replaced": 1, "depth_mm": None}), 2)

    def test_summary_means(self):
        pools = {"FOREPAW": [{"faulty": False, "depth_mm": 1.0, "replaced": 0}, {"faulty": True, "depth_mm": 1.0, "replaced": 0}],
                 "HINDPAW": []}
        steps.score_steps(pools)
        sm = steps.summarize(pools)
        self.assertAlmostEqual(sm["Lepes_Pont_Atlag"], 4.0)
        self.assertAlmostEqual(sm["Lepes_Pont_Helyes_pct"], 50.0)

    def test_replacement_counted(self):
        st = [steps.Stance(0.0, 0.1, 100.0, 0.0), steps.Stance(0.2, 0.3, 103.0, 0.0), steps.Stance(0.5, 0.6, 140.0, 0.0)]
        out = steps.build_steps(st, 1.0)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["replaced"], 1)


class StepScoreExtendedTest(unittest.TestCase):
    base = {"faulty": False, "depth_mm": 2.0, "replaced": 0}

    def test_missing_categories(self):
        b = self.base
        self.assertEqual(steps.score_step({**b, "depth_mm": 45.0, "faulty": True}), 0)  # body drop beats a slip
        self.assertEqual(steps.score_step({**b, "miss": True}), 0)
        self.assertEqual(steps.score_step({**b, "replaced": 1, "replaced_other_rung": True}), 3)
        self.assertEqual(steps.score_step({**b, "replaced": 1}), 4)
        self.assertEqual(steps.score_step({**b, "partial": True}), 5)
        self.assertEqual(steps.score_step({**b, "partial": True, "replaced": 1}), 4)
        self.assertEqual(sorted(steps.SCORE_LABELS), [0, 1, 2, 3, 4, 5, 6])

    def test_rung_identity_reaches_the_steps(self):
        rungs = [(1, 100.0), (2, 112.0), (3, 124.0)]

        def stand(t0, x):
            return steps.Stance(t0, t0 + 0.1, x, 1.0)

        # stance on rung 2, drawn back and put on rung 1 (an earlier rung: a replacement on another rung), then a real step
        sts = [steps.Stance(0.0, 0.1, 112.0, 1.0, 2), steps.Stance(0.2, 0.3, 100.0, 1.0, 1), steps.Stance(0.5, 0.6, 150.0, 1.0, 5)]
        out = steps.build_steps(sts, 1.0)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0]["replaced_other_rung"])
        self.assertEqual(steps.score_step(out[0]), 3)
        samples = [(i / 60.0, 100.0 + (0.5 if i % 2 else 0.0), 0.0) for i in range(12)]
        self.assertEqual(steps.detect_stances(samples, rungs=rungs)[0].rung, 1)
        self.assertIsNone(steps.detect_stances(samples)[0].rung)


class ZeroReasonTest(unittest.TestCase):
    def test_reasons_and_quality_check(self):
        import tempfile
        from pathlib import Path

        from mousekinetics.modules.stats import quality_check as qc

        self.assertEqual(steps.zero_reason({"unassigned": True}), "nem_rendelt")
        self.assertEqual(steps.zero_reason({"depth_mm": 50.0}), "testleeses")
        self.assertEqual(steps.zero_reason({"miss": True, "depth_mm": 1.0}), "kihagyas")
        self.assertEqual(steps.zero_reason({"depth_mm": 3.0}), "")
        base = {"run": 1, "limb": "FOREPAW", "t0": 1.0, "t1": 1.2, "from_mm": 1.0, "to_mm": 2.0, "advance_mm": 1.0,
                "faulty": True}
        # every faulty step is a body drop (score 0) but none is unassigned: no warning
        rows = [{**base, "depth_mm": 50.0, "score": 0}] * 6 + [{**base, "depth_mm": 3.0, "score": 2}] * 4
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "A").mkdir()
            steps.write_csv(Path(d) / "A" / "egyed_A_lepesek.csv", rows)
            text = (Path(d) / "A" / "egyed_A_lepesek.csv").read_text(encoding="utf-8-sig")
            out = qc._check_unassigned_faults([{"folder": str(Path(d) / "A"), "session": "S", "animal": "A"}])
        self.assertIn("testleeses", text)
        self.assertEqual(out["severity"], "ok")


class RungBasedStepTest(unittest.TestCase):
    def test_step_to_a_rung_10_mm_further_is_a_step(self):
        # rungs 10 mm apart: the mm threshold (12) would call this a correction, the rung change makes it a step
        sts = [steps.Stance(0.0, 0.1, 100.0, 1.0, 1), steps.Stance(0.3, 0.4, 110.0, 1.0, 2)]
        out = steps.build_steps(sts, 1.0)
        self.assertEqual(len(out), 1)
        self.assertEqual(steps.score_step(out[0]), 6)
        # without rung identity the old mm rule applies
        sts_nr = [steps.Stance(0.0, 0.1, 100.0, 1.0), steps.Stance(0.3, 0.4, 110.0, 1.0)]
        self.assertEqual(steps.build_steps(sts_nr, 1.0), [])

    def test_stance_between_two_rungs_has_no_rung_and_no_score_3(self):
        rungs = [(1, 100.0), (2, 110.0)]
        self.assertEqual(steps._rung_of(101.0, rungs), 1)
        self.assertIsNone(steps._rung_of(105.0, rungs))  # the midpoint
        samples = [(i / 60.0, 105.0 + (0.4 if i % 2 else 0.0), 0.0) for i in range(12)]
        st = steps.detect_stances(samples, rungs=rungs)
        self.assertIsNone(st[0].rung)
        # two stances at the midpoint: unknown rungs, same place -> a correction (4), never a replacement on another rung (3)
        pair = [steps.Stance(0.0, 0.1, 105.0, 1.0, None), steps.Stance(0.3, 0.4, 105.5, 1.0, None),
                steps.Stance(0.6, 0.7, 160.0, 1.0, None)]
        out = steps.build_steps(pair, 1.0)
        self.assertEqual(steps.score_step(out[0]), 4)


class BodyDropIsFaultyTest(unittest.TestCase):
    def test_deep_step_without_engine_fault_counts_as_faulty_and_scores_zero(self):
        deep = {"t0": 0.0, "t1": 0.2, "depth_mm": 45.0, "faulty": False, "replaced": 0}
        ok = {"t0": 0.5, "t1": 0.7, "depth_mm": 1.0, "faulty": False, "replaced": 0}
        by = {"FOREPAW": [deep, ok]}
        steps.score_steps(by)
        self.assertTrue(deep["faulty"])
        self.assertEqual(deep["score"], 0)
        sm = steps.summarize(by)
        self.assertEqual(sm["Hibas_Lepes_Db"], 1.0)
        self.assertEqual(sm["Hibas_Lepes_Db_Mellso"], 1.0)
        self.assertEqual(sm["Hibaarany_pct"], 50.0)


class RuleColumnTest(unittest.TestCase):
    def test_steps_record_the_rule_and_the_summary_gives_the_share(self):
        with_rungs = steps.build_steps([steps.Stance(0.0, 0.1, 100.0, 1.0, 1), steps.Stance(0.3, 0.4, 110.0, 1.0, 2)], 1.0)
        by_mm = steps.build_steps([steps.Stance(0.0, 0.1, 100.0, 1.0), steps.Stance(0.3, 0.4, 130.0, 1.0)], 1.0)
        self.assertEqual((with_rungs[0]["rule"], by_mm[0]["rule"]), ("fok", "mm"))
        by = {"FOREPAW": with_rungs + by_mm + by_mm}
        steps.score_steps(by)
        self.assertAlmostEqual(steps.summarize(by)["Lepes_Fok_Szabaly_pct"], 33.3, places=1)
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "x_lepesek.csv"
            steps.write_csv(path, [{"run": 1, "limb": "FOREPAW", **s} for s in with_rungs + by_mm])
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        self.assertTrue(lines[0].endswith("Szabaly"))
        self.assertEqual([ln.split(";")[-1] for ln in lines[1:]], ["fok", "mm"])
