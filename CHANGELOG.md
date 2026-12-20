# Changelog

Feature-level summary of each release. Experimental data, recordings and results are never part of this repository.

## v1.10.111
- **A third scorer gets the recordings that still have fewer than two scorers.** The scoring guide used to decide once for the whole sample: when two people had scored anywhere, a third person was told there was nothing to score, even if half of the recordings had only one scorer. It now decides per recording, and the "x / y done" counter counts only what is assigned to that person.
- **The AI scorer's results are honest about what it watched.** It watches the whole video (the engine's runs only decide where it looks more closely), and a video too long for the sheet limit is stored as truncated and left out of the report instead of counting unwatched faults against the AI. An unknown-limb mark and a specific-limb mark on a shared frame are now one fault.
- **The AI scorer samples fast slips properly**: 12 frames a second inside the engine's runs (4 elsewhere), frames cropped to the ladder strip, and read in sequence instead of by jumping (jumps are not exact on MTS/H.264 files). The report prints the sampling next to the AI row.
- **A body drop is a faulty step.** A step that sinks 40 mm or more now counts in the faulty-step columns as well as scoring 0, so the mean score and the fault rate no longer disagree.
- **Which rule made each step is recorded.** The step table has a `Szabaly` column (`fok` = rung change, `mm` = distance limit) and the run summary gives the share counted by the rung rule (`Lepes_Fok_Szabaly_pct`), so a run mixing the two rules is visible.
- The English interface now covers the guided scoring (step titles, states, buttons, messages), with a test over every state of the guide.
- The false-positive test of the mixed model runs 200 simulations with a 10% limit (500 with `MKS_FULL_TYPE1=1`). The measured rate with 8 animals per group is about 9%, slightly above the nominal 5%.

## v1.10.110
- **Guided scoring of the validation sample**: the card now opens with a short checklist (draw the sample, choose your profile, score the videos, a second person scores, decide the differences, report) and one button that does the next step. It says how many videos are left for the person at the keyboard and opens the next one; after the last "I watched it all" tick it offers the next video. A third person is guided to the adjudication instead of the scoring
- **The AI can score the sample too**: "Let the AI watch the remaining videos" sends each sampled ladder video, as numbered contact sheets without the detector's events, names or groups, to the configured vision model (with the usual consent for remote services). Its marks are kept apart and never join the human reference; the report shows how well they match the humans, i.e. whether the AI could stand in for a scorer
- The scoring view shows a three-step reminder (play, mark each fault with S, tick "I watched it all")

## v1.10.109
- **The validation report states which limits the analysis used, and that they are not tuned yet.** Minimum step advance, deep-slip depth, body-drop depth, rung tolerance and the two event-merging limits of the engine are listed in the report with `tuned_on_validation_sample = false`. They stay estimates until two people have scored the blind validation sample; there is no recorded sample to tune them on yet, so no value was changed.

## v1.10.108
- **The statistics' mixed models are checked against glmmTMB inside the Studio's own tests too.** The reference results (coefficients, standard errors, variance, likelihood; the animal x time test's likelihood-ratio statistic, chi-square p and a 300-replicate bootstrap p) and the false-positive simulation (no group effect, animals that change differently from time point to time point) now run with every Studio test run, so an engine sync cannot silently break them. The primary measure's p value is the parametric bootstrap below 60 animals (was 30), and the method text says which p is reported. Bundled engine: MouseAnalyzer v1.6.33.

## v1.10.107
- **Why a step scores 0 is now in the step file** (new column `Nulla_Ok`: not assigned to a step / body drop / total miss). The quality check's "faults that fit no step" warning counts only the unassigned ones, so a severely impaired animal with many body drops no longer triggers it. Score 5 (partial placement) is marked "only with a second view": a single camera cannot score it.
- **Steps follow the rung change when the rungs are known.** With calibrated rungs a step is a move to a further rung, the same rung is a correction, and an earlier rung is a replacement on another rung (score 3); the 12 mm threshold is used only without calibration. Closely spaced rungs no longer turn a real step into a correction, so the step count (the denominator of the fault rate) and the score average are no longer biased low. A stance farther than 35% of the rung gap from its nearest rung belongs to no rung, so noise at the midpoint between two rungs never makes a step or a score 3.

## v1.10.106
- **Step score: the missing Metz–Whishaw categories.** Score 0 now also covers a body drop (the paw sank 40 mm or more below the rung line, a provisional limit) and a step flagged as a total miss; score 3 is a re-placement on another rung (the stances now know their rung from the calibration); score 5 (partial placement) is scored when a source that sees the contact surface flags the step, which the single-camera analysis cannot do yet, so it needs the second view. The score labels in the step file follow.
- The regression check installs the contrib OpenCV build in exactly the version of the lock file, so a newer OpenCV can no longer change its result. (Regression clips with annotated real recordings still cannot live in this public repository; they need to be supplied as a separate, checksummed download.)

## v1.10.105
- **The quality filter's exclusions are no longer silent.** Every candidate the filter excludes or reclassifies is written to a trace (`_minosegszures.csv`, with the reason) and stays in the fault file as an excluded row. The review shows them in a separate, greyed list ("Minőségszűrő által kizárt jelöltek") with a restore button; a restored candidate counts in the faults, the nose/paw counts and the statistics, an unrestored one never does. Bundled engine: MouseAnalyzer v1.6.32.

## v1.10.104
- **Videos with a stand-in scale no longer feed cm and cm/s values into the statistics.** When the analysis could measure the scale of no video it carries on with a fixed 40 px/cm; every length and speed of such a video is then wrong by an unknown factor. The statistics now leave their cm, mm and cm/s values out (counts, times and rates per step are unaffected) and the log and the run record say how many values were left out. A new statistics setting, "approve stand-in scale values", keeps them in on purpose; it is part of the analysis plan and so of the audit log. The quality check says which of the two applies.
- Bundled engine: MouseAnalyzer v1.6.30. Count models (faults, nose dips, faulty-step rate) use one row per animal and time point with an adaptive-quadrature mixed model checked against glmmTMB; the time x group p value no longer comes out far too liberal when animals change differently from session to session (about 47% false positives in the simulation, now about 7%), and a model that did not converge is shown as a fallback, not as a finding.

## v1.10.103
- **Validation with two scorers no longer uses only the shared marks as the reference.** The shared marks (intersection) leave only the clear faults, which flatters the detector's sensitivity. The report now gives the detector's recall and precision for each scorer separately, and against both the intersection (upper bound for recall, lower for precision) and the union of all marks (the opposite), so the true values are bracketed. A third person, the adjudicator, can decide the disagreements blind (the marks come without whose they are, and the adjudicator cannot be one of the scorers); the reference is then the shared marks plus the confirmed ones, and the report adds recall and precision against it. Review > Validation sample has a "Döntnök" button for recordings with two finished scorers.

## v1.10.102
- **The Statistics explorer follows the main report's hot plate rules.** The Cox model no longer uses a fixed 20 s cap: the cap comes from each row's own score cap, "video ended" and maximum rows are censored (not events), and rows scored with different caps are refused. The count model's offset is the counted step number (`Lepesek_Db`) first; the cadence x time estimate is used only when there is no counted step, and the result says which. The explorer's result is labelled as a GEE (population-average) model, while the main report uses a mixed model (GLMM). Bundled engine: MouseAnalyzer v1.6.29 (the censoring rule is shared).
- **Hot plate trials without a detected reaction are no longer silently counted as events.** When the engine finds no nociceptive reaction before the removal and nobody chose an endpoint, the statistics leave the trial out and the report counts them; the quality check shows an error listing the animals with a link to Review. A new statistics setting (and plan field, recorded in the audit log and the run record) keeps them in as events on purpose. After a manual endpoint the trial enters as usual.

## v1.10.101
- **Faults that fit no step are no longer lost from the fault rate.** A deep slip or a total miss breaks the chain of placements, so no step exists there and the fault used to vanish from `Hibas_Lepes_Db` and `Hibaarany_pct`, which biased the primary endpoint downwards exactly for the worst runs. Such a fault is now a faulty step without a placement: it raises the step count and the faulty-step count by one, scores 0 in `egyed_<id>_lepesek.csv` ("teljes kihagyás / nem rendelhető") and is counted in the new `Lepeshez_Nem_Rendelt_Hiba_Db` (per limb and total). The statistics quality check warns when more than 30% of an animal's faults fit no step (the step thresholds do not suit that recording).

## v1.10.100
- **Calibration: marker places are saved right after the distances are filled in.** Before, the fit kept working from the previously saved (default) places until "Save markers" was pressed, so a correct layout still showed a large "inaccurate fit" error and blocked saving the calibration. Now the filled-in places are saved and the fit is refreshed at once.

## v1.10.99
- Bundled engine: MouseAnalyzer v1.6.28. The moving-camera dip merge distances follow the video's px/cm and the quality filter's grey-level limits follow the recording's brightness (unchanged at the usual scale and exposure).

## v1.10.98
- **Step scoring (Metz-Whishaw style)**: every step of the pose analysis gets a score: 6 correct placement, 4 correction (put down again at the same place), 2 slight slip, 1 deep slip (paw at least 12 mm below the rung). New per-animal values `Lepes_Pont_Atlag` (mean score) and `Lepes_Pont_Helyes_pct`, and score columns in `egyed_<id>_lepesek.csv`. A single camera cannot tell a total miss (0), a replacement onto another rung (3) or a partial placement (5), so these are not scored. The deep-slip limit is provisional and has to be tuned on the validation sample before the scores are used for conclusions.

## v1.10.97
- **Ladder mean speed is gate distance / transit time**: the old value (length of the smoothed trajectory / time) also counted the detector's jitter, so it depended on the frame rate and resolution. Runs analysed with earlier versions are not directly comparable in mean speed; re-analyse them for a consistent series. Bundled engine: MouseAnalyzer v1.6.27.

## v1.10.96
- **Frame step from the frame rate**: the analysis now reads about 60 frames per second whatever the camera recorded (30 and 60 fps frame by frame, 120 fps every second frame, 240 fps every fourth) instead of a fixed every-second frame, so event timing and speeds no longer depend on the recording's fps. Bundled engine: MouseAnalyzer v1.6.26.

## v1.10.95
- **Count statistics are modelled as counts (engine MouseAnalyzer v1.6.19–v1.6.25)**: foot faults and nose dips use a negative-binomial mixed model instead of a square-root linear model; the faulty-step rate (faulty steps per step, step count as exposure) is the first ladder measure. Continuous measures get a random time slope where the data allow it, and the primary measure of a small experiment (under 30 animals) its p value from a parametric bootstrap
- **Effect sizes with 95% confidence intervals** in the statistics table and the PDF report: ratio of rate ratios or time ratios (last vs first session), adjusted difference, hazard ratio
- **ANCOVA** (post-measurement ~ baseline + group) next to the time × group test, in its own FDR family; hot plate: hazard ratios (Cox) per session and a stratified Cox time × group test with animal-clustered standard errors for repeated exposures
- **Primary endpoint, fixed before the run**: the Statistics step asks for it (required), it is part of the locked plan and of the audit log, its test gets its own FDR family and opens the report; the methods paragraph describes the new models. Everything else is explicitly exploratory

## v1.10.94
- Bundled engine: MouseAnalyzer v1.6.24 (includes v1.6.19: ladder detection size, standstill and merge-distance thresholds follow each video's own px/cm; unchanged at about 20 px/cm).

## v1.10.93
- **Regression check of the analysis engine**: a slower CI job (`regression.yml`, on `main`, by hand, on pull requests that touch the engine, the analysis modules or the pinned packages, and on any pull request labelled `regression`) installs the pinned CPU packages, draws three synthetic hot plate clips (no real recordings) and runs the real engine on them twice. It fails when the start or end time moves by more than 0.2 s, the event count changes, or the two runs do not give identical result files. Run it by hand with `python tests/regression/run_regression.py`
- Ladder clips and annotated events (F1) need real, annotated recordings: they are not in the public repository and wait for the validation sample

## v1.10.92
- **Fewer silent failures in the modules**: when the position-in-mm alignment of a ladder run cannot be written, when its START/GOAL/fault anchors cannot be read, or when the deinterlace check fails (an interlaced video then keeps its comb artefacts), the run log now carries a warning with the reason instead of nothing. Recorder camera and write errors leave a log trace too
- A test now fails when a broad `except Exception` in the modules has neither a stated reason nor a log call, so a new silent fallback cannot slip in

## v1.10.91
- **Pinned analysis environment**: `requirements/elemzes-macos-arm64.txt`, `elemzes-windows.txt` and `elemzes-linux-cpu.txt` list the exact version of every analysis package (the same torch and ultralytics on every platform). The one-click install in the Analysis step uses the pinned list on macOS (Apple silicon) and Windows. `tools/lock_requirements.py` rewrites them (a test fails when `requirements-elemzes.txt` changed without it)
- **The analysis record says what it ran on**: SHA-256 of every model file, the exact torch / torchvision / ultralytics / OpenCV / NumPy versions, the GPU or Apple Metal, and whether the run was deterministic, in `_jegyzokonyv_*.json` and in the log
- **Deterministic analysis** (on by default, `deterministic_analysis` in the settings): the engine scripts run with fixed seeds, a fixed hash seed and deterministic PyTorch algorithms, so the same video gives the same events

## v1.10.90
- **The paw-depth threshold is tuned only on the tuning part**: recordings in the validation sample are left out of the suggestion (and of the local model's training), so the validation figures stay an honest check
- **Cross-validated by animal**: the suggested threshold is chosen on some animals and judged on the held-out ones; the Review shows that sensitivity and specificity next to the suggestion
- **Precision and recall on the validation sample** are shown for the threshold in use and the suggested one, against the blind scorers' marks (marks the detector never proposed count as missed)
- **The threshold's source is recorded**: `atnezes_kuszob.json` and the audit log say whether the value is the suggestion (with the tuning, cross-validation and validation figures) or typed in by hand

## v1.10.89
- **Two independent blind scorers on the validation sample**: each scorer (own profile name) is shown only their own marks, never the detector's events or the other scorer's. The detector is compared with the marks both scorers made; recordings with one scorer are reported as such
- **Better event matching**: optimal one-to-one matching in a ±0.3 s window (same limb when both name one) instead of a greedy one; precision, recall and F1 are also given per fault type (fore paw, hind paw, slip, …)
- **Agreement between scorers**: share of marks both made (F1), Cohen's kappa of the fault type on the marks both made, and ICC(2,1) of the per-recording counts; the detector's counts are compared with the reference the same way
- **Hot plate in the sample**: the scorer times the latency by hand (stopwatch) without seeing the engine's; the report gives the Bland–Altman bias and 95 % limits of agreement
- **The report is frozen with the engine version**: every statistics run saves `statisztika/validacio_riport.json` and an audit entry that name the engine and program version the figures belong to

## v1.10.88
- **Steps and fault rate per step (new `modules/review/steps.py`)**: the ladder results counted paw dips only, so a slower animal that took more steps could "earn" more faults. From the pose track (needs a millimetre calibration) the program now finds where each paw stands, counts a step between two successive stances of one paw and marks a step faulty when a fault of the same limb (confirmed or not rejected in the Review, plus added ones) falls in it. New run columns `Lepesek_Db`, `Hibas_Lepes_Db` and `Hibaarany_pct` (faulty steps / steps) are available in the statistics explorer, the model runs and the export; the per-limb values and one row per step are written to `egyed_<id>_lepesek.csv` at every statistics run
- The stance and step thresholds are first values (paw moves at most 2.2 mm per 1/60 s, at most 6 mm above the rung line, at least 40 ms; a step advances 12 to 110 mm) and are meant to be tuned on the validation set
- Not yet: the fault rate is not yet the primary ladder measure of the engine's statistics (that file is being reworked separately)

## v1.10.87
- **A fore paw and a hind paw that slip at the same rung are two faults (engine MouseAnalyzer v1.6.18)**: the analysis merged dip detections that were close in time or place into one event, so the hind paw stepping where the fore paw had been counted as one fault. Detections now merge only within the same limb (static and moving camera). Results of earlier analyses are unchanged until the videos are analysed again; fault counts can go up where both paws slipped

## v1.10.86
- **Silent fall-backs are visible (engine MouseAnalyzer v1.6.17)**: when a ladder video's automatic calibration fails and the first video's is used, when a moving-camera video has nothing to measure the scale from (fixed 40 px/cm), or when a file has no readable frame rate (30 / 25 fps assumed), the analysis says so in `_kalibracio/kalibracio.csv` (`Kalibracio_forras`, `Skala_forras`, `FPS_forras`, `Visszaeses`), logs a warning and, for the hot plate, adds a warning to the trial
- **New check before the statistics ("Stand-in values in the analysis")** lists those videos with the reason, so their speed and time measures are not trusted unseen
- **A failed mixed model is no longer silent**: the statistics label the fallback test `VISSZAESÉS` with the reason, put it in its own FDR family and never list it as a significant result

## v1.10.85
- The suggested hot plate endpoint in the Review is shown as a highlighted button instead of longer text, so the event table keeps its row height

## v1.10.84
- **Hot plate latency is the animal's first reaction, not the removal time**: the analysis now reports the time to the first paw licking or jump/flinch (engine MouseAnalyzer v1.6.16). The time the experimenter takes to lift the animal off no longer counts. The removal time stays in `Kivetel_Latencia_mp`, and the new `Latencia_Mod` column and the audit log record which endpoint was used
- **Warnings instead of silent fallbacks**: a trial whose first reaction is more than 3 s before the removal gets a warning; a trial with no detected reaction is labelled "Kivétel (reakció nem detektálva)" and the Review shows "manual decision needed" for it
- **Review suggests the endpoint**: the animal's first paw licking or jump gets a highlighted, dashed *Endpoint* button; rearing is never suggested and the "reaction before removal" mode no longer accepts it
- Existing results keep their old latency until the video is analysed again

## v1.10.83
- **The bundled analysis engine is a pinned MouseAnalyzer release**: `mousekinetics/engine` is no longer a copy that can drift. `tools/sync_engine.py` takes only committed files from a clean MouseAnalyzer checkout whose commit is already on its `main`, and records the version, the exact commit and a SHA-256 of every file; `--check` and a test fail when a bundled file was edited by hand. Engine changes now go into MouseAnalyzer first (the studio's earlier engine edits are in MouseAnalyzer v1.6.15)
- **No Tk window in the analysis**: the engine (MouseAnalyzer v1.6.15) runs headless; its desktop window is a separate module that the studio does not bundle. Results are unchanged

## v1.10.82
- **English texts for the ladder-detector validation check**: the Statistics quality check showed its title and messages in Hungarian in the English interface; a regression test now covers them

## v1.10.81
- **Lockable analysis plan (Statistics → Setup)**: the *Lock analysis plan* button freezes the chosen sessions, factors, covariate and review setting with a date and writes the lock to the audit log. A locked plan cannot be edited (unlocking needs a reason and is audited), and a run always uses the locked plan. Every result records whether it was made from the locked plan; the results panel and the first page of the PDF report say so, and flag results that were not as exploratory
- **Depth thresholds in millimetres (engine)**: the 20 mm limit between a slip and a deep fall, and the depth limits that tell the tail from a hind paw, were pixel values, so the same dip scored differently on a video with a different scale. They are now millimetres, converted with each video's own px/cm (nothing changes at about 1 px per mm). Each dip also records its depth in mm and the scale it was measured at
- **Estimated joints are labelled**: the hind knee and fore elbow were interpolated between hip/shoulder and paw. They are drawn as thin, hollow markers and the pose carries an `estimated_joints` list
- **Movement irregularity index**: the engine's "uncertainty" percentage is a heuristic of how irregular a run was, not a statistical uncertainty. The column is now `Mozgasi_Rendezetlenseg_Index` (older master files with the old name keep working) and the overlay says "Irregularity index"
- **Scale source in the results (`skala_forras`)**: every exported pose row and run row says whether its mm scale comes from a calibration, from the ladder model's estimate, or is only pixels; the depth chart shows it, and the analysis job record lists it per video
- **Count and survival models**: ladder foot faults are modelled per run with a negative-binomial (or Poisson) GEE clustered on the animal, with the log of the estimated steps (else crossing time) as the offset. Hot-plate latency is a Cox model censored at the 20 s cap, with time × factor and standard errors robust by animal; repeated measurements of one animal at one time point are reduced to the first one and the number left out is shown. These are not random-effects GLMM or frailty models (statsmodels has no frequentist version of those), and the labels say so

## v1.10.80
- **A trial number is no longer taken for an animal (`modules/analysis/identify.py`, `inventory.py`, Analysis page)**: with animals numbered `1…20` next to ones like `D9`, a name such as `D9_1` fitted two animals and nothing was chosen. A name of the form `<ID>_<number>` now gives the animal and, from the number, the trial
- **File name pattern per source folder**: each source folder on the Analysis page can have a pattern (for example `{animal}_{trial}`) that is tried first on its files
- **Test and session suggestions from the folder name and the file date**: when the file name gives no test or session, a test named in the folder name and the session whose date is nearest to the file's date (within three days) are suggested; everything stays a suggestion that has to be confirmed

## v1.10.79
- **Older loose name matches need confirming again (`inventory.py`, `api/videos.py`)**: videos that earlier versions "recognised" from the file name alone (no per-field source, never confirmed) stayed identified without any question, so a wrong match could be analysed under the wrong animal. When a project is opened, these entries are changed once into suggestions (*Suggested*, to be confirmed on the Analysis page); identifications from a QR card, entered by hand or confirmed stay as they are. The change is written to the audit log (`azonositas_migracio`). Confirming a suggestion now marks all its fields as confirmed

## v1.10.78
- **Validation sample: random recordings scored blind, then compared with the detector (`review/validation_sample.py`, Review page, `/api/review/validation/sample`)**: reviewing what the detector found makes the reviewer see only its candidates, so missed faults are under-counted and sensitivity looks too good. A new *Validation sample* card draws at random, per session and group, at least 10 % of the ladder recordings (fixed seed, repeatable, written to the audit log). A sampled recording opens with an empty timeline: no detector events, decisions or AI verdicts, only the reviewer's own marks, and a *Watched it all* box that makes a recording with no marked fault count as a real zero. The marks are matched to the detector's events in a ±0.3 s window with the same limb. The report keeps the blind sample apart from the ordinary reviewing (sensitivity and precision with 95 % intervals), a sampled recording is judged only by its blind scoring, and the Statistics quality check uses the sample when there is one

## v1.10.77
- **The Review score is a data-quality score, and shows no number without a body position (`review/quality.py`, Review page)**: the column called *Reliability* was a fixed deduction (every recording without a marker calibration showed exactly 85) with nothing behind it that links it to the real error rate, and computing the body position could only lower it. It is renamed *Data quality score*, its tooltip says it is not the detector's reliability (the validation report measures that) and lists the deductions, and while no body position has been computed it shows a dash instead of a number

## v1.10.76
- **Small unreadable video files are broken recordings (`modules/analysis/clipcheck.py`)**: a file under 30 MB that cannot be opened, or has no frames (a cut-off transfer, a stub), used to pass the short-clip check and could be analysed. It now shows as *Faulty / short recording* with the reason, and stays out of the analysis; files of 30 MB and above are still not opened, to keep long lists quick

## v1.10.75
- **Primary analysis: mixed model per measure (`stats/factorial.py`, `/api/stats/model`, Statistics page)**: a new *Primary analysis: mixed model* block under the changes table fits, for every measure, `value ~ time × grouping (× a second factor)` with the animal as a random effect, and lists a Wald test for every term (time, factors, their interactions) with p and the q corrected over all measures (Benjamini-Hochberg). The grouping and an optional second factor are chosen from the animal table's columns (for example a treatment and a dose), so a factorial design is no longer read as many independent groups; the per-group paired tests above stay as exploratory. It needs the optional `statsmodels` package; without it the block says so
- **Validation report without the meaningless kappa (`review/validation.py`, quality check)**: kappa needs true negatives, and the report has none (only detected, rejected and added events), so even a very good detector came out near 0 or negative ("poor"). It is removed. Sensitivity and precision now come with a Wilson 95 % confidence interval, there is a mean over recordings next to the pooled event-level figures (so animals with many events do not dominate), and the quality check warns about low sensitivity only when even the upper end of the interval is below 80 %
- **Small groups stay out of the tests, and the page says so (`stats/explorer.py`, `stats.js`, Statistics page)**: a group needs at least 3 animals (settable, 2 to 5, under *More options*) to take part in a between-group, change or Δ test; before, groups of 2 were tested and a group of 1 silently dropped out while its row stayed in the table. Now the cell shows *too little data* with the reason in the tooltip, the result lists which groups were left out, and a test with fewer than two usable groups gives no p at all. When the chosen *Before* session has no analysed data the page says so instead of calculating

## v1.10.74
- **No plain-HTTP exception on the phone cable network (`core/netguard.py`)**: the 172.20.10.x hotspot network is shared with whoever joins it, so the pairing token is accepted over HTTPS only there as well (the phone app already tries the HTTPS ports first).
- **Project search (`core/project.py`)**: the program's working directory and its parent are no longer searched, and the file-system root and system/temporary folders are never default search roots.
- **Natural order in the Analysis table (`core.js`, `inventory.py`)**: `…_2` comes before `…_10` in the video list, using one shared natural sort for the page and the scan.
- **Journal quick entry**: a short example ("13: 24,5 g"), the button that only empties the fields is called "Clear fields", the unit label and the "Body weight (g)" list entry are translated, and the card uses the full width on a wide screen.
- **Animal table to Journal**: the project's sessions with a date are offered for each column (a matching session name is suggested); columns left without a date are not moved and the page says how many.

## v1.10.73
- **A failed video no longer inherits the source record of an older result (`inventory.py`, `jobs.py`)**: the engine goes on when one video of a batch fails, so the batch still ends well. The source record (`forras.json`) was written for every video of the batch, so an older result left in the same slot got the new video's fingerprint and showed as *Analysed*, the very mistake v1.10.54 was made to catch. Now a record is written only into result folders the run wrote into; the others keep their old record and show *Result of another video*

## v1.10.72
- **Ladder detector validation report (`review/validation.py`, `/api/review/validation`, Statistics quality check)**: the manual scoring on the Review page (confirmed, rejected and added events, with blind mode kept apart) is now compared with the automatic detector per session and per group: sensitivity, precision, F1, Cohen's kappa and the ratio of manual to automatic event counts (`/api/review/validation.csv` gives the table). Only recordings whose events are all decided count. A new *Ladder detector validation* line in the Statistics quality check warns while nothing has been scored by hand, while a session has under 10 % of its recordings scored, when the detector finds under 80 % of the events of a session, or when sessions differ by more than 15 points, because then the fault counts of different sessions cannot be compared

## v1.10.71
- **Significance is judged on the corrected q, not the raw p (`stats.js`, `stats/explorer.py`)**: the stars, the green colour and the significant counter in the statistics tables now follow the FDR-corrected q (Benjamini-Hochberg, all tests of a kind together); the raw p stays next to it in small print. A result that is only significant without correction is yellow and has no star. The summary tile that said *Real change* (any non-zero difference of the mean) is now called *Non-zero change*, and a new tile counts the measures that are significant at q < 0.05
- **Main menu, progress matrix and step marks add up (`api/project.py`, `inventory.py`, `nav.js`)**: one function (`status_counts`) now sorts the videos into groups that never overlap (analysed, waiting for analysis, unidentified, suggested, source unknown, different source, short, not an animal), and the main menu uses it. The *Next step* card names the open work by kind (for example *62 unidentified videos*, then *33 suggestions wait for confirmation · 2 waiting for analysis*). In the matrix a cell is *Analysed* only when the result belongs to a checked video; a result with an unknown or different source gets its own dashed red colour and is counted separately. The *Analysis* and *Review* steps are marked done only when everything expected is finished, and show an amber *partial* mark otherwise (the badge shows the ratio, for example 1/169)

## v1.10.70
- **Animal-table measures can be moved to the Journal (`modules/journal`, `api/journal.py`, `journal.js`)**: the Journal page lists animal-table columns that measure the same quantity as a Journal quantity, asks for the day each belongs to and, after a preview and an explicit confirmation, copies the numbers into the Journal. The Journal stays the single source: existing Journal values are never overwritten and the animal table is left untouched. Nothing happens automatically.

## v1.10.69
- **The pairing token no longer travels over plain HTTP (`core/netguard.py`, `api/pages.py`, `launcher.py`)**: the phone QR code and `lan_url` use the HTTPS address only; a non-loopback client on plain HTTP is refused (the phone's USB/hotspot cable network is the one exception). The window QR is shown only while HTTPS is running.
- **Test host names only while testing**: `testserver`/`testclient` are accepted by the guard only when `MKS_TESTING` is set.
- **Key file permissions (`core/keystore.py`)**: a leftover temporary key file with wide permissions is removed and the new one is created exclusively with mode 0600.

## v1.10.68
- **Phone uploads are bounded (`api/record.py`)**: one piece may be at most 64 MB and one video at most 4 GB; an upload that got no new piece for an hour is abandoned (its half-written file is deleted and the entry forgotten).
- **Swallowed errors say what failed**: the debug/warning lines of ignored errors now name the operation and the file or device (never a secret value).
- **Project cards (`core/project.py`, `nav.js`)**: the video count includes the per-test and per-session subfolders of `felvetelek/`; every part of the card meta line is translated in the English UI, as are "filename" values in the video table; a project opened while the project search still runs no longer shows the "found projects" list above "Next step".
- **Video table**: status is a short coloured chip (full text in the tooltip) and the warning is cut to one line with the full text in the tooltip, so rows stay one line high.
- **Skin check (`tools/skin_screens.js`, `tests/test_skin_screens.py`)**: opens the main pages in every skin, theme and three accents and checks for script errors, sideways scrolling and heading contrast (skipped when node/playwright are missing).

## v1.10.67
- **The application is built by a function (`app.py`, `launcher.py`)**: `create_app()` makes a complete, independent application and returns it (the shared objects are on `app.state.studio`); importing `mousekinetics.app` builds nothing any more. The launcher builds one application for the HTTP and the HTTPS server, and the restart hook for updates is passed in as an argument. The tests make a fresh application each, so they cannot leak state into one another, and the aliases that were kept only for the tests are gone. Nothing changes for the user

## v1.10.66
- **Change % agrees with the change (`stats/explorer.py`)**: the percentage next to a group's change is now computed from the same paired animals as the change itself (mean change divided by the mean starting value), so its sign always matches. Before, it was the average of each animal's own percentage, which could show a drop next to a rise. A group whose mean starting value is zero (typical for counts) shows no percentage. The average of the per-animal percentages stays available as a separate field with its own animal count

## v1.10.65
- **Statistics and export warn about results of unknown source (`inventory.py`, `api/stats.py`, `api/export.py`, Statistics and Export pages)**: when some results were imported (no record of the video they came from) or were made from a different file than the one in the list, the Statistics and Export pages now show a notice with the counts and a link to the Analysis step, because the calculation uses these results anyway
- **Calibration clips leave the recordings folder (`inventory.py`, `api/videos.py`)**: marking files as *not an animal recording* now moves those in the project's recordings folder to `kalibracio/felvetelek` (names kept, nothing overwritten); files in other folders are only marked and stay where they are

## v1.10.63
- **Short clips and non-animal files stay out of the analysis (`clipcheck.py`, `inventory.py`, Analysis page)**: a clip that is only a moment long (a failed start, a stopped transfer) used to be listed and analysed like a real recording, and calibration or test clips in the recordings folder were counted as recordings. Small video files are now opened and measured: one shorter than 3 s is marked *Faulty / short recording* and cannot be analysed (a file that cannot be read at all is left to the analysis and the phone check, which report it). The new button *Selected: not an animal recording* marks files as such (calibration clips, test shots): they get the status *Not an animal recording*, stay on disk, are skipped by the analysis and can be unmarked with the same button. The marks are kept in the project's `elemzes.json`

## v1.10.62
- **Interface tidy-up (Analysis, Main menu, Journal, Settings; `analysis.js`, `nav.js`, `updater.js`, `journal.js`, `review.py`, `styles.css`, `pages/*.html`)**:
  - The video list shows *File, Animal, Test, Session, Trial, Status, Identified* and a new *Warning* column; the animal-table columns (group, dose, extra measurements) are off until ticked in the new *Columns* menu, which remembers the choice, so *Status* no longer slides out of view
  - The measurement matrix on the main menu is a compact grid of small coloured squares (hover for the state), grouped by group, each group foldable
  - Small fixes: the update banner's second line is the first line of the release notes (not a repeat of the title); the side menu has one version item (*v1.10.58 → v1.10.59* when an update is waiting) instead of two; the Review list sorts animals naturally (1, 2, …, 10); grey bars hold the place while the project list loads; the three start cards on the first-run main menu sit in one row; the Journal's time chart has a real date axis (the distance follows the days between measurements)
  - Colours of the Telemetry, Terminal and Hybrid styles and the paw-depth colours are named tokens, and the font sizes use the six-step scale (a few text sizes moved by at most 1.5 px); the six styles and eight accents stay as they are
  - `index.html` is split: each page is a file in `static/pages/` that the server puts together into the same single document, and the inline `style` attributes became small layout classes
  - Swallowed errors (`try/except/pass`) now write a log line, and unused `noqa` comments were removed (no change in behaviour)

## v1.10.61
- **Updates need a checksum; project data ignored by git (`core/updater.py`, `.gitignore`)**: a release asset without a SHA-256 checksum is no longer installed automatically (the install button is hidden and the release page is the way to get it; a download that reaches the installer step without one is deleted and refused). A download whose checksum does not match was already refused. The data folders and files of a project (`felvetelek/`, `eredmenyek/`, the log and the analysis record) and test project folders are now in `.gitignore`, so they cannot be added by accident

## v1.10.60
- **The hot plate score cap is the one the analysis ran with (`stats_engine.py`, `hotpad_beep.py`, `run_stats.py`, `jobs.py`)**: the cap (*upper limit of scoring*) can be set from 0 to 600 s, but the statistics always censored and cut at 20 s, and the audio-beep analysis ignored the setting, so Kaplan–Meier and log-rank results were silently wrong with any other cap. Now the audio-beep analysis applies the cap and writes `Cutoff_mp` and `Pontozasi_Plafon_mp` into its table; every finished hot plate run also records `cutoff_sec` and `score_cap_sec` in the animal's `forras.json`, and the statistics read the cap per animal (older results without a record keep 20 s). Manual endpoint and beep corrections in Review keep the cap the result was scored with. If one comparison mixes different caps, the table shows an error instead of a p-value, and the plots use the real cap

## v1.10.59
- **Identifying a video never invents values (`identify.py`, `api/videos.py`, `inventory.py`, Analysis page)**: one shared module now reads the file name for both the video list and the import. Before, a video whose name said nothing got the default animal, the first test and the first session and was marked "recognised by file name". Now only a field that really matched gets a value, and a match from a loose file name is only a *suggestion*: the list shows *Suggested identification*, such a video cannot be analysed, and the new *Confirm suggestions* button (one click for many videos, with the test and session of the import form for what the name does not say) writes the decision into the project. A name token that fits several animals is reported as ambiguous and nothing is chosen. The *Identified* column tells the source field by field (file name / ID card / given / suggestion / confirmed). A name that matches nothing stays *Unknown animal*. A phone upload with a guessed or missing animal is no longer analysed automatically

## v1.10.56
- **The Wi-Fi mode is secured (`core/netguard.py`, `launcher.py`, `api/pages.py`, iPhone app)**: until now, with the phone access switched on, every computer on the network could use the whole program. Now a random pairing token is made each time the mode is switched on and is part of the QR-code address (`?pair=...`); the phone gets a cookie (HttpOnly, SameSite=Strict) at the first request, the iPhone app sends the token in a header. Other computers need the token and then reach only the phone camera page and its files, the recording and phone functions and the Journal quick entry; everything else (opening projects, updates, package install, engine and model paths) answers 403. This computer itself is unaffected. A new QR code is needed after the mode is switched off and on again
- **Host and Origin checks (`core/netguard.py`)**: requests with a foreign host name are refused (protection against DNS rebinding; IP addresses and `localhost` work), and changing requests or WebSockets coming from another web page (foreign `Origin`) are refused
- **AI keys (`pose_ai.py`, `core/keystore.py`)**: the keys are kept in the system key store (macOS Keychain, Windows Credential Manager; an owner-only file where there is none) and no longer in `settings.json`; keys already there move over by themselves. A key is given out only for the address it was saved for: changing the address deletes the key, a request-time address never gets it, and a key from the environment is used only with the provider's own address. Anthropic and Gemini take no custom address
- **Names are shown as text in the Journal chart and the Review ladder strip (`core.js`, `journal.js`, `review.js`)**: an animal, group or quantity name with markup in it could run as code; one shared `escHtml` function now escapes them

## v1.10.55
- **Stability fixes (`core/project.py`, `api/project.py`, `review.js`, `pose.js`, `main.js`)**: the project search skips folders the system will not let it read (macOS privacy-protected folders) instead of failing; the Review page no longer throws a script error when the pose or the depth chart is drawn before the subject has loaded; the start-up check for an open project no longer ends in a 409 error in the console when none is open (new `/api/project/current`); and the service worker is registered only over HTTPS (the phone page registers its own) and a failure to load it is no longer an uncaught error

## v1.10.54
- **A result is tied to the video it was made from (`inventory.py`, `jobs.py`, Analysis page)**: until now a video counted as "analysed" whenever a result folder for its animal / session / trial existed, whichever video it was made from, so a short clip could show as analysed while the real recording looked new. Every finished analysis now writes `forras.json` (file, path, size, time, fingerprint of the first and last 4 MB) into each animal's result folder. The status is *Analysed* only when the fingerprint matches; otherwise *Result of another video* (the result came from a different file) or *Analysed, source unknown* (imported results). Results of earlier runs are checked against the fingerprints in their job record, so they keep their status

## v1.10.51
- **Marker places measured on the picture (`layout.py`, `api/calib.py`, Calibration page)**: no need to type the (x, y) of every marker. The new button *Measure the marker places on the picture* shows the frame, asks for two clicks (the start and the end of the rung line), then goes through pairs of points (marker to marker, marker to the start or end), draws a yellow line between each pair and asks for its length in millimetres. From the answers the program works out the places by least squares (it asks only for short pairs, enough for a rigid layout and at least three per point, so a wrong number shows as a misfit) and fills the table, including how each marker is turned (from the picture). The rung line and the ladder length from the ladder model fix the frame. The accuracy shown in the fitting after saving tells whether the numbers were right

## v1.10.50
- **No rungs drawn across the picture when the marker fit is wrong (`calibrate.py`)**: when the measured marker places do not match the markers in the picture (for instance the default table was left unchanged), the fit is skewed and the rungs were drawn as slanted lines across the screen. The check frame now shows a red note instead, and the rungs appear only when the fit holds

## v1.10.49
- **Calibration videos with a wrong length in the file now work (`core/videocount.py`, `calibrate.py`, `lens.py`)**: some recordings carry a wrong length in the container (a video of one minute that claims many hours and millions of frames). The calibration page and the lens measurement then looked for frames far behind the real end of the video, found nothing, and the lens board "was not seen" and the marker video could not be read at all. The real number of frames is now checked (the reported one is trusted only when its last frame can be read; otherwise the last readable frame is found by bisection, a second per file) and used for the time slider, the sampling of the lens video and the camera-movement check
- **Markers can be placed anywhere (`calibrate.py`, `api/calib.py`, Calibration page)**: the ladder no longer needs markers at the start, middle and goal, above and below the rung line. Markers may be only on one side of the ladder, in any rows, and turned: a new *Rotation (°)* column (0, 90, 180 or 270 degrees clockwise from upright, empty = 0) tells how each is mounted. The fit also reports an *estimated uncertainty along the ladder*: the marker corners are shaken by a typical detection noise and refitted, and the result says how far points along the ladder move. Under 1 mm is fine; 1 to 3 mm is accepted with a warning (the far rungs are less accurate); above 3 mm the layout is refused with the advice to add markers towards the far parts of the ladder. Saved calibrations and layouts without a rotation work as before

## v1.10.48
- **iPhone app: cable connection through the Personal Hotspot (`Addresses.swift`, `CameraController.swift`, `Home.swift`, `ContentView.swift`, `Link.swift`)**: with the phone's Personal Hotspot on and a USB cable to the computer, the two share a private network (172.20.10.x) that nothing else touches, so the live picture arrives directly at full frame rate with little delay, the phone charges meanwhile, and the Wi-Fi or university network does not matter. The app notices the hotspot by itself, looks for the program on that network (all addresses and ports at once, about a second) and switches to it, but never in the middle of a recording; when the cable is pulled it goes back to the earlier address. A *Find cable connection* button on the Home screen and in the settings does it by hand and says what is missing (hotspot off, computer not on the hotspot, program not running). The certificate of the program is trusted on the hotspot network like on the typed address

## v1.10.47
- **Server code split finished: `app.py` is only the assembly now (`mousekinetics/api/`)**: the last areas moved out into classes: the project and home page (`ProjectApi`), recording with the phone as a camera and the phone uploads (`RecordApi`), the video list and import (`VideosApi`), backup (`BackupApi`) and updates (`UpdateApi`). `app.py` went from 2,800 to about 120 lines and only creates the areas and connects them. Nothing changes for the user (same addresses and answers)

## v1.10.46
- **Faster video list, lighter job status and live preview (`inventory.py`, `jobs.py`, `recorder.py`)**: the video list no longer walks into the results and staging folders of a recordings or source folder (a large results tree made every list refresh slow); the job status lists the result folders of running analyses outside the job lock, so a slow disk never holds up starting or cancelling a job; and the live picture is encoded once per camera frame and shared by every viewer, without copying the frame first. Nothing else changes

## v1.10.45
- **Clearer first start (`nav.js`, `styles.css`, `index.html`, `core.js`, `project.js`, `i18n_en.js`)**: when there is no project to continue, the *Create a new project* card comes first, is highlighted and says *Start here*; with projects to continue the order stays as before. The side menu says what the Analysis step does (*Process the videos*) instead of *Batch, GPU*. The first measuring session of a new project is called *Baseline* in the English interface (it was always the Hungarian word)

## v1.10.44
- **Body tracking and OpenCV detection confirm each other (`pose_track.py`, `pose.py`)**: during pose tracking a frame is trusted when both the OpenCV mouse detector and the pose network report the mouse. A frame reported by only one of them is kept only within 0.2 s of a frame both agree on (so brief dropouts, the start and the end of a run still work); isolated one-sided stretches (a shadow, a hand or a rung taken for the mouse, a blob without a body) are removed, so poses exist only where the mouse is seen and the mouse only where there is a pose. The grace is set in time, so it does the same at any frame rate. The job log shows how many frames agreed and how many were removed. If the two trackers hardly ever agree (under 10 % of the frames) the check is skipped so a broken tracker cannot erase a run. Turn it off with the setting `pose_cross_check: false`

## v1.10.40
- **Analysis fits the computer; the marked report video can be skipped (`core/hardware.py`, `jobs.py`, `analysis.py`, Analysis page)**: ladder analyses no longer always run six videos side by side; the number is sized to the computer (about one per two processor cores and one per 3 GB of memory, 1 to 6), which is faster on a cheaper laptop where six workers fight for memory. A new switch *Make the marked report video (hot plate)* skips the annotated check video of the hot-plate analysis, which often takes half of the run time; the data are the same

## v1.10.39
- **Server code split, step 5: Statistics and Export (`app.py`, `mousekinetics/api/stats.py`, `mousekinetics/api/export.py`)**: the statistics endpoints (overview, quality check, rung profile, explorer, test run) are now the class `StatsApi`, and the export endpoints (figures, tables, ZIP bundle) the class `ExportApi`; each owns its runner. Nothing changes for the user (same addresses and answers)

## v1.10.37
- **Server code split, step 4: Analysis (`app.py`, `mousekinetics/api/analysis.py`)**: the analysis endpoints (engine and packages, the job queue, interrupted runs, results and their import) are now the class `AnalysisApi`, which also owns the job queue and the package installer; the other areas of `app.py` reach them through it. Nothing changes for the user (same addresses and answers)

## v1.10.38
- **iPhone app: nothing overlaps in the camera view, small touch animations (`ContentView.swift`, `Home.swift`)**: lying down the phone is only about 390 points high, so the status line, the quality line, the connection card, the upload card, the lens chips and the buttons were stacked over each other. Lying down, the controls and lens chips now sit in a column at the right and the information at the left; upright, long texts shrink or wrap instead of running into their neighbours. The buttons shrink a little and give a light tap when pressed, the red recording dot pulses, cards slide and fade in and out, and the lens chips, the buttons' active state and the upload bar change smoothly
- **iPhone app: very large text and long messages (`ContentView.swift`, `Home.swift`, `Overview.swift`, `Journal.swift`)**: a lost connection no longer cuts its reason off in the camera's status line (the line is short, the reason is in the card), the camera controls keep a fixed largest text size, and in the other screens very large text puts values under their names, shows one template card per row and uses a small title instead of cutting it. The red dot really pulses while filming and stands still otherwise

## v1.10.36
- **Server code split, step 3: Review (`app.py`, `mousekinetics/api/review.py`)**: the review endpoints (events and decisions, thresholds, video, pose tracking and models, AI verdicts and the local model, hot-plate beeps and endpoints) are now the class `ReviewApi`, which owns the pose runners itself. Nothing changes for the user (same addresses and answers)

## v1.10.35
- **Phone layout and English texts of the web interface (`styles.css`, `index.html`, `i18n.js`, `i18n_en.js`, `journal.py`)**: the logo in the phone's top bar is bigger and readable; the *Compute* tile on the main menu spans the full width on a phone instead of wrapping word by word; folded cards (e.g. *Data quality check*) keep their title wide and put the badges on their own line; the *Today* button beside a date looks like a button; the quick-entry block in the Journal no longer sits in a card inside a card. Texts that stayed Hungarian in the English interface are translated: the package state (*7 missing*), the main-menu progress line, the model names on Settings (*built in*), the local-access hint, the Journal's example line (a textarea's placeholder was skipped before). The Journal's quick entry also understands English words (*animal 13, 14.34 value, 20 weight*)

## v1.10.34
- **Server code split, step 2: calibration (`app.py`, `mousekinetics/api/calib.py`)**: the ladder set-up, camera view fit, drift check and lens profile endpoints are now the class `CalibApi`. The set-up helper that the analysis jobs use stays reachable from `app.py`. Nothing changes for the user (same addresses and answers)

## v1.10.32
- **iPhone app: home screen, lens switcher and recording templates (`Home.swift`, `Profiles.swift`, `CameraController.swift`, `ContentView.swift`)**: the app opens on a *Home* tab instead of the camera: connection state (with QR scan and retry), one card per recording template, the running upload and links to the overview and the journal. A template (camera settings only: lens, frame rate, sound, grid) is applied with one tap and opens the camera. Two profiles come ready: *Hotpad* (0.5x ultra wide lens, sound on) and *Ladder* (1x, sound off); they can be renamed, changed, deleted, or made from the camera's current settings. The camera has a lens switcher (0.5x, 1x, tele, front, whichever the phone has), also locked while filming. Templates stay on the phone (user profiles come separately)

## v1.10.33
- **Profiles instead of typing a name (`core/profiles.py`, `api/audit.py`, `profile.js`)**: pick who is working once (button at the bottom of the side menu, or on first start) and stop typing it. The *Who reviewed* and *Who recorded* fields are gone: the active profile fills Review, point fixes, the Hotpad end point, depth threshold and Journal entries, and goes into the Jegyzőkönyv by itself, so the name is only seen there when needed. No password. Profiles are stored on the computer (`/api/profiles`: list, add, switch, delete), so the iPhone app can later use the same list. A name set by an older version becomes a profile; deleting a profile keeps the earlier log lines
- **Sortable video list on the Analysis page (`analysis.js`, `inventory.py`)**: click a column title to sort ascending, again for descending, a third time for the original order. The animal table's own columns (group, dose, ...) are columns of the list now, so it can be sorted by them; numbers sort as numbers (2 before 10), empty values go last

## v1.10.31
- **Shorter interface texts, second pass (`index.html`, `analysis.js`, `calib.js`, `main.js`, `nav.js`, `pose.js`, `record.js`, `review.js`, `stats.js`, `telefon.js`, `updater.js`, `i18n_en.js`, iPhone app)**: another sweep over the hints, descriptions and messages in Hungarian and English (project, preparation, recording, calibration, analysis, review, statistics, journal, settings, phone page and the iPhone app's connection texts). Sentences that restated the heading or the obvious were cut to the minimum; warnings and the facts a step needs stay

## v1.10.30
- **Server code split into one class per area (`app.py`, new `mousekinetics/api/`)**: first step of taking the 2,800-line `app.py` apart. A shared `AppContext` (the open project, its lock and the small request helpers) and a base class `ApiArea` are new. The pages and phone/PWA files with the health check and network info (`PagesApi`), the preparation tools (`PrepApi`), the native file picker (`DialogApi`), the Journal (`JournalApi`) and the audit log (`AuditApi`) now live there, about 450 lines out of `app.py`. Nothing changes for the user: every address, request and answer is the same (checked against the generated API description); the remaining areas follow in the next releases

## v1.10.29
- **iPhone app: live picture follows the real network delay (`CameraController.swift`, `app.py`, `telefon.js`)**: the program now answers every live picture with a short *arrived* message. The app sends the next picture only after the previous one has really arrived on the computer (before, it only knew the phone's system had taken it over, and a VPN relay or slow Wi-Fi kept seconds of pictures in the system's queue). The measured round trip also picks the picture size (960, 640, 480 or 320 px). The browser page ignores the new message; an older program without it keeps the earlier behaviour

## v1.10.28
- **Upload progress of phone recordings (`Link.swift`, `ContentView.swift`, `Overview.swift`, `app.py`, `record.js`, `index.html`)**: a recording is sent while it is filmed, in one-second pieces, and what is left after the stop goes at once; the file appears on the computer when the last piece has arrived. The iPhone app now shows an upload card (on the Camera tab and at the top of the Overview): how much has been sent, how much still waits on the phone, a progress bar that is exact once the recording has stopped, the file name, a problem line when the computer cannot be reached, and a green *Saved on the computer* at the end. The computer's Recording page lists the recordings the phone is sending right now with a progress bar (what has arrived and what the phone still holds, and how long it has been silent). The phone reports what it still holds with every piece (`pending`)

## v1.10.27
- **iPhone app: live picture no longer falls behind (`CameraController.swift`)**: the app counted a picture as sent as soon as it was encoded, so on a slow link (a VPN relay, weak Wi-Fi) pictures piled up in the network queue and the view lagged by minutes. A picture is now sent only when the earlier ones have been confirmed, and on a slow link the picture gets smaller and rarer by itself (960, 640, 480 or 320 px) and returns to full size when the link is fast again. While a recording is filmed the live picture is at most 640 px, so the recording's upload gets the bandwidth first
- **iPhone app: the keyboard closes in the Journal (`Journal.swift`)**: a *Kész* button above the keyboard, dragging the list down, pressing *Interpret* or *Save measurement*, and a saved or understood entry all close the keyboard (the decimal pad has no return key)

## v1.10.26
- **iPhone app finds the right port by itself (`ios/MouseKineticsCamera/`)**: the program listens on two ports (plain HTTP, and HTTPS one above it), and both move up when a port is taken. With the wrong one typed, the app stopped with a security error (-1200). It now tries the typed address over HTTPS, the neighbouring ports and plain HTTP, uses the first that answers for everything, and searches again when the connection is lost. *Kapcsolat tesztelése* says which one worked, or what each of them answered

## v1.10.25
- **iPhone app: new layout and an overview page (`ios/MouseKineticsCamera/`, `app.py`)**: three tabs. *Overview* shows everything in one place and refreshes every few seconds: the connection, the running recording and the picture check, the project and the computer's camera, the latest recordings (animal, test, session, time, size, status, sound, and the problems found by the check of the uploaded video), the analyses with their state and the latest Journal entries (new endpoint `/api/phone/overview`). *Camera* has large round buttons (lock focus and light, lamp, grid, save the set-up, settings) and a clear card with a QR button while there is no connection; the settings (address, QR, connection test, frame rate, sound) are on their own sheet. *Journal* is unchanged. The camera and the connection start with the app, whichever tab is open

## v1.10.24
- **iPhone app connects over a VPN address too (`ios/MouseKineticsCamera/`)**: iOS refused the computer's self-signed certificate on addresses it does not count as local network (for example a VPN address), so the app never got through. The app now allows this, and still trusts only the computer whose address was typed or scanned. It also no longer waits for a message from the computer before it counts itself connected and starts sending the picture (the computer only answers once pictures arrive, so the two could wait for each other). The status line says why the computer cannot be reached, and a new *Kapcsolat tesztelése* button in the settings checks it on demand

## v1.10.23
- **Colours for the Telemetry, Terminal and Hybrid styles (`theme.js`, `index.html`, `styles.css`)**: under *Kiemelő szín* a row with each style's own accent colours appears while one of these styles is on (Telemetry: mint, violet, blue, green; Hybrid: mint, violet, blue, yellow; Terminal: green, amber, cyan, white). The ready-made accent colours and *Saját szín* now keep their bright dark-surface variants in these styles also when the light theme is selected, and a chosen own colour is kept when the style is switched. The base-colour palettes stay without effect in these three styles, which have fixed surfaces

## v1.10.22
- **iPhone app turns with the phone (`ios/MouseKineticsCamera/`)**: the live view, the picture sent to the computer and the recorded video now follow the phone's orientation (portrait, landscape, upside down). A recording keeps the direction it started in, so its size does not change in the middle; if the phone is turned during a recording, the next one takes the new direction

## v1.10.21
- **iPhone app journal: decimals starting with zero (`ios/MouseKineticsCamera/Sources/Journal.swift`)**: a dictated or previous value such as 10,05 was shown as 105 and could be saved that way. Only the trailing ",0" of whole numbers is removed now

## v1.10.20
- **iPhone app: Journal, name and icon (`ios/MouseKineticsCamera/`)**: the app is now called *MouseKinetics Studio* and has the program's icon. A new *Journal* tab enters measurements (body weight and any other measure the Journal page has set up) from the phone: choose the animal or say a line with the keyboard's microphone key (the same understanding as the Journal page's quick entry), type the values, and the previous value and the warnings (outside the normal range, large change) show under each field; *Save measurement* writes into the project's Journal on the computer. The sound setting reads *Sound in the video: only hot plate / always / never* (also on the browser page), with a note that the hot plate latency is measured from the beep. The camera starts once, not again when returning from the Journal tab

## v1.10.19
- **Three new interface styles: Telemetry, Terminal, Hybrid (`styles.css`, `index.html`, `theme.js`, `nav.js`, `main.js`, `project.js`, `i18n_en.js`)**: selectable under Settings, next to the four existing ones (the choice is kept per computer, as before). *Telemetry* is a dark, card-based look with a calm Catppuccin-style palette and a 264 px step list. *Terminal* is phosphor green on black, all monospace, with sharp panel lines, a tree-shaped step list (`├─ 1 projekt [ok]`), a shell-style top path and a status bar at the bottom. *Hybrid* keeps the Telemetry frame and adds a top bar with the path and a terminal-like data layer (monospace values, `ok` / `--` step tags, accent stripe on the current step). All three are dark whatever light/dark setting is chosen, use their own default accent while the standard teal accent is selected (a picked accent colour still wins), and change the layout only on screens at least 861 px wide, like the other styles. The GPU box in the top bar shows the real compute device and appears only when a GPU (CUDA or Metal) is present; no utilisation numbers are drawn because the program does not measure them. Pages, labels and functions are unchanged

## v1.10.18
- **iPhone app for the phone camera, first version (`ios/MouseKineticsCamera/`)**: a small native app (SwiftUI, built with Xcode and free personal signing, see its README) that does what the browser page does and what Safari does not allow: locking focus, exposure and white balance, the lamp, 30, 60 or 120 frames per second and raw sound. It uses the same connection as the page, so the program is unchanged: live picture, the picture check, the saved set-up with tilt, and recordings sent in one-second pieces while they are filmed. The computer's address is read from the QR code of the *Phone camera* section. Not yet tested on a phone; the Xcode project is generated from `project.yml` and is not stored in the repository

## v1.10.17
- **Phone camera: sound, picture check, grid and tilt, installable page (`telefon.js`, `telefon.html`, `telefon.webmanifest`, `sw.js`, `recorder.py`, `app.py`)**: the phone films with sound (setting *Hang*: on for hot plate recordings by default, always, or off; the sound is raw, without echo cancelling or noise reduction, so the steady beep survives) and warns on screen when a hot plate recording is made without it. The computer's image check (sharpness, light, camera shake) is now shown on the phone too, with a short summary of the problems when a recording ends. *Save the current set-up* stores the picture and the phone's tilt and orientation; afterwards a deviation of more than 1.5° or another orientation is shown at the top, and the computer warns when the picture moved against the saved one. A 3 x 3 grid with a centre cross can be switched on. *Lock focus and light* fixes focus, exposure and white balance where the browser allows it (Android Chrome); iPhone Safari offers no such control, which the page says instead of showing a dead button; a lamp button appears where the phone has one. The page can be added to the home screen as its own full-screen app and opens even when the computer is unreachable for a moment
- **Check of every phone video right after the upload (`preflight.py`, `app.py`, `record.js`)**: the saved file is read for a missing sound track (hot plate), a frame rate below what was asked for, variable frame rate, and a dark, burnt-out or unsharp film; the result is listed under *Phone camera* on the Recording page and in the audit log. With automatic analysis on, the analysis of a phone video is queued by itself, as for videos from a camera connected to the computer
- **Parallel analyses (`jobs.py`, `app.py`, `analysis.js`, `index.html`)**: *Analyses running at once* (1 to 4, default 1) lets several sessions or tests run together; jobs writing into the same result folder still run one after another, and the sound-only beep analysis has a lane of its own next to the engine jobs. The setting is kept per computer

## v1.10.16
- **Quick analysis of one video without a project (`project.py`, `app.py`, `analysis.js`, `nav.js`, `core.js`, `main.js`, `index.html`, `styles.css`, `i18n_en.js`)**: the home page has a new *Quick analysis* card, and the Analysis step opens even when no project exists. The program silently makes a hidden folder for the video (in `MouseKinetics/Gyors elemzések`), takes the video's own name as the animal, selects the imported video and leaves nothing to set up: pick the test, press *Start analysis*, and the results appear on the page. Quick folders are not listed as projects and are not backed up. When videos of more than one animal are added, a note offers to keep them as a project (just a name is needed, `/api/quick/promote`); *Not now* dismisses it and nothing is forced

## v1.10.15
- **Skeletons while content loads (`core.js`, `nav.js`, `journal.js`, `stats.js`, `prep.js`, `styles.css`)**: what is still loading from the server now shows grey placeholder bars instead of an empty space or an old value: the numbers on the home page, the home matrix, the journal day table, the backup list, and on the Statistics page the summary tiles, the data check, the rung profile summary and the overview table. New helpers `showBlockSkeleton`/`clearBlockSkeleton` (blocks) and `markLoading`/`unmarkLoading` (single values) sit beside the existing table skeleton, which now also copes with tables whose header is built later. Motion is switched off with the reduced-motion setting

## v1.10.14
- **Shorter interface texts (`index.html`, `analysis.js`, `pose.js`, `record.js`, `review.js`, `i18n_en.js`)**: about fifty hints and descriptions that explained more than needed were shortened in Hungarian and English (project start, backup, ID cards, phone camera, calibration, analysis, review, statistics, journal, settings). Warnings and the facts a step needs are kept; repeated explanations and obvious restatements of the heading were removed

## v1.10.13
- **Quick entry with dictation on the Journal page (`journal.py`, `app.py`, `journal.js`, `index.html`, `styles.css`, `i18n_en.js`)**: a new *Quick entry* card for entering one animal's measurements from a phone. A line said with the keyboard's microphone key (or typed), e.g. "13-as állat, 14,34 érték, 20 tömeg", is understood by the new `/api/journal/parse` (number before or after its name, comma or spoken decimal point, animal ids with letters, a second line can add a missing value) and fills a form with the animal and one large field per quantity, with the usual previous-value and change warnings. Nothing is saved until *Save measurement* is pressed; what was not understood is listed. The phone's own speech recognition is used, so it works on iPhone and Android without extra permissions

## v1.10.12
- **Camera-only phone page, recording sent while it is filmed (`telefon.html`, `telefon.js`, `app.py`, `record.js`, `index.html`, `styles.css`, `i18n_en.js`)**: the Recording page has a new *Phone camera* section with a QR code. Scanning it opens a page that is only the camera: full-screen picture, one status line (connected, recording, how much was sent) and a small settings menu for the picture width and the video quality. The camera and the connection start by themselves, the screen stays awake and the connection is rebuilt after a Wi-Fi gap. A button next to the QR code makes the phone the program's camera. While the phone films a recording it sends the video to the computer in one-second pieces and keeps only the pieces not yet confirmed, so the phone needs hardly any free storage, and a recording survives a dead battery or a lost connection up to that point; pieces are numbered, so a repeated or missing piece is detected. The old remote-control view keeps its own buttons

## v1.10.11
- **Phone films the recording itself at its full frame rate (`recorder.py`, `app.py`, `record.js`)**: with the phone browser as the camera, a recording started on the computer (ID card or button) is no longer built from the Wi-Fi picture. The computer sends a start command, the phone records the video with its own camera at the frame rate it really delivers (60 fps where the browser gives it) and uploads the file into the same session folder with the computer's file name when the recording stops. The Wi-Fi picture stays the live view for ID-card recognition and the image check. In the recordings table the entry notes that the file appears after the upload; automatic analysis does not start for these recordings

## v1.10.10
- **Faster phone camera feed (`record.js`, `recorder.py`, `app.py`, `index.html`, `i18n_en.js`)**: the phone encoded its JPEG frames one after the other, which capped the picture at about 20 frames per second. It now encodes up to three at once, numbers the frames (a frame that finishes late is skipped instead of shown after a newer one), sends 960 px wide frames by default (a selector offers 640, 1280 and 1920 px) and shows under the live view how many frames per second it sends and how long encoding takes, so a remaining limit can be told apart (phone, Wi-Fi or computer)

## v1.10.9
- **Phone browser as the program's camera (`recorder.py`, `app.py`, `record.js`, `index.html`, `i18n_en.js`)**: the live camera of the phone's browser can now send its picture to the computer (a tick box, on by default, under the live view). On the Recording page *Find cameras* then lists *Phone (browser)*; choosing it makes the phone the camera of the whole page, so the live view, ID-card start, the image check, live analysis and automatic recording work with it like with any other camera. The phone sends up to 1280 px wide JPEG frames, the recording is saved at the frame rate actually received, and the existing frame-rate check warns when it differs from the file's. The phone's own *Start recording* button (uploads the phone's video file) is unchanged. New dependency `websockets`

## v1.10.8
- **Live phone camera in the browser, experimental (`tlscert.py`, `launcher.py`, `app.py`, `record.js`, `index.html`)**: with phone access (Wi-Fi) on, the program also opens an HTTPS port (the HTTP port + 1) with its own self-signed certificate, because a phone browser only gives the camera to HTTPS pages. Open that address on the phone (accept the browser's warning once), switch the Recording page to remote mode and turn the live camera on: the page asks the phone for 1080p at 60 fps, shows the frame rate it really got (and says when it is below 55), records in the browser and uploads the video to the chosen animal, test and session. Browsers may deliver less than 60 fps; the Camera-app button remains the sure way. New dependency `cryptography`; `.webm` videos are accepted for import

## v1.10.7
- **Interface microanimations, round 3 (`styles.css`, `core.js`, `analysis.js`, `review.js`, `journal.js`, `i18n_en.js`)**: checkboxes draw their check in with a small spring (and show a dash when only some rows are selected); when an analysis finishes or fails, a short message appears in the corner with a button that jumps to Analysis; the video, review and audit tables show grey placeholder rows with a soft sheen while they load, then the rows fade in one after the other; the state text of a running step in the side rail (analysis running, recording) shimmers; folded sections open softly when clicked; "Next" buttons and external links nudge their arrow on hover. Only transform, opacity and filter move, apart from the shimmering text's background, and reduced-motion settings turn all of it off

## v1.10.6
- **Phone camera recording at 60 fps (`index.html`, `record.js`, `styles.css`, `i18n_en.js`)**: the iPhone as a live camera on macOS (Continuity Camera) is limited to 30 fps by the system, which the program cannot change. The remote-control view of the Recording page now has a *Record with the phone camera* button: it opens the phone's own Camera app (whose frame rate you set on the phone, e.g. 1080p HD at 60 fps), and the finished video is uploaded straight into the project for the chosen animal, test and session. The frame-rate hint on the live view points to it

## v1.10.5
- **Interface microanimations, round 2 (`styles.css`, `core.js`, `analysis.js`, `stats.js`, `record.js`, `review.js`, `journal.js`, `main.js`, `i18n_en.js`)**: the Statistics tab underline slides to the chosen tab and the panel fades in; analysis jobs get a smooth progress bar with a soft sheen while running, a drawn check when a job finishes and one short shake when it fails; new jobs and new rows of the recording history appear with a brief highlight that survives the regular re-render; dialogs rise in over a fading backdrop, and the AI-check upload question is an in-app dialog instead of the browser's; copy buttons turn into "Copied ✓" for a moment; the video drop zone grows under a dragged file and settles when it is dropped. Only transform, opacity and filter move, and reduced-motion settings turn all of it off

## v1.10.4
- **Simpler Statistics page (`index.html`, `stats.js`, `styles.css`, `i18n_en.js`)**: the page that grew to about 3,700 px is split into four tabs. *Overview* opens first: the data check collapsed to one line with its counters (it opens by itself only on an error), three summary tiles (groups and animals, the compared sessions, how many measures really changed) and the change table, which by default lists only the measures that changed or are significant (a tick box and a note show the rest; test and view settings sit under *More options*). *Chart* holds the chart builder and the rung heat map, *Setup* the one-time session and column choices with the run button, and *Results and report* the p-value table, figures and PDF link. Clicking a table row opens the chart for that measure, and a finished run opens the results by itself. The tabs work with the arrow keys

## v1.10.3
- **Frame-rate check of every recording (`recorder.py`)**: when a recording is saved, the frames actually captured per second are compared with the frame rate written into the video file; a difference of more than 2 % (which makes every time read from the video run fast or slow, e.g. hot plate latencies) is shown in the recording's image-quality column (`felvetelek.csv`, history), and `fps_file` / `fps_real` go into the audit log
- **Tests (`tests/`)**: new tests for the rung heatmap, the results import and the chart builder

## v1.10.2
- **Local classifier and hybrid check for ladder events (`local_model.py`, `ai_verdict.py`, `app.py`, `review.js`)**: a small offline model (ridge logistic regression in numpy, no extra package) learns from the events the person has confirmed or rejected, using the body-position track around each event (paw depth, paw confidence, missing paw share, event type, position in the run). *Train local model* in Review says how many decisions of each kind are still missing (at least 20 real and 20 rejected) and, once trained, reports its cross-validated accuracy on its confident answers; it is switched on only when these are right at least 90 % of the time. The AI check then works as a hybrid: the clear open events are decided locally (no frames leave the machine), only the unclear ones go to the vision model, and what is still uncertain stays for the person. Local verdicts are suggestions too and are shown as "Local: …" chips

## v1.10.1
- **Engine MouseAnalyzer v1.6.13 (`engine/`)**: the ladder fault table (`*_letra_hibak.csv`, moving-camera and calibrated static ladder) carries a confidence column (`Megbizhatosag`, 0–1) from the engine: how clearly each fault meets its detection criteria (dip depth, paw colour, position along the body). It is a ranking for the review, not a calibrated probability
- **Review (`review.py`, `review.js`)**: the engine's confidence is read and shown as "conf. N %" next to the event (the studio's pose-based estimate is used only when the engine gives none); the `B` key (least certain open event) now works for engine-confident ladder events too

## v1.10.0
- **AI check of every detected slip (`ai_verdict.py`, `app.py`, `review.py`, `review.js`, `pose.js`)**: in Review, *AI check of the open events* sends a strip of five frames around each open ladder event (±0.4 s, cropped to the mouse) to the configured AI vision model (OpenAI, Claude, Gemini or a local server) and gets back CONFIRM / REJECT / UNSURE with a confidence and a one-line note, shown as a chip next to the event. It is only a suggestion: a person's decision is never overwritten. *Accept the sure suggestions* records the verdicts above 75 % as decisions for the open events (undoable); the verdicts are kept in `atnezes_ai.json` and the agreement with the person's own decisions is counted separately. Frames leave the machine only after an explicit confirmation (a local server needs none); no file names, animal IDs or sessions are sent

## v1.9.0
- **Interface polish after a UI-glossary review (`styles.css`, `compare.js`, `i18n_en.js`)**: the engine summary on Analysis no longer wraps into the box below; empty Journal cells look like input fields; the phone top bar drops the home icon that duplicated the Home tab; long stat tiles wrap instead of being cut off; the "Before–After" button explains why it is inactive; the "Back" and "Home" buttons read as secondary buttons

## v1.8.20
- **Resume an interrupted analysis (`resume.py`, `jobs.py`, `app.py`, `analysis.js`)**: a running job leaves a marker in its results folder, removed when it finishes; after a crash, a power cut or closing the app, the Analysis page offers to continue with only the videos still missing (the newest result folder is redone, as it may have been cut off)
- **Confidence for ladder events (`event_confidence.py`, `review.py`, `review.js`)**: the ladder engine reports none, so the studio derives one from the body-position track: the mean confidence of the paw points around the event (not found = 0, corrected by hand = 1, bridged across a gap = its low bridge value); it shows as "conf. N %" next to the event and makes the `B` key (least certain open event) work for the ladder too, once the body position is computed
- **English interface (`i18n_en.js`)**: translations for the new texts

## v1.8.19
- **Keyboard use (`index.html`, `styles.css`, `main.js`)**: a "skip to content" link, a visible focus frame on every button and link, and page switching without the mouse: `G` then `H` / `1`–`7` / `N` / `E` / `J` / `S` (shown in the sidebar tooltips; not active in Review or while typing)
- **Review on phones and tablets (`styles.css`)**: the player controls form a tidy two-column grid with 44 px targets, the speed buttons span the full width, and the Confirm / Reject buttons are large enough for a finger; the keyboard-shortcut button is hidden where there is no keyboard
- **Re-analysis comparison (`rerun_diff.py`, `jobs.py`)**: when a session is analysed again, the job log lists per animal how many events appeared or vanished compared with the earlier results, and the analysis record keeps the list; so an engine update or changed settings never alters results unnoticed
- **English interface (`i18n_en.js`)**: translations for the new texts

## v1.8.18
- **Next step on the home screen (`app.py`, `nav.js`, `index.html`, `styles.css`)**: a highlighted card works out from the project's state what to do next (enter animals, record, analyse, review, run the statistics, export) and takes you there with one button
- **Sidebar (`styles.css`, `nav.js`, `main.js`)**: a soft fade at the bottom shows when more steps are scrolled out of view; on lower windows the spacing is tighter so more of the list fits
- **Empty states with an action (`index.html`)**: lists without data (videos, review, home matrix, animal table, journal) offer a button to the step that fills them
- **Package install on the Statistics page (`stats.js`, `core.js`, `export.js`)**: missing packages can be installed right there with the same one-click install as in Export; the shared code lives in one function
- **Agreement between reviewers (`agreement.py`, `review.py`, `app.py`, `review.js`)**: when another person saves an animal's review, the earlier reviewer's decisions are kept; a new card in Review shows Cohen's kappa, the percentage of agreement and the events they judged differently
- **Effect sizes and test choice in the statistics (`explorer.py`, `stats.js`)**: group comparisons give Hedges' g, paired changes Cohen's dz (both with 95 % CI) and three or more groups eta squared; the chart note says why the parametric or the rank-based test was used (Shapiro-Wilk p)
- **Analysis progress and notification (`jobs.py`, `analysis.js`)**: a running job shows a progress bar with the videos finished and an estimated time left; when a long analysis ends while the tab is in the background, the title gets a mark and, if allowed, a desktop notification appears
- **Least certain event first in Review (`review.js`)**: `B` jumps to the undecided event with the lowest confidence (events that carry one, currently the hot plate ones)
- **Project check on the home screen (`integrity.py`, `app.py`, `nav.js`)**: unreadable project or review files, video folders that are gone and empty result folders are listed with what to do; nothing is repaired silently
- **Export bundle (`export.py`, `app.py`, `index.html`)**: one ZIP with every export file, the methods paragraph (Hungarian and English) and the log, for archiving or submission
- **English interface (`i18n_en.js`)**: translations for the new texts

## v1.8.17
- **Camera-motion compensation (`calibrate.py`, `calib_link.py`, `ladder_calibrated.py`, `kinematics.py`, `pose.js`)**: the ladder markers are followed through every calibrated video; if the camera moved during the recording (by more than 2 mm at the ladder), the moment of the move is found to 0.1 s and each still piece gets its own homography. Fault positions, the body path and the body-position (pose) measures are converted with the homography of the moment they were seen, instead of one for the whole video. The start and goal gates the engine times the runs with still come from one homography
- **Lens distortion correction (`lens.py`, `calibrate.py`, `calib_link.py`, `ladder_calibrated.py`, `kinematics.py`, `pose.js`, Calibration page)**: an optional one-time measurement per camera and resolution from a short video of a printed ChArUco board (*Download board (PDF)* → *Measure the lens*). With a profile, every marker corner and tracked point is straightened before the millimetre conversion, and the rungs drawn on the calibration frame follow the bent picture. The profile is stored in `kalibracio/lencse/profilok.json` and used for every video of the same resolution; the calibration facts show whether it was applied
- **Pose fine-tuning validated on held-out frames (`pose_train.py`, `train_pose_cli.py`, `pose.js`)**: when there are enough corrected frames, every fifth video (or, from a single video, the last fifth of the frames) is kept out of training; the new model is compared with the one in use on those frames and adopted only if its mean error is not larger. The result and the error in px are shown next to the custom model
- **Reliability score per recording in Review (`quality.py`, `review.py`, `review.js`)**: a 0–100 score with its reasons (no marker calibration, calibration error, frames where the mouse was not found, share of only estimated paw points); hovering shows the reasons, and *Order → Least reliable first* lists the doubtful recordings first
- **Paw-depth threshold suggested from the review decisions (`thresholds.py`, `kinematics.py`, `app.py`, Review page)**: from the confirmed / added paw faults and the rejected flags, the threshold that separates them best (largest sensitivity + specificity) is suggested per unit (mm or px), with the sensitivity and specificity of the current and the suggested threshold. *Apply suggestion* stores it for the project (`atnezes_kuszob.json`, logged in the audit log) and the suspect paw dips are flagged with it from then on; *Default threshold* goes back to 5 mm / 12 px
- **English interface (`i18n_en.js`)**: translations for the new texts
- **Project page without an open project (`index.html`, `styles.css`, `nav.js`)**: the suggested projects no longer stick out of the card past its right edge; they fill the card's full width as a grid under the open form, long names and paths wrap inside their card, and each has a clear *Open* button
- **Backup copies are no longer suggested as projects (`project.py`)**: folders of the automatic backup (`MouseKinetics mentés`, marked by `_mentes.json`) are skipped, so the same project is not listed twice and the backup is not opened by mistake as the working copy

## v1.8.16
- **Subtle microanimations for feedback (`styles.css`, `static/js/*`)**: buttons and cards respond to presses and hover, status lines confirm success with a drawn check and errors with one short shake, changed home counters and finished steps are highlighted, state buttons fade to their new label; only transform / opacity animate, and `prefers-reduced-motion` turns every animation off
- **Interface code split into per-page scripts (`static/js/`)**: the former single `app.js` is now one script per page with the same behaviour, which makes later changes safer
- **README**: module overview brought up to date with the current features
- **Fix: after an update the browser could mix new and old UI files (`app.py`)**: the page now loads its stylesheet and scripts with the version in the URL and every UI file is revalidated (`Cache-Control: no-cache`), so panels no longer slide over each other and new settings such as the layout skins take effect right after an update
- **Layout fixes (`styles.css`, `index.html`)**: the *Clinical* skin's top bar wraps the steps onto their own row instead of hiding them behind an invisible scrollbar; the API key field in Settings is styled like the other fields; spacing under *Find cameras* in Recording; the note under the Statistics data table sits below the table instead of inside its border; page headers with an opened guide keep their buttons beside the title
- **Animal table import fixes (`animals.py`)**: rows with more cells than the header no longer crash the import; the delimiter is chosen from the header row, so notes with commas keep a `;` table intact; a BOM or blank lines above the header are tolerated
- **Correct "analysed" status per trial (`inventory.py`)**: a second trial's results (`Egyed_<ID>_p2_…`) no longer mark the first trial as analysed; result folders are listed once per scan instead of once per video
- **Analysis queue robustness (`jobs.py`)**: a job queued at the moment the worker finished no longer waits forever; an unexpected error ends the job with a message instead of leaving the queue busy (which blocked updates and package installs); stopping a job while it is staged or looking for calibrations starts no engine process; every job keeps the engine chosen when it was queued
- **Package checks cached and refreshed after installs (`app.py`, `engine.py`)**: the Statistics/Export pages no longer start a Python process on every visit; the cache is dropped after every install run, so a finished install is seen at once; Statistics now also checks `matplotlib`
- **Audit log (`audit.py`)**: repeated saves replace only the last line instead of rewriting the whole log; labels and summaries for result import and hot plate endpoint/beep entries
- **Safe writes (`fsutil.py`)**: project settings, video identifications and review decisions are written via a temporary file and a rename
- **Recorder robustness (`recorder.py`)**: an error while starting a card-triggered recording, in an image check or in the live AI preview no longer stops card watching silently
- **Updater (`updater.py`)**: the downloaded installer is checked against the release asset's SHA-256 digest when GitHub provides one
- **API errors (`app.py`)**: pose endpoints answer 400 instead of 500 for a folder outside the project; a preview that cannot start FFmpeg reports an error instead of staying "running"; restoring a backup clears the recording selection
- **Post-hoc pairwise p-values corrected (`explorer.py`)**: with three or more groups the pairwise comparisons in the instant comparison now carry a Holm-adjusted `p_adj`, and their significance stars follow it (the raw `p_value` is kept)
- **English interface (`i18n_en.js`)**: 42 missing translations, including the mixed "New project létrehozása" on the home screen

## v1.8.15
- **Blind review mode (`review.py`, `audit.py`, `app.py`, `index.html`, `app.js`)**: a *Blind review* switch in Review hides the animal IDs and sessions, lists the recordings under random codes in random order, disables the Before–After comparison, and stores `blind: true` in `atnezes.json` and the audit log; the methods paragraph (HU / EN) states that the review was blind
- **Undo and paw-specific manual events in Review (`app.js`, `index.html`)**: `Ctrl/⌘+Z` undoes the last decision, type change, added or deleted event (per animal, up to 100 steps); `F` / `H` add a missed forepaw / hindpaw fault at the current time (ladder), next to `S` for a generic one
- **Frame stepping at the recording's own frame rate (`review.py`, `app.js`)**: `,` / `.` step by one real frame (the video's fps is sent with the review data) instead of assuming 60 fps when no pose data was computed
- **More accurate and honest marker calibration (`calibrate.py`, `calib_link.py`, `app.py`, `app.js`)**:
  - The fit uses the per-corner median of 15 consecutive frames (7 per probe point in the analysis), so detection noise averages out and a hand or the mouse briefly covering a marker does not matter
  - New held-out check: every marker lying between the others along the ladder is predicted from the others alone; its error (*Check error*) shows how well the calibration works away from the fitted points, and is saved with the calibration
- **Methods paragraph mentions variable-frame-rate recordings (`audit.py`)** analysed from a constant-frame-rate copy
- **Fix: the pose model training status in Review did not load (`app.js`)** because of a wrong variable name

## v1.8.14
- **Variable frame rate (VFR) recordings are analysed on an exact time base (`frame_timing.py`, `jobs.py`, `app.py`, `index.html`, `app.js`)**:
  - Before an analysis every recording's frame timestamps are read with FFmpeg (stream copy, no decoding) and compared with the `frame index / fps` time the engines use
  - When the two drift apart by more than one frame (typical for phone cameras), the analysis runs on a constant-frame-rate H.264 copy at the video's own rate, kept in the session's staging folder (`_bemenet/.cfr`) and reused while the original is unchanged; the original file is never touched
  - Event times, hot plate latencies and the pose overlay therefore stay on the real time of the recording; the recordings found VFR are listed in the audit log, and the check can be turned off in the Analysis step (*Correct variable frame rate*)
- **Frame-rate independent kinematics (`kinematics.py`, `pose_track.py`)**:
  - Suspect paw dips need a duration (30 ms) instead of a number of frames; stance detection, the pose-based speed and the hot plate turning rate are computed on a common 60 Hz time grid
  - Pose post-processing bridges gaps and smooths over a fixed time (83 ms) instead of a fixed number of frames
  - Recordings made at 30, 60 or 120 fps now give comparable stride length, cadence, speed and dip counts
- **Keypoint reliability in the kinematics (`kinematics.py`)**: points that were only interpolated across a short tracking gap are still drawn on the paw-depth curve, but can no longer create a suspect dip, set the maximum paw depth or mark a stance; points corrected by hand always count as seen

## v1.8.13
- **Review pose visibility toggle, smaller dots, and mouse contour silhouette (`pose_track.py`, `pose.py`, `index.html`, `app.js`)**:
  - Added a quick `Pose: On / Off` (`P` shortcut) toggle button directly in the Review player bar
  - Reduced default pose dot & skeleton sizes (`Small` / `Medium` / `Large` selector) so underlying paw/rung details remain clear
  - Added faint mouse body outline contours in the 2D reconstruction (`#chkPoseOutline`), backed by real MouseAnalyzer segmentation contours saved in `testhelyzet_kontur.json` with smooth anatomical keypoint-envelope fallback
- **Instant all-data comparison, change/delta p-values, and Interactive Chart Builder (`explorer.py`, `app.py`, `index.html`, `styles.css`, `app.js`)**:
  - Added `/api/stats/explore` and `/api/stats/explore.csv` aggregating Ladder, Hot plate, Pose kinematics, and Journal measurements with Baseline→Compare changes ($\Delta$, %), within-group paired `p`-values, between-group `p`-values, and between-group $\Delta$ `p`-values + BH `q_FDR`
  - Added an interactive SVG Chart Builder in Statistics supporting Box-plot, Bar chart, Line time-course, Before–After paired lines, Change ($\Delta$), and Correlation Scatter plots with significance brackets and SVG/PNG download

## v1.8.12
- **Hot plate audio-beep latency measurement (`hotpad_beep.py`, `jobs.py`, `app.py`, `app.js`)**: New `hotpad-hang` batch analysis mode and interactive Review beep scanner (`POST /api/review/hotpad/beeps`, `PUT /api/review/hotpad/beeps/apply`) using FFmpeg mono PCM extraction + NumPy STFT narrowband tone detection to pair Start/Stop instrument beeps, play back clips to verify by ear, and write standard `Hotpad_Osszesito.csv` results
- **Operator-chosen Hot plate trial endpoint in Review (`hotpad_beep.py`, `review.py`, `app.py`, `app.js`)**: Let researchers choose the exact anomaly (or custom video timestamp / Cutoff) that marks discomfort and ends a Hot plate trial (`PUT /api/review/hotpad/endpoint`), immediately updating `atnezes.json`, per-subject summaries, and session `Hotpad_Osszesito.csv` for Statistics & Export
- **Refined layout styles & independent color customization (`styles.css`, `index.html`, `app.js`)**: Decoupled structural layouts (`studio`, `clinical`, `lab`, `soft`) from 5 independent surface palettes (`graphite`, `slate`, `forest`, `warm`, `midnight`) and 8 accent color presets plus a custom hex color picker
- **Phone Wi-Fi QR code fix (`app.py`, `app.js`)**: Fixed `/api/network/qr.svg` (`segno.save(..., kind="svg", omitsize=True)`) so the LAN access QR renders properly on the web Settings page and refreshes when opening the network panel

## v1.8.11
- **Layout-changing UI styles (`styles.css`, `index.html`)**: Each visual theme preset now adapts the desktop structure as well — *Modern Studio* (classic left sidebar), *Profi Orvosi* (horizontal top navigation bar + multi-column forms), *Labor / Műszer* (compact 192 px high-density workbench with tabular metrics), and *Lágy / Klasszikus* (floating rounded sidebar + airy centered layout) — with wireframe previews in Settings
- **Collapsible secondary & import panels (`index.html`, `app.js`)**: Clean fold-cards (`details.fold-card` / `sub-fold`) collapse secondary/advanced sections (Results import, Backup, Engine setup, Video drop/sources, Filename builder, Manual start, Batch pose, Pre-stats audit, and Settings sections) while auto-opening when attention is needed
- **Pre-export OriginPro configurator (`index.html`, `app.js`, `export.py`, `run_export.py`)**: Prompts before OriginPro export to choose chart-ready table layouts (`line_err`, `bar_err`, `box_jitter`, `before_after`, `raw_wide`), summary/error metric (`SEM`, `SD`, `IQR`), statistical test (`auto`, `parametric`, `nonparametric`, `none`), descriptive/inferential summary CSVs (with BH `q_FDR` and significance stars), and an automated `origin_grafikonok.ogs` LabTalk script
- **Rung Error Heatmap & Forepaw/Hindpaw breakdown (`rung_profile.py`, `app.py`, `app.js`, `run_export.py`)**: Per-rung fault density heatmap (`Letrafok_ID`), top hotspot rungs, stacked forepaw/hindpaw/general-paw percentage breakdown in Statistics, and OriginPro-ready CSV export
- **High-accuracy pose tracking mode (`pose_track.py`, `pose.py`, `app.js`)**: Optional toggle for 512 px RoI-zoom, horizontal-flip TTA averaging, pure-AI keypoint output without silhouette heuristics, and per-keypoint spike & anatomical outlier filtering

## v1.8.10
- **Pose-overlay frame & timestamp sync fix (`pose_track.py`, `app.js`)**: Eliminated skeleton lag behind the mouse when using "Runs only" (`chkPoseRunsOnly`) or keyframe-seeked H.264/HEVC/MTS videos by introducing a frame-exact `_SequentialVideoReader` (`grab()`/`read()` from frame 0 with monotonic PTS fallback), matching overlays by nearest `Ido_mp` timestamp (`poseFrameIndexFor`), and syncing playback redraws via `requestVideoFrameCallback` (`meta.mediaTime`)

## v1.8.9
- Fix `ReferenceError: renderResults is not defined` after importing existing MouseAnalyzer results on the Analysis page (`app.js`)

## v1.8.8
- **MouseAnalyzer pre-analyzed results import (`import_results.py`, `/api/analysis/import-results*`, `#secImportResults`)**: Import existing `Egyed_*_eredmenyek` / `Egyed_*_hotpad` output folders directly into any session (matching animals, normalizing `Egyed_ID` in CSVs, linking source videos for playback, rebuilding `Hotpad_Osszesito.csv`, and optionally adding missing animals to `allatok.csv`)
- **App-grade UI & 4 selectable UI themes (`studio`, `clinical`, `lab`, `soft`)**: Unified elevated section cards across all pages and added a visual style preset selector in Settings alongside Light/Dark mode
- **Review event type switching (`review.py`, `app.js`)**: Reclassify any detected or manually added event in Review (e.g. `FOREPAW`, `HINDPAW`, `SLIP`, `DEEP`, `NOSE`, `REARING`, `LICKING`, `JUMP`) via an inline dropdown saved in `atnezes.json`
- **Custom Pose Model browser & discovery (`pose.py`, `/api/pose/models`, `#secPoseModels`)**: Select any local Ultralytics YOLO-pose (`.pt`) file for Ladder or Hot plate via native file picker, place models in `~/.mousekinetics/models`, or pick from auto-discovered `.pt` models (while flagging non-YOLO SLEAP `.ckpt` folders clearly)
- **macOS 60 fps AVFoundation fix & 30 fps hint (`recorder.py`, `app.js`)**: Avoids forcing MJPG pixel format on macOS AVFoundation and retries `1280×720` before `30 fps` fallback, plus explains hardware/Continuity Camera 30 fps limits clearly in Recording

## v1.8.7
- **Automatic phone Install prompt (`#pwaInstallBanner`, `#dlgPwaGuide`)**: Detects mobile phones & tablets (iOS & Android) when running in a mobile browser and offers a dismissible top **Install** banner (uses 1-tap native `beforeinstallprompt` when available, or opens an OS-tailored step-by-step "Add to Home Screen" guide over local Wi-Fi HTTP)

## v1.8.6
- **Windows camera crash fix (`recorder.py`, `app.py`, `launcher.py`)**: Prevented native OpenCV crashes (`Failed to fetch` + app exit) during camera discovery and preview by removing mid-stream `CAP_PROP_FOURCC`/FPS mutations during discovery, isolating Windows enumeration in a hidden child process (`CREATE_NO_WINDOW`), opening Windows cameras with `CAP_DSHOW` first and automatic 30 fps fallback, enforcing single-thread `VideoCapture` open/read/release affinity inside `CameraSource`, preferring `mp4v` writer on Windows, and writing native crash traces to `~/.mousekinetics/crash.log` via `faulthandler`

## v1.8.5
- **Windows in-app updater fix (`updater.py`, `launcher.py`)**: Eliminated repeated `find <PID>` CMD console popup windows during self-update on Windows by replacing the `DETACHED_PROCESS` + `timeout` `.cmd` loop with a hidden PowerShell updater script (`CREATE_NO_WINDOW` + `SW_HIDE`, bounded wait with `Stop-Process` fallback) and shortening Uvicorn's graceful shutdown timeout

## v1.8.4
- **Before–After Split-screen comparison (`#secCompare`)**: Side-by-side synchronized video & pose comparison in Review across two sessions (auto-matched per animal+test or free pick), with 1st-run alignment toggle, synchronized scrub bar & speed controls, dual paw-depth curves, and Before→After delta summary
- **Pre-Stats Data Quality Check (`GET /api/stats/quality-check`, `#secStatQC`)**: Automatic pre-flight audit in Statistics checking missing group assignments, incomplete measurement cells / unanalyzed videos, unreviewed events & zero-run recordings, camera calibration drift/RMS, Tukey fault & run-duration outliers, and flagged journal values with 1-click navigation
- **Synchronized Phone Remote Control view (`#recRemoteDeck`)**: Thumb-friendly remote recording view synced two-way with the desktop browser (`/api/record/selection` & live camera/timer/quality/AI polling), including Prev/Next animal stepper, big Start/Stop button, quick toggles, and optional Wake Lock
- **PWA install support (`manifest.webmanifest`, `sw.js`)**: Add MouseKinetics Studio to a phone or desktop Home Screen (`Add to Home Screen`) as a standalone full-screen web app
- **Sidebar footer cleanup**: Kept only essential project/system facts + a single clean Settings button in the left sidebar footer

## v1.8.3
- **ArUco marker PDF layout & copy (`aruco_sheet.py`)**: Prevented text overflow on small markers and calibration rows using fitted font sizes, multi-row bottom grid, and shorter, clearer instructions
- **Smaller default ID QR cards (`qr_cards.py`)**: New default compact size (`60×42 mm`, 18 cards per A4 sheet) with an optional large (`92×62 mm`, 8 per sheet) size selector on the Preparation page

## v1.8.2
- **Phone / Wi-Fi (LAN) access toggle (`launcher.py`)**: One-click switch in the desktop window (remembered across restarts) to expose the web UI on the local network (`0.0.0.0`), complete with copyable Wi-Fi URL and scannable QR code
- **Dedicated Settings page (`#page-beallitasok`)**: Centralized page in the sidebar & Main Menu for AI Vision providers/API keys, Appearance & Language, Phone/Wi-Fi QR & URL, and Updates
- **Desktop & mobile polish**: Fixed the mobile drawer `×` close button accidentally showing next to the sidebar logo on desktop viewports, and added the wide MouseKinetics logo to the sticky mobile header bar

## v1.8.1
- **Built-in in-app updater (`updater.py`)**: Background & manual check for newer GitHub releases right from the sidebar and Main Menu (`Check for updates`), streaming download with live progress bar, and one-click install + relaunch (`MouseKinetics Studio.app` / `.dmg` on macOS and silent Inno Setup `.exe` upgrade on Windows)
- **Responsive mobile app UI & sidebar scroll**: Sticky mobile header bar, slide-over navigation drawer + bottom quick-tab bar for phones (`≤ 860px`), fixed sidebar footer with independently scrollable navigation menu above it, and custom-styled scrollbars across dark and light themes

## v1.8.0
- **Live AI preview overlay (`live_analyzer.py`)**: Real-time lightweight pose estimation, spine angle, and acute paw-dip counter during camera recording (preview only, raw video untouched), with 60 fps default recording and MJPG 120 fps support when supported by the camera
- **Main Menu dashboard (`#page-home`) & Measurement Progress Matrix**: Overview hub with step completion rings and an interactive Animal × Session × Test checklist (jump straight to recording, analysis, or review)
- **Automatic Project Discovery**: Suggests recent projects and recognizes existing or uninitialized MouseKinetics folders on the computer for one-click opening or adoption
- **Drag & Drop Video Import**: Drop or select external video files directly on the Analysis page with automatic filename, QR ID card, and loose token animal/test/session matching
- **Faster Review Navigation**: Jump to next unreviewed event (`U`), cycle pose suspect points (`[` / `]`), switch subjects (`Shift+←` / `Shift+→`), `2×` playback speed & `1–4` hotkeys, always-on `,`/`.` frame stepping, live save badge, and `?` shortcuts dialog
- **Redesigned Desktop Launcher**: HiDPI scaling, cross-platform native typography, clickable status URL, live compute badge, and EN/HU interface toggle

## v1.7.1
- Fix `pose_ai.sdk_installed()` raising `ModuleNotFoundError` when the optional `google-genai` package is not installed
- Guard `log()` output in `run_export.py` and `run_stats.py` against `UnicodeEncodeError` on Windows `cp1252` consoles

## v1.7.0
- Paw-depth curve (`cnvDepth`) and clickable suspect foot-fault chips in Átnézés / Review with one-click jump and event creation
- Moving-camera 2D mm pose reconstruction (`testhelyzet_mm.json`) aligned per segment to `*_ladder_registration.json` and `START`/`CEL`/`HIBA` anchors
- Sequential batch pose estimation across visible subjects with cancellation and fast `--intervals` ("Runs only") mode
- Optional multi-provider **AI vision** frame review (OpenAI, Anthropic, Google Gemini, and OpenAI-compatible servers including key-optional local Ollama / LM Studio) and project-local active-learning YOLO-pose fine-tuning (`tanitas/<kind>/best.pt`)
- Pose-based biomechanical kinematics integrated into Review, Excel/OriginPro/Figures export (`Póz kinematika` sheet + `poz_*` outputs), and mixed-model statistics
- English (`en`) set as default language (with optional Hungarian UI switch) and strictly English burned-in text on canvases, exported figures, and printable PDFs

## v1.6.0
- Deeper MouseAnalyzer engine integration for frame-by-frame body position (`pose_track.py`), keeping the bundled `mousekinetics/engine/` untouched:
  - Fixed-camera ladder (`static`): uses `MouseTracker` adaptive calibration, elastic rung tracking, Kalman prediction, experimenter-occlusion filtering, biological skin chromaticity and anatomical silhouette fitting, combined with per-frame Stage-2 RoI Zoom (`imgsz=320`) and wide-ROI horizontal tiling
  - Moving-camera ladder (`moving`): uses `moving_camera_engine` automatic deinterlacing, dynamic ladder line estimator, chromatic/glove rejection and anatomical fallback, refined with Stage-2 RoI Zoom
  - Hot plate (`hotpad`): 8-keypoint top-view pose tracking via `hotpad_engine` and `hotpad_pose_ai.pt` with mouse-centered crops and full-plate fallback
- Temporal post-processing across all modes: isolated single-frame spike/teleport rejection, short-gap (≤ 5 frames) linear bridging and gentle Savitzky–Golay smoothing
- Átnézés: body position overlay, pixel-precise hand correction and 2D reconstruction enabled for hot plate recordings as well, with active pose engine shown in the status line and updated English translations

## v1.5.0
- English interface: "Magyar / English" switch in the sidebar (remembered in the browser). Every page, message and server error is shown in English; the methods paragraph starts in the chosen language
- The translations live in `mousekinetics/static/i18n_en.js` (Hungarian original → English); file names, folder names, column names of the result files and the PDF cards stay Hungarian, so projects stay compatible between the two

## v1.4.0
- Átnézés: body position of the mouse in every frame — nine points (nose, head, shoulder, fore paw, mid-back, hip, hind paw, tail base, tail tip) found by the bundled pose model, drawn on the video ("Testhelyzet számítása", runs in the background; the frame is cut to the engine's ladder region first)
- Correction by hand, to the pixel: drag a point (a magnifier shows the pixels around it), place a missing point, step frame by frame with , and . ; corrections are stored apart from the model's output (`testhelyzet_javitas.json`) and can be undone
- Reconstruction under the video: the mouse on the ladder at the current moment with the last second of its paws; in mm with the real rungs, start and goal when the video is calibrated, in pixels otherwise; faults appear at their rung as they happen. "A futás teljes útja" draws the whole run (paw tracks and body outlines); "Kép mentése" saves it as PNG
- The ladder strip uses the real rung positions of calibrated videos

## v1.3.0
- The analysis uses the marker calibration: for every fixed-camera ladder video the start and goal lines and the scale come from the video's own ArUco markers through the ladder model (previously guessed gates and an assumed 60 cm between them)
- A video whose markers are not seen well uses a calibration saved on the Kalibráció page (same session first, same frame size, only if the camera did not move)
- Every fault gets its rung and its position along the ladder in mm (`egyed_<id>_letra_hibak.csv`, shown in Átnézés); the body's path in px and mm (`egyed_<id>_palya.csv`); the calibration used is kept next to the results and in the project log
- Videos without any calibration are analysed as before; one job runs the calibrated and the uncalibrated videos in two passes
- The engine itself is unchanged: the calibrated pass is the studio's own script built on it

## v1.2.0
- Automatic backup of the open project (Projekt page, "Biztonsági mentés"); setting it up is optional: by default it goes to `Documents/MouseKinetics mentés/<code>_<name>/`, any other folder (another drive, a synced cloud folder) can be chosen
- Updated a few seconds after every change, every minute while a project is open and every 15 seconds during an analysis, so each video's results are backed up soon after the video is done; only new or changed files are copied
- Nothing is deleted from the backup; a file overwritten after it had settled keeps its earlier copy under `_korabbi/<date>/`
- Raw recordings only when asked ("A nyers felvételeket is"); staging folders are never copied
- "Mentés most" button, last backup time in the sidebar, and restore: a backup is copied into a new empty folder and opened there (the original folder is not touched)

## v1.1.0
- Animal life status in the animal table: Él / Elhullott / Kivéve, with the date from which the animal is out and the reason (new optional columns `Allapot`, `Allapot_datum`, `Allapot_ok`; `Bevetel_datum` for an animal that joined later)
- Felvétel: a dead or removed animal's card starts no recording (a warning says why; manual start still works); a card for an animal not in the table is recorded anyway and the page offers to add the animal with its group
- Napló: on days after an animal's death (or before it joined) its cells are greyed out; values already entered stay
- ID cards for a whole session leave out animals that are not in the experiment on that day; the Elemzés list warns about such videos
- Statisztika lists the animals that were not in the whole experiment; the project log records new animals and status changes

## v1.0.1
- Windows: file paths in the export list use forward slashes

## v1.0.0
- Installers: `MouseKinetics-Studio-<version>-macOS.dmg` (Apple silicon) and `MouseKinetics-Studio-<version>-Windows-Setup.exe`, built by GitHub Actions for every release and attached to it
- Both bring their own Python with the studio and its base packages; no Terminal, no separate Python installation. The analysis packages (PyTorch etc.) are installed with the one-click install in the Elemzés step
- macOS: a real app with its own camera permission prompt; Windows: per-user install without administrator rights, Start menu and desktop shortcut
- Starting the studio a second time opens the one already running instead of a second copy
- `pyproject.toml`: the studio can also be installed with `pip install .` (`pip install .[elemzes]` with the analysis packages)

## v0.11.0
- New page Export (under "Nyilvántartás"), everything into the project's `export/` folder and downloadable from the page:
  - Excel workbook: animals, ladder runs, ladder animal means per session, hot plate, review, journal, statistics and the project log on separate sheets, as numbers, with filters and frozen headers
  - OriginPro tables: one CSV per measure, animals in rows, sessions in columns, Long Name / Units / Comments header lines
  - figures for publication: group mean ± SEM over the sessions with every animal as a faint line; single (85 mm) or double column (180 mm), font size, SVG / PDF / PNG 300 dpi
- Ladder counts follow the review (can be switched off); several trials of an animal are joined
- `openpyxl` added to the analysis packages (one-click install in the Elemzés step)

## v0.10.0
- Felvétel: live image checks in preview and while recording — sharpness (also a sudden drop), exposure (too dark / burnt out), camera shake, frame rate actually delivered, set-up compared with a reference view (taken when card watching starts or with "Ez a jó beállítás", so a bumped camera is noticed), and the project's ArUco markers when it uses them
- "Mozgó (követő) kamera" setting: the camera's movement is not a fault and only a really unsharp picture is flagged
- Every recording gets its image problems (share of time, e.g. "Életlen kép 35%") in the recordings table, in `felvetelek.csv` (new column `Kep_minoseg`; older logs keep their columns) and in the project log

## v0.9.0
- New page Jegyzőkönyv: every recording, calibration, analysis (start and end), review, statistics run and journal entry with time, person, studio and engine version and settings (`jegyzokonyv.jsonl`; repeated saves of the same item within 10 minutes update one entry)
- Videos identified by a fingerprint (size + SHA-256 of the first and last 4 MB)
- Machine-readable records next to the results: `_jegyzokonyv_<time>.json` per analysis run, `statisztika/jegyzokonyv.json` with the package versions used
- Methods paragraph (Hungarian / English) written from what the log shows was done; CSV download of the log
- The person's name for the log can be set once per computer

## v0.8.0
- New page Napló (own entry in the side bar, under "Nyilvántartás"): regular measurements per animal, e.g. weekly body weight
- Measuring day as a quick-entry table (Enter down, arrows anywhere, autosave), the previous value under every cell, warning outside the normal range or at a large change
- Quantities with unit, normal range and change limit; time series chart (animals thin, group means thick); download as a wide CSV
- Statisztika: a journal quantity as covariate (value closest to each session's date), with a figure of its relation to the change of the measures
- Files: `naplo_mennyisegek.json`, `naplo.csv` (one row per date, animal and quantity)
- Reloading the page keeps the open project

## v0.7.0
- New step Statisztika with the bundled statistics module: per-session overview (animals with ladder / hot-plate results, events still unchecked), choice of sessions and of the animal-table columns to compare (groups or a numeric trend), colours and panels of the figures
- The review counts: rejected slips are taken off, added ones counted as paw slips (can be switched off)
- Several trials of an animal are joined, runs numbered on; any animal ID works (IDs the module would not recognise get a temporary number and are written back)
- Results: tests with p and FDR q (significant rows highlighted), figures, PDF report, tables and the blinded validation sheet in `statisztika/`; settings kept in `statisztika_beallitas.json`

## v0.6.0
- The analysis engine is part of the studio: MouseAnalyzer's ladder and hot-plate analyses, models and statistics module are bundled in `mousekinetics/engine`, file for file the released version (`tools/sync_engine.py` refreshes it); no separate MouseAnalyzer download
- The Elemzés step checks the Python packages the analyses need and installs the missing ones with one click (`requirements-elemzes.txt`), with a visible log
- Another MouseAnalyzer folder can still be used, as an advanced option, and switched back to the bundled engine
- CI: newer GitHub actions, time limit and cancelled duplicate runs

## v0.5.0
- New step Átnézés: every analysed animal with the events the engine found (ladder slips per run, hot-plate behaviours) and how many are still unchecked
- Video player with event list, timeline of runs and events, playback speed, jump to the next / previous event (plays it with 1.5 s around it)
- Confirm or reject each event (J / N), add missed ones at the current time (S); decisions saved automatically next to the results (`atnezes.json`)
- `atnezes_osszesito.csv` per session: engine count, confirmed, rejected, added and final count per animal and run, for the statistics
- Ladder strip with the slip positions where the engine gives them (moving camera); browser preview (H.264) made once for formats the browser cannot play (e.g. .MTS)

## v0.4.0
- New step Elemzés: batch analysis with the MouseAnalyzer engine on the computer's GPU (ladder with a static or a moving camera, hot plate)
- Video list from the Felvétel step and any added folders; animal, test, session and trial from the file name, or from the ID card at the start of the recording (read once, remembered in `elemzes.json`)
- Filters, selection, state of every video (not yet analysed / analysed / unknown animal)
- Jobs per test and session, run one after the other, with live log, elapsed time and stop button; results in `eredmenyek/<test>/<session>/`
- The engine folder is set once per computer (`~/.mousekinetics/settings.json`); calibration is not needed for the analysis

## v0.3.2
- Felvétel: camera search shows a picture of every camera; clicking one opens its live preview
- ID-card search starts only when the assistant starts it ("Kártyafigyelés indítása") and can be stopped again; preview alone never records

## v0.3.1
- Recording: clearer message when the camera cannot be opened (camera permission); steadier synthetic camera in the tests

## v0.3.0
- New step Felvétel: live view from a connected camera (webcam, USB camera, iPhone as camera on macOS), resolution and frame-rate choice
- Recording starts when an ID card of the project is shown; the file is named from the card and the trial number counts up (`p1`, `p2`, …)
- Stops when the same card is shown again, on the stop button or at a maximum length; another animal's card closes the recording and starts the next one; cards of other projects are ignored with a warning
- Manual start without a card (animal, test, session); recordings go to `felvetelek/<session>/`, with a `felvetelek.csv` log
- Kalibráció is marked optional: recordings without markers are analysed from the ladder's rungs, as before

## v0.2.0
- Kalibráció: ladder model per project (default or imported `ladder_model.json`), marker layout table (ID, x, y in mm), marker size and dictionary
- Video loading with resolution / fps / duration and ID-card QR detection in the first 10 s
- ArUco-based calibration on any frame: image → ladder-plane homography (RANSAC over all marker corners), accuracy in mm, rungs of the ladder model drawn back onto the frame
- Camera-movement check across the recording; calibrations saved to the project's `kalibracio/` folder
- Native folder / file pickers (Finder on macOS) for projects, ladder models and videos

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
