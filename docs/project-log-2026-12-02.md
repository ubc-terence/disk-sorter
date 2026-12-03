# Project log — 2 December 2026

First full day on the real conveyor. The sorter went from **3.8 fps with nothing sorted** to **30 fps, classifying every puck that crossed after the belt locked**, at up to about 730 mm/s. Everything below is merged into `main` and pushed. The gates and the ESP32 are **not tested yet**.

## Where things stood this morning

- The launcher and set-gate work from 1 December was on `main`. Duplicate circles and background hits were fixed the evening before.
- Open problems:
  - The text shadow on the video window didn't line up with the text.
  - The computer froze briefly when a disk came into view (seen with the iPhone camera).
- **147** tests passed.

## Changes merged today

| Commit | What changed |
|---|---|
| `b012ccc` (merge of `0d07cfe`) | Overlay text: the shadow is drawn as eight 1 px copies instead of one thick stroke, which OpenCV 5 widened |
| `edbe94e` / `6dd35e7` | **Stall logger**: a frame over 0.5 s prints `stall at …` with the time in each step. **Windows support**: ports listed through pyserial, `Disk Sorter.bat`, Preview opens snapshots on each platform, `config.toml` rewritten as UTF-8 |
| `5bb9317` / `2dfa7a1` | **Belt region** (`[detection] region`). **Edge thresholds** for the rig (`param1 = 60`, `param2 = 20`). **Freeze fix**: a frame with more than 5% edges is skipped and the status shows `VIEW BLOCKED OR TOO BUSY` |
| `d0425f9` | Flowcharts: belt region, blocked view, stall log, Windows launcher |
| `37ecf8f` / `6dfa027` | **30 fps** (colour report vectorised). **Fewer false relearns.** `channel = "both"`. **Tracking fast disks** at the belt's speed. Flowcharts and README updated |

Tests: 147 → **182**, all passing. Every bug fix has a test that failed first.

### Settings changed in `config.toml` (rig-specific)

| Key | Was | Now | Why |
|---|---|---|---|
| `[detection] region` | (whole frame) | `[315, 0, 985, 720]` | Ignore the wiring comb and rails beside the belt |
| `param1` / `param2` | 100 / 30 | 60 / 20 | Blue was invisible to brightness edges in the lower half |
| `channel` | `"gray"` | `"both"` | Blue and purple are as bright as the green belt; glare turns yellow white |

The test that keeps `config.toml` in step with the code's defaults lets these three differ, because they're tuned to this rig. Set `region` again if the camera moves.

### Behaviour changed in code (all setups)

- **Detection:**
  - Frames with more than 5% edges aren't searched.
  - Circles closer than 1.5 radii are one disk (two fits on one blurred disk).
  - `channel = "both"` searches brightness and colour and merges them.
- **Belt learning:**
  - Once colours are taught, only taught-colour disks count.
  - A disk must be seen at least 5 times.
  - On a settled belt, disks moving backwards are ignored.
  - The size agreement tolerance went from 10% to 15%.
- **Tracking:**
  - A disk too young to have its own speed, or lost for a moment, is predicted at the belt's speed, for up to 0.4 s (was 0.2 s).
  - On a moving belt, a detection behind a lost disk's last position never takes over its track.
- **Speed:** the colour report on the calibration overlay is computed in one batch.

## What happened, in order

### 1. Freeze: simulated tests (morning)

- I built a simulated 30 fps camera with disks moving at 0.1–30 km/h, with motion blur and an optional cluttered background. I ran it through the sorter, then through the real launcher and sorter windows.
- **No freeze reproduced.** The worst frame was 0.6 s (cluttered background, 1920×1080).
- A plain belt took 10–14 ms per frame, and a cluttered one 50–77 ms.
- **Correction I made the same day:** I first reported that detection held up to 10 km/h. That was wrong. Above about 4 km/h the disks moved further per frame than their spacing, so the tracker linked different disks and those counts were invalid.

### 2. Windows support and stall logger

- Added at your request after I reviewed the code for Windows compatibility. Not yet run on a Windows PC.

### 3. First look at the rig (lab run 1)

The camera was the EMEET (camera 0) at 1280×720, looking down on a green belt with pucks moving up the image.

| Measured | Value |
|---|---|
| Frame rate | **3.8 fps** |
| Processing per frame | 212 ms, of which the circle search was 225 ms on replay |
| Candidate circles per frame | 119, almost all on the wiring comb and side rails |
| Pucks sorted in 100 s | **0**, and the belt never settled |

- **The clutter beside the belt caused the slowdown.** Searching only the belt strip cut the time to **3 ms**.
- The Mac was also on battery with Low Power Mode on.
- The taught samples were mixed up (spread within a class about 40, gaps between classes 2–6), so they were cleared and taught again.
- Yellow is overexposed in the upper half of the view. The lighting can't be changed and macOS refuses the camera's exposure controls, so yellow is taught as the camera sees it at the classify line.

### 4. Belt region, then teaching (lab run 2)

- With the region set: **29.8 fps, 2.5 ms per frame**, and the belt locked at 270°.
- **Blue was never taught:** both blue pucks were first detected after the classify line.
  - Lowering the edge thresholds to 60/20 raised blue detection near the line from 0–17% to 100% of frames.
  - I checked this against pucks located by colour in the recording.

### 5. Long run (lab run 3, 19 minutes)

- **Mixed test: 28 of 28 pucks** were labelled with the colour they measured as (distances 0.2–2.7, limit 20).
  - These are the sorter's own labels checked against measured colour. You were asked to note the dispensing order, but it was never compared.
- **The freeze was caught by the stall logger:** one frame took 5.65 s, while a knitted sleeve filled the view. That frame had 80,000 edge pixels, against about 1,300 for a clear belt, and the circle search slows down much faster than the edge count grows.
  - Fix: skip frames with more than 5% edges.
  - Replaying 28,800 recorded frames, only that frame was skipped, and the slowest frame became 0.47 s.
  - Whether this was also the iPhone freeze isn't confirmed.
- **7 false relearns.** Fingers were read as disks moving the wrong way, and blue measures about 10% larger than yellow and purple (32 px against 29).
- Merged and pushed (`5bb9317`), then the flowcharts (`d0425f9`).

### 6. Frame rate stuck at 15 fps

- The camera can't exceed **30 fps** at any size; I tried down to 640×360.
- With the calibration overlay on, a frame took about 34 ms against a 33 ms budget, so every frame missed the next one and the rate halved to 15 fps.
  - The cause was the colour report: it compared every pair of samples, taking **13 ms** with 125 samples, and grew as more were taught.
  - Vectorised, it takes **0.16 ms**.
  - macOS window handling costs about 11 ms per frame and can't be avoided.
- **You confirmed 30 fps** on the rig.

### 7. False relearns

- Replaying run 3's learning: learning only from taught colours plus a 15% size tolerance cut relearns from **7 to 2**, and sorted pucks rose from 169 to 178.
- The 2 left were pucks pushed sideways or backwards by hand.

### 8. Only yellow sorted at higher speed (lab run 4)

- At about 230–300 mm/s, blue and purple were often first detected past the classify line, because their brightness edges blur away against the green belt.
- Fix: `channel = "both"`. In the fast section, sorted pucks rose from **25 to 51** (yellow 19 → 19, purple 3 → 17, blue 3 → 15).
- Cost: detection went from 5.3 to 10.4 ms per frame, still within 30 fps.

### 9. Lost and swapped tracks (lab run 5, about 370–550 mm/s)

- **Lost tracks:** blurred disks dropped out for up to 8 frames. A disk could need 0.3 s of history before having its own speed, but it crosses the view in about 0.5 s. So a disk that came back after the line became a new, unclassified track.
- **Swapped tracks:** with disks close together, a young track grabbed the disk behind it, which mixed colours.
- Fixes:
  - predict young and lost disks at the belt's speed;
  - never match behind a lost disk on a moving belt;
  - treat fits closer than 1.5 radii as one disk.
- Replay: classified pucks rose from **45 to 129**, of which about 18 were double counts. Colour mismatches fell from 5 to 1.

### 10. Speed check (lab run 6, up to about 730 mm/s)

- **After the belt locked, every disk that crossed the line was classified:**
  - yellow 36/36, purple 28/28, blue 24/24;
  - one of each was missed in the first 12 s, while the belt was still learning.
- You reported that purple fails first at higher speed. Live, purple was found in 51% of fast frames.
- The recordings were compressed (MJPEG), so they couldn't show why.

### 11. Purple, on raw video (lab run 8)

- I recorded lossless video (HuffYUV). Replaying it reproduced the live detections exactly, in 590 of 590 sampled frames.
- **Detection wasn't purple's problem:** five detection variants all found purple in 92–96% of frames.
- Purple's misses came from two false relearns:
  - **28.7 s:** two blurred purples, seen only 2–3 times each, measured too large (radius 33–35 against 28).
  - **70.4 s:** a column of yellow pucks moved backwards, outvoted the learned direction, and stopped sorting for about 30 s until a manual reset.
- Fixes: a disk must be seen at least 5 times to teach the belt, and backward motion is ignored on a settled belt.
- Replay: relearning time fell from **30 s to 0**, and classified pucks rose from 87 to 105.
  - All remaining misses fall in three windows: the initial learning, the backward-moving column, and the relearn after the manual reset.
- Merged and pushed (`37ecf8f` / `6dfa027`).

### 12. README, launcher and double-counted yellow (end of day)

- **README** brought up to date:
  - Python 3.14 from python.org (Tk 9 for the launcher on macOS 26) and the test count;
  - how detection, tracking and learning now work;
  - the belt region as a setup step, and teach-on-crossing as the better way on the rig;
  - the 30 fps camera ceiling, which replaces the wrong "lower the resolution" advice;
  - the layout, which now lists the launcher, docs and the start files.
- **Launcher:**
  - Lines worth noticing are shown in red: stalls, warnings, gate conflicts, board errors and the watchdog, and refused set-gates.
  - The log keeps the newest 2,000 lines.
  - The log font is Tk's own fixed-width font instead of the Mac-only Menlo.
- **Double-counted fast yellow (open item 2 below):**
  - When a track reaches the classify line and another track has stayed within 1.85 radii of it, as a median over at least 2 shared frames, and that other track is already classified, the new track is the same disk. It is skipped: no second sort and no gate request.
  - Two real disks can't be closer than 2 radii. The run 5 doubles were 1.56–1.74 radii apart.
  - Tested on injected detections: a second circle 1.6 r behind in every frame, or every other frame, is sorted once, and touching disks 2 r apart are still sorted twice.
  - **Not yet checked on the rig**, because the recordings were deleted. At higher speeds the two circles may be more than 1.85 r apart, and then it would still double count.
- Tests: 182 → **202**.

## Verified, and how

| Claim | Evidence |
|---|---|
| 30 fps on the rig | You confirmed it live |
| Region, edge settings, freeze fix | Live run 3, plus a replay of 28,800 frames |
| `both`, belt-speed tracking, learning fixes | Replays of recorded runs 4, 5, 6 and 8 through the real code |
| No regressions | 182 tests pass on the merged `main` |

The rough count of pucks crossing in run 5 came from my own colour segmentation of the video, not from your notes, so treat it as approximate.

## Open items

1. **Gates and ESP32 not tested.** The board wasn't connected all day. The gate positions are still the defaults (40 and 90 mm); set them with **Set gate N here** once the board is on.
2. **Fast yellow pucks are sometimes counted twice.** A first fix (step 12) handles the doubles seen in run 5 but needs checking on the rig.
   - A blurred yellow becomes a capsule about 1.75 diameters long, with a circle fitted at each end, about 55 px apart.
   - Touching disks are 68 px apart, so a distance rule can't safely separate the two cases.
   - Both halves have the same colour and position, so they should open the same gate. The main harm is a high count, though a double read as the wrong colour could cause a gate conflict.
   - Possible fix: check whether the space between the two circles is puck or belt.
3. **Backward-moving column at 70 s in run 8:** was it a belt reversal or a jam? Still unanswered. A jam would matter for the gates.
4. **Camera turned more than 90°** is no longer detected automatically. Press **Relearn belt** after such a move.
5. **Speed ceiling.**
   - The camera is capped at 30 fps, and macOS won't let the code shorten its exposure.
   - The tracker can follow up to about 90 px per frame. Tested up to about 1,750 px/s (about 58 px per frame).
   - Above that is untested, and purple will likely fail first, being found in the fewest frames.
6. **The iPhone freeze** isn't confirmed to be the same as the sleeve freeze. The stall logger will name the step if it happens again.
7. **Windows** support hasn't been run on a Windows PC.
8. **The README setup** still says Python 3.11. The launcher needs Tk 9 on macOS 26, which the python.org Python 3.14 provides.

## Data handling

- **Recordings:** every lab recording (runs 1–8, about 9 GB in total) and every still taken from them was deleted after analysis. Only short analysis scripts remain, in Claude's temporary folder.
- **Samples:** the taught colour samples (`samples.json`, not in git) hold 51 yellow, 50 purple and 24 blue, after the wrong ones were undone in run 3. Copies from before clearing and from mid-run 3 are in the same temporary folder.
