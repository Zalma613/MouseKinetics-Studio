"""Jegyzőkönyv: what was done in a project, when, by whom, with which program and engine versions and settings.

Kept as JSON lines in ``<project>/jegyzokonyv.jsonl`` (one event per line, appended). Repeated saves of the same
thing in a short time (the review and the journal save on every change) update the last line instead of adding new
ones. Videos are identified by a fingerprint: size + SHA-256 of their first and last 4 MB, fast even for large files.
"""

from __future__ import annotations

import datetime as dt
import functools
import getpass
import hashlib
import json
import platform
import sys
import threading
from pathlib import Path
from typing import Any, Optional

from . import settings

LOG_FILE = "jegyzokonyv.jsonl"
COALESCE_S = 600
_LOCK = threading.Lock()

ACTIONS = {
    "projekt": "Projekt létrehozva",
    "felvetel": "Felvétel",
    "kalibracio": "Kalibráció mentve",
    "elemzes_indul": "Elemzés indítva",
    "elemzes_kesz": "Elemzés befejezve",
    "atnezes": "Átnézés",
    "statisztika": "Statisztika",
    "naplo": "Napló",
    "export": "Export",
    "allat": "Állat",
    "import": "Videó importálása",
    "import_eredmeny": "Eredmények importálása",
    "hotpad_csippanas": "Hotpad csippanás-idő",
    "hotpad_vegpont": "Hotpad mérés vége",
    "visszaallitas": "Visszaállítás mentésből",
    "kuszob": "Mancsmélység-küszöb",
    "lencse": "Lencsetorzítás bemérése",
}


def studio_version() -> str:
    from .. import __version__  # noqa: PLC0415

    return __version__


@functools.lru_cache(maxsize=1)
def engine_version() -> str:
    """Version of the bundled engine (read once: it changes only with a new program version)."""
    f = Path(__file__).resolve().parents[1] / "engine" / "engine_version.json"
    try:
        return json.loads(f.read_text(encoding="utf-8")).get("version", "")
    except (OSError, ValueError):
        return ""


def user_name() -> str:
    """The active profile, else the name set by an older version, else the computer's account name."""
    from . import profiles  # noqa: PLC0415

    name = profiles.active() or str(settings.load().get("user_name") or "").strip()
    if name:
        return name
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 - no account name available
        return ""


def who(given: str = "") -> str:
    """Who is doing it: the name sent with a request, else the active profile (else the computer's account name)."""
    return (given or "").strip() or user_name()


def fingerprint(path: Path, chunk: int = 4 * 1024 * 1024) -> str:
    p = Path(path)
    size = p.stat().st_size
    h = hashlib.sha256(str(size).encode())
    with p.open("rb") as fh:
        h.update(fh.read(chunk))
        if size > 2 * chunk:
            fh.seek(size - chunk)
            h.update(fh.read(chunk))
    return f"{size}:{h.hexdigest()[:16]}"


def environment() -> dict[str, str]:
    return {"studio": studio_version(), "engine": engine_version(), "python": sys.version.split()[0],
            "platform": f"{platform.system()} {platform.release()}"}


def log(folder: Path, action: str, details: dict[str, Any], who: str = "", key: Optional[str] = None) -> dict[str, Any]:
    """Add an event. With ``key``, an event with the same action and key from the last 10 minutes is updated."""
    now = dt.datetime.now()
    entry = {"time": now.isoformat(timespec="seconds"), "action": action, "who": who or user_name(),
             "studio": studio_version(), "engine": engine_version(), "details": details}
    if key:
        entry["key"] = key
    f = Path(folder) / LOG_FILE
    with _LOCK:
        if key and f.is_file():
            start, last_line = _last_line(f)
            try:
                last = json.loads(last_line) if last_line.strip() else None
                if last is not None:
                    age = (now - dt.datetime.fromisoformat(last["time"])).total_seconds()
                    if last.get("action") == action and last.get("key") == key and last.get("who") == entry["who"] \
                            and age < COALESCE_S:
                        entry["first_time"] = last.get("first_time", last["time"])
                        # only the last line is replaced: the rest of the log is never rewritten (fast, and a crash
                        # here cannot lose the earlier events)
                        with f.open("r+b") as fh:
                            fh.seek(start)
                            fh.truncate()
                            fh.write((json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8"))
                        return entry
            except (ValueError, KeyError, TypeError):
                pass
        with f.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def _last_line(f: Path, block: int = 8192) -> tuple[int, str]:
    """Byte offset and text of the file's last non-empty line, read from the end."""
    with f.open("rb") as fh:
        fh.seek(0, 2)
        end = fh.tell()
        while end > 0:  # trailing newlines
            fh.seek(end - 1)
            if fh.read(1) not in (b"\n", b"\r"):
                break
            end -= 1
        pos, tail = end, b""
        while pos > 0:
            step = min(block, pos)
            pos -= step
            fh.seek(pos)
            tail = fh.read(step) + tail
            cut = tail.rfind(b"\n")
            if cut >= 0:
                return pos + cut + 1, tail[cut + 1:].decode("utf-8", "replace")
        return 0, tail.decode("utf-8", "replace")


def read(folder: Path) -> list[dict[str, Any]]:
    f = Path(folder) / LOG_FILE
    out = []
    if not f.is_file():
        return out
    for line in f.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def summary_text(e: dict[str, Any]) -> str:
    """One line of plain Hungarian for the table."""
    d = e.get("details", {})
    a = e.get("action")
    if a == "projekt":
        return f"{d.get('name', '')} ({d.get('code', '')}), tesztek: {', '.join(d.get('tests', []))}"
    if a == "felvetel":
        return f"{d.get('file', '')} · {d.get('animal', '')} · {d.get('seconds', 0)} s · {d.get('trigger', '')}"
    if a == "kalibracio":
        return f"{d.get('video', '')} · rms {d.get('rms_mm', '–')} mm"
    if a in ("elemzes_indul", "elemzes_kesz"):
        base = f"{d.get('kind_label', d.get('kind', ''))} · {d.get('session', '')} · {d.get('videos', 0)} videó"
        return base + (f" · {d.get('state', '')}" if a == "elemzes_kesz" else "")
    if a == "atnezes":
        s = d.get("summary", {})
        return (f"{d.get('animal', '')} ({d.get('test', '')}, {d.get('session', '')}): {s.get('confirmed', 0)} megerősítve, "
                f"{s.get('rejected', 0)} elvetve, {s.get('added', 0)} hozzáadva, {s.get('open', 0)} nyitott")
    if a == "statisztika":
        s = d.get("summary", {})
        return f"{', '.join(d.get('sessions', []))} · {s.get('tests', 0)} teszt, {s.get('significant_q05', 0)} szignifikáns (q<0,05)"
    if a == "lencse":
        if d.get("removed"):
            return f"{d.get('size', '')}: profil törölve"
        rms = str(d.get("rms_px", "–")).replace(".", ",")
        return f"{d.get('video', '')} · {d.get('size', '')} · {d.get('frames', 0)} képkocka · hiba {rms} px"
    if a == "kuszob":
        parts = [f"{str(d[k]).replace('.', ',')} {k[6:]}" for k in ("depth_mm", "depth_px") if d.get(k) is not None]
        return "küszöb: " + (", ".join(parts) if parts else "alapértelmezett")
    if a == "visszaallitas":
        return f"{d.get('files', 0)} fájl a(z) {d.get('from', '')} mentésből"
    if a == "allat":
        ev = {"uj": "új állat", "elhullott": "elhullott", "kiveve": "kivéve a kísérletből", "el": "újra él (javítás)"}
        txt = f"{d.get('animal', '')}: {ev.get(d.get('event', ''), d.get('event', ''))}"
        return txt + (f" ({d['date']})" if d.get("date") else "") + (f" – {d['reason']}" if d.get("reason") else "")
    if a == "export":
        return f"{', '.join(d.get('formats', []))} · {d.get('files', 0)} fájl"
    if a == "naplo":
        return f"{d.get('date', '')}: {d.get('cells', 0)} érték"
    if a == "azonositas_migracio":
        return f"{d.get('videos', 0)} régi, laza fájlnév-azonosítás javasolt állapotba téve (megerősítés kell)"
    if a == "import":
        who = f" · {d['animal']}" if d.get("animal") else ""
        return f"{d.get('file', '')}{who} ({d.get('matched_by', '')})"
    return ""


def _primary_label(code: str) -> str:
    try:
        from ..modules.stats import stats as st_mod  # noqa: PLC0415

        return next((o["label"] for o in st_mod.primary_options() if o["value"] == code), code)
    except Exception:  # noqa: BLE001 - the code is a fine label
        return code


def methods_text(folder: Path, lang: str = "en") -> str:
    """A methods paragraph from what the log shows was actually done."""
    ev = read(folder)
    by = {}
    for e in ev:
        by.setdefault(e["action"], []).append(e)
    studio = sorted({e.get("studio", "") for e in ev if e.get("studio")})
    engine = sorted({e.get("engine", "") for e in ev if e.get("engine")})
    kinds = sorted({e["details"].get("kind", "") for e in by.get("elemzes_kesz", []) if e["details"].get("state") == "kész"})
    n_videos = sum(e["details"].get("videos", 0) for e in by.get("elemzes_kesz", []) if e["details"].get("state") == "kész")
    reviewed = {(e["details"].get("test"), e["details"].get("session"), e["details"].get("animal")) for e in by.get("atnezes", [])}
    reviewers = sorted({e.get("who", "") for e in by.get("atnezes", []) if e.get("who")})
    last_review: dict[Any, bool] = {}
    for e in by.get("atnezes", []):  # oldest first: the last save of a recording decides
        d = e["details"]
        last_review[(d.get("test"), d.get("session"), d.get("animal"))] = bool(d.get("blind"))
    n_blind = sum(1 for b in last_review.values() if b)
    n_vfr = len({n for e in by.get("elemzes_kesz", []) if e["details"].get("state") == "kész"
                 for n in (e["details"].get("frame_timing") or {})})
    stats = by.get("statisztika", [])
    rec = by.get("felvetel", [])
    sv = ", ".join(studio) or "?"
    ev_ = ", ".join(engine) or "?"
    if lang == "en":
        parts = []
        if rec:
            parts.append(f"Recordings ({len(rec)} videos) were made with MouseKinetics Studio; each was started by the animal's QR-coded ID "
                         "card and named from it automatically.")
        if kinds:
            k = {"letra": "horizontal ladder (static camera)", "letra-mozgo": "horizontal ladder (moving camera)", "hotpad": "hot plate"}
            parts.append(f"Videos ({n_videos}) were analysed with MouseKinetics Studio {sv} using the bundled MouseAnalyzer engine "
                         f"{ev_} ({', '.join(k.get(x, x) for x in kinds)}), with pose estimation on the computer's GPU.")
        if n_vfr:
            parts.append(f"{n_vfr} recording(s) had a variable frame rate; these were analysed from a constant-frame-rate copy "
                         "made from their presentation timestamps, so that event times follow the real time of the recording.")
        if reviewed:
            parts.append(f"Every automatically detected event of {len(reviewed)} recordings was reviewed on the video by "
                         f"{len(reviewers) or 'one'} reviewer(s) and confirmed or rejected; missed events were added by hand.")
            if n_blind:
                parts.append(("The review was blind: " if n_blind == len(last_review) else f"{n_blind} of these recordings were reviewed blind: ")
                             + "the reviewer did not see the animal's identity or the measuring session, and the recordings were "
                             "presented in random order.")
        if stats:
            prim = str((stats[-1]["details"] or {}).get("primary") or "")
            parts.append("Ladder times and speeds were compared with linear mixed models (measure ~ time × group, animal as random intercept, "
                         "plus a random time slope where the data allowed; likelihood-ratio test of the interaction, with a parametric "
                         "bootstrap for the primary endpoint in small groups), fault counts with negative-binomial mixed models "
                         "(offset: log of the number of steps), each with an effect size and 95% confidence interval, and in addition "
                         "ANCOVA (post-measurement ~ baseline + group). Hot-plate latencies, right-censored at the scoring cap, were "
                         "shown with Kaplan–Meier curves and compared with log-rank tests and Cox models (hazard ratios; for repeated "
                         "exposures stratified by exposure, with standard errors clustered by animal). "
                         + (f"The primary endpoint ({_primary_label(prim)}) was fixed before the run; its tests form their own FDR family. " if prim
                            else "No primary endpoint was fixed before the run; all results are exploratory. ")
                         + "All other p values were corrected within their family (Benjamini–Hochberg FDR).")
        return " ".join(parts) or "No analysis has been logged in this project yet."
    parts = []
    if rec:
        parts.append(f"A felvételek ({len(rec)} videó) a MouseKinetics Studióval készültek; mindegyiket az állat QR-kódos ID-kártyája "
                     "indította, és a fájl nevét is a kártyából kapta.")
    if kinds:
        k = {"letra": "létra, álló kamera", "letra-mozgo": "létra, mozgó kamera", "hotpad": "hotpad"}
        parts.append(f"A videókat ({n_videos}) a MouseKinetics Studio {sv} verziójával, a beépített MouseAnalyzer {ev_} motorral "
                     f"elemeztük ({', '.join(k.get(x, x) for x in kinds)}); a testhelyzet-becslés a számítógép GPU-ján futott.")
    if n_vfr:
        parts.append(f"{n_vfr} felvétel képkockasebessége változó volt; ezeket a képkockák valódi időbélyegei alapján készített, "
                     "állandó képkockasebességű másolaton elemeztük, így az események ideje a felvétel valódi idejét követi.")
    if reviewed:
        parts.append(f"{len(reviewed)} felvétel minden automatikusan talált eseményét a videón átnéztük ({len(reviewers) or 1} átnéző), "
                     "megerősítettük vagy elvetettük; a kimaradt eseményeket kézzel vettük fel.")
        if n_blind:
            parts.append(("Az átnézés vakon történt: " if n_blind == len(last_review) else f"Ebből {n_blind} felvételt vakon néztünk át: ")
                         + "az átnéző nem látta az állat azonosítóját és a mérési alkalmat, a felvételek véletlen sorrendben követték "
                         "egymást.")
    if stats:
        prim = str((stats[-1]["details"] or {}).get("primary") or "")
        parts.append("A létra időit és sebességét lineáris kevert modellel hasonlítottuk össze (mutató ~ idő × csoport, állat véletlen "
                     "intercepttel, és ahol az adat elbírta, véletlen időmeredekséggel; a kölcsönhatás likelihood-arány tesztje, kis "
                     "csoportnál az elsődleges végpontra parametrikus bootstrappel), a hibaszámokat negatív binomiális kevert "
                     "modellel (offset: a lépésszám logaritmusa), mindegyiket hatásmérettel és 95%-os megbízhatósági tartománnyal, "
                     "emellett ANCOVA-val (utómérés ~ alapérték + csoport). A pontozási felső határnál cenzúrázott hotpad-időket "
                     "Kaplan–Meier görbével mutattuk be, és log-rank próbával és Cox-modellel hasonlítottuk össze (hazárdhányados; "
                     "ismételt expozíciónál expozíciónként rétegezve, állatonkénti klaszter-robusztus SE-vel). "
                     + (f"Az elsődleges végpontot ({_primary_label(prim)}) a futtatás előtt rögzítettük; próbái külön FDR-családot kaptak. " if prim
                        else "Elsődleges végpontot nem rögzítettünk a futtatás előtt, minden eredmény feltáró jellegű. ")
                     + "A többi p-értéket családonként korrigáltuk (Benjamini–Hochberg FDR).")
    return " ".join(parts) or "Ebben a projektben még nincs naplózott elemzés."
