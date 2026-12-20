"""The guided scoring of the validation sample: what the person at the keyboard has to do next.

Everything is derived from the files, so the guide is the same on every computer and after every restart: there is no
separate progress state to lose. ``guide`` returns the steps with their state and the one to do now (``current``), the
recordings this person still has to score, and, where one is due, the recordings that need the adjudicator.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...core.project import Project
from . import pose_ai, validation_ai, validation_sample

HUMANS_NEEDED = 2


def _label(it: dict[str, Any]) -> str:
    return f"{it['animal']} · {it['session']}" + (" · forrólap" if it.get("kind") == "hotpad" else "")


def guide(p: Project, reviewer: str) -> dict[str, Any]:
    reviewer = (reviewer or "").strip()
    sample = validation_sample.load(p)
    items = (sample or {}).get("items", [])
    scores = {i["folder"]: validation_sample.load_scores(Path(i["folder"])) for i in items}
    done_by = {i["folder"]: {n for n, v in scores[i["folder"]].items() if v["complete"]} for i in items}
    humans = sorted({n for names in done_by.values() for n in names})
    # per recording: this person scores what they have not done yet and fewer than two people have finished
    mine_done = sum(1 for i in items if reviewer and reviewer in done_by[i["folder"]])
    mine_todo = [{"folder": i["folder"], "label": _label(i), "kind": i.get("kind", "letra")}
                 for i in items if reviewer and reviewer not in done_by[i["folder"]] and len(done_by[i["folder"]]) < HUMANS_NEEDED]
    assigned = mine_done + len(mine_todo)
    # recordings two people finished whose differing marks nobody has decided yet (and the viewer is not one of the two)
    adj = []
    for i in items:
        if i.get("kind", "letra") != "letra" or len(done_by[i["folder"]]) < HUMANS_NEEDED:
            continue
        f = Path(i["folder"])
        if validation_sample.disagreements(f) and not validation_sample.load_adjudication(f).get("complete"):
            adj.append({"folder": i["folder"], "label": _label(i), "mine": reviewer in done_by[i["folder"]]})
    adj_for_me = [a for a in adj if not a["mine"]]
    ladder = [i for i in items if i.get("kind", "letra") == "letra"]
    ai_todo = [i for i in ladder if not validation_ai.load(Path(i["folder"]))]
    st = pose_ai.ai_settings_public()
    ai_ready = bool(st.get("configured"))
    two_done = sum(1 for i in items if len(done_by[i["folder"]]) >= HUMANS_NEEDED)
    all_two = bool(items) and two_done == len(items)

    steps = [
        {"key": "draw", "title": "Minta kisorsolása",
         "state": "done" if items else "todo",
         "text": (f"Kisorsolva: {len(items)} felvétel (mag {sample.get('seed')})." if items else
                  "Sorsold ki a felvételek véletlen részét. Ezt csak egyszer kell megtenni.")},
        {"key": "me", "title": "Ki pontoz?",
         "state": "done" if reviewer else "todo",
         "text": (f"Most {reviewer} pontoz. A pontozás a profilnévhez kötődik." if reviewer else
                  "Válassz profilt (bal alul: „Choose a profile”). Ez a neved a pontozásban.")},
        {"key": "score", "title": "Videók pontozása",
         "state": "done" if items and reviewer and not mine_todo else ("todo" if items and reviewer else "wait"),
         "text": (f"{mine_done} / {assigned} kész. Következő: {mine_todo[0]['label']}." if mine_todo else
                  ("Mind a(z) %d videót végigpontoztad." % len(items) if items and reviewer and mine_done == len(items) else
                   "Minden rád eső videót végigpontoztál (%d db)." % mine_done if items and reviewer and mine_done else
                   "Ehhez nem kell pontoznod: már ketten pontoztak." if items and reviewer else "")),
         "detail": "Játszd le a videót, és minden hibánál jelöld meg (S billentyű az aktuális időpontnál). A végén pipáld ki a „Végignéztem” jelölőt, akkor is, ha nem volt hiba. Forrólapnál add meg a stopperrel mért latenciát."},
        {"key": "second", "title": "Második pontozó",
         "state": "done" if len(humans) >= HUMANS_NEEDED and all_two else ("todo" if items and reviewer and not mine_todo else "wait"),
         "text": (f"Két pontozó kész: {', '.join(humans)}." if all_two else
                  (f"Eddig pontozott: {', '.join(humans) or 'senki'}. Váltson profilt egy MÁSIK ember (bal alul), és ugyanezt ismételje meg: "
                   "nem láthatja az első jelöléseit." if items else ""))},
        {"key": "adjudicate", "title": "Eltérések eldöntése",
         "state": "wait" if not all_two else ("done" if not adj else "todo"),
         "text": ("Nincs eldöntendő eltérés." if all_two and not adj else
                  (f"{len(adj)} felvételen eltér a két pontozó jelölése. A döntnök egy harmadik ember legyen." if adj else ""))},
        {"key": "ai", "title": "AI-pontozó (nem kötelező)",
         "state": "done" if ladder and not ai_todo else "opt" if items else "wait",
         "text": ("Az AI mind a(z) %d létra-videót végignézte." % len(ladder) if ladder and not ai_todo else
                  ("Az AI is végignézheti a videókat a te jelöléseid nélkül, és a riport megmutatja, mennyire egyezik veletek. "
                   + ("" if ai_ready else "Előbb állítsd be az AI API-kulcsot (Beállítások).")) if items else "")},
        {"key": "report", "title": "Riport",
         "state": "done" if all_two and not adj else "wait",
         "text": "A riport lent, a kártya alján látható." if all_two and not adj else "A pontozások és az eltérések eldöntése után jelenik meg."},
    ]
    order = ["draw", "me", "score", "second", "adjudicate", "report"]
    current = next((s["key"] for k in order for s in steps if s["key"] == k and s["state"] == "todo"), "report")
    return {"steps": steps, "current": current, "reviewer": reviewer, "humans": humans, "total": len(items),
            "mine_done": mine_done, "assigned": assigned, "mine_todo": mine_todo, "adjudicate": adj_for_me, "adjudicate_all": len(adj),
            "ai_todo": [{"folder": i["folder"], "label": _label(i)} for i in ai_todo], "ai_ready": ai_ready}


