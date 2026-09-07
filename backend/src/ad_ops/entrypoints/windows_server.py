"""Run an HTTP entry point with psycopg-compatible asyncio behavior on Windows."""

import argparse
import asyncio

import uvicorn

from ad_ops.entrypoints.event_loop import configure_asyncio_for_psycopg

APPLICATIONS = {
    "api": "ad_ops.entrypoints.api.main:app",
    "webhook": "ad_ops.entrypoints.webhook.main:app",
}


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("application", choices=APPLICATIONS)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    return parser.parse_args()


def main() -> None:
    args = arguments()
    configure_asyncio_for_psycopg()
    uvicorn.run(
        APPLICATIONS[args.application],
        host=args.host,
        port=args.port,
        loop=asyncio.SelectorEventLoop,
    )


if __name__ == "__main__":
    main()
