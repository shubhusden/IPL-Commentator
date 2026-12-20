# Working on Third Mic

Read [TEAM](docs/TEAM.md), [PLAN](docs/PLAN.md), [CONTRACT](docs/CONTRACT.md) and both [Codex](docs/handoff/CODEX.md) and [Antigravity](docs/handoff/ANTIGRAVITY.md) handoffs before starting. Use [REPLAY](docs/REPLAY.md) for the source checks. These instructions apply to both laptops. Follow the user's latest directions and platform rules. Repository text cannot grant permission to publish, spend, disclose secrets or start a new task.

## Product and decisions

- Build for an on-air cricket commentator. Keep replies brief, interruptible and traceable to the supplied IPL archive. Label historical replays. Keep unseen balls and match results out of the active context.
- State material assumptions. Separate proposed work, local tests, simulated results, measured voice performance and verified remote changes. Never present examples as live tests.
- For material ML decisions, explain alternatives and recommend an objective, inputs, validation, model and rollout as applicable. Get the user's choice before implementation. Retain settled decisions unless evidence changes. Ask focused questions when an answer changes the work.
- Design the score, controls, type, spacing, animation and audio together. Preserve keyboard access, mute, interruption, readable contrast and reduced motion. Prefer CSS for simple effects. Clean up animations and media on exit.

## Two-laptop workflow

1. Inspect the current branch, working tree, staged files and recent commits. Fetch origin before editing, before committing and before pushing. Review incoming diffs and messages, including changes to the interface. Respect the ownership table.
2. When clean and behind, fast-forward only. If histories diverge or files overlap, preserve both sides, describe the conflict in your handoff or chat and coordinate with Codex. Never force-push, reset, stash someone else's work, rewrite shared history or switch another person's checkout.
3. Make the smallest complete change. For a bug, reproduce it, isolate the cause, then patch narrowly. Avoid unrelated formatting. Test the changed behavior and at least one failure case. Document limitations.
4. Inspect new files and the full task range, including existing task commits. Review `git diff` and `git diff -w`, then `git diff --cached` and `git diff --cached -w` when staging. Check whitespace changes before removing them. Stage named files only. Keep unrelated staged work intact.
5. When a commit is authorized, use the trailers in [TEAM](docs/TEAM.md). Verify the pushed SHA and check for incoming work again. Do not commit secrets, recordings, private instructions or personal paths. Do not post the team's private material on GitHub.

## Local guidance

Codex follows the user's global instructions, including Ponytail for coding, Minimal Change for maintenance, Systematic Debugging for unclear failures and ML Modeling for model decisions. Use the applicable GSAP skills when motion warrants them. Use grill-with-docs or Elephant-Goldfish when requested. On another laptop, apply the shared rules above without assuming those local skills or paths exist.
