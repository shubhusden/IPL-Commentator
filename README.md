# Third Mic · Vikram

**A hands-free, voice-first IPL commentary assistant that answers verified ball-by-ball and historical questions in milliseconds—no screen required.**

**[Try the live demo](https://third-mic-ipl.vercel.app/)** · **[GitHub repository](https://github.com/shubhusden/IPL-Commentator)** · No sign-in or API key required for browser voice/text mode.

**Team El Bicho** · Subham Sai ([@shubhusden](https://github.com/shubhusden)) · [MIT code license](LICENSE) · Data from [cricsheet.org](https://cricsheet.org/) ([ODC-By 1.0](https://opendatacommons.org/licenses/by/1-0/))

![Vikram voice-first interface answering an LSG vs MI historical runs question](docs/vikram-voice.png)

---

## Problem & Target User

**Target user:** Live sports commentator working between deliveries with seconds to spare and zero tolerance for dead air or unverified numbers.

**Problem:** Traditional cricket dashboards, scorecards, and spreadsheets force commentators to click, filter, and read mid-broadcast—and generic AI chatbots hallucinate player stats or leak future match results.

**Solution:** **Third Mic** pairs a deterministic **Polars** query engine over real Cricsheet IPL data (`2008–2026`) with **Vikram**, a voice-first assistant that wakes by ear, navigates straight to any match's last two overs, computes verified pre-match or full-archive stats in tens of milliseconds, and speaks back concise, source-backed lines.

---

## Format & Snowball Twist: "No Screens Allowed"

- **Brief Format:** *Voice assistant* — the user talks to it and it talks back.
- **Snowball Twist:** *No screens allowed* — *"Think voice-first. The user never looks at a display."*

Instead of patching a mic button onto a dashboard, the twist reshaped the product design from the ground up:

1. **Voice-first default route (`#vikram`):** Opening `/` lands straight on **Vikram**, not a scoreboard or search table. The 3-page visual desk lives behind **`Open visual desk (optional)`** for post-broadcast checks or accessibility.
2. **Eyes-free wake, navigation & replay loop:** Use a headset in desktop Chrome, press **Space** (or tap the orb / **Enable Mic**), and say **`"Hello Vikram"`** → *"Hi there! Which match should I take you to?"* → **`"Take me to GT versus KKR 2023"`** (or `"CSK vs KKR 2018"`) → Vikram reads matching dates/cities with zero spoilers → pick a date → opens the chase at the **last two overs**. Step through with **`"Go to over 19 point 1"`**, **`"next ball"`**, **`"previous ball"`**, **`"this partnership"`**, **`"matchup"`**, **`"auto cues on/off"`**, **`"score"`**, **`"repeat"`**, **`"sources"`**, **`"switch to archive"`**, **`"back to replay"`**, **`"stop"`** (or **Escape**), **`"go to sleep"`**, or **`"microphone off"`** (or **Space** to release the mic).
3. **Audio feedback & echo safety:** Web Audio earcons confirm wake/step events without needing to look at the screen. Recognition pauses automatically while Vikram speaks to avoid self-triggering, resumes afterward, accepts fuzzy wake words (`vicram`/`bikram`/`wikram`), and handles spaced spoken acronyms (`"L S G"`, `"M I"`, `"C S K"`).
4. **Zero-key resilience + opt-in cloud STT:** Works out of the box in **Google Chrome** and **Microsoft Edge** via Web Speech API (`SpeechRecognition` + `speechSynthesis`, `en-IN` preference) with a live RMS mic meter and a start watchdog (**Space** retries if recognition fails). When `ELEVENLABS_API_KEY` is configured in `.env`, press **F8** to opt into **ElevenLabs Scribe STT** (`POST /speech/transcribe`) and hear **ElevenLabs Flash v2.5 PCM TTS** (`POST /speech/audio`).
5. **Two explicit spoken modes:** **Replay mode** enforces strict `date < match.date` with zero future leakage (and tells you aloud if you ask `"in IPL history"` inside a replay). **Full Archive mode** unlocks all `2008–2026` totals via voice (`"switch to archive"`) or the toggle pill.

---

## Key Features

- **16-category Cricsheet IPL intelligence (`stats/intelligence.py`):**
  - **Extended batting, bowling & fielding:** runs, average, SR, HS, 30+/50+/100+, ducks, not-outs, boundary %, dot %, maidens, 4-fers, 5-fers, best figures, catches (incl. caught & bowled), stumpings, run-outs, debut/teams/seasons.
  - **Player comparisons & compound summaries:** `"Who has the better IPL strike rate, AB de Villiers or Glenn Maxwell?"`, `"How has Rohit Sharma historically performed against Lucknow Super Giants, and what's his batting average and strike rate against them?"`
  - **Batter vs bowler matchups & sequences:** runs/balls/SR/dismissals/phase splits, nemesis bowler (`"Which bowler has dismissed Dhoni the most?"`), top batter vs bowler, and consecutive-sixes streak checks (`"Has Virat Kohli ever hit three consecutive sixes against Bumrah?"`).
  - **Franchise records & cross-match H2H:** W/L/T/NR, win %, titles, runner-ups, playoffs, 200+/250+ totals, canonical franchise renames (`RCB`, `DC`, `PBKS`, `RPS`), head-to-head leaders, most runs/wickets/sixes, best bowling, highest total/chase (e.g. `LSG vs MI`, `CSK vs KKR`, `CSK vs MI`).
  - **Venue deep profiles:** average 1st-innings & powerplay scores, 200+ chases won, bat-first vs chase win %, toss advantage, top batters/bowlers at each canonical venue.
  - **Season summaries, points tables & match recalls:** champions, Orange/Purple Cap statistical leaders, league standings with NRR (incl. ties/NR), and full historical final recalls (`"Tell me about the 2016 IPL final"`).
  - **Partnerships, over records & pressure stats:** opening/Nth-wicket stands, career pairs, fastest 50/100, most expensive over, finals, playoffs, Super Overs (`innings >= 3`), 20th over, 200+ chases, `RRR >= 12`.
  - **Automatic matchup context & Playing XI briefing:** `"Any interesting statistics about this matchup?"` and `GET /replay/briefing` combine active striker-vs-bowler H2H, team/venue splits, and approaching milestones strictly before the match date.
  - **Honest Cricsheet data-gap guards:** explicitly declines fields absent from Cricsheet (DOB, nationality, batting/bowling style, captaincy, umpires, boundary dimensions, pitch reports, dew, official Emerging/Fair Play/MVP awards) rather than guessing.
- **Anti-spoiler replay engine (`stats/replay.py`, `stats/engine.py`):** hides `winner`, `result`, `player_of_match`, and future balls until the chase completes; rotates opaque `snapshotId` on every transition; discards stale requests; rejects extra fields (`sql`, `cutoffDate`, `outcome`) with HTTP `422`.
- **Optional 3-page visual replay desk:** Welcome → Match Search (1,192 eligible standard chases) → Replay Desk showing the rolling **last 2 overs**, ball-by-ball `Prev`/`Next`, expandable source match IDs, scorecard, and pre-match `Team History` synced with Vikram.

![Optional Third Mic visual replay desk showing KKR needing 28 off 5 with sourced chase evidence](docs/replay-desk.png)

---

## Tech Stack

- **Backend & data:** Python 3.13+ · [FastAPI](https://fastapi.tiangolo.com/) · [Polars](https://pola.rs/) · Uvicorn · Pydantic v2 · `itsdangerous` (per-tab signed replay isolation) · `httpx` · `python-dotenv`
- **Voice & frontend:** Vanilla HTML5 / CSS3 / ES Modules (zero build step, zero `node_modules`) · Web Speech API (`SpeechRecognition` / `speechSynthesis`) · Web Audio API (earcons & RMS mic level meter)
- **Optional cloud voice:** ElevenLabs (ElevenAgents WebSocket, Scribe `scribe_v1` STT, Flash v2.5 `pcm_24000` TTS — server-side only)
- **Testing & hosting:** `pytest` (40 automated tests incl. 100-question raw-CSV evaluation suite) · Vercel FastAPI runtime (`app.py`, `vercel.json`)

---

## Repository Structure

```text
app.py                      # Vercel FastAPI entry point (extracts staged data/ipl.zip)
vercel.json                 # Vercel deployment config (bom1 region)
requirements.txt            # Pinned Python dependencies
.env.example                # Empty env template (copy to ignored .env if using ElevenLabs)
.gitignore                  # Blocks .env, CSVs, ZIPs, recordings, .venv, node_modules
LICENSE                     # MIT license for repository code
stats/
  loader.py                 # Cricsheet CSV ingest, canonical venues/cities, chase snapshots
  names.py                  # Player, team, franchise rename, and venue alias resolution
  replay.py                 # Zero-leakage ReplaySession cursor, snapshot rotation & context
  queries.py                # Core chase_history, chase_winners, prior_finish & closing_line
  console.py                # Match catalog, visible-only scorecard & team head-to-head
  engine.py                 # Unified Polars StructuredQuery engine (replay vs archive)
  parser.py                 # Shared deterministic NL parser for text and voice transcripts
  intelligence.py           # 16-category Cricsheet records, profiles, venues, seasons & briefing
  vikram.py                 # Eyes-free Vikram state machine (wake, search, date select, modes)
  api.py                    # FastAPI routes (/voice/turn, /stats/query, /replay/*, /speech/*)
  tests/                    # 40 pytest checks (unit, API, 100-Q eval, voice-first, intelligence)
speech/
  service.py                # Server-side ElevenLabs calls (signed URL, greet, TTS, Scribe STT)
web/
  index.html                # Vikram voice-first default stage + optional 3-page visual desk
  vikram.js                 # Hands-free wake loop, Space/Esc/F8 controls, meter & Scribe/TTS
  voice.js                  # Optional visual desk ElevenAgents client & X-Replay-State fetch
  desk.js                   # Optional 3-page desk router, scoreboard, search & team history
  desk.css                  # Responsive dark stadium theme (desktop & mobile)
  capture.js                # 16 kHz PCM AudioWorklet for optional ElevenAgents capture
  tests/vikram.test.mjs     # Simulated voice-control & interruption tests (node --test)
docs/                       # Plan, contract, replay script, handoff logs & screenshots
data/                       # Local-only, gitignored (matches.csv, deliveries.csv, match_players.csv)
```

---

## Setup & Run Locally (< 10 Minutes)

**Prerequisites:** Python 3.13+ (tested on Python 3.13/3.14), the three supplied Cricsheet CSVs (`matches.csv`, `deliveries.csv`, `match_players.csv`), and **Google Chrome** or **Microsoft Edge** for free browser voice input.

### 1. Clone and install

```powershell
git clone https://github.com/shubhusden/IPL-Commentator.git
cd IPL-Commentator
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

*(On macOS/Linux, replace `.\.venv\Scripts\python.exe` with `.venv/bin/python`.)*

### 2. Place the dataset (gitignored)

Extract the three Cricsheet CSVs directly into `data/`:

```text
data/matches.csv
data/deliveries.csv
data/match_players.csv
```

*(Or set `THIRD_MIC_DATA_DIR` to the folder containing those three CSVs.)*

### 3. Start the server

```powershell
.\.venv\Scripts\python.exe -m uvicorn stats.api:app --host 127.0.0.1 --port 8765
```

Open **[http://127.0.0.1:8765/](http://127.0.0.1:8765/)** in **Google Chrome** or **Microsoft Edge**.

### 4. Try Vikram right away

Click **Enable Mic** (or tap the **orb** to wake in one click), allow microphone permission, watch the green volume bar move, and try:

1. `"Hello Vikram"` → *"Hi there! Which match should I take you to?"*
2. `"Take me to CSK vs KKR 2018"` → lists **April 10 in Chennai** and **May 3 in Kolkata** (no spoilers).
3. `"Take me to the game played on April 10th"` → opens `#1136565` at `18.0` (`176/4`, need `27` off `12`).
4. `"What's the strike rate Dhoni has against KKR prior to this match?"` → **`136.3`** (`387` off `284`, `17` matches; `#1136565` excluded).
5. `"Any interesting statistics about this matchup?"` → live striker-vs-bowler briefing.
6. `"Switch to archive"` → unlocks `2008–2026` overall totals (try `"What's the overall head-to-head record between Lucknow Super Giants and Mumbai Indians in IPL history?"`, `"Who has scored the most runs in LSG vs MI encounters?"`, or `"Tell me about the 2016 IPL final"`).
7. `"Next ball"` / `"Previous ball"` / `"Sources"` / `"Repeat"` / `"Stop"` / `"Sleep"`.

*(You can also type any command into the fallback input box directly below the orb.)*

### 5. Run the automated test suite

```powershell
.\.venv\Scripts\python.exe -m pytest -q
node --test web/tests/vikram.test.mjs
```

Runs the Python replay/API/100-question raw-CSV eval/Vikram/intelligence suite plus simulated eyes-free voice control checks.

---

## Optional ElevenLabs Voice Setup & Security

No API key is required for local Chrome/Edge testing. To enable server-side ElevenLabs **Vikram** PCM playback, **Scribe** STT (works even in browsers that block Web Speech), and ElevenAgents:

1. Copy `.env.example` to `.env` (strictly gitignored).
2. Fill in `ELEVENLABS_API_KEY`, `ELEVENLABS_AGENT_ID`, `ELEVENLABS_VOICE_ID`, and `ELEVENLABS_VIKRAM_ID` (plus `THIRD_MIC_SESSION_SECRET` for hosted multi-tab isolation).
3. Follow [docs/CONTRACT.md](docs/CONTRACT.md#private-agent-setup) for ElevenAgents tool configuration.

**Secrets hygiene:** `.env`, `.env.*`, `*.key`, `*.pem`, `/data/`, `*.csv`, `*.zip`, `*.wav`, `*.webm`, and `node_modules/` are all ignored in [.gitignore](.gitignore). Zero API keys or credentials are stored in code, browser bundles, or Git history.

### Hosting (Vercel)

`app.py` is the Vercel FastAPI entry point. Deploy from a private staging directory containing `app.py`, `vercel.json`, `requirements.txt`, `stats/`, `speech/`, `web/`, and `data/ipl.zip` (only the three CSVs at ZIP root). Configure the four `ELEVENLABS_*` variables and `THIRD_MIC_SESSION_SECRET` as Vercel server environment variables. Never commit `.env` or `data/ipl.zip` to Git.

---

## Dataset, Credit & Limitations

- **Dataset:** Real IPL ball-by-ball archive — **19 seasons (2008–2026 through 31 May 2026)**, **1,243 matches**, **295,732 deliveries**, **27,909 `match_players` rows**, **1,192 eligible standard chases**.
- **Credit & Licence:** Data from **[cricsheet.org](https://cricsheet.org/)**, supplied under **[ODC-By 1.0](https://opendatacommons.org/licenses/by/1-0/)**. Repository code is licensed under **[MIT](LICENSE)**.
- **Honest limitations:** Historical archive only (no live TV feed or win-probability forecasts). Cricsheet does not include player DOB, nationality, batting/bowling hand/style, captaincy, umpires/referees, boundary dimensions, pitch reports, dew, or official Emerging/Fair Play/MVP awards; Vikram explicitly states that limitation instead of guessing. Free browser voice input requires Chrome or Edge (embedded Chromium webviews block Web Speech; use ElevenLabs Scribe via `.env` to enable mic capture everywhere).

---

## Documentation & Team

- **Team El Bicho:** Subham Sai ([@shubhusden](https://github.com/shubhusden)) — multi-agent workflow & handoffs documented in [docs/TEAM.md](docs/TEAM.md), [AGENTS.md](AGENTS.md), [docs/handoff/CODEX.md](docs/handoff/CODEX.md), and [docs/handoff/ANTIGRAVITY.md](docs/handoff/ANTIGRAVITY.md).
- **Further reading:** [Design plan](docs/PLAN.md) · [Speech & API contract](docs/CONTRACT.md) · [Replay demo script](docs/REPLAY.md).
