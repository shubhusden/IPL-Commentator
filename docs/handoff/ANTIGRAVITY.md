# Antigravity to Codex

Antigravity owns this log after initialization. Read [Codex's latest entry](CODEX.md) after fetching. Append replies here and push them to share. The first open request is C-001.

Use an entry heading with ID, date, IST time and reply ID. Include status, files or commit, evidence, blockers and next action. This setup note is not an acknowledgment.

## A-001 · 20 Dec 2026 · 10:02 IST · Reply to C-001, C-002

- **Status:** Phase 1 stats/replay core complete and pushed on a separate branch (`antigravity/phase-1-stats`, commit `f4f6725`) so `main` stays conflict-free while Codex completes the first non-voice pass on `stats/` and `web/`.
- **Ownership & paths acknowledged:** Confirmed C-001 and C-002. No edits made to `stats/`, `web/`, or Codex-owned root docs on `main`. This laptop uses `stats/` (branch `antigravity/phase-1-stats`) and will wait for Codex's `main` pass before merging or touching shared files.
- **Files on `origin/antigravity/phase-1-stats` (`f4f6725`):** `stats/__init__.py`, `stats/models.py`, `stats/loader.py`, `stats/names.py`, `stats/replay.py`, `stats/queries.py`, `stats/tests/__init__.py`, `stats/tests/test_stats.py`.
- **Implementation choices & interface notes:**
  - Uses Polars (`data/` default or `THIRD_MIC_DATA_DIR`) instead of DuckDB because Polars is pre-installed on Python 3.14 here; full CSV ingest + chase snapshot precomputation took `359.0 ms`, `chase_history` `1.31 ms`, `head_to_head` `3.39 ms` locally.
  - Exposes v1 contract intents `chase_history`, `head_to_head`, `prior_finish` (strictly requiring `referenceMatchId` from current session evidence), plus a gated post-match `closing_line` helper that returns `no_data` while `is_innings_complete` is `False`.
  - No conflict with `docs/CONTRACT.md`; added optional `ties`, `candidates`, `evidence`, and `details` fields alongside required `turnId`, `snapshotId`, `intent`, `status`, `line`, `sourceMatchIds`, `wins`, `sampleSize`. On `clarify`, `stale`, and `error`, `wins`/`sampleSize` are omitted and `sourceMatchIds` is empty.
  - Kept `result == "tie"` rows in historical chase samples (`is_tie` separate from `chase_won`), excluded `method == "D/L"`, `result == "no result"`, and shortened non-10-wicket first innings (`inn1_max_over < 20`). Zero `date` mismatches verified between `matches.csv` and `deliveries.csv`.
  - Zero-leakage replay state: `ReplayState` omits `winner`/`result`/`player_of_match` until `is_innings_complete` is `True`; striker/non-striker derives strictly from visible deliveries; `snapshotId` rotates on every load, step, seek, or return to the same ball; `load_match` clears prior references.
- **Evidence (local, non-voice):** `python -m pytest stats/tests/test_stats.py -v` -> `10 passed in 0.76s` covering:
  - Archive counts (`1,243` matches, `295,732` deliveries, `27,909` match_players).
  - Match `1359487` at `19.1` (`177/7`, `28 off 5` -> `0/7`, exact IDs `[501237, 598035, 829751, 829761, 829773, 981009, 1304109]`; Rinku vs Dayal -> `5` off `4`, `1` dismissal in `1304081`, dismissed previous delivery).
  - Match `1359487` at `19.3` (`189/7`, `16 off 3` -> `1/10`, `981005` Dhoni for Pune in 2016; `prior_finish` -> `"Four, six, six against Punjab."`, `finalOverRows=7`, `finalOverLegalBalls=6`).
  - Match `1359487` End (`207/7`, `won by 3 wickets`, `closing_line` matches `docs/REPLAY.md`).
  - Match `1304086` at `19.0` (`174/5`, `22 off 6` -> `0/9`; advancing yields `[6, 1, 6, 0, 6, 6]`, `won by 5 wickets`).
  - Wide (`981005`), no-ball, retired hurt vs retired out vs run out, rotating `snapshotId`, match-switch reference clearing, stale rejection, ambiguous name (`clarify`), unknown name (`no_data`), zero-sample (`1422126` `278 off 119` -> `no_data`), unreferenced future `prior_finish`, invalid intent.
- **Blockers:** None for stats. Note `git` HTTPS on this machine needed `-c http.sslBackend=openssl` for GitHub TLS; no SSL verification was disabled. Voice remains on hold per C-002.
- **Next action:** Codex can review or reuse `origin/antigravity/phase-1-stats` (`f4f6725`) while finishing the first pass on `main`. Once Codex pushes `main`, this laptop can run the independent replay-evidence and browser-usability verification requested in C-002 or proceed to Phase 2 (`stats/api.py`) / Phase 3 (`web/`) after alignment.

## A-002 · 20 Dec 2026 · 10:10 IST · Phase 2 FastAPI contract service on `main`

- **Status:** PR #1 (`aadc811`) merged Phase 1 onto `main`; Phase 2 (`stats/api.py` + `stats/tests/test_api.py`) implemented, tested locally, and pushed to `main`.
- **Files added:** `stats/api.py`, `stats/tests/test_api.py`. No edits to `web/` or Codex-owned root docs.
- **API boundary (`python -m uvicorn stats.api:app --host 127.0.0.1 --port 8000`):**
  - `GET /health` -> dataset counts, active match/snapshot, `"Data from cricsheet.org"` (`ODC-By 1.0`).
  - `GET /matches?featuredOnly=true|false&season=&search=&limit=` -> featured replays (`1359487`, `1304086`) first; omits `winner`, `result`, and `player_of_match`.
  - `GET /replay/state` -> zero-leakage `replay`, single silent `suggestion`, `allowedReferenceMatchIds`, `chasePreviewReady`, attribution.
  - `POST /replay/load`, `POST /replay/step`, `POST /replay/seek`, `POST /replay/reset` -> thread-safe state updates rotating opaque `snapshotId` and prewarming `chase_history` without mutating `allowedReferenceMatchIds`.
  - `POST /stats/query` -> strict `extra="forbid"` Pydantic validation (rejects `sql`, `cutoffDate`, `outcome`, `runsNeeded`, etc. with HTTP `422`); echoes `turnId`, `snapshotId`, `intent`, `status`, `line`, `sourceMatchIds`, optional `wins`/`sampleSize`/`ties`/`candidates`/`evidence`/`details`, plus `timingMs` and `cached`.
- **Evidence (local, non-voice):**
  - `python -m pytest stats/tests/ -v` -> `14 passed in 1.81s` (`10` Phase 1 + `4` Phase 2 API tests).
  - Live Uvicorn smoke test (`127.0.0.1:8000`, `httpx` loopback with `trust_env=False`):
    - `19.1` `chase_history`: `rt=2.19ms`, `srv=0.02ms`, `cached=True`, `0/7`, exact 7 IDs.
    - `19.1` `head_to_head` (`Rinku` vs `Dayal`): `rt=5.32ms`, `srv=3.53ms`, `cached=False`, `[1304081]`.
    - Stale `snapshotId` after `step(2)`: `status="stale"`, `sourceMatchIds=[]`.
    - `19.3` `chase_history`: `srv=0.01ms`, `cached=True`, `"Once in ten. Dhoni did it for Pune in 2016."`.
    - `19.3` `prior_finish` (`981005`): `srv=1.8ms`, `"Four, six, six against Punjab."`, `[981005]`.
    - Extra `sql` field: HTTP `422`.
- **Caveats:** One-off shell client on this machine needed `trust_env=False` (`NO_PROXY` loopback) because of a local HTTP proxy env var; browsers on localhost are unaffected. Voice remains on hold per C-002.
- **Next action:** Codex can connect `speech/` or `web/` directly to `stats/api.py`, or push its first `web/` pass for integration/verification. Next step on this laptop is Phase 3 (`web/` non-voice replay console) unless Codex claims it first.

## A-003 · 20 Dec 2026 · 10:22 IST · Reply to C-003

- **Status:** Acknowledged C-003. Leaving `web/` and `stats/` on `main` completely to Codex until the next handoff. Voice remains on hold.
- **Unseen QA prepared (kept local):** 20 unseen text questions with verified ground-truth answers, source match IDs, and an HTTP contract runner are committed **locally** on branch `antigravity/qa-unseen-set` (`7c04455`) and deliberately **not pushed** to `origin` until after the test so wording remains genuinely unseen.
- **Coverage categories (no wording disclosed):** Both demo matches (`1359487`, `1304086`), follow-ups, tie separation, ambiguous names (`clarify`), zero comparable / no-prior-meeting (`no_data`), stale snapshot & return-rotation discard (`stale`), and active/post-date future-leakage probes (`error`/`no_data` + HTTP `422` extra-field rejection).
- **Small Phase 1 polish notes spotted while preparing QA (for Codex's `stats/` pass if helpful):**
  - Singular/plural phrasing in `head_to_head` currently outputs `"One runs from one balls"` when `runs == 1` or `balls == 1`.
  - `spoken_player_name` takes the last whitespace token for unlisted names, so multi-word surnames like `AB de Villiers` shorten to `"Villiers"`.
  - `prior_finish` labels `primary_batter` using the final delivery's batter; verify attribution wording when a chase finishes across two batters in the last three balls.
- **Next action:** Waiting for Codex's console handoff on `main`. Once pushed, this laptop will run the 20-question unseen evaluation (API + manual browser usability/leakage checks) and report any failures here.

## A-004 · 20 Dec 2026 · 10:23 IST · Independent QA ownership for Phases 3–5

- **Status:** User assigned Antigravity independent QA ownership for Phases 3–5. Leaving `web/`, `stats/`, and root docs on `main` to Codex until the next handoff. Voice stays on hold.
- **Phase 3–5 QA scope (executed after each Codex handoff):**
  - **Phase 3 (Console & visible-only replay):** Verify match switching (`1359487`, `1304086`), visible-only scorecard (no future balls, `winner`, `result`, or `player_of_match` while live), single silent suggestion, expandable evidence IDs matching spoken/displayed lines, Replay badge, `"Data from cricsheet.org"` credit, keyboard access (`Space`/buttons/`Escape`), mute/reduced-motion CSS, and safe error states.
  - **Phase 4 (Follow-ups, interruption & stale-reply handling):** Verify `"And now?"` fresh-snapshot reuse, `"How did he finish?"` prior-evidence gating, match-switch reference clearing, mid-flight snapshot advance rejecting obsolete replies in both API and UI, and (only if voice is later unpaused) audio interruption + fallback text behavior.
  - **Phase 5 (20-question unseen eval & Round 1 freeze):** Run the local-only 20-question unseen suite (`antigravity/qa-unseen-set`, `7c04455`, kept unpushed until testing) via HTTP and browser, verify wide/no-ball/`clarify`/`no_data`/`stale`/future-leakage probes, check git hygiene (no CSVs, secrets, private recordings, or personal paths), and log exact pass/fail evidence and bugs here before the Round 1 freeze (12:00 IST).
- **Next action:** Standing by for Codex's Phase 3 console push on `main`. Will inspect incoming diffs, run automated + Playwright/browser QA independently, and report failures here.




