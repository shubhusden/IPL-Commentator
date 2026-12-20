# Third Mic

**A private voice assistant for IPL commentators between deliveries.**

Kolkata need 28 off five. A commentator asks, “Has anyone won from here?” Two sixes later they ask, “And now?” Third Mic checks the new score and speaks one short, sourced line into the headset.

> **19.1 overs** · “Seven previous chases needed 28 off five. No wins.”
>
> **19.3 overs** · “Once in ten. Dhoni did it for Pune in 2016.”

These are historical counts from the supplied archive. They compare exact runs needed and legal balls left, regardless of wickets.

## Start here

The **replay desk** runs locally. Browse 1,192 eligible IPL chases, step through deliveries, compare a chase to earlier matches, inspect the evidence and save lines in this tab. Voice uses ElevenAgents with Gemini 3.5 Flash Lite for question routing. FastAPI computes the answer from the IPL archive. ElevenLabs reads that exact line. The typed shortcuts work without an API key.

![Third Mic answering a spoken question about KKR needing 28 off five with three wickets left](docs/replay-desk.png)

### Run the console

Use Python 3.13, extract the three supplied CSVs into `data/` and run these commands in PowerShell from the repository root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn stats.api:app --host 127.0.0.1 --port 8765
```

Open [the local console](http://127.0.0.1:8765/). Run `.\.venv\Scripts\python.exe -m pytest -q` in a second terminal. On macOS or Linux use `.venv/bin/python`. Use one local server per commentator. Tabs on the same server share the replay position.

1. Start at KKR 177/7. Type **Rinku vs Dayal**, then **Has anyone won from here?** Open the seven supporting matches.
2. Advance two deliveries with **Next ball**. Ask **And now?** and **How did he finish?**
3. Play to the end for the closing line. Open **Match library** and choose the other featured chase, Gujarat vs Hyderabad.

The arrow keys step one delivery, **P** toggles replay, **R** resets, **/** focuses questions and **Escape** interrupts. Use the question mark in the input to see supported text shortcuts.

### Ask by voice

Use a headset and desktop Chrome. For a new installation, follow the [private agent setup](docs/CONTRACT.md#private-agent-setup). Put these values in an ignored `.env` at the repository root. Never commit credentials or put them in browser code.

```dotenv
ELEVENLABS_API_KEY=
ELEVENLABS_AGENT_ID=
ELEVENLABS_VOICE_ID=
```

1. Tap **Talk**, allow the mic and wait for **Listening**. Ask a short question and tap **Send**. You can also hold **V** or hold **Space** with focus on the page, then release. Questions are limited to 12 seconds.
2. Press **Escape** to cancel. The speaker button mutes answers. Changing the delivery stops the current turn. If audio fails, any verified line stays visible.
3. Tap **Heard it** or press **F** as you hear the key fact. **Trials** shows release-to-playback timing, manual fact marks, failures, interruptions and sources. Review accuracy separately. Reloading clears the trial history.

Only explicit voice turns use provider credits. The question goes to ElevenAgents for transcription and routing. ElevenLabs also receives the verified line for speech synthesis. The archive stays on this machine. This single-user demo uses same-origin loopback requests. A public deployment needs authentication, usage limits and separate replay state for each commentator.

- **Both laptops** — Read [AGENTS.md](AGENTS.md), [ownership and handoffs](docs/TEAM.md) and both linked inboxes first.
- **Build** — [Plan and milestones](docs/PLAN.md) and [speech integration agreement](docs/CONTRACT.md).
- **Demo** — [Replay script and source checks](docs/REPLAY.md).

## Data

Data from [cricsheet.org](https://cricsheet.org/), supplied for Blind Build under [ODC-By 1.0](https://opendatacommons.org/licenses/by/1-0/). This archive covers 19 seasons, 1,243 matches and 295,732 deliveries through 31 May 2026. Coverage may have gaps.

For local development, place `deliveries.csv`, `matches.csv` and `match_players.csv` directly under `data/` on each laptop. Keep private recordings, credentials and the original ZIP out of Git.
