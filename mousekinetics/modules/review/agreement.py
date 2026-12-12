"""Agreement between reviewers: Cohen's kappa on the confirm / reject decisions of the same events.

``atnezes.json`` holds the active decisions (the latest save) and, when a different person saved afterwards, the
earlier reviewer's decisions as ``rounds``. For every animal with two or more reviewers the latest decision set of each
reviewer is compared; only events both of them decided count. Events one rejected and the other confirmed are listed so
they can be looked at again.
"""

from __future__ import annotations

from itertools import combinations
from typing import Any

from ...core.project import Project
from ..analysis.inventory import RESULTS_DIR
from .review import load_decisions, load_events, subject_stem


def cohen_kappa(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    """Kappa for two raters over the categories ``ok`` / ``no``; ``None`` when it is undefined."""
    n = len(pairs)
    if n == 0:
        return {"n": 0, "agree": 0, "observed": None, "kappa": None}
    agree = sum(1 for a, b in pairs if a == b)
    po = agree / n
    pe = 0.0
    for cat in ("ok", "no"):
        pa = sum(1 for a, _ in pairs if a == cat) / n
        pb = sum(1 for _, b in pairs if b == cat) / n
        pe += pa * pb
    kappa = None if pe >= 1.0 else (po - pe) / (1.0 - pe)
    return {"n": n, "agree": agree, "observed": round(po, 4), "kappa": None if kappa is None else round(kappa, 4)}


def kappa_label(k: float | None) -> str:
    """Landis & Koch wording for the size of kappa."""
    if k is None:
        return ""
    if k < 0.0:
        return "poor"
    for limit, name in ((0.2, "slight"), (0.4, "fair"), (0.6, "moderate"), (0.8, "substantial")):
        if k <= limit:
            return name
    return "almost perfect"


def reviewer_sets(dec: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Latest decisions per reviewer name (case-insensitive); the active save is the newest."""
    out: dict[str, dict[str, str]] = {}
    names: dict[str, str] = {}
    for r in list(dec.get("rounds") or []) + [{"reviewer": dec.get("reviewer", ""), "decisions": dec.get("decisions", {})}]:
        name = str(r.get("reviewer") or "").strip()
        if not name or not r.get("decisions"):
            continue
        key = name.lower()
        names[key] = name
        out[key] = dict(r["decisions"])
    return {names[k]: v for k, v in out.items()}


def compute(p: Project) -> dict[str, Any]:
    base = p.folder / RESULTS_DIR
    subjects_out: list[dict[str, Any]] = []
    all_pairs: list[tuple[str, str]] = []
    reviewers: set[str] = set()
    if base.is_dir():
        for test_dir in sorted(x for x in base.iterdir() if x.is_dir()):
            for sess_dir in sorted(x for x in test_dir.iterdir() if x.is_dir()):
                for f in sorted(x for x in sess_dir.iterdir() if x.is_dir() and x.name.startswith("Egyed_")):
                    sets = reviewer_sets(load_decisions(f))
                    if len(sets) < 2:
                        continue
                    events = {e["id"]: e for e in load_events(f)["events"]}
                    for a, b in combinations(sorted(sets), 2):
                        common = sorted(set(sets[a]) & set(sets[b]) & set(events))
                        pairs = [(sets[a][i], sets[b][i]) for i in common]
                        if not pairs:
                            continue
                        reviewers.update((a, b))
                        all_pairs.extend(pairs)
                        diffs = [{"id": i, "t": events[i]["t"], "code": events[i].get("code", ""), a: sets[a][i], b: sets[b][i]}
                                 for i in common if sets[a][i] != sets[b][i]]
                        subjects_out.append({"animal": subject_stem(f), "test": test_dir.name, "session": sess_dir.name,
                                             "folder": str(f), "reviewers": [a, b], **cohen_kappa(pairs),
                                             "differences": diffs})
    overall = cohen_kappa(all_pairs)
    overall["label"] = kappa_label(overall["kappa"])
    return {"reviewers": sorted(reviewers), "overall": overall, "subjects": subjects_out}
