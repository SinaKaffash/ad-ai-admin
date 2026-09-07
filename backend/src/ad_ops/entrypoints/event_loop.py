"""Process-level event-loop compatibility for native Windows entry points."""

import asyncio
import sys


def configure_asyncio_for_psycopg() -> None:
    """Select the Windows loop implementation supported by psycopg async connections."""

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
