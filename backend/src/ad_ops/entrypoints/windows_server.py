"""Run an HTTP entry point with psycopg-compatible asyncio behavior on Windows."""

import argparse
import asyncio
import sys
from contextlib import suppress
from typing import Protocol

import uvicorn

from ad_ops.entrypoints.event_loop import configure_asyncio_for_psycopg

APPLICATIONS = {
    "api": "ad_ops.entrypoints.api.main:app",
    "webhook": "ad_ops.entrypoints.webhook.main:app",
}


class _Server(Protocol):
    def run(self) -> None: ...

    async def serve(self) -> None: ...


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("application", choices=APPLICATIONS)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    return parser.parse_args()


def run_server(server: _Server) -> None:
    """Run Uvicorn with the loop Psycopg supports on native Windows.

    Setting an event-loop *policy* alone is insufficient here: Uvicorn owns
    the call to ``asyncio.run`` and can create its loop after another library
    has selected Proactor.  ``Runner(loop_factory=...)`` makes the required
    selector loop an invariant of the HTTP process.
    """

    if sys.platform != "win32":
        server.run()
        return
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(server.serve())


def main() -> None:
    args = arguments()
    configure_asyncio_for_psycopg()
    config = uvicorn.Config(
        APPLICATIONS[args.application],
        host=args.host,
        port=args.port,
        # ``run_server`` owns loop creation on Windows. Avoid Uvicorn's loop
        # setup path so it cannot replace the selector loop.
        loop="none",
    )
    server = uvicorn.Server(config)
    with suppress(KeyboardInterrupt):
        run_server(server)


if __name__ == "__main__":
    main()
