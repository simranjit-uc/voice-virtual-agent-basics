import os, json

with open("config.json", "r") as f:
    config_json = json.load(f)

DEEPGRAM_API_KEY = config_json["deepgram_api_key"]

def require_key():
    if not DEEPGRAM_API_KEY:
        raise RuntimeError('DEEPGRAM_API_KEY is not set.')

# =============================================================================
# Turn-taking (the "dead air" controllers)
# =============================================================================
ENDPOINTING_MS = 900        # silence after which Deepgram may end the turn (speech_final)
UTTERANCE_END_MS = 1000     # second end-of-turn signal from Deepgram
FLUSH_SECONDS = 1.2         # last resort: text pending + this much quiet = end of turn
NO_INPUT_SECONDS = 8        # silence after the agent finishes before it reprompts

# =============================================================================
# Barge-in
# True : caller can interrupt the agent mid-sentence. Use HEADPHONES, or the agent will
#        hear its own voice from the speakers and interrupt itself.
# False: mic is muted (silence sent) while the agent talks. Safe with speakers.
# =============================================================================
BARGE_IN = False
TAIL_SECONDS = 0.3          # only when BARGE_IN is False: let the last audio leave the sound card

# =============================================================================
# Deepgram
# =============================================================================
STT_MODEL = "nova-3"
TTS_VOICE = "aura-2-thalia-en"
KEYTERMS = ["Cardiology", "Dermatology", "Orthopedics", "reschedule", "cancel", "book", "appointment",
            "appointments", "medical records", "test results", "clinic hours", "agent",
            "Dr. Singh", "Dr. Andrews", "Dr. Green"]      # department and doctor names
TTS_TIMEOUT = 30            # seconds, for each text-to-speech request
PREBUFFER_MS = 150          # TTS audio collected before playback starts

# =============================================================================
# Audio format every adapter must deliver / accept (16-bit mono PCM)
# =============================================================================
MIC_RATE = 16000            # Hz, audio coming IN from the caller
MIC_CHUNK_FRAMES = 1024     # samples per mic read (about 64 ms)
TTS_RATE = 24000            # Hz, audio going OUT to the caller
BYTES_PER_SAMPLE = 2

TTS_URL = (f"https://api.deepgram.com/v1/speak?model={TTS_VOICE}"
           f"&encoding=linear16&container=none&sample_rate={TTS_RATE}")

MAX_TTS_FAILURES = 2        # consecutive speech failures before the call is abandoned
