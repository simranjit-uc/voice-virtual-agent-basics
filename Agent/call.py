import asyncio
import logging
import time

import httpx

import agent
import config
import deepgram_io
import hospital_db as data

log = logging.getLogger("call")

# =============================================================================
# Per-call state
# =============================================================================

def new_call(session_id):
    return {
        "session_id": session_id,
        "turns": asyncio.Queue(),        # finished turns: (text, how_it_ended, timestamp)
        "text": [],                      # final pieces of the turn being heard (the notepad)
        "flush_timer": None,             # fallback timer handle
        "last_heard": time.monotonic(),  # last time the caller made recognized sound
        "speaking": False,               # True while the agent is talking
        "interrupt": asyncio.Event(),    # set when the caller barges in
        "tts_failures": 0,
    }


def cancel_flush(call):
    if call["flush_timer"]:
        call["flush_timer"].cancel()
        call["flush_timer"] = None


def end_turn(call, how):
    cancel_flush(call)
    if call["text"]:
        call["turns"].put_nowait((" ".join(call["text"]).strip(), how, time.monotonic()))
        call["text"].clear()


# =============================================================================
# Task 1: caller audio -> Deepgram
# =============================================================================

async def pump_mic(call, stt, read_chunk):
    # Mic to Deepgram. Forward audio continuously.
    # When muting for echo, send silence (it also keeps Deepgram's socket alive)
    while True:
        chunk = await read_chunk()
        if chunk is None:
            return                                   # caller hung up
        if call["speaking"] and not config.BARGE_IN:
            chunk = bytes(len(chunk))
        await stt.send_media(chunk)


# =============================================================================
# Task 2: Deepgram text -> finished turns
# =============================================================================

async def listen(call, stt):
    # Deepgram sends text back. Assemble Deepgram's fragments into turns.
    # Three independent signals can end a turn.
    loop = asyncio.get_running_loop()

    async for kind, text, speech_final in deepgram_io.stt_events(stt):
        if call["speaking"]:
            if not config.BARGE_IN:
                continue                             # that is our own voice or echo.. so ignore
            call["interrupt"].set()                  # caller is talking over the agent

        if kind == "utterance_end":                  # signal 2: Deepgram says they stopped
            end_turn(call, "utterance_end")
            continue

        call["last_heard"] = time.monotonic()
        cancel_flush(call)                           # they are still talking: restart the fallback

        if kind == "final":
            call["text"].append(text)
            if speech_final:                         # signal 1: Deepgram's endpointing
                end_turn(call, "speech_final")
            else:                                    # signal 3: fallback timer
                call["flush_timer"] = loop.call_later(config.FLUSH_SECONDS, end_turn, call, "flush")


# =============================================================================
# Task 3: the conversation
# =============================================================================

async def speak(call, http, text, play_chunk, timing):
    # Stream TTS audio to the caller as it is generated. Records when the first audio went out.
    prebuffer = int(config.TTS_RATE * config.BYTES_PER_SAMPLE * config.PREBUFFER_MS / 1000)
    pending, leftover = bytearray(), b""

    async for chunk in deepgram_io.tts_stream(http, text):
        buf = leftover + chunk
        usable = len(buf) - (len(buf) % config.BYTES_PER_SAMPLE)   # keep whole 2-byte samples
        pending.extend(buf[:usable])
        leftover = buf[usable:]
        if "first_audio" not in timing and len(pending) < prebuffer:
            continue
        timing.setdefault("first_audio", time.monotonic())
        await play_chunk(bytes(pending))
        pending.clear()

    if pending:
        timing.setdefault("first_audio", time.monotonic())
        await play_chunk(bytes(pending))


async def say(call, http, text, play_chunk):
    """
    Speak one reply. Returns (ok, interrupted, timing).
    With barge-in on, the caller's speech cancels the audio mid-sentence.
    """
    log.info("Agent: %s", text)
    timing = {"start": time.monotonic()}
    call["speaking"] = True
    call["interrupt"].clear()
    if not config.BARGE_IN:
        cancel_flush(call)
        call["text"].clear()

    speak_task = asyncio.create_task(speak(call, http, text, play_chunk, timing))
    interrupt_task = asyncio.create_task(call["interrupt"].wait())
    try:
        await asyncio.wait({speak_task, interrupt_task}, return_when=asyncio.FIRST_COMPLETED)
        interrupted = not speak_task.done()
    finally:
        interrupt_task.cancel()
        if not speak_task.done():
            speak_task.cancel()

    outcome = (await asyncio.gather(speak_task, return_exceptions=True))[0]
    ok = True
    if interrupted:
        log.info("  [caller interrupted]")
    elif isinstance(outcome, BaseException):
        log.warning("speech failed: %s", outcome)
        ok = False

    if not config.BARGE_IN:
        await asyncio.sleep(config.TAIL_SECONDS)     # let the tail leave the sound card
        call["text"].clear()
    call["speaking"] = False
    call["last_heard"] = time.monotonic()            # the no-input clock starts when the agent stops
    return ok, interrupted, timing


async def next_turn(call):
    """Wait for a finished turn. Returns the turn, or None if the caller stayed silent too long."""
    while True:
        quiet = time.monotonic() - call["last_heard"]
        if quiet > config.NO_INPUT_SECONDS and not call["text"] and call["turns"].empty():
            return None
        try:
            return await asyncio.wait_for(call["turns"].get(), timeout=0.25)
        except asyncio.TimeoutError:
            continue


def log_turn_safely(session_id, caller_text, reply):
    try:
        data.log_turn(session_id, caller_text, reply)
    except Exception:
        log.exception("could not log turn")          # losing a log line must never drop a call


async def conversation(call, http, play_chunk):
    """The call itself. Returns how it ended: goodbye, transfer or error."""
    session_id = call["session_id"]
    session = agent.get_session(session_id)

    reply = agent.start_call(session_id)
    ok, _, _ = await say(call, http, reply, play_chunk)
    log_turn_safely(session_id, "", reply)
    failures = 0 if ok else 1

    while not session["ended"]:
        turn = await next_turn(call)

        t_think = time.monotonic()
        if turn is None:
            log.info("(no input)")
            caller_text, how, ended_at = "", None, None
            reply = agent.no_input(session_id)
        else:
            caller_text, how, ended_at = turn
            log.info("You said: %s", caller_text)
            reply = agent.respond(session_id, caller_text)
        think = time.monotonic() - t_think

        ok, interrupted, timing = await say(call, http, reply, play_chunk)
        if ended_at and "first_audio" in timing:
            log.info("  [turn ended by %s -> first audio %.2fs (think %.3fs + speech %.2fs)]",
                     how, timing["first_audio"] - ended_at + think,
                     think, timing["first_audio"] - timing["start"])
        log_turn_safely(session_id, caller_text, reply)

        failures = 0 if ok else failures + 1
        if failures >= config.MAX_TTS_FAILURES:
            return "error"

    return session["end_reason"]


# =============================================================================
# One call, start to finish
# =============================================================================

def task_failed(task):
    return task.done() and not task.cancelled() and task.exception() is not None


async def handle_call(session_id, read_chunk, play_chunk):
    """Run one call. Returns how it ended: goodbye, transfer, hangup or error."""
    config.require_key()
    call = new_call(session_id)
    reason = "error"

    try:
        async with httpx.AsyncClient(timeout=config.TTS_TIMEOUT) as http:
            async with deepgram_io.open_stt() as stt:
                tasks = {
                    "mic": asyncio.create_task(pump_mic(call, stt, read_chunk)),
                    "listen": asyncio.create_task(listen(call, stt)),
                    "convo": asyncio.create_task(conversation(call, http, play_chunk)),
                }
                try:
                    await asyncio.wait(tasks.values(), return_when=asyncio.FIRST_COMPLETED)
                    if tasks["convo"].done() and not task_failed(tasks["convo"]):
                        reason = tasks["convo"].result()
                    elif tasks["mic"].done() and not task_failed(tasks["mic"]):
                        reason = "hangup"
                    for name, task in tasks.items():
                        if task_failed(task):
                            log.error("%s task failed: %r", name, task.exception())
                finally:
                    for task in tasks.values():
                        task.cancel()
                    await asyncio.gather(*tasks.values(), return_exceptions=True)
                    await deepgram_io.close_stt(stt)
    except Exception:
        log.exception("call failed")
        reason = "error"
    finally:
        cancel_flush(call)
        try:
            data.audit(session_id, "call_end", reason)
        except Exception:
            pass
        agent.sessions.pop(session_id, None)         # free this call's memory

    return reason
