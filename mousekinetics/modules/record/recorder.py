"""Camera recording that starts when an ID card is shown.

States: ``off`` (no camera) -> ``preview`` (live view only, no card search) -> ``armed`` (watching for ID cards,
started by the assistant) -> ``recording`` -> ``armed`` ...

- A valid card of this project, seen in two consecutive checks, starts a recording named after the card
  (``<project>_<test>_<session>_<animal>_p<next trial>.mp4``). The card is still in view for a moment, so
  the recording itself also begins with the card.
- The same card shown again (after it was out of view for a while) stops the recording; another animal's
  card stops it and starts the next one at once. Manual stop and a maximum length also stop it.
- A manual start (animal / test / session chosen in the interface) works without a card.

Frames come from a ``FrameSource`` (a camera, or a synthetic source in tests). The capture loop writes every
frame; QR detection runs in its own thread on the newest frame a few times per second.
"""

from __future__ import annotations

import logging

import csv
import datetime as dt
import json
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Protocol

import cv2
import numpy as np

from ...core.naming import RecordingName
from ..prep.qr_cards import Card, parse_card_payload
from .live_analyzer import LiveAnalyzer
from .quality import QualityMonitor, QualitySettings

log = logging.getLogger(__name__)

LOG_FILE = "felvetelek.csv"


class FrameSource(Protocol):
    def read(self) -> tuple[bool, Optional[np.ndarray]]: ...
    def release(self) -> None: ...
    @property
    def fps(self) -> float: ...


def _open_capture(index: int, prefer_dshow: bool = True) -> tuple[Any, int]:
    """Open a camera index preferring DirectShow on Windows to avoid MSMF native crashes."""
    if sys.platform == "win32":
        dshow = getattr(cv2, "CAP_DSHOW", None)
        if prefer_dshow and dshow is not None:
            cap = cv2.VideoCapture(index, dshow)
            if cap.isOpened():
                return cap, int(dshow)
            cap.release()
        cap = cv2.VideoCapture(index)
        return cap, int(getattr(cv2, "CAP_MSMF", getattr(cv2, "CAP_ANY", 0)))
    return cv2.VideoCapture(index), int(getattr(cv2, "CAP_ANY", 0))


class CameraSource:
    """Thread-affine OpenCV camera reader: opens, reads, and releases VideoCapture on one thread."""

    def __init__(self, index: int, width: int = 1920, height: int = 1080, fps: float = 60.0) -> None:
        self._index = int(index)
        self._req_w = int(width)
        self._req_h = int(height)
        self.requested_fps = float(fps)
        self.width = int(width)
        self.height = int(height)
        self._fps = float(fps)

        self._lock = threading.Lock()
        self._ready_evt = threading.Event()
        self._frame_evt = threading.Event()
        self._stop_evt = threading.Event()
        self._latest: Optional[np.ndarray] = None
        self._open_error: Optional[str] = None

        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        if not self._ready_evt.wait(timeout=15.0):
            self._stop_evt.set()
            raise RuntimeError(f"a(z) {self._index + 1}. kamera nem válaszolt időben")
        if self._open_error:
            raise RuntimeError(self._open_error)

    def _configure_cap(
        self,
        cap: Any,
        backend: int,
        fps: float,
        use_mjpg: bool,
        width: Optional[int] = None,
        height: Optional[int] = None,
    ) -> None:
        try:
            # AVFoundation on macOS uses native NV12/420v; forcing MJPG can stall reads or drop frame rate.
            want_mjpg = (
                (sys.platform == "win32" and backend == getattr(cv2, "CAP_DSHOW", -1))
                or sys.platform.startswith("linux")
            )
            if use_mjpg and want_mjpg:
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(width if width is not None else self._req_w))
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(height if height is not None else self._req_h))
            cap.set(cv2.CAP_PROP_FPS, float(fps))
        except Exception:
            log.debug("camera refused the requested size/fps setting", exc_info=True)

    @staticmethod
    def _warmup_read(cap: Any, attempts: int = 5) -> Optional[np.ndarray]:
        for _ in range(attempts):
            try:
                ok, frame = cap.read()
                if ok and frame is not None:
                    return frame
            except Exception:
                log.debug("camera read failed during warm-up", exc_info=True)
            time.sleep(0.03)
        return None

    def _run(self) -> None:
        cap, backend = _open_capture(self._index, prefer_dshow=True)
        if not cap.isOpened():
            try:
                cap.release()
            except Exception:
                log.debug("could not release the camera that did not open", exc_info=True)
            self._open_error = (
                f"a(z) {self._index + 1}. kamera nem nyitható meg; macOS-en engedélyezd a kamerát "
                "a Rendszerbeállítások > Adatvédelem > Kamera alatt annak az alkalmazásnak, amelyből a programot indítottad"
            )
            self._ready_evt.set()
            return

        try:
            tried_high = self.requested_fps >= 60.0
            self._configure_cap(cap, backend, self.requested_fps, use_mjpg=tried_high)
            warm = self._warmup_read(cap, attempts=6)

            if warm is None and tried_high and self._req_w > 1280:
                try:
                    cap.release()
                except Exception:
                    log.debug("could not release the camera before retrying at a lower size", exc_info=True)
                cap, backend = _open_capture(self._index, prefer_dshow=True)
                if cap.isOpened():
                    self._configure_cap(cap, backend, self.requested_fps, use_mjpg=tried_high, width=1280, height=720)
                    warm = self._warmup_read(cap, attempts=5)

            if warm is None and tried_high:
                try:
                    cap.release()
                except Exception:
                    log.debug("could not release the camera before retrying", exc_info=True)
                cap, backend = _open_capture(self._index, prefer_dshow=True)
                if not cap.isOpened():
                    self._open_error = f"a(z) {self._index + 1}. kamera nem adott képet"
                    self._ready_evt.set()
                    return
                self._configure_cap(cap, backend, 30.0, use_mjpg=False)
                warm = self._warmup_read(cap, attempts=5)

            cw = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            ch = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            cfps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
            if warm is not None:
                ch = ch or int(warm.shape[0])
                cw = cw or int(warm.shape[1])
                with self._lock:
                    self._latest = warm
                    self._frame_evt.set()
            self.width = cw or self._req_w
            self.height = ch or self._req_h
            self._fps = cfps if 1.0 <= cfps <= 240.0 else (self.requested_fps if self.requested_fps > 0 else 30.0)
            self._ready_evt.set()

            while not self._stop_evt.is_set():
                try:
                    ok, frame = cap.read()
                except Exception:  # noqa: BLE001 - a failed read is retried; the camera check reports one that stays dead
                    log.debug("camera read failed in the first-frame check", exc_info=True)
                    time.sleep(0.02)
                    continue
                if ok and frame is not None:
                    with self._lock:
                        self._latest = frame
                        self._frame_evt.set()
                else:
                    time.sleep(0.01)
        finally:
            try:
                cap.release()
            except Exception:
                log.debug("could not release the camera after the first-frame check", exc_info=True)

    def read(self) -> tuple[bool, Optional[np.ndarray]]:
        if self._stop_evt.is_set():
            return False, None
        self._frame_evt.wait(timeout=0.2)
        with self._lock:
            frame = self._latest
            self._latest = None
            self._frame_evt.clear()
        return (frame is not None), frame

    def release(self) -> None:
        self._stop_evt.set()
        self._frame_evt.set()
        self._thread.join(timeout=4.0)

    @property
    def fps(self) -> float:
        return self._fps


class PhoneSource:
    """Frames pushed by a phone's browser over a WebSocket (JPEG each); same reading interface as a camera."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._evt = threading.Event()
        self._latest: Optional[np.ndarray] = None
        self._thumb: Optional[np.ndarray] = None
        self._times: list[float] = []
        self.last_t = 0.0
        self.width = 0
        self.height = 0
        self.requested_fps = 60.0
        self._released = False
        self._seq: Optional[int] = None
        self.local_record = True  # the phone records the video itself; the computer only sends start/stop
        self._cmds: list[dict[str, Any]] = []
        # image checks for the phone's own screen (own monitor: the recorder's one only runs while it is set up)
        self.view_quality = QualityMonitor(QualitySettings(), nominal_fps=30.0)
        self._view_frame: Optional[np.ndarray] = None

    def check_view(self) -> dict[str, Any]:
        """Image check of the newest phone picture (sharpness, light, shake, set-up against the saved reference)."""
        with self._lock:
            f = self._view_frame
        if f is None:
            return {}
        return self.view_quality.check(f)

    def save_reference(self) -> bool:
        with self._lock:
            f = self._view_frame
        if f is None:
            return False
        self.view_quality.set_reference(f)
        return True

    def push(self, jpeg: bytes, seq: Optional[int] = None) -> bool:
        if seq is not None:
            with self._lock:
                if self._seq is not None and 0 < self._seq - seq < 1000:
                    return True  # an older frame that finished encoding late: skip it
                self._seq = seq
        arr = np.frombuffer(jpeg, np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None:
            return False
        now = time.monotonic()
        with self._lock:
            self._released = False
            self._latest = frame
            self._thumb = frame
            self._view_frame = frame
            self.height, self.width = int(frame.shape[0]), int(frame.shape[1])
            self.last_t = now
            self._times.append(now)
            del self._times[:-60]
        self._evt.set()
        return True

    def command(self, cmd: dict[str, Any]) -> None:
        with self._lock:
            self._cmds.append(cmd)

    def take_commands(self) -> list[dict[str, Any]]:
        with self._lock:
            out, self._cmds = self._cmds, []
        return out

    def new_connection(self) -> None:
        with self._lock:
            self._seq = None

    @property
    def connected(self) -> bool:
        return time.monotonic() - self.last_t < 2.0

    @property
    def fps(self) -> float:
        with self._lock:
            t = list(self._times)
        if len(t) >= 10 and t[-1] > t[0]:
            return round((len(t) - 1) / (t[-1] - t[0]), 1)
        return 30.0

    def thumb(self) -> str:
        with self._lock:
            f = self._thumb
        return _thumb_data_url(f) if f is not None else ""

    def read(self) -> tuple[bool, Optional[np.ndarray]]:
        if not self._evt.wait(timeout=0.2):
            return False, None
        with self._lock:
            frame = self._latest
            self._latest = None
            self._evt.clear()
        return (frame is not None), frame

    def release(self) -> None:
        self._released = True


def _thumb_data_url(frame: np.ndarray, width: int = 360) -> str:
    import base64  # noqa: PLC0415

    f = width / frame.shape[1]
    small = cv2.resize(frame, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 70])
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode() if ok else ""


def _probe_camera_index(i: int) -> Optional[dict[str, Any]]:
    """Safely probe a single camera index without mid-stream FOURCC/resolution mutations."""
    cap, _ = _open_capture(i, prefer_dshow=True)
    try:
        if not cap.isOpened():
            return None
        frame = None
        for _ in range(5):  # let auto-exposure settle briefly
            ok, f = cap.read()
            if ok and f is not None:
                frame = f
        if frame is None:
            return None
        cur_fps = round(float(cap.get(cv2.CAP_PROP_FPS) or 0.0), 1)
        max_fps = max(cur_fps, 60.0 if cur_fps >= 55.0 else cur_fps)
        return {
            "index": i,
            "label": f"Kamera {i + 1}",
            "width": int(frame.shape[1]),
            "height": int(frame.shape[0]),
            "fps": cur_fps,
            "max_fps": round(max_fps, 1),
            "thumb": _thumb_data_url(frame),
        }
    except Exception:  # noqa: BLE001 - the probe answers "no camera" (None), the caller shows that
        log.debug("camera probe failed", exc_info=True)
        return None
    finally:
        try:
            cap.release()
        except Exception:
            log.debug("could not release the camera after the probe", exc_info=True)


def _list_cameras_in_process(max_index: int = 6, emit_jsonl: bool = False) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    misses_after_hit = 0
    for i in range(max_index):
        info = _probe_camera_index(i)
        if info is None:
            if out:
                misses_after_hit += 1
                if misses_after_hit >= 2:
                    break
            continue
        misses_after_hit = 0
        out.append(info)
        if emit_jsonl:
            print(json.dumps(info, ensure_ascii=False), flush=True)
    return out


def _list_cameras_subprocess(max_index: int = 6, runner: Any = None) -> list[dict[str, Any]]:
    """Isolate Windows OpenCV camera enumeration in a hidden child process so bad drivers cannot kill the app."""
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": 20,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        if hasattr(subprocess, "STARTUPINFO"):
            si = subprocess.STARTUPINFO()
            si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
            si.wShowWindow = 0
            kwargs["startupinfo"] = si
    run_fn = runner or subprocess.run
    try:
        proc = run_fn(
            [sys.executable, "-m", "mousekinetics.modules.record.recorder", "--probe-cameras", str(int(max_index))],
            **kwargs,
        )
    except (subprocess.TimeoutExpired, OSError):
        return []
    out: list[dict[str, Any]] = []
    for line in str(getattr(proc, "stdout", "") or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and "index" in item:
            out.append(item)
    return out


def list_cameras(max_index: int = 6) -> list[dict[str, Any]]:
    """Probe camera indexes, with a still picture of each so the user sees which camera is which."""
    if sys.platform == "win32":
        return _list_cameras_subprocess(max_index)
    return _list_cameras_in_process(max_index)


@dataclass
class RecSettings:
    project_code: str
    folder: Path
    stop_on_same_card: bool = True
    max_seconds: float = 600.0
    min_seconds: float = 3.0
    card_absent_s: float = 1.5  # the card must leave the view this long before it can stop the recording
    moving_camera: bool = False  # a tracking camera: its movement is not a fault
    marker_dictionary: Optional[str] = None  # ArUco dictionary of the project's ladder markers, if any
    quality_every_s: float = 0.5
    live_analysis: bool = False
    live_mode: str = "ladder"  # ladder | hotpad
    auto_analyze: bool = False
    engine_folder: Optional[Path] = None
    on_recording_saved: Optional[Callable[[Recording, Path], Any]] = None
    # animal ID -> {"exists", "active", "text"}: is the card's animal in the table and still in the experiment
    animal_info: Optional[Callable[[str], Optional[dict]]] = None


@dataclass
class Recording:
    file: str
    animal: str
    test: str
    session: str
    trigger: str
    started: str
    seconds: float = 0.0
    frames: int = 0
    stop_reason: str = ""
    quality: str = ""  # image problems seen during the recording, e.g. "Életlen kép 35%"
    fps_file: float = 0.0  # frame rate written into the video file
    fps_real: float = 0.0  # frames actually captured per second during the recording


class _NullWriter:
    """Stands in for the video writer when the phone records the file itself."""

    def write(self, frame: Any) -> None:
        pass

    def release(self) -> None:
        pass


@dataclass
class _Active:
    rec: Recording
    writer: Any
    path: Path
    card_payload: Optional[str]
    t0: float
    last_card_seen: float
    card_left: bool = False
    local: bool = False  # the phone records and uploads this file
    t_first: Optional[float] = None  # arrival of the first / last written frame (monotonic)
    t_last: Optional[float] = None


FPS_MISMATCH = 0.02  # a real frame rate this far (2 %) from the file's makes the video's clock run fast or slow
FPS_MIN_SECONDS = 2.0  # shorter recordings: too few frames for a meaningful rate


def frame_rate_check(frames: int, t_first: Optional[float], t_last: Optional[float],
                     fps_file: float) -> tuple[float, str]:
    """Real capture rate of a recording and a warning when the file's frame rate misrepresents it.

    The file is written at a fixed frame rate, so if the camera delivered fewer (or more) frames per second, every
    time read from the video (event times, hot plate latency) is off by the same ratio.
    """
    if t_first is None or t_last is None or frames < 2 or fps_file <= 0:
        return 0.0, ""
    span = t_last - t_first
    if span < FPS_MIN_SECONDS:
        return 0.0, ""
    real = (frames - 1) / span
    if abs(real - fps_file) / fps_file <= FPS_MISMATCH:
        return round(real, 2), ""
    return round(real, 2), f"Valós képsebesség {real:.1f} fps (fájl: {fps_file:g} fps)"


class Recorder:
    def __init__(self, settings: RecSettings, session_dir: Callable[[str], Path]) -> None:
        self.settings = settings
        self.session_dir = session_dir  # session key -> output folder
        self.lock = threading.Lock()
        self.source: Optional[FrameSource] = None
        self.state = "off"
        self.watching = False  # card search runs only after the assistant starts it
        self.message = "A kamera nincs elindítva."
        self.latest: Optional[np.ndarray] = None
        self._preview_cache: Optional[tuple[tuple, Optional[bytes]]] = None  # see preview_jpeg
        self.latest_t = 0.0
        self.last_card: Optional[Card] = None
        self.last_card_payload: Optional[str] = None
        self._pending_payload: Optional[str] = None
        self._ignore_payload: Optional[str] = None  # the card that just stopped a recording, until it leaves the view
        self._ignore_seen = 0.0
        self.warning = ""
        self._warning_t = 0.0
        self._fps_probe: list[float] = []
        self.active: Optional[_Active] = None
        self.history: list[Recording] = []
        self.quality = QualityMonitor()
        self.quality_state: Optional[dict[str, Any]] = None
        self.unknown_animal = ""
        self.fps = 60.0
        self.requested_fps = 60.0
        self.frame_size = (0, 0)
        self.live_analyzer = LiveAnalyzer(
            project_root=settings.folder,
            engine_folder=settings.engine_folder,
            mode=settings.live_mode,
        )
        self.live_analyzer.set_enabled(settings.live_analysis)
        self.last_auto_job = ""
        self._stop_evt = threading.Event()
        self._threads: list[threading.Thread] = []
        self._qr = cv2.QRCodeDetector()

    # ------------------------------------------------------------------ camera
    def start(self, source: FrameSource) -> None:
        self.stop_camera()
        self.source = source
        self.fps = max(1.0, min(240.0, float(getattr(source, "fps", 60.0) or 60.0)))
        self.requested_fps = float(getattr(source, "requested_fps", self.fps) or self.fps)
        self.frame_size = (int(getattr(source, "width", 0) or 0), int(getattr(source, "height", 0) or 0))
        self.quality = QualityMonitor(QualitySettings(moving_camera=self.settings.moving_camera), nominal_fps=self.fps,
                                      marker_dictionary=self.settings.marker_dictionary)
        self._fps_probe = []
        self._stop_evt.clear()
        self._set_idle()
        self._threads = [threading.Thread(target=self._capture_loop, daemon=True),
                         threading.Thread(target=self._detect_loop, daemon=True),
                         threading.Thread(target=self._live_analysis_loop, daemon=True)]
        for t in self._threads:
            t.start()

    def _set_idle(self, prefix: str = "") -> None:
        if self.watching:
            self.state, text = "armed", "Figyeli az ID-kártyákat: mutass fel egyet a felvétel indításához."
        else:
            self.state, text = "preview", "Előnézet. A program még nem keres ID-kártyát."
        self.message = prefix + text

    def stop_camera(self) -> None:
        self._stop_evt.set()
        for t in self._threads:
            t.join(timeout=3)
        self._threads = []
        with self.lock:
            self._finish("kamera leállítva")
        if self.source is not None:
            self.source.release()
        self.source = None
        self.state = "off"
        self.message = "A kamera nincs elindítva."
        self.latest = None

    # ------------------------------------------------------------------ loops
    def _capture_loop(self) -> None:
        while not self._stop_evt.is_set():
            try:
                ok, frame = self.source.read() if self.source else (False, None)
            except Exception:  # noqa: BLE001 - a failed read counts as no frame
                log.debug("camera read failed in the capture loop", exc_info=True)
                ok, frame = False, None
            if not ok or frame is None:
                time.sleep(0.01)
                continue
            now = time.monotonic()
            with self.lock:
                self.latest, self.latest_t = frame, now
                if not self.frame_size[0]:
                    self.frame_size = (int(frame.shape[1]), int(frame.shape[0]))
                self.quality.frame_arrived(now)
                if len(self._fps_probe) < 40:  # measure the real frame rate on the first frames
                    self._fps_probe.append(now)
                    if len(self._fps_probe) == 40 and self.active is None:
                        span = self._fps_probe[-1] - self._fps_probe[0]
                        if span > 0:
                            measured = 39.0 / span
                            if abs(measured - self.fps) / self.fps > 0.1:
                                self.fps = round(measured, 2)
                a = self.active
                if a is not None:
                    try:
                        a.writer.write(frame)
                        a.rec.frames += 1
                        a.rec.seconds = now - a.t0
                        if a.t_first is None:
                            a.t_first = now
                        a.t_last = now
                    except Exception:  # noqa: BLE001 - the recording is ended and labelled "írási hiba"
                        log.warning("writing a frame failed, the recording is ended", exc_info=True)
                        self._finish("írási hiba")
                        continue
                    if a.rec.seconds >= self.settings.max_seconds:
                        self._finish("elérte a maximális hosszt")

    def _detect_loop(self) -> None:
        last_t = 0.0
        last_q = 0.0
        while not self._stop_evt.is_set():
            time.sleep(0.05)
            with self.lock:
                frame, t, watching = self.latest, self.latest_t, self.watching
            if frame is None or t == last_t:
                continue
            last_t = t
            now = time.monotonic()
            if now - last_q >= self.settings.quality_every_s:  # image checks run in preview too
                last_q = now
                try:
                    q = self.quality.check(frame, now)
                except Exception:  # noqa: BLE001 - an image check must never stop the card watching
                    q = None
                if q is not None:
                    with self.lock:
                        self.quality_state = q
            if not watching:
                continue
            payload = self._decode(frame)
            try:
                with self.lock:
                    self.on_card(payload, time.monotonic())
            except Exception as exc:  # noqa: BLE001 - e.g. the session folder cannot be created: warn, keep watching
                with self.lock:
                    self._warn(f"A felvétel nem indult el: {exc}", time.monotonic())
                    self._pending_payload = None

    def _live_analysis_loop(self) -> None:
        last_t = 0.0
        while not self._stop_evt.is_set():
            with self.lock:
                enabled = self.settings.live_analysis
                frame = self.latest.copy() if (enabled and self.latest is not None) else None
                t = self.latest_t
            if not enabled:
                time.sleep(0.15)
                continue
            if frame is None or t == last_t:
                time.sleep(0.03)
                continue
            last_t = t
            try:
                self.live_analyzer.process_frame(frame, time.monotonic())
            except Exception:  # noqa: BLE001 - the live preview is optional; the recording goes on without it
                time.sleep(0.5)
            time.sleep(0.10)

    def _decode(self, frame: np.ndarray) -> Optional[str]:
        small = frame
        if frame.shape[1] > 1280:
            f = 1280.0 / frame.shape[1]
            small = cv2.resize(frame, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
        try:
            text, _, _ = self._qr.detectAndDecode(small)
        except cv2.error:
            return None
        return text if text and parse_card_payload(text) else None

    # ------------------------------------------------------------------ state machine (called with the lock held)
    def _warn(self, text: str, now: float) -> None:
        self.warning, self._warning_t = text, now

    def on_card(self, payload: Optional[str], now: float) -> None:
        if self.warning and now - self._warning_t > (12.0 if self.unknown_animal else 4.0):
            self.warning = ""
        if self._ignore_payload is not None:
            if payload == self._ignore_payload:
                self._ignore_seen = now
                return
            if now - self._ignore_seen >= self.settings.card_absent_s:
                self._ignore_payload = None
        a = self.active
        if a is not None and a.card_payload:
            if payload == a.card_payload:
                if a.card_left and self.settings.stop_on_same_card and now - a.t0 >= self.settings.min_seconds:
                    self._finish("a kártya újra megjelent")
                    self._ignore_payload, self._ignore_seen = payload, now
                    self._pending_payload = None
                    return
                a.last_card_seen = now
            elif now - a.last_card_seen >= self.settings.card_absent_s:
                a.card_left = True
        if payload is None:
            self._pending_payload = None
            return
        card = parse_card_payload(payload)
        self.last_card, self.last_card_payload = card, payload
        if card.round and card.round.upper() != self.settings.project_code.upper():
            self._warn(f"A kártya egy másik projekthez tartozik ({card.round}), nem indítok felvételt.", now)
            return
        if not self.watching or (a is not None and payload == a.card_payload):
            return
        if self._pending_payload != payload:  # require two consecutive sightings
            self._pending_payload = payload
            return
        info = self.settings.animal_info(card.animal) if self.settings.animal_info else None
        if info is not None and info.get("exists") and not info.get("active"):
            self._warn(f"{card.animal}: {info.get('text') or 'nincs a kísérletben'}. Nem indítok felvételt; ha mégis ő, indítsd kézzel.", now)
            self._pending_payload = None
            return
        if a is not None:
            self._finish("új kártya: következő állat")
        if info is not None and not info.get("exists"):
            self.unknown_animal = card.animal  # recorded anyway, so nothing is lost; the page offers to add it
            self._warn(f"Új állat: {card.animal} nincs az állattáblában. A felvétel elindult; vedd fel az állattáblába.", now)
        try:
            self._begin(card.animal, card.test, card.time, "QR-kártya", payload, now)
        except (RuntimeError, OSError) as exc:
            self._warn(str(exc), now)
        self._pending_payload = None

    def _next_name(self, animal: str, test: str, session: str) -> Path:
        folder = self.session_dir(session)
        folder.mkdir(parents=True, exist_ok=True)
        trial = 1
        while True:
            name = RecordingName(self.settings.project_code, test, session, animal, trial, "mp4").filename()
            if not (folder / name).exists():
                return folder / name
            trial += 1

    def _open_writer(self, path: Path, size: tuple[int, int]) -> Any:
        codecs = ("mp4v", "avc1") if sys.platform == "win32" else ("avc1", "mp4v")
        for fourcc in codecs:
            w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*fourcc), self.fps, size)
            if w.isOpened():
                return w
            w.release()
        raise RuntimeError("a videófájl nem hozható létre (nincs megfelelő kodek)")

    def _begin(self, animal: str, test: str, session: str, trigger: str, payload: Optional[str], now: float) -> None:
        frame = self.latest
        if frame is None:
            self.message = "Nincs kép a kamerából."
            return
        path = self._next_name(animal, test, session)
        local = bool(getattr(self.source, "local_record", False))
        if local:  # the phone films at its own full frame rate and uploads the file when we stop
            writer: Any = _NullWriter()
            self.source.command({"cmd": "start", "file": path.name, "animal": animal, "test": test, "session": session})
        else:
            writer = self._open_writer(path, (frame.shape[1], frame.shape[0]))
        rec = Recording(file=str(path.relative_to(self.settings.folder)), animal=animal, test=test, session=session,
                        trigger=trigger, started=dt.datetime.now().isoformat(timespec="seconds"),
                        fps_file=0.0 if local else round(float(self.fps), 3))  # the rate _open_writer gave the file
        self.active = _Active(rec, writer, path, payload, now, now, local=local)
        self.quality.start_recording()
        self.live_analyzer.reset_recording()
        self.state = "recording"
        self.message = f"Felvétel: {animal} · {test} · {session}"

    def _finish(self, reason: str) -> None:
        a = self.active
        if a is None:
            return
        a.writer.release()
        a.rec.stop_reason = reason
        a.rec.seconds = round(a.rec.seconds, 2)
        a.rec.quality = self.quality.recording_summary()
        if a.local:
            self.source.command({"cmd": "stop"})
            a.rec.quality = "; ".join(x for x in (a.rec.quality, "a telefon helyben rögzítette, a fájl feltöltés után jelenik meg") if x)
        else:
            a.rec.fps_real, fps_warn = frame_rate_check(a.rec.frames, a.t_first, a.t_last, a.rec.fps_file)
            if fps_warn:
                a.rec.quality = "; ".join(x for x in (a.rec.quality, fps_warn) if x)
        self.history.insert(0, a.rec)
        self._append_log(a.rec)
        threading.Thread(target=self._audit, args=(a.rec, a.path), daemon=True).start()
        if self.settings.auto_analyze and self.settings.on_recording_saved is not None and not a.local:
            threading.Thread(target=self._trigger_auto_analysis, args=(a.rec, a.path), daemon=True).start()
        self.active = None
        if self.source is not None:
            self._set_idle(f"Mentve: {Path(a.rec.file).name} ({reason}). ")

    def _trigger_auto_analysis(self, rec: Recording, path: Path) -> None:
        if self.settings.on_recording_saved is None:
            return
        try:
            msg = self.settings.on_recording_saved(rec, path)
            if msg:
                with self.lock:
                    self.last_auto_job = str(msg)
        except Exception as exc:  # noqa: BLE001 - shown to the user as the auto-analysis message
            log.warning("starting the analysis after the recording failed", exc_info=True)
            with self.lock:
                self.last_auto_job = f"error: {exc}"

    def _audit(self, rec: Recording, path: Path) -> None:
        from ...core import audit  # noqa: PLC0415

        try:
            fp = audit.fingerprint(path)
        except OSError:
            fp = ""
        try:
            audit.log(self.settings.folder, "felvetel", {**rec.__dict__, "fingerprint": fp, "fps": round(self.fps, 2)})
        except OSError:
            pass

    def _append_log(self, rec: Recording) -> None:
        log = self.settings.folder / LOG_FILE
        new = not log.exists()
        # logs written before the image checks have no quality column: keep their shape
        with_quality = new or "Kep_minoseg" in log.read_text(encoding="utf-8-sig").split("\n", 1)[0]
        with log.open("a", newline="", encoding="utf-8-sig" if new else "utf-8") as fh:
            w = csv.writer(fh, delimiter=";")
            if new:
                w.writerow(["Fajl", "Egyed_ID", "Teszt", "Meresi_alkalom", "Inditas", "Hossz_mp", "Kepkocka", "Indito", "Leallas_oka",
                            "Kep_minoseg"])
            row = [rec.file, rec.animal, rec.test, rec.session, rec.started, f"{rec.seconds:.2f}", rec.frames, rec.trigger, rec.stop_reason]
            w.writerow(row + [rec.quality or "rendben"] if with_quality else row)

    # ------------------------------------------------------------------ public controls
    def manual_start(self, animal: str, test: str, session: str) -> None:
        with self.lock:
            if self.source is None:
                raise RuntimeError("előbb indítsd el a kamerát")
            if self.active is not None:
                self._finish("kézi újraindítás")
            try:
                self._begin(animal, test, session, "kézi", None, time.monotonic())
            except OSError as exc:  # e.g. the session folder cannot be created: a readable 400, not a server error
                raise RuntimeError(f"a felvétel nem indult el: {exc}") from exc

    def stop_recording(self) -> None:
        with self.lock:
            self._finish("kézi leállítás")

    def set_reference(self) -> bool:
        """The current view becomes the reference of the set-up check."""
        with self.lock:
            if self.latest is None:
                return False
            self.quality.set_reference(self.latest)
            return True

    def set_watch(self, on: bool) -> None:
        with self.lock:
            if on and self.quality.reference is None and self.latest is not None:
                self.quality.set_reference(self.latest)  # the view at the start of card watching is the reference
            self.watching = on
            self._pending_payload = None
            if self.source is not None and self.active is None:
                self._set_idle()

    def status(self) -> dict[str, Any]:
        with self.lock:
            a = self.active
            fw, fh = self.frame_size
            if (not fw or not fh) and self.latest is not None:
                fh, fw = self.latest.shape[:2]
            return {
                "state": self.state, "message": self.message, "warning": self.warning, "watching": self.watching,
                "fps": round(self.fps, 2), "requested_fps": round(self.requested_fps, 1),
                "width": fw, "height": fh,
                "recording": None if a is None else {**a.rec.__dict__, "seconds": round(a.rec.seconds, 1)},
                "last_card": None if self.last_card is None else self.last_card.__dict__,
                "history": [r.__dict__ for r in self.history[:50]],
                "settings": {"stop_on_same_card": self.settings.stop_on_same_card, "max_seconds": self.settings.max_seconds,
                             "moving_camera": self.settings.moving_camera,
                             "live_analysis": self.settings.live_analysis,
                             "live_mode": self.settings.live_mode,
                             "auto_analyze": self.settings.auto_analyze},
                "live_analysis": self.live_analyzer.status(),
                "last_auto_job": self.last_auto_job,
                "quality": self.quality_state, "reference_set": self.quality.reference is not None,
                "unknown_animal": self.unknown_animal,
            }

    def preview_jpeg(self, max_w: int = 960) -> Optional[bytes]:
        """The newest picture as a JPEG for the page.

        Every viewer (the computer's page, the phone's page) asks for it ~12 times a second; the picture is
        made once per camera frame and second of the REC clock and handed to all of them."""
        with self.lock:
            frame = self.latest  # replaced, never changed in place, so no copy is needed to read it
            stamp = self.latest_t
            rec = self.active is not None
            elapsed = self.active.rec.seconds if self.active else 0.0
            live_on = self.settings.live_analysis
        if frame is None:
            return None
        key = (stamp, int(elapsed), rec, live_on, max_w)
        cached = self._preview_cache
        if cached is not None and cached[0] == key:
            return cached[1]
        oh, ow = frame.shape[:2]
        f = min(1.0, max_w / ow)
        img = cv2.resize(frame, None, fx=f, fy=f, interpolation=cv2.INTER_AREA) if f < 1 else frame.copy()
        if live_on:
            self.live_analyzer.draw_overlay(img, ow, oh)
        if rec:
            cv2.circle(img, (22, 22), 9, (40, 40, 230), -1, cv2.LINE_AA)
            cv2.putText(img, f"REC {int(elapsed // 60):02d}:{int(elapsed % 60):02d}", (38, 29), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                        (255, 255, 255), 2, cv2.LINE_AA)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 75])
        jpg = buf.tobytes() if ok else None
        self._preview_cache = (key, jpg)
        return jpg


@dataclass
class SyntheticSource:
    """Test source: a grey frame, with an ID card QR pasted in during the given time windows."""

    windows: list[tuple[float, float, str]] = field(default_factory=list)  # (start_s, end_s, payload)
    size: tuple[int, int] = (640, 480)
    rate: float = 25.0
    t0: float = field(default_factory=time.monotonic)

    @property
    def fps(self) -> float:
        return self.rate

    def read(self) -> tuple[bool, Optional[np.ndarray]]:
        from ..prep.qr_cards import qr_matrix  # noqa: PLC0415

        self._n = getattr(self, "_n", 0) + 1
        wait = self.t0 + self._n / self.rate - time.monotonic()  # steady pace, like a camera
        if wait > 0:
            time.sleep(wait)
        t = time.monotonic() - self.t0
        frame = np.full((self.size[1], self.size[0], 3), 140, np.uint8)
        for a, b, payload in self.windows:
            if a <= t < b:
                m = np.array(qr_matrix(payload))
                q = np.kron(np.where(m, 0, 255).astype(np.uint8), np.ones((6, 6), np.uint8))
                q = cv2.copyMakeBorder(q, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255)
                frame[20:20 + q.shape[0], 20:20 + q.shape[1]] = q[:, :, None]
        return True, frame

    def release(self) -> None:
        pass


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Probe camera indexes safely")
    ap.add_argument("--probe-cameras", type=int, default=0)
    ns = ap.parse_args()
    if ns.probe_cameras > 0:
        _list_cameras_in_process(ns.probe_cameras, emit_jsonl=True)
