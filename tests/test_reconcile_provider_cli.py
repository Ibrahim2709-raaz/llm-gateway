import argparse
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.cli import reconcile_provider


def arguments() -> argparse.Namespace:
    return argparse.Namespace(
        client_id=uuid4(),
        provider="openai",
        statement_reference="statement-1",
        period="2026-11",
        estimated_cost_usd=Decimal("1"),
        actual_cost_usd=Decimal("1.25"),
    )


def test_reconciliation_parser_validates_non_negative_financial_inputs() -> None:
    parsed = reconcile_provider.build_parser().parse_args(
        [
            "--client-id",
            str(uuid4()),
            "--provider",
            "anthropic",
            "--statement-reference",
            "statement-1",
            "--period",
            "2026-11",
            "--estimated-cost-usd",
            "0",
            "--actual-cost-usd",
            "1.25",
        ]
    )
    assert parsed.provider == "anthropic"
    assert parsed.actual_cost_usd == Decimal("1.25")
    with pytest.raises(argparse.ArgumentTypeError):
        reconcile_provider.non_negative_decimal("-0.01")
    with pytest.raises(argparse.ArgumentTypeError):
        reconcile_provider.non_negative_decimal("not-money")


@pytest.mark.anyio
async def test_reconcile_uses_one_transaction_and_disposes_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry_id = uuid4()
    entry = MagicMock(id=entry_id)
    operation = AsyncMock(return_value=entry)
    monkeypatch.setattr(reconcile_provider, "reconcile_provider_statement", operation)
    monkeypatch.setattr(
        reconcile_provider,
        "get_settings",
        lambda: MagicMock(database_url="postgresql+asyncpg://test"),
    )
    engine = MagicMock()
    engine.dispose = AsyncMock()
    monkeypatch.setattr(reconcile_provider, "create_async_engine", lambda *_args, **_kwargs: engine)
    session = MagicMock()

    class Transaction:
        async def __aenter__(self) -> MagicMock:
            return session

        async def __aexit__(self, *_args: object) -> None:
            return None

    factory = MagicMock()
    factory.begin.return_value = Transaction()
    monkeypatch.setattr(reconcile_provider, "session_factory", lambda _engine: factory)
    values = arguments()

    result = await reconcile_provider.reconcile(values)

    assert result == entry_id
    operation.assert_awaited_once_with(
        session,
        client_id=values.client_id,
        provider="openai",
        statement_reference="statement-1",
        estimated_cost_usd=Decimal("1"),
        actual_cost_usd=Decimal("1.25"),
        period="2026-11",
    )
    engine.dispose.assert_awaited_once()


def test_main_prints_non_secret_reconciliation_receipt(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    values = arguments()
    parser = MagicMock()
    parser.parse_args.return_value = values
    monkeypatch.setattr(reconcile_provider, "build_parser", lambda: parser)
    monkeypatch.setattr(reconcile_provider, "reconcile", AsyncMock(return_value=uuid4()))

    reconcile_provider.main()

    output = capsys.readouterr().out
    assert "provider=openai" in output
    assert "reference=statement-1" in output
