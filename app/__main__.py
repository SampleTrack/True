"""Module entrypoint for `python -m app`."""

from __future__ import annotations

import asyncio
import logging

from app.bot import run_bot

logger = logging.getLogger("bot")


def main() -> None:
    try:
        asyncio.run(run_bot())
    except KeyboardInterrupt:
        logger.info("Shutdown requested")


if __name__ == "__main__":
    main()
