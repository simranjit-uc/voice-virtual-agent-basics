import asyncio
import logging
import time

import agent
import audio_local
import call
import config
import hospital_db as data


async def main():
    config.require_key()
    try:
        data.init_db(agent.DB_PATH)
    except data.DatabaseError as err:
        raise SystemExit(f"Cannot start: {err}")
    read_chunk, play_chunk, close = audio_local.open_local()
    session_id = f"local-{int(time.time())}"
    try:
        reason = await call.handle_call(session_id, read_chunk, play_chunk)
        print(f"\nCall ended ({reason}).")
    finally:
        close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nStopping...")
