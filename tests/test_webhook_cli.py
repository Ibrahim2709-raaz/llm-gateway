import asyncio
from unittest.mock import AsyncMock, MagicMock

from app.cli import dispatch_webhooks
from app.core.config import Settings


def test_webhook_dispatch_cli_processes_one_bounded_batch(
    monkeypatch,
) -> None:
    engine = MagicMock()
    engine.dispose = AsyncMock()
    session = MagicMock()
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=session)
    context.__aexit__ = AsyncMock(return_value=None)
    factory = MagicMock(return_value=context)
    process = AsyncMock(return_value=3)
    monkeypatch.setattr(dispatch_webhooks, "get_settings", lambda: Settings(_env_file=None))
    monkeypatch.setattr(dispatch_webhooks, "create_async_engine", MagicMock(return_value=engine))
    monkeypatch.setattr(dispatch_webhooks, "session_factory", MagicMock(return_value=factory))
    monkeypatch.setattr(dispatch_webhooks, "dispatch_due_webhooks", process)

    assert asyncio.run(dispatch_webhooks.dispatch(25)) == 3
    assert process.await_args.kwargs["limit"] == 25
    engine.dispose.assert_awaited_once()


def test_webhook_dispatch_cli_parser_bounds_batch_size() -> None:
    assert dispatch_webhooks.build_parser().parse_args(["--limit", "25"]).limit == 25
