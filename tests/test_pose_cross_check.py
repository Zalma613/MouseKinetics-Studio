import unittest

import numpy as np

try:
    from mousekinetics.modules.review import pose_track
except Exception:  # noqa: BLE001  (cv2 may be missing in a bare CI image)
    pose_track = None


@unittest.skipIf(pose_track is None, "pose_track needs OpenCV")
class CrossCheckTest(unittest.TestCase):
    def _arr(self, n):
        a = np.zeros((n, 9, 3))
        a[..., 2] = 0.9
        return a

    def test_isolated_one_sided_stretch_is_removed(self):
        n = 200
        cv = np.zeros(n, bool)
        ai = np.zeros(n, bool)
        cv[20:80] = ai[20:80] = True      # both agree
        ai[140:160] = True                # pose-only blob far from any agreement
        out, st = pose_track._cross_check(self._arr(n), cv, ai, 60.0)
        self.assertTrue(np.isfinite(out[50]).all())
        self.assertTrue(np.isnan(out[150]).all())
        self.assertEqual(st["dropped"], 20)

    def test_edges_next_to_agreement_are_kept(self):
        n = 200
        cv = np.zeros(n, bool)
        ai = np.zeros(n, bool)
        cv[20:80] = ai[20:80] = True
        ai[80:86] = True                  # 0.1 s right after the agreement
        out, st = pose_track._cross_check(self._arr(n), cv, ai, 60.0)
        self.assertTrue(np.isfinite(out[84]).all())
        self.assertEqual(st["dropped"], 0)

    def test_cv_only_frames_far_from_pose_are_removed(self):
        n = 200
        cv = np.zeros(n, bool)
        ai = np.zeros(n, bool)
        cv[20:80] = ai[20:80] = True
        cv[150:170] = True
        out, st = pose_track._cross_check(self._arr(n), cv, ai, 60.0)
        self.assertTrue(np.isnan(out[160]).all())

    def test_skipped_when_trackers_never_agree(self):
        n = 100
        cv = np.zeros(n, bool)
        ai = np.zeros(n, bool)
        cv[:30] = True
        ai[60:90] = True
        out, st = pose_track._cross_check(self._arr(n), cv, ai, 60.0)
        self.assertEqual(st["dropped"], 0)
        self.assertTrue(np.isfinite(out[70]).all())

    def test_grace_scales_with_frame_rate(self):
        n = 300
        cv = np.zeros(n, bool)
        ai = np.zeros(n, bool)
        cv[:50] = ai[:50] = True
        ai[50:62] = True                  # 12 frames: 0.2 s at 60 fps, 0.4 s at 30 fps
        _, st60 = pose_track._cross_check(self._arr(n), cv, ai, 60.0)
        _, st30 = pose_track._cross_check(self._arr(n), cv, ai, 30.0)
        self.assertEqual(st60["dropped"], 0)
        self.assertEqual(st30["dropped"], 6)
