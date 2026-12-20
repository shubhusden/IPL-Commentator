# Third Mic build plan

## The job between deliveries

An English-speaking commentator needs one relevant fact before the next delivery. Hold a key, ask a short question and hear the key fact within five seconds of release. Keep one silent suggestion visible while the commentator is on air. Speech goes to the headset on request.

The agreed scope is a historical IPL replay with follow-ups, timed voice tests and source checks. The desk uses Polars and FastAPI with a local browser console. Codex owns voice and integration. Antigravity owns independent QA for Phases 3–5. See [ownership](TEAM.md), [interface](CONTRACT.md) and [reference matches](REPLAY.md).

## Existing tools and the gap

[IPL stats](https://www.iplt20.com/stats/) is useful for browsing season leaders. [Cricsheet](https://cricsheet.org/) provides delivery records for analysis. [ElevenAgents](https://elevenlabs.io/docs/eleven-agents/overview/) can interpret spoken requests and call tools. A commentator still has to connect “from here” to the current equation, discard matches that happened later and decide whether a comparison is safe to quote before the next ball.

Third Mic keeps those decisions tied to a specific delivery. In the KKR replay, 28 from five has zero wins from seven earlier cases. Two sixes change the comparison to one win from ten. “How did he finish?” now refers to Dhoni in Pune's earlier chase, while “And now?” reruns the comparison at the new ball. The answer, playback and evidence must all refer to the same moment. This combination of short follow-ups, interruptible speech and an inspectable cutoff is our design contribution.

## From archive to spoken line

| Input | Use |
| --- | --- |
| `matches.csv` | Join by `match_id`. Use date, venue and teams for context. Use outcomes only for earlier games. |
| `match_players.csv` | Resolve names against the active playing XIs, then earlier players. Ask for clarification on ambiguity. |
| `deliveries.csv` | Order by innings, over and ball. Sum visible runs and extras. Wides and no-balls consume no legal ball. Compare exact runs needed and legal balls left. |

The [replay script](REPLAY.md) gives the individual source IDs. Wickets left do not define the comparison group, so these small samples describe precedents, never win probabilities. A new ball invalidates the old answer even if a network response is still in flight. Only the stats engine can supply numbers for speech.

## Snowball and format

The Round 1 baseline uses a push-to-talk headset, a silent cue, a visible proof panel and a typed fallback. The twist has not yet been announced. When it arrives, document its impact on the commentator's next decision, reproduce a case that fails on the baseline, then update the interaction and its evidence together. Repeat the same demo and add a twist-specific check before the final handoff.

## Implementation order

| Order | Owner | Outcome and check |
| --- | --- | --- |
| 1 | Antigravity | Load the three CSVs locally. Rebuild both chases. Advancing one delivery updates runs, wickets, striker, legal balls left and target. |
| 1 | Codex | Validate a microphone round trip with the chosen voice and a test tool. Label mock data and record timing. |
| 2 | Both | Connect one query end to end. Ask “Has anyone won from here?” Hear one line and inspect its matching games on screen. |
| 3 | Codex | Resolve follow-ups. “And now?” repeats the comparison at the new score. “How did he finish?” refers to the last historical batter. |
| 3 | Antigravity | Add batter versus bowler history, a single silent suggestion and a second selectable replay. |
| 4 | Both | Test the full demo, interruptions, evidence, latency and error states. Document what runs, setup and limitations. |

## Architecture

- **Stats and console** · Polars indexes the local CSVs. FastAPI owns the replay state and prepares the current chase comparison when the ball changes.
- **Speech** · [ElevenAgents](https://elevenlabs.io/docs/eleven-agents/overview/) with Gemini 3.5 Flash Lite uses a [client tool](https://elevenlabs.io/docs/eleven-agents/customization/tools) to select an approved lookup. The server streams the verified answer with Eleven Flash v2.5 and a library voice. No voice cloning, custom training or prediction.
- **Console** · Score and target first, one readable answer, one evidence control. Hold Space to ask, release to send, Escape to stop. Offer equivalent visible controls, transcript and mute. Avoid autoplay and respect reduced motion.
- **Missing information** · Clarify ambiguous names. Distinguish zero comparable matches from zero wins in a nonempty sample. On audio failure, show the verified line and its replay position. Mark voice unavailable and count it as a failed voice test.

## Acceptance targets

Try 20 previously untried spoken questions across both matches. Include unfamiliar phrasing, follow-ups and player names. Record the replay position, expected fact, actual spoken answer, supporting match IDs and elapsed time from mic release to the key fact. Keep private audio out of test notes.

- Aim for at least 18 of 20 correct spoken answers within five seconds. Also report time to first audio, median time to the fact and slowest response.
- Require zero unsupported numerical claims and zero references to unseen balls or later games.
- Separately check a wide, no-ball, interruption, unclear name, missing sample and stale reply. Compare spoken answers with on-screen evidence.

These are goals. Two synthetic spoken turns in Chrome with the live agent and Vidhita began playback 3.69 s and 0.28 s after release. The corresponding full lines ended at 7.77 s and 2.13 s. Playback start is scheduled by Web Audio. Human key-fact timing and fresh spoken accuracy are still unmeasured.

## Blind Build milestones

All times are IST on 20 December 2026. The public repo is the Round 1 deliverable. Round 2 is a live evaluation with the surprise constraint.

| Time | Target |
| --- | --- |
| By 10:45 | Demonstrate one replay-backed spoken answer. |
| By 11:15 | Add follow-up, evidence view and second match. |
| By 11:45 | Test the demo and update the README with actual setup, limitations and a short recording or screenshot. |
| Before 12:00 | Verify anonymous GitHub access and submit the repo link on the portal. Round 1 carries 30 marks. |
| 12:30 | Read the actual Snowball twist. Define a failing example, adapt the core experience and retest. |
| 15:00–15:15 | Rehearse, verify the final push and leave a buffer. |
| 15:30 | Stop competition commits. Round 2 carries 70% of the total. The twist accounts for 20 of the final round’s 100 points. |
