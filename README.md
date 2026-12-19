# Voice Virtual Agent, Part 2: Rule-Based Hospital Appointment Agent

A voice agent in Python that listens through your microphone, understands the caller with **rule-based NLU** (no LLM), reads and updates a **SQLite** database, and talks back with **Deepgram** streaming speech-to-text and text-to-speech.

This is the code for **Part 2** of the Voice AI Agent series on [learnuccollab.com](https://learnuccollab.com). The blog post explains the code & architecture in much greater detail so don't forget to visit it.

- **Blog post**: [Voice Virtual Agent: Rule-Based NLU, SQLite and Deepgram in Python (Part 2)](https://learnuccollab.com/2026/12/18/voice-virtual-agent-rule-based-nlu-sqlite-python-part-2/)
- **YouTube video**: Currently work in progress. Meanwhile check out other [videos](https://www.youtube.com/@learnuccollab)
- **Part 1** - [Voice Virtual Agent Basics: Streaming STT and TTS with Deepgram in Python (Part 1)](https://learnuccollab.com/2026/11/29/voice-ai-agent-basics-streaming-stt-and-tts-with-deepgram-in-python/)

> **All patient data in this project is synthetic.** This is a learning and test-bed project. It is not safe to put in front of real patients (see [Limitations](#limitations)).

---

## What it does

- Greets the caller and offers three topics: **appointments**, **clinic hours and location**, or **medical records**
- **Clinic hours and address** are read from the database, with no verification needed
- **Verifies the caller** (date of birth and last name, with tolerance for small spelling slips) before touching any patient data
- **Appointments:** check, book, reschedule and cancel, each with a spoken confirmation
- **Medical records:** says honestly that records are not connected yet, and offers a person
- **Emergency safety net:** checks every turn for emergency or self-harm language, speaks a safety message and ends the call
- Handles **silence** (reprompts after 8 seconds), **misunderstandings** (reprompts twice, then hands over to a person) and **"agent"** requests at any point
- **Barge-in** (interrupting the agent) is available but off by default

There is no LLM anywhere. Every sentence the agent speaks is a fixed template filled with values from the database, so it cannot invent facts.

---

## How it fits together

<img width="1462" height="832" alt="Fig 1" src="https://github.com/user-attachments/assets/439dca3f-519b-41fc-bc56-9013e3a1a583" />


The rule the code follows: **the call core knows nothing about microphones or Webex, and the agent knows nothing about audio.** An adapter hands the core two functions, `read_chunk()` and `play_chunk()`. `audio_local.py` provides them from your laptop. A Webex Contact Center adapter can provide the same two later.

### Files

| File | Job |
|---|---|
| `run_local.py` | Starts one call using your mic and speakers |
| `audio_local.py` | The adapter for the laptop mic and speaker (PyAudio) |
| `call.py` | The call core: one call, three asyncio tasks (mic to Deepgram, Deepgram text to turns, conversation) |
| `deepgram_io.py` | The only file that talks to Deepgram. To change speech vendor, rewrite this file |
| `config.py` | Every setting in one place |
| `agent.py` | The conversation: states, session memory, retries, escalation |
| `nlu.py` | Turns words into meaning: intents, dates, names, yes or no, "the second one", emergency check |
| `hospital_db.py` | The data layer: the only code that touches SQLite |

---

## Quick start

### 1. Requirements

- **Python 3.12** (PyAudio installs most smoothly on it, particularly on Windows)
- A microphone and **headphones** (strongly recommended, see [Echo](#echo-and-barge-in))
- A free [Deepgram](https://deepgram.com) account and API key

### 2. Install

```bash
pip install deepgram-sdk pyaudio
```

`httpx` and `websockets` come with the Deepgram SDK.

### 3. Add your key

Create `config.json` next to the code:

```json
{
  "deepgram_api_key": "your_key_here"
}
```

### 4. The database

The agent does **not** create the database. It opens an existing `hospital.db` next to the code. You can download the one from the repo and modify the dates. Appointment times must be in the future

### 5. Run it

```bash
python run_local.py
```

Say "bye" or "exit" to end the call, or press `Ctrl+C`.

### Synthetic patients

| Last name | Date of birth |
|---|---|
| Gupta | 1985-03-14 |
| Smith | 1972-11-02 |
| Anderson | 1990-07-23 |
| Smith | 1968-01-30 |
| Hernandez | 1995-05-19 |

### Things to try

- "What are your hours?" (no verification needed)
- "I'd like to book an appointment." Then give a date of birth and last name, pick a department, pick a time, and confirm
- "Check my appointments", then "reschedule the cardiology one"
- Give a wrong date of birth three times (the agent will play a message to indicate handing over the call to a person)
- Stay silent for eight seconds
- Say something the rules do not know, twice
- "I need my medical records"

---

## Configuration

All settings are in `config.py`.

| Setting | Default | What it does |
|---|---|---|
| `ENDPOINTING_MS` | 900 | Silence before Deepgram may end the turn. Lower is snappier but may cut callers off |
| `UTTERANCE_END_MS` | 1000 | A second end-of-turn signal from Deepgram (1000 is its minimum) |
| `FLUSH_SECONDS` | 1.2 | Last resort: finalised text pending plus this much quiet ends the turn |
| `NO_INPUT_SECONDS` | 8 | Silence after the agent finishes before it reprompts |
| `BARGE_IN` | `False` | Let the caller interrupt the agent mid-sentence |
| `TAIL_SECONDS` | 0.3 | With barge-in off: wait for the last audio to leave the sound card |
| `STT_MODEL` | `nova-3` | Deepgram speech-to-text model |
| `TTS_VOICE` | `aura-2-thalia-en` | Deepgram text-to-speech voice |
| `KEYTERMS` | departments, doctors, key phrases | Words to boost in recognition. **Keep these in step with your database** |
| `PREBUFFER_MS` | 150 | Reply audio collected before playback starts. Raise it if audio stutters |
| `MAX_TTS_FAILURES` | 2 | Consecutive speech failures before the call is abandoned |

Retry limits (`MAX_RETRIES`, `MAX_VERIFY_FAILURES`) are at the top of `agent.py`.

### Echo and barge-in

By default the mic is **muted while the agent talks**: silence is sent to Deepgram and anything transcribed in that window is discarded. That avoids echo by not listening, and it means callers cannot interrupt.

Set `BARGE_IN = True` to let real audio flow during playback. Caller speech then cancels the agent's audio mid-sentence. **Use headphones**, otherwise the agent will hear its own voice from your speakers and interrupt itself. **This project does not include echo cancellation.**

---

## The database contract

The agent is a guest in the database. On startup, `hospital_db.check_schema()` verifies that these tables and columns exist and lists every problem in one plain-English error. Extra tables and columns are fine.

| Table | Columns the agent needs |
|---|---|
| `patients` | `patient_id`, `first_name`, `last_name`, `dob` |
| `appointments` | `appt_id`, `patient_id`, `department`, `doctor`, `start`, `status` |
| `slots` | `slot_id`, `department`, `doctor`, `start`, `taken` |
| `clinic_info` | `info_key`, `info_value` |
| `audit_log` | `ts`, `session_id`, `event`, `detail` |
| `turns` | `ts`, `session_id`, `caller`, `reply` |

Notes:

- Dates are ISO 8601 text: `YYYY-MM-DD` for dates and `YYYY-MM-DDTHH:MM` for date-times
- `appointments.status` is `scheduled` or `cancelled`
- Every query is parameterized, and every change is scoped to the verified patient
- Claiming a slot is atomic (`UPDATE ... WHERE taken = 0`), so two callers cannot get the same slot
- The audit log records events such as `verify_ok`, `book` and `emergency`, never names or dates of birth
- The database file is opened with `mode=rw`, so a wrong path fails loudly instead of silently creating an empty database

---

### Rule-based NLU

`nlu.py` is plain functions, word lists and regular expressions. **The order of checks in `parse_request()` matters**, because it decides which intent wins when a phrase fits several. For example, "cancel my appointment" must match cancel before it can match the vague "appointments" topic. Phrases nobody wrote a rule for are a no-match, and the agent reprompts. That brittleness is the cost of this approach.

---

## Limitations

- **Verification is weak** for real healthcare (date of birth plus last name)
- **Transcripts are stored without redaction** in the `turns` table. Redact personal details before storing in production
- **A transfer is only a flag in the session.** Nothing routes the call anywhere yet
- **Medical records are not connected**
- **Sessions live in memory** and are lost on restart
- **Rule-based language understanding** is brittle with unusual phrasing
- **Local only:** no telephony, no DTMF, no echo cancellation, and text-to-speech is an HTTPS stream rather than a WebSocket

---

## Troubleshooting

| Symptom | What to check |
|---|---|
| `Cannot start: Database file not found` | `hospital.db` must be next to the code. See step 4 |
| `PyAudio` fails to install | Use Python 3.12. On Windows this avoids most build problems |
| The agent never hears you | Check your default microphone, and that `config.json` holds a valid Deepgram key |
| Audio stutters | Raise `PREBUFFER_MS` |
| Turns end too early or too late | Tune `ENDPOINTING_MS`. The log shows which signal ended each turn |
| No appointment times offered | The `slots` table needs open rows with `start` in the future |
