import argparse
import asyncio
from decimal import Decimal, InvalidOperation
from uuid import UUID

from sqlalchemy.ext.asyncio import create_async_engine

from app.billing.ledger import reconcile_provider_statement
from app.cli.set_budget import valid_period
from app.core.config import get_settings
from app.db.session import session_factory


def non_negative_decimal(value: str) -> Decimal:
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError("must be a decimal number") from error
    if not parsed.is_finite() or parsed < 0:
        raise argparse.ArgumentTypeError("must be zero or greater")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Record an idempotent provider-statement reconciliation adjustment."
    )
    parser.add_argument("--client-id", required=True, type=UUID)
    parser.add_argument("--provider", required=True, choices=("openai", "anthropic", "local"))
    parser.add_argument("--statement-reference", required=True)
    parser.add_argument("--period", required=True, type=valid_period)
    parser.add_argument("--estimated-cost-usd", required=True, type=non_negative_decimal)
    parser.add_argument("--actual-cost-usd", required=True, type=non_negative_decimal)
    return parser


async def reconcile(arguments: argparse.Namespace) -> UUID:
    settings = get_settings()
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    factory = session_factory(engine)
    try:
        async with factory.begin() as session:
            entry = await reconcile_provider_statement(
                session,
                client_id=arguments.client_id,
                provider=arguments.provider,
                statement_reference=arguments.statement_reference,
                estimated_cost_usd=arguments.estimated_cost_usd,
                actual_cost_usd=arguments.actual_cost_usd,
                period=arguments.period,
            )
            return entry.id
    finally:
        await engine.dispose()


def main() -> None:
    arguments = build_parser().parse_args()
    entry_id = asyncio.run(reconcile(arguments))
    print(
        f"Reconciliation recorded: provider={arguments.provider} "
        f"reference={arguments.statement_reference} ledger_entry_id={entry_id}"
    )


if __name__ == "__main__":
    main()
