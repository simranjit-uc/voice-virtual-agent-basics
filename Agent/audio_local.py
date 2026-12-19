import asyncio
import time

import pyaudio

import config


def open_local():
    audio = pyaudio.PyAudio()
    mic = audio.open(format=pyaudio.paInt16, channels=1, rate=config.MIC_RATE,
                     input=True, frames_per_buffer=config.MIC_CHUNK_FRAMES)
    speaker = audio.open(format=pyaudio.paInt16, channels=1, rate=config.TTS_RATE, output=True)
    closed = False

    async def read_chunk():
        if closed:
            return None
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, mic.read, config.MIC_CHUNK_FRAMES, False)

    async def play_chunk(pcm):
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, speaker.write, pcm)

    def close():
        nonlocal closed
        closed = True
        time.sleep(0.2)
        for stream in (mic, speaker):
            stream.stop_stream()
            stream.close()
        audio.terminate()

    return read_chunk, play_chunk, close
