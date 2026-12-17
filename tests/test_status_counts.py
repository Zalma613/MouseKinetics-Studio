from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mousekinetics.api.project import ProjectApi  # noqa: E402
from mousekinetics.modules.analysis import inventory as inv  # noqa: E402


class TestStatusCounts(unittest.TestCase):
    ITEMS = [{"status": s} for s in (
        ["elemezve"] * 3 + ["új"] * 2 + ["ismeretlen"] * 4 + ["javasolt"] * 2
        + ["forrás ismeretlen"] + ["eltérő forrás"] + ["rövid"] * 2 + ["nem állat"] * 2 + ["valami új"]
    )]

    def test_groups_add_up(self) -> None:
        c = inv.status_counts(self.ITEMS)
        self.assertEqual(c["analysed"], 3)
        self.assertEqual(c["unidentified"], 4)
        self.assertEqual(c["total"], len(self.ITEMS) - 2)
        parts = sum(v for k, v in c.items() if k not in ("total", "not_animal"))
        self.assertEqual(parts, c["total"])

    def test_step_is_done_only_when_everything_is(self) -> None:
        self.assertEqual(ProjectApi._step_state(0, 169), "")
        self.assertEqual(ProjectApi._step_state(1, 169), "partial")
        self.assertEqual(ProjectApi._step_state(169, 169), "done")
        self.assertEqual(ProjectApi._step_state(0, 0), "")


if __name__ == "__main__":
    unittest.main()
