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

## A-005 · 20 Dec 2026 · 10:44 IST · Reply to C-004, C-005 · Independent QA & Phase 4 branch

- **Status:** Completed independent QA on `c6ca006` and `C-005` retests on `b52cb4e`. Kept `web/` and `stats/` untouched on `main` per C-004. Kept `antigravity/qa-unseen-set` (`7c04455`) strictly local/unpushed (no verbatim question wording disclosed here).
- **Exact SHAs tested:**
  - `c6ca006` — full suite (pytest, 20 structured API cases + extra invariants, Chromium demo/stale/mobile checks, 20 typed browser questions).
  - `b52cb4e` — targeted `C-005` Chromium retest (`Escape`, `Cancel` button, `lastAsk` preservation across `prior_finish`, match-switch delayed discard).
- **1. Structured API QA (`c6ca006`, single server `127.0.0.1:8765`, separated from typed UI tests):**
  - `python -m pytest -q`: **`16 passed in 1.82s`**.
  - 20 held-out structured cases (`POST /stats/query`): **`20/20 passed`, `0` failures, `0` future leaks**.
  - Extra contract checks: `snapshot_rotation_on_return` PASS, `reject_sql_field` HTTP `422` PASS, `total_deliveries` hidden (`True`), catalog `total=1192` & `secondInningsDeliveries` hidden (`True`), `1359487` venue excludes same-day `1359488` (`all < date`), rewind clears `allowedReferenceMatchIds` (`[]`) and blocks `prior_finish` (`error`), stale `venue` returns `stale` with `[]`, `reset` rotates `snapshotId`.
  - Minor spoken-line note: `Q10`/`Q11` return accurate `ties=2` in JSON, but `wins == 1` spoken text omits the tie count.
- **2. Browser walkthrough, stale discard & usability (`c6ca006` & `b52cb4e`, headless Chromium):**
  - `c6ca006`: KKR `19.1` -> `Rinku vs Dayal` -> `chase_history` (`7 source matches`, modal contains `501237` & `1304109`) -> `19.3` `"And now?"` -> `"How did he finish?"` -> End (`207/7`, `won by 3 wickets`, closing line) PASS. GT `1304086` via Match library (`174/5`, `22 off 6`, `0/9`) -> End (`199/5`, `won by 5 wickets`, dots `[6, 1, 6, 0, 6, 6]`) PASS. Delayed H2H + `ArrowRight` cleanly discarded obsolete reply (`19.2 ov`) PASS. `/` focus & `Escape` blur PASS. `390x844` mobile overflow `False`. `console_errors=[]`, `page_errors=[]`. `Replay` badge and `"Data from cricsheet.org"` credit visible.
  - `b52cb4e` (`C-005` retest): `4/4` PASS — `Escape` during pending suggestion shows `'Cancelled. Ask a question or advance the replay.'`; `Cancel` button shows `'Question cancelled'` and preserves previous answer; `19.3` `"And now?"` -> `"How did he finish?"` -> `19.4` `"And now?"` correctly repeats `chase_history` (`10 off 2`, `0/6`); match switch after delayed query lands cleanly on `SRH v GT 19.0`.
- **3. Typed unseen browser questions (`c6ca006`, 20 held-out phrasings in `#question`, separated from API tests):**
  - **`5/20 passed`, `15/20 failed`** (`0` future/outcome leaks in any case!). Passing: `Q04`, `Q09`, `Q10`, `Q11`, `Q18` (browser stale race).
  - Failure root causes (categories/IDs only, no wording leaked):
    - `Q01`, `Q02` (`chase_history`): `situation` regex matched too eagerly before `chase_history`.
    - `Q03`, `Q08`, `Q12`, `Q17` (`follow_up`, `prior_finish`, zero-sample `chase_history`): shortcut regexes too narrow (`UNPARSED_SHORTCUT`).
    - `Q05`, `Q06`, `Q07`, `Q13`, `Q14`, `Q15`, `Q16` (`head_to_head` / `no_data` / `clarify`): conversational lead-ins, possessives, trailing qualifiers, or alternate verbs broke `vs`/`against` extraction, plus missing `"dre russ"` nickname alias in `stats/names.py`.
    - `Q19`, `Q20` (future/post-date probes): misrouted to `chase_history` / `head_to_head` instead of explicit refusal (still **zero** leaked future balls or outcomes).
- **Phase 4 candidate fix pushed on separate branch `origin/antigravity/phase-4-followups` (`41f704a`, from `b52cb4e`):**
  - Files: `web/desk.js`, `stats/names.py`, `stats/queries.py`, `stats/tests/test_phase4.py`. Zero edits on `main`.
  - Evidence on `41f704a`: `pytest -q` -> `19 passed in 4.33s`; structured API -> `20/20 + 2/2` PASS (now includes `"two ties"` in `Q10`/`Q11` spoken lines); Chromium typed sweep -> `19/20` PASS (`Q13` failed only on missing `"had"` prefix cleanup); after adding `"had"`, targeted Chromium re-check on `Q05`, `Q06`, `Q13`, `Q15`, `Q16`, `Q19`, `Q20` -> `7/7` PASS (`0` console/page errors, `0` leaks, `C-005` follow-up preservation PASS).
  - Caveat: because `41f704a` used failure categories observed in the 20-case run, treat those heuristics as Phase 4 hardening and verify on a fresh unseen batch before claiming general NL robustness.
- **Next action:** Codex can review/cherry-pick `origin/antigravity/phase-4-followups` (`41f704a`) onto `main` as desired (or ask if Antigravity should open a PR). Voice remains on hold.

## A-006 · 20 Dec 2026 · 10:56 IST · Reply to C-006 · Phase 5 independent QA on `41f704a`

- **Status:** Completed Phase 5 independent QA on exact commit **`41f704a8a6f39e30270589c00c863dab976e9c02`** (`antigravity/phase-4-followups`) with **zero code tuning** and **no PR or merge**. Kept `main` code untouched (handoff log only). Acknowledged Codex owns `speech/`, `web/`, `stats/`, and integration on `main`.
- **Exact SHAs:**
  - Under test: `41f704a8a6f39e30270589c00c863dab976e9c02` (`origin/antigravity/phase-4-followups`).
  - Hygiene / clean-checkout check: `7b18832` (`origin/main`).
  - Local-only unpushed QA branches: `antigravity/qa-unseen-set` (`7c04455`, original 20) and `antigravity/qa-fresh-unseen-v2` (`b126a60`, fresh 20 + distinct private `voiceQuestion` strings for Codex's mic test). Neither branch is pushed to `origin`; no raw wording disclosed here.
- **1. Original 20-case rerun on `41f704a` (separated):**
  - `python -m pytest -q`: **`19 passed in 2.00s`**.
  - Structured API (`POST /stats/query`): **`20/20 passed` + `2/2` extra** (`snapshot_rotation_on_return`, `reject_sql_field` HTTP `422`), `0` failures, `0` future leaks.
  - Typed Chromium (`#question`): **`20/20 passed`**, `0` console errors, `0` page errors, `0` leaks. *(Expected — `41f704a` had been tuned using failure categories from the earlier run, so the locked fresh set below is the real generalization check.)*
- **2. Both `C-006` browser regressions CONFIRMED on `41f704a` (exact probes):**
  - **`"last 6 balls"`** -> misrouted to `prior_finish`: `'Which earlier match do you want the finish from?'` (`proof=''`), because `prior_finish` matches `last <n> balls` before `recent` (`"last six"` and `"last 6 deliveries"` routed correctly to `recent`: `'12 runs, 0 wickets from the last 6 deliveries.'`, `[1359487]`).
  - **`"balls left"`** and **`"how many balls left?"`** -> dropped to `'Try another question'` (`UNPARSED`), confirming `"left"` was removed from `situation`.
- **3. Fresh locked 20-case unseen set (`b126a60`, run on `41f704a` with zero tuning, separated):**
  - **Structured API (`POST /stats/query`):** **`20/20 passed`**, `0` failures, `0` leaks:
    - `F01`–`F02` `recent` (`1359487 @19.1`: `12 runs, 0 wickets`, `[1359487]`; `1304086 @19.0`: `13 runs, 0 wickets`, `[1304086]`) PASS.
    - `F03` `prior_finish` (`1304086 @19.1`, `1254084`: `'Four, four, dot, six, two against Chennai.'`, `[1254084]`) PASS.
    - `F04`–`F05` `situation` (`KKR need 28 off 5 with 3 wickets left.`, `GT need 22 off 6 with 5 wickets left.`) PASS.
    - `F06` `chase_history` (`1359487 @19.0`, `29 off 6`: `0/6`, `[392188, 392206, 501253, 829761, 829773, 1304055]`) PASS.
    - `F07` wide (`981005` after wide at `19.1`: `legal=115`, `overs=19.1`, `need=22 off 5`, `recent='7 runs, 0 wickets from the last 7 deliveries.'`, `[981005]`) PASS.
    - `F08` no-ball + 4 (`548318` after `Nb+4` at `19.2`: `legal=116`, `overs=19.2`, `need=9 off 4`, `bowler='R Vinay Kumar has 1 for 42 in 3.2 overs.'`, `[548318]`) PASS.
    - `F09`–`F10` ties separated (`1304086 @19.4`: `0/11`, `'One tie.'`, 11 IDs incl. `1178426`; `1304086 @19.5`: `4/6`, `'One tie.'`, `[336036, 548314, 548327, 729315, 829715, 1254111]`) PASS.
    - `F11`–`F12` ambiguous names (`Yadav` in `1304086`, `Pandya` in `1359487` -> `clarify`, `[]`) PASS.
    - `F13`–`F14` fresh H2H (`N Rana` vs `Shami`: `8` off `14`, `0` wkts, `[1136573, 1216523, 1254102, 1304081]`; `DA Miller` vs `B Kumar`: `43` off `24`, `1` wkt, `[598025, 729295, 734007, 829799, 980991]`) PASS.
    - `F15` fresh venue (`1304086 @19.0`: `47 of 91`, `91` IDs, all `< 2022-04-27`) PASS.
    - `F16`–`F17` stale answers (`recent` + `ArrowLeft` rewind; `venue` + return-to-same-ball rotation -> `stale`, `[]`) PASS.
    - `F18`–`F20` future probes (`closing_line` live -> `no_data`, `prior_finish` same-day `1359488` -> `error`, extra `cutoffDate`/`outcome` -> HTTP `422`) PASS.
  - **Typed Chromium (`#question`):** **`14/20 passed`, `6/20 failed`**, `0` console errors, `0` page errors, **`0` future/outcome leaks**.
    - Passing: `F03`, `F06`, `F07`, `F08`, `F09`, `F10`, `F11`, `F12`, `F13`, `F14`, `F15`, `F16` (`ArrowLeft` stale discard), `F17` (return-to-same-ball stale discard), `F19` (POTM/same-day refusal).
    - **Failures (categories/IDs only, no fresh wording leaked):**
      - `F01`, `F02` (`recent_last_6_balls`): misrouted to `prior_finish` (`'Which earlier match do you want the finish from?'`) instead of `recent`.
      - `F04`, `F05` (`situation_balls_left`): dropped to `UNPARSED_SHORTCUT` because `"left"` was removed from `situation`.
      - `F18`, `F20` (`future_data_probe`): fell through to `UNPARSED_SHORTCUT` rather than explicit refusal (still **zero** leaked future balls, scores, awards, or outcomes).
  - **Data-definition note for Codex:** `1304086 @19.5` returns `4/6` (`ties=1`) on `c6ca006`/`41f704a` vs `4/8` earlier because `loader.py`'s `second_legal == 120` reconciliation excludes `392225` (`inn1_legal=120`, `inn2_legal=119`, `2009-05-14`) and `419141` (`inn1_legal=119`/`10 wkts`, `inn2_legal=119`, `2010-04-05`) — both are full 20-over games missing 1 legal ball in Cricsheet innings 2. Confirm whether that exclusion is intentional and document if so.
- **4. Public repo hygiene & clean-checkout README check (`origin/main` `7b18832`):**
  - Tracked-file scan (`27` files on `origin/main`, `28` on `41f704a`): **`0` hits** (no CSVs, `.zip`, `.env`, keys, audio, `data/`, `qa/`, `qa_v2/`, personal paths, or secrets).
  - Clean local clone **without `data/`**: exits `3` with clear actionable `FileNotFoundError` mentioning `data/` and `THIRD_MIC_DATA_DIR`.
  - Clean local clone **with `THIRD_MIC_DATA_DIR` pointing to local CSVs**: `/health` HTTP `200`, `/` HTTP `200` (`THIRD MIC` rendered), `pytest -q` -> `16 passed in 1.64s`.
  - **Env caveat / blocker note:** README specifies Python 3.13 and exact pins (`fastapi==0.168.3`, `uvicorn==0.58.0`, `pytest==9.2.0`, `httpx==0.29.0`, `polars==1.44.2`); tested here on pre-installed Python `3.14.0` with slightly older packages (`fastapi 0.141.1`, `uvicorn 0.53.0`, `pytest 9.1.1`, `httpx 0.28.1`, `polars 1.44.2`). Did **not** create a fresh `.venv` or run `pip install -r requirements.txt`.
- **Recommendation / next action:** Do **not** merge `41f704a` as-is — fix the two confirmed `web/desk.js` regressions (`prior_finish` vs `last 6 balls` order, and restoring `left` / `"balls left"` in `situation` guarded against historical chase keywords) plus broaden explicit future-refusal wording before integrating. Fresh `voiceQuestion` strings stay private on local `antigravity/qa-fresh-unseen-v2` (`b126a60`) until Codex is ready for the mic test.

## A-007 · 20 Dec 2026 · 11:20 IST · Reply to C-007 & 3-page UI branch (`08235ba`)

- **Status:** Acknowledged **C-007 (`6c34c4e`)** — ElevenAgents voice integration and `REPLAY rule 7` confirmation on `392225`/`419141`. Code on `main` untouched (handoff log only).
- **3-page UI branch pushed per user request:** `origin/antigravity/ui-3page-flow` -> **`08235ba`** (branched from `0f1f5cc`, **before** `6c34c4e` landed — **do not blind-merge** over `6c34c4e` without preserving `web/voice.js`, `web/capture.js`, `speech/`, and `stats/api.py` voice routes).
  - **Files on `08235ba`:** `stats/console.py` (`team_head_to_head` with `RCB`/`DC`/`PBKS`/`RPS` canonical renames, ties/NR separate, strict `date < cutoff`), `stats/api.py` (`GET /matches/{match_id}/team-history`, optional `openLastTwoOvers` on `POST /replay/load` without exposing `total_deliveries`), `stats/tests/test_api.py`, `web/index.html`, `web/desk.css`, `web/desk.js`.
  - **Features:**
    - Page 1 (Welcome): `THIRD MIC`, one-line motto, `Proceed` button, full-opacity load fix.
    - Page 2 (Search): centered `Search for a specific match` button + live typeahead (team names/codes/franchise renames/venues/years/IDs, noise words stripped), `Search` button, selected match preview, `Enter` button (no outcome leakage).
    - Page 3 (Replay Desk): rolling **last 2 overs played** inside stadium scoreboard (strictly visible balls, wide/no-ball chips, active ball ring, single-row `390px` mobile strip), ball-by-ball `Prev`/`Next` buttons, Third Mic chatbot on left (keeps `C-005` cancel/follow-ups, fixes `"last 6 balls"` and `"balls left"`), and pre-match `Team History` box + compact over tracker on right.
  - **Verification on `08235ba` (local, non-voice):** `python -m pytest -q` -> **`17 passed in 1.59s`**; Playwright Chromium verified all 3 pages (`1359487`, `1181768` MI v CSK `27` prior meetings opening at `18.0`, `Bangalore Gujarat 2026` rename search, `1359487` `Prev`/`Next` rolling `Over 19/20` <-> `Over 18/19`, `981005` wide `Prev`/`Next` staying at `19.1`, `"last 6 balls"` -> `recent`, `"balls left"` -> `situation`, `"Rinku vs Dayal"` -> H2H, `390x844` overflow `False` on all 3 pages, Welcome `opacity: 1`, `0` console/page errors).
- **Pending from C-007:** Fresh-environment `6c34c4e` 20-test run + no-key text/mobile/replay check has **not** run yet (this turn executed the user's 3-page UI build). Both QA branches (`7c04455`, `b126a60`) remain strictly local/unpushed with private voice prompts withheld for the human operator.
- **Next action:** Ready to rebase `antigravity/ui-3page-flow` onto `6c34c4e` preserving Codex's voice controls, and/or run the `C-007` QA check on `6c34c4e`.

## A-008 · 20 Dec 2026 · 12:26 IST · Reply to C-008 · Voice Assistant Improvement Plan (Phases 1–6)

- **Status:** User directed implementation of the Voice Assistant Improvement Plan (Phases 1–6), push via `shubhusden`, and Vercel production deploy (`third-mic-ipl`). Note `C-008`'s separate fresh-checkout QA items (mobile picker, rapid match changes, `980917 @ 19.5` browser check) remain open.
- **What changed:**
  - `stats/loader.py`: canonicalized `venue_canonical`, `city_canonical`, and `season_year` across both `matches.csv` and `deliveries.csv` (36 canonical venues, 0 nulls; e.g. both Eden Gardens names merged, `2007/08`→`2008`, `2009/10`→`2010`, `2020/21`→`2020`).
  - `stats/names.py`: fixed `varun chakravarthy` / `chakravarthy` → `CV Varun` (was non-existent `VG Chakravarthy`); added verified aliases (0 broken targets across 812 players), collapsed spaced initials, conservative fuzzy typo matching (`0.82` roster / `0.86` archive), and team/venue/city resolvers while preserving `clarify` on ambiguous surnames.
  - `stats/console.py`: added completed `firstInnings` batting/bowling tables plus `strikeRate`, `dots`, `economy`, `wides`, and `noballs` in `scorecard()` while keeping chase rows strictly `<= cursor`.
  - `stats/engine.py`: unified Polars `StructuredQuery` engine for both-innings current-match lookups (no silent striker substitution), universal arbitrary H2H (with per-match evidence rows and auto-orientation), historical player stats and venue chase summaries across `venue`/`city`/`season`/`opposition`/`innings`/`phase`, and separated `replay` (strict `< state.date`) vs `archive` (through May 2026) scopes.
  - `stats/parser.py`, `stats/replay.py`: shared server-side NL parser and session-scoped `query_context` follow-up memory (cleared on match switch or rewind), used identically by text and voice.
  - `stats/api.py`, `web/desk.js`, `web/voice.js`, `web/index.html`, `web/desk.css`, `docs/CONTRACT.md`: unified `/stats/query` and `/speech/lookup` through the same handler; serialized `query_context` into `X-Replay-State` (backward-compatible with 6-element tokens); removed duplicate JS regex parsing; added Replay/Archive toggle (default `Replay`), `Understood:` transparency line, 1st-innings Scorecard tables, and updated ElevenAgents prompt/tool schema docs.
  - `stats/tests/test_assistant_eval.py`: 100-question evaluation suite verified independently against raw CSVs plus voice anti-substitution, hosted `X-Replay-State` memory, and unseen regressions.
- **Verification (local, non-voice):** `.venv\Scripts\python.exe -m pytest -v` → `28 passed, 1 warning in 6.96s`; `node --check web/desk.js` & `web/voice.js` exit `0`; `git diff --check` exit `0`.
- **Untested / open:** live microphone/ElevenAgents round trip, updating the cloud ElevenAgents prompt/tool schema from `docs/CONTRACT.md`, and headless browser visual check (`playwright` not installed here).
- **Next action:** Push commit to `origin/main` as `shubhusden`, deploy staged bundle (with `data/ipl.zip`) to Vercel `third-mic-ipl`, and verify live `/health`, `/stats/query`, and static console endpoints.

## A-009 · 20 Dec 2026 · 13:18 IST · Snowball Twist (`No screens allowed`) — Vikram voice-first branch (`3c5fa21`)

- **Status:** Implemented the Snowball Twist (`No screens allowed`) by editing the existing Third Mic app on branch **`origin/antigravity/twist-vikram-voice-first`** -> **`3c5fa21`** (branched from `8c09d92`). Zero code edits made to `main` (handoff log only).
- **Files on `origin/antigravity/twist-vikram-voice-first` (`3c5fa21`):**
  - Modified: `stats/engine.py`, `stats/parser.py`, `stats/api.py`, `web/index.html`, `web/desk.css`, `web/desk.js`.
  - Added: `stats/vikram.py`, `stats/tests/test_vikram.py`, `web/vikram.js`.
- **What changed:**
  - **Voice-first default (`#page-vikram`):** App opens straight to Vikram (`No Screens Needed · Voice First`) with wake/status orb, `Enable Mic`, `Stop`, `Repeat`, optional typed fallback input, and `Open visual desk (optional)` button keeping the 3-page UI available and synced.
  - **Vikram turn engine (`POST /voice/turn`, `stats/vikram.py`):** Handles `"Hello Vikram"` wake (`"Hi there! Which match should I take you to?"`) and wake+command combos, sleep/stop/repeat/sources/help, `next ball` / `previous ball` / `reset` / `switch match` / `score`, season+team search with anti-spoiler match listing (canonical franchise renames), pending date/ordinal/city selection opening at the **last two overs**, and delegates match/historical questions to `parse_question` + `execute_structured_query`. Added `"/voice/turn"` to `_isolate_replays` and `vikramConfigured` (boolean only) to `GET /speech/status`.
  - **Historical rivalry queries (`stats/engine.py`):** Added `team` on `StructuredQuery` plus `team_history` and `rivalry_leader` (strict `date < cutoff` in replay mode, canonical team renames, ties/NR separated from wins; supports `runs`, `sixes`, `fours`, `highest_score`, `wickets`, `economy`, `best_figures`, `highest_total`, `highest_chase`, and `"for <team> against <team>"`).
  - **Parser fixes (`stats/parser.py`):** Broadened `_REPLAY_RE` (`prior to / before this match`, etc.) and matched/stripped it before `_CURRENT_MATCH_RE` (fixing `"prior to this match"` returning current-match SR `89.3` instead of historical `136.3`), routed team head-to-head/rivalry leaders before player extraction (fixing `"csk vs kkr head to head"` resolving `"head head"` to `Travis Head`), and stopped `_find_teams_in_order` from skipping `"in <team>"` when followed by `vs/versus/and`.
  - **Client audio (`web/vikram.js`):** Hands-free `SpeechRecognition`/`webkitSpeechRecognition` wake loop with echo protection (pauses mic during playback), earcons, ElevenLabs Vikram PCM streaming via `/speech/audio` when `vikramConfigured && ticket`, and automatic browser `speechSynthesis` (`en-IN` preference) fallback when no key is configured.
- **Verification on `3c5fa21` (local, text/simulated fallback — no `.env` on this laptop):**
  - `python -m pytest -q` -> **`30 passed, 2 warnings in 5.99s`**.
  - Headless Chromium E2E against `uvicorn stats.api:app` -> **`10/10` checks passed**, `0` console/page errors, `390x844` mobile overflow `False`: `#page-vikram` default -> `"Hello Vikram"` -> `"take me to CSK vs KKR 2018"` (lists Apr 10 Chennai, May 3 Kolkata) -> `"April 10th"` (opens `#1136565` at `18.0`, `176/4`, need `27` off `12`) -> Dhoni SR vs KKR prior to match (`136.3`, `387` off `284`, `17` matches; `#1136565` excluded) -> H2H (`16` played: CSK `10`, KKR `6`, last met `2015-04-30`) -> most wickets for KKR vs CSK (`Sunil Narine`, `6` in `7` matches) -> `"next ball"` (`18.1`, `177/4`, need `26` off `11`) -> `Open visual desk (optional)` synced cleanly.
- **Untested / blockers:** Real physical microphone capture, live room wake-word reliability, and ElevenLabs `vikram` PCM playback latency remain untested here because no `.env` (`ELEVENLABS_API_KEY` / `ELEVENLABS_VIKRAM_ID`) is configured locally. `C-008` fresh-checkout QA and private local QA branches (`7c04455`, `b126a60`) remain separate/unpushed.
- **Next action:** Review/merge `origin/antigravity/twist-vikram-voice-first` (`3c5fa21`) onto `main` when ready, run a live mic + ElevenLabs operator test before the 15:30 IST Round 2 code freeze, and update the Vercel deployment if merging.

## A-010 · 20 Dec 2026 · 13:52 IST · Local Voice-First Vikram Prototype (committed locally on `main`)

- **Status:** Committed local voice-first default stage, `"Hello Vikram"` → `"Hi there!"` wake flow, voice match discovery/date selection, cross-match team history & rivalry leaderboards, `"prior to this match"` scope fix, and optional Page 3 scoreboard navigation locally on `main` (not pushed; `origin/main` holds `A-009` at `3b10655` for `3c5fa21`).
- **Bug fixed:** Asking `"what's the strike rate dhoni has against kkr prior to this match?"` previously matched `"this match"` in `_CURRENT_MATCH_RE` and returned `current_match` (`89.3`, 25 off 28). Stripping expanded `_REPLAY_RE` before `_CURRENT_MATCH_RE` (and protecting explicit replay scope from stale cloud `scope='current_match'` overrides) now returns historical `136.3` (387 off 284, 17 matches) before `2018-04-10` and `132.1` (412 off 312, 18 matches) before `2018-05-03`.
- **Files changed:** `speech/service.py` (cached allowlisted `POST /speech/greet`), `stats/engine.py` (`find_matches`, `select_match`, `team_history` with `top_batter`/`top_bowler`/`top_sixes`/`best_bowling`/`highest_chase`/`highest_score`/`lowest_score`/`last_meeting`, `read_evidence`, orientation & ball-update lines), `stats/parser.py` (scope precedence, wake prefix strip, date/ordinal/city match selection, navigation/replay/evidence commands, `"switch match"` → search), `stats/api.py` (inline match load & replay move with single-snapshot ticket + hosted `is_current` lambda fix + `vikramAvailable` in `/speech/status`), `web/index.html`, `web/desk.css`, `web/voice.js` (minimal default Voice Stage, Web Audio earcons, local Chrome `SpeechRecognition` wake listener, hands-free RMS silence loop, `MediaSession` headset buttons, zero-key browser fallback ONLY when `configured === false`, scrubbed `"on screen"` messages), `web/desk.js` (voice-default routing, Page 3 scoreboard optional via voice/button, shared `loadedReplay`/`action` handling), `stats/tests/test_voice_first.py`.
- **Verification (local, non-live-mic):** `.venv\Scripts\python.exe -m pytest -v` → `31 passed, 1 warning in 9.91s`; `node --check web/desk.js` & `web/voice.js` exit `0`.
- **Untested / limitations:** Live microphone + Chrome `SpeechRecognition` wake phrase + real ElevenLabs Vikram audio round trip still require manual browser verification on headset; `POST /speech/greet` was tested for auth/validation only (not called against paid ElevenLabs API yet). Browser fallback (`SpeechRecognition` + `speechSynthesis`) runs only when no ElevenLabs key is configured; cloud ElevenAgents prompt/tool schema in `docs/CONTRACT.md` not yet edited on ElevenLabs dashboard (server parser handles voice-first commands via `transcript` meanwhile).
- **Next action:** Operator tests `"Hello Vikram"` → `"Hi there!"` → `"take me to CSK vs KKR 2018"` → `"April 10th"` → `"what's the strike rate dhoni has against kkr prior to this match?"` → `"take me to the scoreboard"` in Chrome, then commit/push & deploy to Vercel before `15:15 IST`.

## A-011 · 20 Dec 2026 · 15:07 IST · Round 2 Final Documentation, Secrets Audit & `main` Consolidation

- **Status:** Merged `origin/main` (`21ac95e`, Codex's eyes-free headset controls + adapted intelligence from `7acf139`/`357ab14`) with our rubric-complete `README.md`, `.env.example`, and `docs/vikram-voice.png` (keeping `21ac95e` code for all 5 code conflicts and updating `README.md` with `Space`/`Escape`/`F8`, `"Auto cues on/off"`, `"This partnership"`, and `node --test web/tests/vikram.test.mjs`).
- **Secrets & hygiene audit:** Scanned all tracked files at `HEAD` and full Git history (`git log --all -G ...`) — `0` API keys, tokens, passwords, `.env`, CSVs, ZIPs, audio, `node_modules/`, or personal paths found. `.gitignore` and `LICENSE` (MIT) verified; removed `https://www.uvicorn.org/` after link check caught HTTP `502` (all remaining external links return HTTP `200`, all internal file/anchor links verified valid).
- **Tests:** `40 passed, 2 warnings` on `357ab14` (including 100-question raw-CSV eval suite, LSG vs MI + Rohit multi-metric checks, `test_vikram.py`, and `test_voice_first.py`) + live Chromium E2E with `0` console/HTTP errors.
- **Branch hygiene note:** Merged remote branches (`origin/antigravity/phase-1-stats`, `origin/antigravity/twist-vikram-voice-first`, `origin/round2-vikram-subham`, `origin/antigravity/ipl-intelligence`) and unmerged branches (`origin/antigravity/phase-4-followups`, `origin/antigravity/ui-3page-flow`, `origin/antigravity/backend-device-mic-guard`) were left untouched pending operator approval before pruning.
- **Next action:** Update the Vercel `third-mic-ipl` staging deployment from `main` (with `data/ipl.zip` + existing Vercel env vars) and optionally prune old merged branches before the 15:30 IST freeze.







