"""Engine depth thresholds are millimetres: the same physical dip gives the same class at any video scale."""
from __future__ import annotations

import ast
import textwrap
import unittest
from pathlib import Path

SRC = (Path(__file__).resolve().parents[1] / "mousekinetics" / "engine" / "MouseTracker.py").read_text(encoding="utf-8")


def _load():
    tree = ast.parse(SRC)
    ns: dict = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "dip_depth_mm":
            exec(compile(ast.Module([node], []), "engine", "exec"), ns)
        if isinstance(node, ast.ClassDef) and node.name == "DLCAddonManager":
            for sub in node.body:
                if isinstance(sub, ast.FunctionDef) and sub.name == "classify_dip_features":
                    code = textwrap.dedent(ast.get_source_segment(SRC, sub)).replace("@staticmethod", "")
                    sub2 = ast.parse(code).body[0]
                    sub2.decorator_list = []
                    exec(compile(ast.Module([sub2], []), "engine", "exec"), ns)
    return ns


class MmThresholds(unittest.TestCase):
    def test_conversion(self):
        ns = _load()
        self.assertAlmostEqual(ns["dip_depth_mm"](20, 10.0), 20.0)   # 10 px/cm = 1 px/mm: unchanged
        self.assertAlmostEqual(ns["dip_depth_mm"](40, 20.0), 20.0)   # twice the resolution, same 20 mm

    def test_same_dip_same_class_at_any_scale(self):
        ns = _load()
        f = ns["classify_dip_features"]
        # tail zone, shallow (<14 mm) and flat: tail; the same dip filmed at twice the resolution is 2x the pixels
        a = f(0.20, 1.8, 10.0, 0.0, False, px_per_cm=10.0)
        b = f(0.20, 1.8, 20.0, 0.0, False, px_per_cm=20.0)
        self.assertEqual(a, b)
        self.assertEqual(a[1], "HIND_TAIL")
        # a deep (>= 18 mm) pink dip is a hindlimb, not the tail
        c = f(0.20, 1.8, 40.0, 11.0, False, px_per_cm=20.0)
        self.assertEqual(c[1], "PAW")


if __name__ == "__main__":
    unittest.main()


class ScaleSource(unittest.TestCase):
    def test_scale_source(self):
        from mousekinetics.modules.review.kinematics import scale_source

        self.assertEqual(scale_source({"H_img_to_mm": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}), "calibration")
        self.assertEqual(scale_source({"frame_mm": [1]}), "ladder_model")
        self.assertEqual(scale_source(None), "pixel")
        self.assertEqual(scale_source({}), "pixel")
