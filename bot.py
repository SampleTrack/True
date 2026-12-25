"""Compatibility entrypoint for platforms configured to run `python bot.py`."""

from app.__main__ import main

if __name__ == "__main__":
    main()
