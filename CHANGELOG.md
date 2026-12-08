# Changelog

Feature-level summary of each release. Experimental data, recordings and results are never part of this repository.

## v0.1.3
- Desktop window on start: shows that the interface opened in the browser, with open / stop buttons; closing it stops the program
- Steps unlock only when what they need exists (open project, at least one included animal); locked steps and Next buttons say why
- Light and dark mode (or follow the system), remembered between sessions; light logo in light mode

## v0.1.2
- Brand: logo in the sidebar, favicon; app icons bundled for the desktop builds
- Project settings: project identifier (short code) instead of round code; tests as checkboxes
- Measurement sessions with a name and a date replace the time-point list; the date goes on the ID cards
- Animal table: starts empty with one greyed sample row, spreadsheet-style keyboard entry (Enter, arrows), automatic saving, duplicate-ID warning, extra columns
- "Next" / "Back" buttons at the bottom of every page

## v0.1.1
- New interface: workflow rail with the six steps and their state, page headers, quiet sections
- Live previews: the ID card and the ArUco markers exactly as generated
- Animal table as an editable grid (add / remove rows, include / exclude), paste from a spreadsheet
- Clear empty states and inline messages; bundled IBM Plex fonts (works offline); responsive down to phone width

## v0.1.0
- Local FastAPI backend (127.0.0.1 only) and browser UI with module tabs
- Projekt: create / open a project folder, edit and validate the animal table
- Előkészítés: QR ID cards (PDF), exact-size ArUco marker sheets with a print-check scale (PDF), file-name scheme
- Compute device detection (Apple Metal / NVIDIA CUDA / CPU)
