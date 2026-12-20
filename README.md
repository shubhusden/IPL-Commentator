# Third Mic

**A private voice assistant for IPL commentators between deliveries.**

Kolkata need 28 off five. A commentator asks, “Has anyone won from here?” Two sixes later they ask, “And now?” Third Mic should use the new score and speak one short, sourced line into the headset.

> **19.1 overs** · “Seven previous chases needed 28 off five. No wins.”
>
> **19.3 overs** · “Once in ten. Dhoni did it for Pune in 2016.”

These are historical counts from the supplied archive. They compare exact runs needed and legal balls left, regardless of wickets.

## Start here

This is the planning checkpoint. The match figures have been checked. The app and voice latency have yet to be tested.

- **Both laptops** — Read [AGENTS.md](AGENTS.md), [ownership and handoffs](docs/TEAM.md) and both linked inboxes first.
- **Build** — [Plan and milestones](docs/PLAN.md) and [speech integration agreement](docs/CONTRACT.md).
- **Demo** — [Replay script and source checks](docs/REPLAY.md).

## Data

Data from [cricsheet.org](https://cricsheet.org/), supplied for Blind Build under [ODC-By 1.0](https://opendatacommons.org/licenses/by/1-0/). This archive covers 19 seasons, 1,243 matches and 295,732 deliveries through 31 May 2026. Coverage may have gaps.

For local development, place `deliveries.csv`, `matches.csv` and `match_players.csv` directly under `data/` on each laptop. Keep private recordings, credentials and the original ZIP out of Git.
