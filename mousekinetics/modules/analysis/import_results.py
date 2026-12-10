"""Import existing MouseAnalyzer per-subject result folders into a Studio project."""

from __future__ import annotations

import csv
import os
import re
import shutil
from pathlib import Path
from typing import Any, Optional

from ...core.animals import write_animals
from ...core.naming import clean_part, parse_filename
from ...core.project import ANIMALS_FILE, Project
from .inventory import RESULTS_DIR, STAGING_DIR, VIDEO_EXTS, staged_stem

_TRIAL_RE = re.compile(r"^(.*)_p(\d+)$", re.IGNORECASE)


def _strip_subject_dir_name(name: str) -> tuple[str, str]:
    """Return ``(raw_stem, kind_hint)`` from an ``Egyed_*`` directory name."""
    if name.endswith("_hotpad"):
        return name[len("Egyed_"):-len("_hotpad")], "hotpad"
    if name.endswith("_eredmenyek"):
        return name[len("Egyed_"):-len("_eredmenyek")], "letra"
    return name[len("Egyed_"):], ""


def detect_subject_folders(src: Path) -> tuple[str, list[Path]]:
    """Locate ``Egyed_*_eredmenyek`` or ``Egyed_*_hotpad`` directories and infer test type."""
    if src.is_dir() and src.name.startswith("Egyed_"):
        if src.name.endswith("_hotpad"):
            return "hotpad", [src]
        if src.name.endswith("_eredmenyek"):
            return "letra", [src]

    hot = sorted(x for x in src.iterdir() if x.is_dir() and x.name.startswith("Egyed_") and x.name.endswith("_hotpad"))
    let = sorted(x for x in src.iterdir() if x.is_dir() and x.name.startswith("Egyed_") and x.name.endswith("_eredmenyek"))
    if not hot and not let:
        raise ValueError("Ebben a mappában nem találhatók MouseAnalyzer-eredménymappák (Egyed_*_eredmenyek vagy Egyed_*_hotpad).")
    if len(hot) > len(let):
        return "hotpad", hot
    return "letra", let


def _split_trial(raw_stem: str) -> tuple[str, int]:
    m = _TRIAL_RE.match(raw_stem)
    if m and m.group(1):
        return m.group(1), max(1, int(m.group(2)))
    return raw_stem, 1


def match_animal_id(raw_stem: str, known_ids: list[str]) -> tuple[str, int, bool]:
    """Match an external MouseAnalyzer folder stem to an animal ID in ``allatok.csv``."""
    base_raw, trial = _split_trial(raw_stem)
    by_upper = {k.strip().upper(): k.strip() for k in known_ids if k.strip()}

    if base_raw.strip().upper() in by_upper:
        return by_upper[base_raw.strip().upper()], trial, True

    parsed = parse_filename(f"{raw_stem}.mp4")
    if parsed is not None:
        p_id = parsed.animal.strip()
        if p_id.upper() in by_upper:
            return by_upper[p_id.upper()], parsed.trial, True
        return clean_part(p_id), parsed.trial, False

    # Tokenize or match leading numeric/alphanumeric ID (e.g. "27extra" -> "27" if "27" is known)
    tokens = [t for t in re.split(r"[_\-\s]+", base_raw) if t]
    for tok in tokens:
        if tok.upper() in by_upper:
            return by_upper[tok.upper()], trial, True
    m_lead = re.match(r"^([A-Za-z]?\d+)", base_raw)
    if m_lead and m_lead.group(1).upper() in by_upper:
        return by_upper[m_lead.group(1).upper()], trial, True

    cleaned = clean_part(base_raw)
    if cleaned.upper() in by_upper:
        return by_upper[cleaned.upper()], trial, True
    return cleaned, trial, False


def _read_video_name_from_csv(sub_dir: Path) -> str:
    for p in sorted(sub_dir.glob("*.csv")):
        if p.name.startswith("._"):
            continue
        try:
            with p.open(encoding="utf-8-sig", newline="") as fh:
                sample = fh.read(2048)
                fh.seek(0)
                delim = ";" if sample.count(";") >= sample.count(",") else ","
                row = next(csv.DictReader(fh, delimiter=delim), None)
                if row and (row.get("Video_Fajl") or "").strip():
                    return Path(row["Video_Fajl"].strip()).name
        except (OSError, ValueError):
            continue
    return ""


def _find_matching_video(sub_dir: Path, raw_stem: str, animal_id: str, search_dirs: list[Path]) -> Optional[Path]:
    csv_vid = _read_video_name_from_csv(sub_dir)
    wanted_names = {csv_vid.lower()} if csv_vid else set()
    base_raw, _ = _split_trial(raw_stem)
    wanted_stems = {
        s.lower()
        for s in (raw_stem, base_raw, animal_id, Path(csv_vid).stem if csv_vid else "")
        if s
    }

    for d in search_dirs:
        if not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            if not f.is_file() or f.name.startswith("._") or f.suffix.lower() not in VIDEO_EXTS:
                continue
            low_name = f.name.lower()
            if low_name.endswith("_audit.mp4") or low_name == "_elonezet.mp4":
                continue
            if low_name in wanted_names or f.stem.lower() in wanted_stems:
                return f.resolve()
    return None


def preview_import(p: Project, folder: str, video_folder: str = "", test_override: str = "") -> dict[str, Any]:
    """Inspect a pre-analyzed MouseAnalyzer directory and report subjects, test type, and matched videos."""
    src = Path(str(folder or "").strip()).expanduser().resolve()
    if not src.is_dir():
        raise ValueError(f"A mappa nem található: {folder}")

    detected_test, dirs = detect_subject_folders(src)
    test = test_override.strip().lower() if test_override.strip().lower() in ("letra", "hotpad") else detected_test
    _, rows = p.animals()
    known_ids = [r["Egyed_ID"].strip() for r in rows if (r.get("Egyed_ID") or "").strip()]

    search_dirs: list[Path] = []
    if video_folder.strip():
        vf = Path(video_folder.strip()).expanduser().resolve()
        if vf.is_dir():
            search_dirs.append(vf)
    search_dirs.extend([src, src / STAGING_DIR, src.parent, p.folder / "felvetelek"])

    items: list[dict[str, Any]] = []
    for d in dirs:
        raw_stem, _ = _strip_subject_dir_name(d.name)
        animal, trial, matched = match_animal_id(raw_stem, known_ids)
        video = _find_matching_video(d, raw_stem, animal, search_dirs)
        n_files = sum(1 for x in d.iterdir() if x.is_file() and not x.name.startswith("._"))
        items.append({
            "src_path": str(d),
            "src_name": d.name,
            "raw_stem": raw_stem,
            "animal": animal,
            "trial": trial,
            "matched": matched,
            "video": str(video) if video else None,
            "video_name": video.name if video else None,
            "files": n_files,
        })

    return {
        "folder": str(src),
        "test": test,
        "count": len(items),
        "unknown_count": sum(1 for x in items if not x["matched"]),
        "videos_found": sum(1 for x in items if x["video"]),
        "items": items,
    }


def _normalize_subject_csvs(folder: Path, animal: str) -> None:
    """Update ``Egyed_ID`` column in copied subject CSV files to match the Studio animal ID."""
    for p in sorted(folder.glob("*.csv")):
        if p.name.startswith("._"):
            continue
        try:
            with p.open(encoding="utf-8-sig", newline="") as fh:
                sample = fh.read(2048)
                fh.seek(0)
                delim = ";" if sample.count(";") >= sample.count(",") else ","
                rd = csv.DictReader(fh, delimiter=delim)
                fields = list(rd.fieldnames or [])
                if "Egyed_ID" not in fields:
                    continue
                rows = list(rd)
        except (OSError, ValueError):
            continue
        for r in rows:
            r["Egyed_ID"] = animal
        tmp = p.with_suffix(".csv.tmp")
        with tmp.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, delimiter=delim, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        tmp.replace(p)


def _link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() or dst.is_symlink():
        dst.unlink()
    try:
        os.symlink(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _rebuild_hotpad_summary(dest_root: Path) -> None:
    """Merge per-animal ``*_hotpad_osszesito.csv`` into session ``Hotpad_Osszesito.csv``."""
    cols: list[str] = []
    merged: list[dict[str, str]] = []
    for sub in sorted(dest_root.glob("Egyed_*_hotpad")):
        hits = sorted(x for x in sub.glob("*_hotpad_osszesito.csv") if not x.name.startswith("._"))
        if not hits:
            continue
        try:
            with hits[0].open(encoding="utf-8-sig", newline="") as fh:
                rd = csv.DictReader(fh, delimiter=";")
                flds = list(rd.fieldnames or [])
                for f in flds:
                    if f not in cols:
                        cols.append(f)
                merged.extend(rd)
        except (OSError, ValueError):
            continue
    if not cols or not merged:
        return
    out = dest_root / "Hotpad_Osszesito.csv"
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(merged)


def import_folder(
    p: Project,
    folder: str,
    session: str,
    test: str = "",
    video_folder: str = "",
    add_unknown: bool = True,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Copy a MouseAnalyzer output directory into ``eredmenyek/<test>/<session>/``."""
    sess = p.session(session)
    if sess is None:
        raise ValueError(f"Ismeretlen mérési alkalom: {session}")

    prev = preview_import(p, folder, video_folder, test_override=test)
    eff_test = prev["test"]
    dest_root = p.folder / RESULTS_DIR / eff_test / sess.key
    dest_root.mkdir(parents=True, exist_ok=True)
    suffix = "_hotpad" if eff_test == "hotpad" else "_eredmenyek"

    imported = 0
    skipped = 0
    videos_linked = 0
    unknown_ids: list[str] = []

    for it in prev["items"]:
        animal = it["animal"]
        trial = int(it.get("trial") or 1)
        stem = staged_stem(animal, trial)
        src_sub = Path(it["src_path"])
        dst = dest_root / f"Egyed_{stem}{suffix}"

        if dst.exists():
            if not overwrite:
                skipped += 1
                continue
            shutil.rmtree(dst)

        shutil.copytree(src_sub, dst, ignore=shutil.ignore_patterns("._*", ".DS_Store"))
        _normalize_subject_csvs(dst, animal)
        imported += 1

        if not it["matched"] and animal not in unknown_ids:
            unknown_ids.append(animal)

        if it.get("video"):
            vsrc = Path(it["video"])
            _link_or_copy(vsrc, dest_root / STAGING_DIR / f"{stem}{vsrc.suffix}")
            videos_linked += 1

    src_dir = Path(prev["folder"])
    if eff_test == "hotpad":
        _rebuild_hotpad_summary(dest_root)
    if (src_dir / "_kalibracio").is_dir() and not (dest_root / "_kalibracio").exists():
        shutil.copytree(src_dir / "_kalibracio", dest_root / "_kalibracio", ignore=shutil.ignore_patterns("._*", ".DS_Store"))

    added_animals: list[str] = []
    if add_unknown and unknown_ids:
        cols, rows = p.animals()
        existing = {r["Egyed_ID"].strip().upper() for r in rows if (r.get("Egyed_ID") or "").strip()}
        for aid in unknown_ids:
            if aid.upper() not in existing:
                row = {c: "" for c in cols}
                row["Egyed_ID"] = aid
                row["Bevon"] = "igen"
                rows.append(row)
                existing.add(aid.upper())
                added_animals.append(aid)
        if added_animals:
            write_animals(p.folder / ANIMALS_FILE, cols, rows)

    return {
        "test": eff_test,
        "session": sess.key,
        "imported": imported,
        "skipped": skipped,
        "videos_linked": videos_linked,
        "added_animals": added_animals,
        "dest": str(dest_root),
    }
