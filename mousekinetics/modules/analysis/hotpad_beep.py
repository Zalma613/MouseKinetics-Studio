#!/usr/bin/env python3
"""Audio beep latency measurement for Hot Plate (Hotpad) recordings.

Laboratory hot-plate devices typically emit a sharp narrowband tone (beep) when
starting the timer and/or when stopping at nociception. This standalone module
extracts the mono audio track from a video via FFmpeg (or reads WAV directly),
detects sustained narrowband buzzer tones, pairs Start & Stop beeps, and writes
or updates standard Hotpad result tables (``*_hotpad_osszesito.csv``,
``*_hotpad_esemenyek.csv``, ``Hotpad_Osszesito.csv``, ``Hotpad_Osszes_Esemeny.csv``).

Zero relative imports: can be imported by the studio AND invoked as a CLI
script by ``jobs.py`` under the engine's Python environment.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import re
import shutil
import subprocess
import sys
import wave
from pathlib import Path
from typing import Any, Optional

import numpy as np

VIDEO_EXTS = {".mov", ".mp4", ".m4v", ".avi", ".mkv", ".mts", ".m2ts", ".wav"}
BEEP_CODES = {"BEEP_START", "BEEP_STOP"}
BEEP_CACHE_SUFFIX = "_hang_csippanas.json"
SOURCE_BEEP = "HANG_CSIPPANAS"

SUMMARY_HEADERS = [
    "Egyed_ID", "Video_Fajl", "Video_Hossz_mp",
    "Kezdes_t0_mp", "Veg_t_end_mp", "Meresi_Idotartam_mp", "Cutoff_Elerve",
    "Elso_Anomalia_Rel_mp", "Elso_Anomalia_Video_mp", "Elso_Anomalia_Tipus",
    "Elso_Agaskodas_Rel_mp", "Elso_Labnyalogatas_Rel_mp", "Elso_Ugras_Rangas_Rel_mp",
    "Osszes_Esemeny_Db", "Agaskodas_Db", "Labnyalogatas_Db", "Ugras_Rangas_Db",
    "Esemenyek_Idopontjai_Rel_mp", "Pose_Motor",
    "Elso_Nociceptiv_Rel_mp", "Elso_Nociceptiv_Tipus",
    "Allat_Ideje_mp", "Allat_Ideje_Forras", "Latencia_Mod", "Kivetel_Latencia_mp",
    "Kivetel_Elotti_Reakcio_Rel_mp", "Kivetel_Elotti_Reakcio_Tipus", "Figyelmeztetes",
    "Cutoff_mp", "Pontozasi_Plafon_mp",
]

EVENTS_HEADERS = [
    "Egyed_ID", "Video_Fajl", "Esemeny_Sorszam", "Tipus", "Tipus_Kod",
    "Kezdet_Rel_mp", "Veg_Rel_mp", "Idotartam_mp", "Csucs_Rel_mp",
    "Kezdet_Video_mp", "Veg_Video_mp", "Megbizhatosag", "Ervenyes",
]


def _log(msg: str) -> None:
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "utf-8"
        print(msg.encode(enc, errors="replace").decode(enc), flush=True)


def _safe_id(raw: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", str(raw or "").strip()).strip("_")
    return s or "ismeretlen"


def _fmt_num(val: Optional[float], fmt: str = "{:.2f}") -> str:
    if val is None:
        return ""
    return fmt.format(float(val))


def _num(v: Any) -> Optional[float]:
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def ffmpeg_exe() -> Optional[str]:
    """Return system ffmpeg or imageio-ffmpeg executable if available."""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg  # noqa: PLC0415

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - optional dependency: no ffmpeg means no beep detection, which the caller reports
        return None


def _read_wav_pcm(wav_path: Path, sample_rate: int = 16000) -> tuple[np.ndarray, int]:
    """Read uncompressed PCM WAV cleanly using Python stdlib + NumPy."""
    with wave.open(str(wav_path), "rb") as wf:
        n_ch = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        orig_sr = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
    if not raw or orig_sr <= 0:
        raise ValueError("A hangfájl üres vagy sérült.")
    if sampwidth == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sampwidth == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Nem támogatott WAV bitmélység: {sampwidth * 8} bit")
    if n_ch > 1:
        usable = (data.size // n_ch) * n_ch
        data = data[:usable].reshape(-1, n_ch).mean(axis=1)
    if orig_sr != sample_rate and data.size > 1:
        t_old = np.linspace(0.0, (data.size - 1) / float(orig_sr), num=data.size, dtype=np.float64)
        n_new = max(1, int(round(data.size * float(sample_rate) / float(orig_sr))))
        t_new = np.linspace(0.0, t_old[-1], num=n_new, dtype=np.float64)
        data = np.interp(t_new, t_old, data).astype(np.float32)
    return data, int(sample_rate)


def extract_audio_pcm(media_path: Path, sample_rate: int = 16000) -> tuple[np.ndarray, int]:
    """Extract mono float32 PCM samples in [-1, 1] from a video or WAV file."""
    path = Path(media_path)
    if not path.is_file():
        raise FileNotFoundError(f"A fájl nem található: {path}")
    if path.suffix.lower() == ".wav":
        return _read_wav_pcm(path, sample_rate=sample_rate)

    exe = ffmpeg_exe()
    if exe is None:
        raise RuntimeError("Nincs FFmpeg ezen a gépen (pip install imageio-ffmpeg)")
    cmd = [
        exe, "-v", "error", "-i", str(path),
        "-vn", "-ac", "1", "-ar", str(int(sample_rate)),
        "-f", "s16le", "pipe:1",
    ]
    res = subprocess.run(cmd, capture_output=True, check=False)
    if res.returncode != 0:
        err = res.stderr.decode("utf-8", errors="replace").strip().splitlines()
        detail = err[-1] if err else f"kód {res.returncode}"
        raise RuntimeError(f"A hangsáv nem olvasható ki: {detail}")
    samples = np.frombuffer(res.stdout, dtype="<i2").astype(np.float32) / 32768.0
    if samples.size == 0:
        raise ValueError("A videóban nincs hangsáv, vagy nem olvasható ki a hang.")
    return samples, int(sample_rate)


def _bridge_short_gaps(mask: np.ndarray, max_gap_frames: int) -> np.ndarray:
    """Fill short False gaps up to max_gap_frames between True regions."""
    out = mask.copy()
    if max_gap_frames <= 0 or out.size < 3:
        return out
    i = 0
    n = out.size
    while i < n:
        if out[i]:
            j = i + 1
            while j < n and not out[j] and (j - i - 1) <= max_gap_frames:
                j += 1
            if j < n and out[j] and (j - i - 1) <= max_gap_frames:
                out[i:j] = True
                i = j
                continue
        i += 1
    return out


def detect_beeps(
    samples: np.ndarray,
    sr: int = 16000,
    freq_min: float = 800.0,
    freq_max: float = 6000.0,
    min_snr_db: float = 12.0,
    min_dur_ms: float = 40.0,
    max_dur_ms: float = 2500.0,
    min_gap_ms: float = 200.0,
    max_freq_std_hz: float = 120.0,
    env_bins: int = 180,
) -> tuple[list[dict[str, Any]], list[float]]:
    """Detect narrowband buzzer beeps in a 1D mono signal using pure NumPy STFT."""
    x = np.asarray(samples, dtype=np.float32).ravel()
    n_fft = 512
    hop = 128
    if x.size < n_fft:
        return [], [0.0] * max(1, int(env_bins))

    frames = np.lib.stride_tricks.sliding_window_view(x, n_fft)[::hop]
    n_frames = frames.shape[0]
    if n_frames == 0:
        return [], [0.0] * max(1, int(env_bins))

    win = np.hanning(n_fft).astype(np.float32)
    spec = np.fft.rfft(frames * win[None, :], axis=1)
    power = (spec.real ** 2 + spec.imag ** 2).astype(np.float64)

    freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sr))
    f_lo = max(100.0, float(freq_min))
    f_hi = min(float(sr) * 0.49, float(freq_max))
    if f_hi <= f_lo + 40.0:
        f_hi = min(float(sr) * 0.49, f_lo + 200.0)
    band_idx = np.where((freqs >= f_lo) & (freqs <= f_hi))[0]
    if band_idx.size < 3:
        band_idx = np.where(freqs >= 100.0)[0]

    band_p = power[:, band_idx]
    n_band = band_p.shape[1]
    pk_local = np.argmax(band_p, axis=1)
    pk_pow = band_p[np.arange(n_frames), pk_local]

    # Exclude +/- guard bins around the peak so narrowband floor estimate is clean.
    guard = 3 if n_band >= 12 else 1
    k_grid = np.arange(n_band)[None, :]
    bg_mask = np.abs(k_grid - pk_local[:, None]) > guard
    masked_bg = np.where(bg_mask, band_p, np.nan)
    noise_floor = np.nanmedian(masked_bg, axis=1)
    noise_floor = np.where(np.isfinite(noise_floor), noise_floor, 1e-12)

    tonality_db = 10.0 * np.log10((pk_pow + 1e-12) / (noise_floor + 1e-12))
    global_floor = max(float(np.percentile(pk_pow, 20)), 1e-9)
    rel_level_db = 10.0 * np.log10((pk_pow + 1e-12) / global_floor)

    # Parabolic peak frequency interpolation on log-power.
    bin_hz = float(sr) / float(n_fft)
    log_band = np.log(band_p + 1e-12)
    delta = np.zeros(n_frames, dtype=np.float64)
    inner = (pk_local > 0) & (pk_local < (n_band - 1))
    if np.any(inner):
        ii = np.where(inner)[0]
        kk = pk_local[ii]
        y_l = log_band[ii, kk - 1]
        y_c = log_band[ii, kk]
        y_r = log_band[ii, kk + 1]
        denom = y_l - 2.0 * y_c + y_r
        safe_d = np.where(np.abs(denom) > 1e-9, 0.5 * (y_l - y_r) / denom, 0.0)
        delta[ii] = np.clip(safe_d, -0.5, 0.5)
    pk_freq = (band_idx[pk_local].astype(np.float64) + delta) * bin_hz

    active = (tonality_db >= float(min_snr_db)) & (rel_level_db >= 8.0) & (pk_pow >= 1e-7)
    max_gap_fr = max(1, int(round(0.025 * float(sr) / float(hop))))
    active = _bridge_short_gaps(active, max_gap_fr)

    raw_beeps: list[dict[str, Any]] = []
    i = 0
    while i < n_frames:
        if not active[i]:
            i += 1
            continue
        j = i
        while j + 1 < n_frames and active[j + 1]:
            j += 1
        t_start = float(i * hop) / float(sr)
        t_end = float(j * hop + n_fft) / float(sr)
        dur_ms = (t_end - t_start) * 1000.0
        if float(min_dur_ms) <= dur_ms <= float(max_dur_ms):
            seg_freqs = pk_freq[i : j + 1]
            freq_med = float(np.median(seg_freqs))
            freq_std = float(np.std(seg_freqs))
            if freq_std <= float(max_freq_std_hz):
                raw_beeps.append({
                    "t_start": round(t_start, 3),
                    "t_end": round(t_end, 3),
                    "duration_ms": round(dur_ms, 1),
                    "freq_hz": round(freq_med, 1),
                    "snr_db": round(float(np.max(tonality_db[i : j + 1])), 1),
                    "level_db": round(float(np.max(rel_level_db[i : j + 1])), 1),
                })
        i = j + 1

    # Merge fragments close in time with matching frequency (double-chirp buzzers).
    merged: list[dict[str, Any]] = []
    for b in raw_beeps:
        if (
            merged
            and (b["t_start"] - merged[-1]["t_end"]) * 1000.0 < float(min_gap_ms)
            and abs(b["freq_hz"] - merged[-1]["freq_hz"]) <= 150.0
        ):
            prev = merged[-1]
            prev["t_end"] = max(prev["t_end"], b["t_end"])
            prev["duration_ms"] = round((prev["t_end"] - prev["t_start"]) * 1000.0, 1)
            prev["snr_db"] = round(max(prev["snr_db"], b["snr_db"]), 1)
            prev["level_db"] = round(max(prev["level_db"], b["level_db"]), 1)
            prev["freq_hz"] = round(0.5 * (prev["freq_hz"] + b["freq_hz"]), 1)
        else:
            merged.append(b)

    # Compact normalized beep-prominence envelope for UI mini waveform.
    score_curve = np.clip((tonality_db - 4.0) / 22.0, 0.0, 1.0) * (rel_level_db >= 6.0)
    bins = max(16, int(env_bins))
    if n_frames <= bins:
        envelope = [round(float(v), 3) for v in score_curve]
    else:
        edges = np.linspace(0, n_frames, num=bins + 1, dtype=int)
        envelope = [
            round(float(np.max(score_curve[edges[k] : max(edges[k] + 1, edges[k + 1])])), 3)
            for k in range(bins)
        ]
    return merged, envelope


def pair_start_stop_beeps(
    beeps: list[dict[str, Any]],
    cutoff_s: float = 30.0,
    min_latency_s: float = 0.5,
) -> dict[str, Any]:
    """Select the best matching Start/Stop beep pair from detected beeps."""
    if not beeps:
        return {
            "status": "none",
            "start_beep": None,
            "stop_beep": None,
            "t_start": None,
            "t_stop": None,
            "raw_latency_s": None,
            "latency_s": None,
            "censored": False,
            "note": "Nem található csippanás a hangsávban.",
        }
    if len(beeps) == 1:
        b0 = beeps[0]
        return {
            "status": "single",
            "start_beep": b0,
            "stop_beep": None,
            "t_start": b0["t_start"],
            "t_stop": None,
            "raw_latency_s": None,
            "latency_s": None,
            "censored": False,
            "note": "Csak 1 csippanás hallható — az Átnézésben pontosítható a kezdés és a vég.",
        }

    max_span = float(cutoff_s) + 5.0
    best_score = -1e18
    best_pair: Optional[tuple[dict[str, Any], dict[str, Any]]] = None
    for i in range(len(beeps)):
        for j in range(i + 1, len(beeps)):
            b1, b2 = beeps[i], beeps[j]
            dt_s = float(b2["t_start"]) - float(b1["t_start"])
            if dt_s < float(min_latency_s) or dt_s > max_span:
                continue
            df = abs(float(b1["freq_hz"]) - float(b2["freq_hz"]))
            freq_bonus = 30.0 if df <= 150.0 else max(0.0, 15.0 - df / 40.0)
            snr_score = 0.5 * (float(b1["snr_db"]) + float(b2["snr_db"]))
            adj_bonus = 4.0 if j == i + 1 else 0.0
            score = freq_bonus + snr_score + adj_bonus
            if score > best_score:
                best_score = score
                best_pair = (b1, b2)

    if best_pair is not None:
        b1, b2 = best_pair
        raw_dt = round(float(b2["t_start"]) - float(b1["t_start"]), 3)
        censored = raw_dt >= float(cutoff_s)
        lat = round(min(raw_dt, float(cutoff_s)), 3)
        note = (
            f"Csippanás-pár felismerve ({b1['t_start']:.2f} s → {b2['t_start']:.2f} s, "
            f"~{b1['freq_hz']:.0f} Hz)"
        )
        return {
            "status": "pair",
            "start_beep": b1,
            "stop_beep": b2,
            "t_start": b1["t_start"],
            "t_stop": b2["t_start"],
            "raw_latency_s": raw_dt,
            "latency_s": lat,
            "censored": censored,
            "note": note,
        }

    b1, b2 = beeps[0], beeps[1]
    raw_dt = round(float(b2["t_start"]) - float(b1["t_start"]), 3)
    return {
        "status": "unpaired",
        "start_beep": b1,
        "stop_beep": b2,
        "t_start": b1["t_start"],
        "t_stop": b2["t_start"],
        "raw_latency_s": raw_dt,
        "latency_s": round(min(max(0.0, raw_dt), float(cutoff_s)), 3),
        "censored": raw_dt >= float(cutoff_s),
        "note": "Több csippanás hallható, de kívül esnek a várt időablakon — ellenőrizd az Átnézésben.",
    }


def detect_video_beeps(
    media_path: Path,
    freq_min: float = 800.0,
    freq_max: float = 6000.0,
    min_snr_db: float = 12.0,
    cutoff_s: float = 30.0,
    min_dur_ms: float = 40.0,
    max_dur_ms: float = 2500.0,
    min_gap_ms: float = 200.0,
) -> dict[str, Any]:
    """Extract audio and detect Hotpad buzzer beeps in a recording."""
    samples, sr = extract_audio_pcm(media_path, sample_rate=16000)
    duration_s = round(float(samples.size) / float(sr), 3)
    beeps, envelope = detect_beeps(
        samples, sr=sr, freq_min=freq_min, freq_max=freq_max, min_snr_db=min_snr_db,
        min_dur_ms=min_dur_ms, max_dur_ms=max_dur_ms, min_gap_ms=min_gap_ms,
    )
    suggestion = pair_start_stop_beeps(beeps, cutoff_s=cutoff_s)
    return {
        "beeps": beeps,
        "suggestion": suggestion,
        "duration_s": duration_s,
        "envelope": envelope,
        "params": {
            "freq_min": float(freq_min),
            "freq_max": float(freq_max),
            "min_snr_db": float(min_snr_db),
            "cutoff_s": float(cutoff_s),
        },
        "updated": dt.datetime.now().isoformat(timespec="seconds"),
    }


def _read_csv_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        sample = fh.read(4096)
        fh.seek(0)
        delim = ";" if sample.count(";") >= sample.count(",") else ","
        rd = csv.DictReader(fh, delimiter=delim)
        return list(rd.fieldnames or []), list(rd)


def _write_csv_rows(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def rebuild_hotpad_session_csvs(session_dir: Path) -> None:
    """Rebuild session-level ``Hotpad_Osszesito.csv`` and ``Hotpad_Osszes_Esemeny.csv``."""
    sum_cols: list[str] = list(SUMMARY_HEADERS)
    sum_rows: list[dict[str, str]] = []
    ev_cols: list[str] = list(EVENTS_HEADERS)
    ev_rows: list[dict[str, str]] = []
    for sub in sorted(session_dir.glob("Egyed_*_hotpad")):
        if not sub.is_dir():
            continue
        shits = sorted(x for x in sub.glob("*_hotpad_osszesito.csv") if not x.name.startswith("._"))
        if shits:
            try:
                flds, rows = _read_csv_rows(shits[0])
                for f in flds:
                    if f not in sum_cols:
                        sum_cols.append(f)
                sum_rows.extend(rows)
            except (OSError, ValueError):
                pass
        ehits = sorted(x for x in sub.glob("*_hotpad_esemenyek.csv") if not x.name.startswith("._"))
        if ehits:
            try:
                flds, rows = _read_csv_rows(ehits[0])
                for f in flds:
                    if f not in ev_cols:
                        ev_cols.append(f)
                ev_rows.extend(rows)
            except (OSError, ValueError):
                pass
    if sum_rows:
        _write_csv_rows(session_dir / "Hotpad_Osszesito.csv", sum_cols, sum_rows)
    if ev_rows or sum_rows:
        _write_csv_rows(session_dir / "Hotpad_Osszes_Esemeny.csv", ev_cols, ev_rows)


def _beep_event_row(
    sid: str, vname: str, seq: int, code: str, label: str, t_vid: float, t0: float, dur_s: float = 0.15, conf: float = 1.0,
) -> dict[str, str]:
    rel = t_vid - t0
    return {
        "Egyed_ID": sid,
        "Video_Fajl": vname,
        "Esemeny_Sorszam": str(seq),
        "Tipus": label,
        "Tipus_Kod": code,
        "Kezdet_Rel_mp": _fmt_num(rel),
        "Veg_Rel_mp": _fmt_num(rel + dur_s),
        "Idotartam_mp": _fmt_num(dur_s),
        "Csucs_Rel_mp": _fmt_num(rel + 0.5 * dur_s),
        "Kezdet_Video_mp": _fmt_num(t_vid),
        "Veg_Video_mp": _fmt_num(t_vid + dur_s),
        "Megbizhatosag": _fmt_num(conf, "{:.3f}"),
        "Ervenyes": "Igen",
    }


def _subject_id_from_folder(folder: Path) -> str:
    n = folder.name
    if n.startswith("Egyed_"):
        n = n[len("Egyed_"):]
    for suf in ("_hotpad", "_eredmenyek"):
        if n.endswith(suf):
            n = n[: -len(suf)]
    return n or folder.name


def _load_subject_summary_row(folder: Path) -> tuple[Path, list[str], dict[str, str], str, str]:
    """Load existing Hotpad per-subject summary CSV row, or initialize a clean default."""
    shits = sorted(x for x in folder.glob("*_hotpad_osszesito.csv") if not x.name.startswith("._"))
    sid = _subject_id_from_folder(folder)
    safe = _safe_id(sid)
    sum_path = shits[0] if shits else (folder / f"egyed_{safe}_hotpad_osszesito.csv")
    if sum_path.is_file():
        cols, rows = _read_csv_rows(sum_path)
    else:
        cols, rows = list(SUMMARY_HEADERS), []
    for c in SUMMARY_HEADERS:
        if c not in cols:
            cols.append(c)
    if rows:
        row = dict(rows[0])
        sid = row.get("Egyed_ID") or sid
        vname = row.get("Video_Fajl") or ""
    else:
        row = {c: "" for c in cols}
        row["Egyed_ID"] = sid
        vname = ""
    return sum_path, cols, row, sid, vname


def _row_cap(row: dict[str, Any]) -> Optional[float]:
    """The score cap the analysis wrote into the subject's summary row (``None`` for older results)."""
    v = _num(row.get("Pontozasi_Plafon_mp"))
    return float(v) if v is not None and v > 0 else None


def apply_beep_times_to_subject(
    folder: Path,
    t_start: float,
    t_stop: float,
    cutoff_s: float = 30.0,
    start_conf: float = 1.0,
    stop_conf: float = 1.0,
    start_dur_s: float = 0.15,
    stop_dur_s: float = 0.15,
) -> dict[str, Any]:
    """Persist Start/Stop beep times into a Hotpad subject folder and rebuild session CSVs."""
    t0 = float(t_start)
    t1 = float(t_stop)
    if t0 < 0 or t1 <= t0:
        raise ValueError("A vég csippanásnak nagyobbnak kell lennie a kezdő csippanásnál.")
    raw_dt = t1 - t0
    censored = raw_dt >= float(cutoff_s)
    lat = min(raw_dt, float(cutoff_s))

    sum_path, cols, row, sid, vname = _load_subject_summary_row(folder)
    cap = _row_cap(row)
    if cap is not None and cap < float(cutoff_s):  # the result keeps the cap it was scored with
        censored = raw_dt >= cap
        lat = min(raw_dt, cap)
    ehits = sorted(x for x in folder.glob("*_hotpad_esemenyek.csv") if not x.name.startswith("._"))
    ev_path = ehits[0] if ehits else (folder / f"egyed_{_safe_id(sid)}_hotpad_esemenyek.csv")

    # Preserve non-beep events; update or insert BEEP_START and BEEP_STOP.
    if ev_path.is_file():
        ev_cols, ev_existing = _read_csv_rows(ev_path)
    else:
        ev_cols, ev_existing = list(EVENTS_HEADERS), []
    for c in EVENTS_HEADERS:
        if c not in ev_cols:
            ev_cols.append(c)
    if not vname and ev_existing:
        vname = ev_existing[0].get("Video_Fajl", "")

    kept = [r for r in ev_existing if (r.get("Tipus_Kod") or "").upper() not in BEEP_CODES]
    beep_rows = [
        _beep_event_row(sid, vname, 0, "BEEP_START", "Kezdő csippanás", t0, t0, dur_s=start_dur_s, conf=start_conf),
        _beep_event_row(sid, vname, 0, "BEEP_STOP", "Vég csippanás", t1, t0, dur_s=stop_dur_s, conf=stop_conf),
    ]
    all_ev = kept + beep_rows
    all_ev.sort(key=lambda r: _num(r.get("Kezdet_Video_mp")) or 0.0)
    for idx, r in enumerate(all_ev, start=1):
        r["Esemeny_Sorszam"] = str(idx)
    _write_csv_rows(ev_path, ev_cols, all_ev)

    row["Egyed_ID"] = sid
    row["Video_Fajl"] = vname
    row["Kezdes_t0_mp"] = _fmt_num(t0)
    row["Veg_t_end_mp"] = _fmt_num(t1)
    row["Meresi_Idotartam_mp"] = _fmt_num(raw_dt)
    row["Cutoff_Elerve"] = "Igen" if censored else "Nem"
    row["Allat_Ideje_mp"] = _fmt_num(lat)
    row["Allat_Ideje_Forras"] = SOURCE_BEEP
    row["Kivetel_Latencia_mp"] = _fmt_num(raw_dt)
    if not row.get("Pose_Motor"):
        row["Pose_Motor"] = "Audio-Beep"
    warn = str(row.get("Figyelmeztetes") or "")
    if "csippanás" in warn.lower():
        row["Figyelmeztetes"] = ""
    _write_csv_rows(sum_path, cols, [row])
    rebuild_hotpad_session_csvs(folder.parent)

    return {
        "t_start": round(t0, 3),
        "t_stop": round(t1, 3),
        "raw_latency_s": round(raw_dt, 3),
        "latency_s": round(lat, 3),
        "censored": censored,
        "source": SOURCE_BEEP,
    }


def apply_hotpad_endpoint_to_subject(
    folder: Path,
    t_start: float,
    t_end: Optional[float] = None,
    cutoff_s: float = 30.0,
    censored: bool = False,
    event_id: str = "",
    event_code: str = "",
    event_label: str = "",
) -> dict[str, Any]:
    """Persist an operator-chosen Hotpad trial endpoint (or cutoff) and rebuild session CSVs."""
    t0 = float(t_start)
    cut = float(cutoff_s)
    if t0 < 0 or cut <= 0:
        raise ValueError("Érvénytelen kezdőidő (t0) vagy cutoff.")

    if censored:
        raw_dt = cut
        eff_t_end = t0 + raw_dt
        lat = cut
        is_cens = True
        src = "ATNEZES_CUTOFF"
    else:
        if t_end is None or float(t_end) <= t0:
            raise ValueError("A mérés vége nem lehet korábban a kezdésnél (t0).")
        eff_t_end = float(t_end)
        raw_dt = eff_t_end - t0
        is_cens = raw_dt >= cut
        lat = min(raw_dt, cut)
        src = "ATNEZES_VEGPONT"

    sum_path, cols, row, sid, vname = _load_subject_summary_row(folder)
    cap = _row_cap(row)
    if cap is not None and cap < cut:
        lat = min(lat, cap)
        is_cens = is_cens or raw_dt >= cap
    rx_label = "Nincs" if is_cens else (event_label or event_code or "Kézi végpont")
    rx_rel = "" if is_cens else _fmt_num(raw_dt)

    row["Egyed_ID"] = sid
    row["Video_Fajl"] = vname
    row["Kezdes_t0_mp"] = _fmt_num(t0)
    row["Veg_t_end_mp"] = _fmt_num(eff_t_end)
    row["Meresi_Idotartam_mp"] = _fmt_num(raw_dt)
    row["Cutoff_Elerve"] = "Igen" if is_cens else "Nem"
    row["Elso_Nociceptiv_Rel_mp"] = rx_rel
    row["Elso_Nociceptiv_Tipus"] = rx_label
    row["Kivetel_Elotti_Reakcio_Rel_mp"] = rx_rel
    row["Kivetel_Elotti_Reakcio_Tipus"] = rx_label
    row["Allat_Ideje_mp"] = _fmt_num(lat)
    row["Allat_Ideje_Forras"] = src
    row["Kivetel_Latencia_mp"] = _fmt_num(raw_dt)
    warn = str(row.get("Figyelmeztetes") or "")
    if "csippanás" in warn.lower():
        row["Figyelmeztetes"] = ""
    _write_csv_rows(sum_path, cols, [row])
    rebuild_hotpad_session_csvs(folder.parent)

    return {
        "t_start": round(t0, 3),
        "t_end": round(eff_t_end, 3),
        "raw_latency_s": round(raw_dt, 3),
        "latency_s": round(lat, 3),
        "cutoff_s": round(cut, 3),
        "censored": is_cens,
        "source": src,
        "event_id": str(event_id or ""),
        "event_code": str(event_code or ""),
        "event_label": str(event_label or ""),
    }


def write_hotpad_beep_subject(
    video_path: Path,
    subject_id: str,
    out_dir: Path,
    cutoff_s: float = 30.0,
    score_cap_s: float = 20.0,
    freq_min: float = 800.0,
    freq_max: float = 6000.0,
    min_snr_db: float = 12.0,
) -> dict[str, Any]:
    """Analyze one Hotpad recording by audio beeps and write subject result files."""
    cap_s = float(score_cap_s) if float(score_cap_s) > 0 else float(cutoff_s)  # 0 = no separate score cap
    safe = _safe_id(subject_id)
    subj_dir = out_dir / f"Egyed_{safe}_hotpad"
    subj_dir.mkdir(parents=True, exist_ok=True)

    scan_error = ""
    try:
        res = detect_video_beeps(
            video_path, freq_min=freq_min, freq_max=freq_max,
            min_snr_db=min_snr_db, cutoff_s=cutoff_s,
        )
    except Exception as exc:  # noqa: BLE001
        scan_error = str(exc)
        res = {
            "beeps": [],
            "suggestion": {
                "status": "error", "t_start": None, "t_stop": None,
                "raw_latency_s": None, "latency_s": None, "censored": False,
                "note": scan_error,
            },
            "duration_s": 0.0,
            "envelope": [],
        }

    (subj_dir / f"egyed_{safe}{BEEP_CACHE_SUFFIX}").write_text(
        json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8",
    )

    sug = res["suggestion"]
    dur_s = float(res.get("duration_s") or 0.0)
    t0 = sug.get("t_start")
    t1 = sug.get("t_stop")

    ev_rows: list[dict[str, str]] = []
    if t0 is not None and t1 is not None and t1 > t0:
        b1 = sug.get("start_beep") or {}
        b2 = sug.get("stop_beep") or {}
        d1 = max(0.05, float(b1.get("duration_ms") or 150.0) / 1000.0)
        d2 = max(0.05, float(b2.get("duration_ms") or 150.0) / 1000.0)
        c1 = min(1.0, max(0.3, float(b1.get("snr_db") or 20.0) / 30.0))
        c2 = min(1.0, max(0.3, float(b2.get("snr_db") or 20.0) / 30.0))
        ev_rows.append(_beep_event_row(subject_id, video_path.name, 1, "BEEP_START", "Kezdő csippanás", t0, t0, d1, c1))
        ev_rows.append(_beep_event_row(subject_id, video_path.name, 2, "BEEP_STOP", "Vég csippanás", t1, t0, d2, c2))
        raw_dt = float(t1) - float(t0)
        censored = raw_dt >= cap_s
        lat = min(raw_dt, cap_s)
        ev_str = f"0.00s[BEEP_START], {raw_dt:.2f}s[BEEP_STOP]"
        warn = "" if sug.get("status") == "pair" else str(sug.get("note") or "")
    else:
        raw_dt = None
        censored = False
        lat = None
        if t0 is not None:
            b1 = sug.get("start_beep") or {}
            d1 = max(0.05, float(b1.get("duration_ms") or 150.0) / 1000.0)
            c1 = min(1.0, max(0.3, float(b1.get("snr_db") or 20.0) / 30.0))
            ev_rows.append(_beep_event_row(subject_id, video_path.name, 1, "BEEP_START", "Kezdő csippanás", t0, t0, d1, c1))
        ev_str = "Nincs"
        warn = scan_error or str(sug.get("note") or "Nincs érvényes csippanás-pár")

    row = {c: "" for c in SUMMARY_HEADERS}
    row.update({
        "Egyed_ID": subject_id,
        "Video_Fajl": video_path.name,
        "Video_Hossz_mp": _fmt_num(dur_s),
        "Kezdes_t0_mp": _fmt_num(t0),
        "Veg_t_end_mp": _fmt_num(t1),
        "Meresi_Idotartam_mp": _fmt_num(raw_dt),
        "Cutoff_Elerve": "Igen" if censored else "Nem",
        "Osszes_Esemeny_Db": str(len(ev_rows)),
        "Agaskodas_Db": "0",
        "Labnyalogatas_Db": "0",
        "Ugras_Rangas_Db": "0",
        "Esemenyek_Idopontjai_Rel_mp": ev_str,
        "Pose_Motor": "Audio-Beep",
        "Elso_Nociceptiv_Tipus": "Nincs",
        "Allat_Ideje_mp": _fmt_num(lat),
        "Allat_Ideje_Forras": SOURCE_BEEP if lat is not None else "",
        "Kivetel_Latencia_mp": _fmt_num(raw_dt),
        "Kivetel_Elotti_Reakcio_Tipus": "Nincs",
        "Figyelmeztetes": warn,
        "Cutoff_mp": _fmt_num(float(cutoff_s)),
        "Pontozasi_Plafon_mp": _fmt_num(cap_s),
    })
    _write_csv_rows(subj_dir / f"egyed_{safe}_hotpad_osszesito.csv", SUMMARY_HEADERS, [row])
    _write_csv_rows(subj_dir / f"egyed_{safe}_hotpad_esemenyek.csv", EVENTS_HEADERS, ev_rows)
    return {"subject_id": subject_id, "folder": str(subj_dir), **res}


def analyze_folder(
    videos_dir: Path,
    out_dir: Path,
    only: Optional[list[str]] = None,
    cutoff_s: float = 30.0,
    score_cap_s: float = 20.0,
    freq_min: float = 800.0,
    freq_max: float = 6000.0,
    min_snr_db: float = 12.0,
) -> list[dict[str, Any]]:
    """Run audio-beep detection on staged videos in ``videos_dir``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    if only:
        targets = [videos_dir / name for name in only if (videos_dir / name).is_file()]
    else:
        targets = sorted(
            f for f in videos_dir.iterdir()
            if f.is_file() and f.suffix.lower() in VIDEO_EXTS and not f.name.startswith("._")
        )
    if not targets:
        raise FileNotFoundError(f"Nem található videófájl ebben a mappában: {videos_dir}")

    results = []
    for idx, vpath in enumerate(targets, start=1):
        sid = vpath.stem
        _log(f"[{idx}/{len(targets)}] Hotpad hang-csippanás: {vpath.name}")
        info = write_hotpad_beep_subject(
            vpath, sid, out_dir, cutoff_s=cutoff_s, score_cap_s=score_cap_s,
            freq_min=freq_min, freq_max=freq_max, min_snr_db=min_snr_db,
        )
        sug = info.get("suggestion") or {}
        if sug.get("latency_s") is not None:
            _log(f"  -> {sug['latency_s']:.2f} s ({sug.get('note', '')})")
        else:
            _log(f"  -> ! {sug.get('note', 'Nincs csippanás-pár')}")
        results.append(info)
    rebuild_hotpad_session_csvs(out_dir)
    _log(f"Kész: {len(results)} videó feldolgozva -> {out_dir}")
    return results


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Hotpad audio beep latency analyzer")
    ap.add_argument("--videos", required=True, help="Staging video directory")
    ap.add_argument("--out", required=True, help="Output session directory")
    ap.add_argument("--cutoff", type=float, default=30.0)
    ap.add_argument("--score-cap", type=float, default=20.0)
    ap.add_argument("--freq-min", type=float, default=800.0)
    ap.add_argument("--freq-max", type=float, default=6000.0)
    ap.add_argument("--min-snr", type=float, default=12.0)
    ap.add_argument("--only", nargs="*", default=None)
    args = ap.parse_args(argv)
    analyze_folder(
        Path(args.videos),
        Path(args.out),
        only=args.only,
        cutoff_s=args.cutoff,
        score_cap_s=args.score_cap,
        freq_min=args.freq_min,
        freq_max=args.freq_max,
        min_snr_db=args.min_snr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
