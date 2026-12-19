from deepgram import AsyncDeepgramClient
import config

def open_stt():
    # Open the streaming speech-to-text WebSocket.
    client = AsyncDeepgramClient(api_key=config.DEEPGRAM_API_KEY)
    return client.listen.v1.connect(
        model=config.STT_MODEL,
        language="en",
        smart_format=True,               # "March 14th, 1985" instead of words
        interim_results=True,            # live partial text.. needed for UtteranceEnd and barge-in
        endpointing=config.ENDPOINTING_MS,
        utterance_end_ms=config.UTTERANCE_END_MS,
        encoding="linear16",
        sample_rate=config.MIC_RATE,
        channels=1,
        keyterm=config.KEYTERMS,
    )


async def stt_events(stt):
    # Turn Deepgram's messages into simple tuples:
    # ("partial", text, False)            a guess that may still change
    # ("final", text, speech_final)       settled text; speech_final True = Deepgram says the turn ended
    # ("utterance_end", "", False)        Deepgram says the caller has stopped talking

    async for message in stt:
        if isinstance(message, bytes):
            continue
        kind = getattr(message, "type", None)
        if kind == "Results":
            text = message.channel.alternatives[0].transcript
            if text:
                yield ("final" if message.is_final else "partial", text, bool(message.speech_final))
        elif kind == "UtteranceEnd":
            yield ("utterance_end", "", False)
        elif kind == "Error":
            raise RuntimeError(f"Deepgram STT error: {message}")


async def close_stt(stt):
    try:
        await stt.send_close_stream()
    except Exception:
        pass                              # already closed; nothing to do


async def tts_stream(http, text):
    # Yield raw 16-bit PCM audio (config.TTS_RATE) for this text as it is generated.
    headers = {"Authorization": f"Token {config.DEEPGRAM_API_KEY}", "Content-Type": "application/json"}
    async with http.stream("POST", config.TTS_URL, json={"text": text}, headers=headers) as response:
        if response.status_code != 200:
            body = (await response.aread()).decode(errors="replace")
            raise RuntimeError(f"TTS error {response.status_code}: {body}")
        async for chunk in response.aiter_bytes(4096):
            if chunk:
                yield chunk
