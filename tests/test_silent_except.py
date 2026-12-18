"""``except Exception`` in the modules must say why it is fine (a reason after the noqa) or leave a trace in the log."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

MODULES = Path(__file__).resolve().parents[1] / "mousekinetics" / "modules"
TRACE = re.compile(r"\blog(?:ger)?\.(?:debug|info|warning|error|exception)\(|\braise\b|\[\"error\"\]|self\._error|_error\s*=")


class TestSilentExcept(unittest.TestCase):
    def test_every_broad_except_explains_itself(self) -> None:
        bad = []
        for f in sorted(MODULES.rglob("*.py")):
            lines = f.read_text(encoding="utf-8").splitlines()
            for i, ln in enumerate(lines):
                if not re.match(r"\s*except Exception\b", ln):
                    continue
                reason = re.search(r"noqa: BLE001\s*-\s*\S", ln)
                body = "\n".join(lines[i + 1:i + 4])
                if not reason and not TRACE.search(body):
                    bad.append(f"{f.relative_to(MODULES)}:{i + 1}")
        self.assertEqual(bad, [], "except Exception without a reason after 'noqa: BLE001 - ' or a log call")


if __name__ == "__main__":
    unittest.main()
