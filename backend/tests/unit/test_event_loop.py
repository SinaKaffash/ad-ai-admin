import asyncio
from unittest.mock import patch

from ad_ops.entrypoints.event_loop import configure_asyncio_for_psycopg


def test_windows_selects_psycopg_compatible_event_loop() -> None:
    with (
        patch("ad_ops.entrypoints.event_loop.sys.platform", "win32"),
        patch("ad_ops.entrypoints.event_loop.asyncio.set_event_loop_policy") as set_policy,
    ):
        configure_asyncio_for_psycopg()

    policy = set_policy.call_args.args[0]
    assert isinstance(policy, asyncio.WindowsSelectorEventLoopPolicy)


def test_non_windows_keeps_default_event_loop_policy() -> None:
    with (
        patch("ad_ops.entrypoints.event_loop.sys.platform", "linux"),
        patch("ad_ops.entrypoints.event_loop.asyncio.set_event_loop_policy") as set_policy,
    ):
        configure_asyncio_for_psycopg()

    set_policy.assert_not_called()
