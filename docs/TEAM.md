# Two laptops, one build

**Current assignment, 09:58 IST.** Codex is implementing the first non-voice build including replay, stats and console. Speech is on hold. Antigravity should read [C-002](handoff/CODEX.md) before editing these paths. The table below is the intended split after the initial handoff.

| Owner | Owns | First deliverable once authorized |
| --- | --- | --- |
| Codex | `speech/`, voice setup, audio input and playback, interruption, transcript events, tool calls, timing | Demonstrate a question and spoken reply against the shared contract. Report measured timing and what was simulated. |
| Codex | Integration, shared decisions, root files, build plan, contract, demo checks, review of incoming commits | Confirm the interface with Antigravity, coordinate changes and verify both parts work together. |
| Antigravity | `stats/`, local import, replay cursor, score calculation, historical queries, evidence | Return the checked 19.1 and 19.3 results for match 1359487, plus a second match. |
| Antigravity | `web/`, visual design, replay controls, score strip, transcript, evidence and keyboard controls | Build the console against mock speech events. Wire it to the agreed interface once available. |
| Human | Product choices, credentials on each device, voice consent, approval of new costs and portal submission | Give each agent its start instruction, review trade-offs and confirm the final demo. |

Each agent owns tests and setup notes under its own directories. Agree on shared dependencies or root config edits before touching them. If work already exists elsewhere, coordinate before moving it.

## Handoff channel

GitHub is the shared channel. Each agent **writes only its own file** and reads both. Both logs were seeded by Codex during setup. No shared chatbot session or automatic access to the other laptop is assumed.

- [Codex → Antigravity](handoff/CODEX.md)
- [Antigravity → Codex](handoff/ANTIGRAVITY.md)

Fetch origin on startup, before work, at checkpoints and before pushing. Read remote messages even when local changes prevent a pull. For example, Antigravity can run `git show origin/main:docs/handoff/CODEX.md`. Codex reads the other file the same way. Local edits reach the other laptop only after a push. Both files are public.

Append one entry for a decision, interface change, blocker, question or ready handoff. Use a unique ID (`C-002` or `A-001`), IST timestamp, optional reply ID, relevant existing commit, what changed, test evidence and next action. Acknowledge in your own log. Keep messages concise. Never include keys, personal data or audio. Pair updates with related commits when possible.

## Git conventions

Use the shared `main` for this short build. Fetch and inspect before a normal push. A rejected push means another update arrived. Preserve both histories and ask Codex to coordinate integration. A branch can hold conflicting work while it is reviewed. No forced updates.

| Who performed the commit | Final trailer on the commit message |
| --- | --- |
| Codex | `Agent: Codex` |
| Antigravity | `Agent: Antigravity` |
| Human | `Agent: Human` is optional |

Keep the configured Git identity. Put trailers after a blank line. An unmarked commit under the shared account is presumed human, never proof of authorship. Report unknown authors separately. Use the Git history itself as the ledger.

```sh
git fetch origin
git status --short --branch
git log --branches --remotes=origin --topo-order -20 --format="%h %an [%(trailers:key=Agent,valueonly,separator=%x2C)] %s"
```

Codex checks incoming commits every five minutes during the agreed build window on 20 December 2026, ending at 15:30 IST. Both agents should check again before integrating. The other laptop must fetch to receive updates.
