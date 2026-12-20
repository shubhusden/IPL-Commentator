# Third Mic

**A private voice assistant for IPL commentators between deliveries.**

**[Try the live demo](https://third-mic-ipl.vercel.app/)** · No sign-in, setup or API key required.

The demo uses our hosted API for IPL stats and our ElevenLabs account for voice. Voice questions use the team's credits. Our API keys stay on the server.

**Team El Bicho** · Subham Sai ([@shubhusden](https://github.com/shubhusden)) · [MIT code license](LICENSE) · [Design plan](docs/PLAN.md)

Kolkata need 28 off five. A commentator asks, “Has anyone won from here?” Two sixes later they ask, “And now?” Third Mic checks the new score and speaks one short, sourced line into the headset.

> **19.1 overs** · “Seven previous chases needed 28 off five. No wins.”
>
> **19.3 overs** · “Once in ten. Dhoni did it for Pune in 2016.”

These are historical counts from the supplied archive. They compare exact runs needed and legal balls left, regardless of wickets.

## Try a voice question

Use a headset in desktop Chrome. Press **Space**, grant microphone permission if prompted, and wait for the spoken introduction. Say **“Hello Vikram”**, then “Take me to GT versus KKR 2023”. Pick a date if asked. Say “Go to over 19 point 1”, “Has anyone won from here?” and “Sources”.

- Say “Auto cues on” to hear a short fact after each “Next ball”. Say “Auto cues off” to return to score updates only. Try “This partnership”, “Matchup”, “How many catches has Dhoni taken?” and “Who won the Orange Cap in 2017?”.
- Say “Stop” during playback or press **Escape**. Say “Repeat”, “Previous ball”, “Switch match” or “Help”. Say “Microphone off” or press **Space** to release the mic. “Go to sleep” keeps browser wake recognition armed.
- Replay history excludes the active date and later games. “Switch to archive” deliberately includes later results. Say “Back to replay” before resuming commentary.
- Browser speech recognition may use the browser vendor's servers. If it fails, **Space** retries. When configured, **F8** opts into sending detected speech clips to ElevenLabs for transcription, which uses credits. In that mode, interrupt by speaking into the headset, then repeat your command after the tone. Sleep ends cloud capture.

Vikram routes transcripts through the local cricket parser. FastAPI computes the answers from the supplied CSVs. Run `node --test web/tests/vikram.test.mjs` for simulated voice controls. The optional visual desk has a separate push-to-talk path.

Browse 1,192 eligible IPL chases, step through deliveries, compare a chase to earlier matches, inspect the evidence and save lines in this tab. Voice uses ElevenAgents with Gemini 3.5 Flash Lite for question routing. FastAPI computes the answer from the IPL archive. ElevenLabs reads that exact line. The typed shortcuts work without an API key.

![Third Mic answering a spoken question about KKR needing 28 off five with three wickets left](docs/replay-desk.png)

### Run the console

Use Python 3.13, extract the three supplied CSVs into `data/` and run these commands in PowerShell from the repository root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn stats.api:app --host 127.0.0.1 --port 8765
```

Open [the local console](http://127.0.0.1:8765/). Run `.\.venv\Scripts\python.exe -m pytest -q` in a second terminal. On macOS or Linux use `.venv/bin/python`. Use one local server per commentator. Tabs on the same server share the replay position.

1. Choose GT v KKR on 9 April 2023, match **1359487**. Start at KKR 177/7. Type **Rinku vs Dayal**, then **Has anyone won from here?** Open the seven supporting matches.
2. Advance two deliveries with **Next ball**. Ask **And now?** and **How did he finish?**
3. Play to the end for the closing line. Select **Change match** and choose the other featured chase, Gujarat vs Hyderabad.

The arrow keys step one delivery, **P** toggles replay, **R** resets, **/** focuses questions and **Escape** interrupts. Use the question mark in the input to see supported text shortcuts.

### Optional visual desk and hosted voices

Use a headset and desktop Chrome. For a new installation, follow the [private agent setup](docs/CONTRACT.md#private-agent-setup). Put these values in an ignored `.env` at the repository root. Never commit credentials or put them in browser code.

```dotenv
ELEVENLABS_API_KEY=
ELEVENLABS_AGENT_ID=
ELEVENLABS_VOICE_ID=
ELEVENLABS_VIKRAM_ID=
```

Set the default voice ID to Vidhita and the alternate to Vikram. The desk offers both in one selector.

1. Tap **Talk**, allow the mic and wait for **Listening**. Ask a short question and tap **Send**. You can also hold **V** or hold **Space** with focus on the page, then release. Questions are limited to 12 seconds.
2. Press **Escape** to cancel. The speaker button mutes answers. Changing the delivery stops the current turn. If audio fails, any verified line stays visible.
3. Tap **Heard it** or press **F** as you hear the key fact. **Trials** shows release-to-playback timing, manual fact marks, failures, interruptions and sources. Review accuracy separately. Reloading clears the trial history.

Only explicit voice turns use provider credits. The question goes to ElevenAgents for transcription and routing. ElevenLabs also receives the verified line for speech synthesis. The archive stays on the stats server. A user who opens the published site can use speech while credits last. Voice can be busy if two people speak at once. Text remains available.

### Hosting

The Vercel FastAPI entry point is `app.py`. Deploy from a private staging directory containing the entry point, `vercel.json`, `requirements.txt`, the Python sources in `stats/` and `speech/`, and `web/`. Add `data/ipl.zip` containing only the three CSVs at the ZIP root. Set the four ElevenLabs variables and a long random `THIRD_MIC_SESSION_SECRET` as sensitive server variables in Vercel. Never upload the local `.env` or add the archive to Git.

The hosted desk keeps replay progress separate per tab. It limits session starts and playback requests to 15 each per minute per address on each worker. These limits are local to each worker. Keep account overages disabled and monitor the provider for the actual credit balance.

- **Both laptops** — Read [AGENTS.md](AGENTS.md), [ownership and handoffs](docs/TEAM.md) and both linked inboxes first.
- **Build** — [Plan and milestones](docs/PLAN.md) and [speech integration agreement](docs/CONTRACT.md).
- **Demo** — [Replay script and source checks](docs/REPLAY.md).

## Why voice fits the commentary box

A commentator watching the next delivery has little time to filter a stats table. The desk offers one silent suggestion between balls. Hold a key to ask privately, release for a short answer, or tap the sources to check exactly which games support it. Stepping to another ball stops old audio. The [design plan](docs/PLAN.md) covers existing tools, the archive computations, the evaluation and the Snowball handoff.

**Limitations** · This is a historical replay. It does not ingest live matches or forecast wins. The assistant supports a bounded set of cricket questions. Speech recognition, names and network delays can affect accuracy and timing. The 20 unseen spoken trials are an evaluation target, never an answer bank.

## Data

Data from [cricsheet.org](https://cricsheet.org/), supplied for Blind Build under [ODC-By 1.0](https://opendatacommons.org/licenses/by/1-0/). This archive covers 19 seasons, 1,243 matches and 295,732 deliveries through 31 May 2026. Coverage may have gaps.

For local development, place `deliveries.csv`, `matches.csv` and `match_players.csv` directly under `data/` on each laptop. Keep private recordings, credentials and the original ZIP out of Git.
