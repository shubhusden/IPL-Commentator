# Third Mic build plan

## The job between deliveries

An English-speaking commentator needs one relevant fact before the next delivery. Hold a key, ask a short question and hear the key fact within five seconds of release. Keep one silent suggestion visible while the commentator is on air. Speech goes to the headset on request.

The agreed scope is a historical IPL replay with follow-ups, timed voice tests and source checks. The desk uses Polars and FastAPI with a local browser console. Codex owns voice and integration. Antigravity owns independent QA for Phases 3–5. See [ownership](TEAM.md), [interface](CONTRACT.md) and [reference matches](REPLAY.md).

## Implementation order once authorized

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
| 15:30 | Stop competition commits. Round 2 carries 70 marks, including 14 for the twist. |
