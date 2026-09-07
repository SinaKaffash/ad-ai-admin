import argparse
import asyncio
from unittest.mock import patch

from ad_ops.entrypoints.windows_server import main


def test_windows_server_passes_selector_loop_to_uvicorn() -> None:
    arguments = argparse.Namespace(application="api", host="127.0.0.1", port=8000)

    with (
        patch("ad_ops.entrypoints.windows_server.arguments", return_value=arguments),
        patch("ad_ops.entrypoints.windows_server.configure_asyncio_for_psycopg") as configure,
        patch("ad_ops.entrypoints.windows_server.uvicorn.run") as run,
    ):
        main()

    configure.assert_called_once_with()
    run.assert_called_once_with(
        "ad_ops.entrypoints.api.main:app",
        host="127.0.0.1",
        port=8000,
        loop=asyncio.SelectorEventLoop,
    )
