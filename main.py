"""Точка входа-обёртка для хостингов, автоматически запускающих main.py."""

from __future__ import annotations

import asyncio

from bot import main

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
