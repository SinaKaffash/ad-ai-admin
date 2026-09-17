import argparse
import asyncio
from unittest.mock import patch

from ad_ops.entrypoints.windows_server import main, run_server


def test_windows_server_constructs_a_server_without_uvicorn_loop_setup() -> None:
    arguments = argparse.Namespace(application="api", host="127.0.0.1", port=8000)
    config = object()
    server = object()

    with (
        patch("ad_ops.entrypoints.windows_server.arguments", return_value=arguments),
        patch("ad_ops.entrypoints.windows_server.configure_asyncio_for_psycopg") as configure,
        patch(
            "ad_ops.entrypoints.windows_server.uvicorn.Config", return_value=config
        ) as build_config,
        patch(
            "ad_ops.entrypoints.windows_server.uvicorn.Server", return_value=server
        ) as build_server,
        patch("ad_ops.entrypoints.windows_server.run_server") as run,
    ):
        main()

    configure.assert_called_once_with()
    build_config.assert_called_once_with(
        "ad_ops.entrypoints.api.main:app",
        host="127.0.0.1",
        port=8000,
        loop="none",
    )
    build_server.assert_called_once_with(config)
    run.assert_called_once_with(server)


def test_windows_server_forces_selector_loop_for_async_server() -> None:
    seen: list[asyncio.AbstractEventLoop] = []

    class Server:
        def run(self) -> None:
            raise AssertionError("Windows must use the explicit selector-loop runner")

        async def serve(self) -> None:
            seen.append(asyncio.get_running_loop())

    with patch("ad_ops.entrypoints.windows_server.sys.platform", "win32"):
        run_server(Server())

    assert len(seen) == 1
    assert isinstance(seen[0], asyncio.SelectorEventLoop)


def test_non_windows_server_uses_uvicorn_run() -> None:
    class Server:
        called = False

        def run(self) -> None:
            self.called = True

        async def serve(self) -> None:
            raise AssertionError("non-Windows must use Uvicorn's normal runner")

    server = Server()
    with patch("ad_ops.entrypoints.windows_server.sys.platform", "linux"):
        run_server(server)

    assert server.called
