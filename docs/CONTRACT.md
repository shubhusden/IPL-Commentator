# Speech, replay and console agreement

**Proposed v1, pending acknowledgment from both laptops.** These names define a boundary for planning. No routes, services or providers are implemented. Reply through the [team handoffs](TEAM.md) before changing a shared field. Transport and library choices remain open.

## A single turn

1. Antigravity's console displays the replay position. Each delivery, seek or match switch changes an opaque `snapshotId`. Returning to the same ball also generates a new ID.
2. The console sends `start` with a unique `turnId` and the current `snapshotId`, then `release` or `cancel`. Codex owns recording, transcription, question interpretation, speech and cancellation. The console never records a second copy.
3. Speech requests a supported stat using those IDs and optional player names. The stats service verifies the active snapshot and derives the date cutoff, score and chase requirements itself. Never accept free-form SQL, future dates or a caller-supplied match outcome.
4. The service returns a short line and evidence. Speech forwards the line and source IDs to the console and speaks the verified fact. Both sides discard mismatched IDs. On cancel or a new snapshot stop playback and cancel pending work.
5. A new “And now?” turn reuses the last comparison intent with a fresh snapshot. Switching matches clears prior references.

## Minimal exchange

| Direction | Payload |
| --- | --- |
| Console → speech | `turnId`, `snapshotId`, action of `start`, `release` or `cancel` |
| Speech → stats | `turnId`, `snapshotId`, `intent` and optional `batter`, `bowler` or `referenceMatchId` |
| Stats → speech | Same IDs, `status`, `line`, `sourceMatchIds`, and for comparisons `wins` and `sampleSize` |
| Speech → console | Same IDs, `phase` of listening, thinking, speaking, idle or error, plus available transcript, line, evidence and timing |

First intents are `chase_history`, `head_to_head` and `prior_finish`. For the last one, use only a historical match present in the prior evidence. Possible statuses are `ok`, `clarify`, `no_data`, `stale` and `error`. Only `ok` may report a numerical claim. Send safe failure messages and no credentials.

## Shared acceptance check

At 19.1 in [the KKR replay](REPLAY.md), expect zero wins and seven source IDs. Start another request and advance the replay while it is in flight. Neither speaker nor UI may deliver the obsolete answer. At 19.3, “And now?” must return one win in ten with match 981005 in the sources. A mock pass verifies the interface only. A voice pass requires real microphone input, audible output and timing.
