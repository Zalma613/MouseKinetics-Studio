<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="mousekinetics/assets/logo/mousekinetics_logo_dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="mousekinetics/assets/logo/mousekinetics_logo_light.svg">
    <img alt="MouseKinetics Studio" src="mousekinetics/assets/logo/mousekinetics_logo_light.svg" width="520">
  </picture>

  <p><strong>Local all-in-one workstation for rodent behavioural experiments (horizontal ladder, hot plate):</strong><br>preparation, calibration, analysis, review and statistics in one window.</p>
</div>

The program runs on your own computer: a Python backend listens on `127.0.0.1` only (unless you switch on
the phone access over Wi-Fi; then a phone that scanned the QR code, which carries a random pairing token and opens an HTTPS address, can reach
the phone camera page and the recording and Journal quick-entry functions, and nothing else), and the user
interface opens in the browser. Analyses use the local GPU when there is one (Apple Metal / NVIDIA
CUDA). Experimental data stays in your own project folders and is never part of this repository.

## Modules

| Tab | Status | What it does |
|---|---|---|
| Főmenü | ✅ | overview of the project: counts, a measurement matrix (animal × session × test: recorded / analysed / reviewed) and the steps in order |
| Projekt | ✅ | open / create a project (one experiment), recent and discovered projects, measurement sessions, animal table with spreadsheet-style entry (`allatok.csv`), automatic backup |
| Előkészítés | ✅ | ID cards with a QR code (PDF, two sizes), ArUco marker sheet at exact size (PDF), recording file-name scheme |
| Felvétel | ✅ | records from a connected camera (pick it by its picture, live preview, live image checks: focus, light, shake, frame rate, set-up, optional live pose preview); once card watching is started, recording starts when an ID card is shown, names the file from the card, stops on the same card again, the next animal's card, a button or a maximum length; can be driven from a phone |
| Kalibráció | optional | ArUco-based ladder calibration from a recording: fit on the median of several frames, mm accuracy with a held-out check (each inner marker predicted from the others), rung overlay, camera-movement check, ID-card detection; without markers the analysis finds the ladder from its rungs |
| Elemzés | ✅ | batch ladder (static / moving camera) and hot-plate analysis (video, or start / stop beeps in the sound track) with the bundled MouseAnalyzer engine on the GPU (one-click install of its packages); recordings identified by file name or by the ID card at their start, also by drag and drop; variable-frame-rate (phone) recordings analysed from a constant-frame-rate copy so event times stay exact; import of earlier MouseAnalyzer results; jobs with live log |
| Átnézés | ✅ | review of the events found: video with timeline, confirm / reject / reclassify / add missed events with the keyboard (with undo), blind mode (animal and session hidden, random order), hot-plate endpoint choice; body position (pose) of the mouse frame by frame with paw-depth curve, suspect dips, kinematics and correction by mouse, optional AI-vision check and fine-tuning of an own pose model from the corrections; before–after comparison of two sessions |
| Napló | ✅ | regular measurements per animal (e.g. weekly body weight): quick-entry table, previous value, warnings, time series, CSV; usable as a covariate in the statistics |
| Jegyzőkönyv | ✅ | log of every recording, calibration, analysis, review, statistics run and journal entry (who, when, versions, settings, video fingerprints); methods paragraph in Hungarian / English |
| Export | ✅ | Excel workbook of all results, OriginPro tables (chart-ready layouts, summary statistics, LabTalk script), publication figures (SVG / PDF / PNG 300 dpi) |
| Statisztika | ✅ | data-quality check before the run, mixed models (ladder), Kaplan–Meier + log-rank (hot plate), FDR, rung heatmap, change from baseline with p values, interactive chart builder, figures, PDF report and blinded validation sheet, with the review's decisions |
| Beállítások | ✅ | appearance (layouts, colour themes, light / dark, Hungarian / English), AI-vision providers, phone access over Wi-Fi (QR code, installable as an app), updates |

The program checks GitHub for a newer release and can update itself from the sidebar.

## Install

Download the installer of the newest release from the [Releases](../../releases) page:

- **macOS (Apple silicon):** `MouseKinetics-Studio-<version>-macOS.dmg` — open it and drag the app into Applications.
  The app is not notarised by Apple: the first time, right-click it and choose *Open*. The camera permission is asked
  for by the app itself.
- **Windows:** `MouseKinetics-Studio-<version>-Windows-Setup.exe` — installs for the current user (no administrator
  rights needed), with a Start menu and an optional desktop shortcut.

Both bring their own Python. The analysis packages (PyTorch, Ultralytics, …, about 1–2 GB) are installed on first
use with the one-click install in the Elemzés step. The installers are built by `.github/workflows/release.yml`
(`packaging/`) for every new version on main or release tag; the release goes public once both are attached.

## Run from source

```bash
pip install -r requirements.txt
python -m mousekinetics            # small desktop window + the interface in the browser (http://127.0.0.1:8010/)
python -m mousekinetics --no-gui   # console only
```

Closing the desktop window stops the program. Light / dark mode is chosen at the bottom of the sidebar.

## Analysis engine

The ladder and hot-plate analyses are MouseAnalyzer's, bundled in `mousekinetics/engine` (file for file the released
version, with its models, pinned by commit and file checksums; `python tools/sync_engine.py <MouseAnalyzer checkout>`
refreshes it and `--check` verifies it, so engine changes are made in MouseAnalyzer, never in this copy). They run as separate
processes on the GPU. Their extra packages (PyTorch, Ultralytics, SciPy, …) are listed in `requirements-elemzes.txt`;
the Elemzés step installs the missing ones with one click. Another MouseAnalyzer folder can be set there as an
advanced option.

## Project folder

```
<project folder>/
  mousekinetics_project.json   name, project identifier (short code), tests, measurement sessions (name + date)
  allatok.csv                  Egyed_ID;Csoport;Bevon;Megjegyzes (+ any extra columns, e.g. Dozis)
  letramodell.json             optional own ladder model (otherwise the bundled default)
  felvetelek/<session>/        recordings from the Felvétel step (<project id>_<test>_<session>_<animal>_p<trial>.mp4)
  felvetelek.csv               one line per recording: file, animal, test, session, start, length, trigger, stop reason
  elemzes.json                 extra video folders, recordings identified from their ID card
  eredmenyek/<test>/<session>/ analysis results (Egyed_<animal>_… folders, summary tables, run logs);
                               atnezes.json per animal and atnezes_osszesito.csv per session after the review
  naplo.csv                    journal: one row per date, animal and quantity; naplo_mennyisegek.json = what is measured
  jegyzokonyv.jsonl            the project log (one JSON event per line)
  export/                      Excel workbook, origin/*.csv, abrak/*.svg|pdf|png
  statisztika/                 tables, figures (abrak/), PDF report, validation sheet; statisztika_beallitas.json = its settings
  kalibracio/<video>.json      saved calibrations: homography image <-> ladder plane (mm), accuracy, held-out check, camera check
  tanitas/<ladder|hotpad>/     own pose model fine-tuned from the corrections made in Átnézés (best.pt, meta.json)
```

Ladder plane: millimetres on the camera-facing side, `x` along the ladder from the start end, `y` downward, `y = 0` = rung line.

`Bevon=nem` excludes an animal everywhere (cards, analyses, statistics). An animal that died or was taken out keeps `Bevon=igen` and gets `Allapot` (`elhullott` / `kiveve`) with `Allapot_datum`: its data up to that day stay in the analyses, and from that day on it gets no cards, no recordings and no journal entries. `Bevetel_datum` marks an animal that joined later.

## Backup

The open project is copied automatically into a backup folder: by default `Documents/MouseKinetics mentés/<code>_<name>/`, or any folder chosen on the Projekt page (setting per computer). Results are backed up while an analysis runs, video by video. Raw recordings are copied only when that option is on. Nothing is deleted from the backup, and earlier versions of changed files are kept under `_korabbi/`. A backup is restored into a new, empty folder.

## ID cards and markers

- **ID card:** shown to the camera for 2–3 s at the start of every recording. In the Felvétel step the
  card itself starts the recording; showing it again (after it left the view) stops it. The QR text is
  `MKS1|<project id>|<test>|<session>|<animal ID>|<group>|<date>`.
- **File-name scheme** (when a card was missed): `<project id>_<test>_<session>_<animal>_p<trial>.<ext>`,
  e.g. `EXP3_letra_Kiindulas_B14_p1.MOV`; repeats are `p2`, `p3`.
- **ArUco sheet:** `DICT_4X4_50`, 25 mm markers with a 5 mm white border by default; print at 100 %
  (actual size) on matte paper and check the 50 mm scale bar on the sheet. Presets: ladder (IDs 0–5,
  start / middle / goal, top and bottom of the side rail) and hot plate (IDs 10–13, plate corners).

## Tests

```bash
python -m unittest discover -s tests -v
ruff check --select E9,F,B --ignore B008 .
```

## Changelog

See [`CHANGELOG.md`](CHANGELOG.md).

Fonts: IBM Plex Sans / Mono (SIL Open Font License, `mousekinetics/static/fonts`) and DejaVu Sans for PDFs (`mousekinetics/assets/fonts`).
