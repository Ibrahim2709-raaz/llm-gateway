import argparse
import asyncio

from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.db.session import session_factory
from app.security.secrets import SecretCipher
from app.webhooks.service import WebhookDispatcher, dispatch_due_webhooks


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Deliver due signed webhook events once.")
    parser.add_argument("--limit", type=int, default=100, choices=range(1, 1001))
    return parser


async def dispatch(limit: int) -> int:
    settings = get_settings()
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    factory = session_factory(engine)
    try:
        async with factory() as session:
            return await dispatch_due_webhooks(
                session,
                WebhookDispatcher(SecretCipher.from_settings(settings)),
                limit=limit,
            )
    finally:
        await engine.dispose()


def main() -> None:
    arguments = build_parser().parse_args()
    delivered = asyncio.run(dispatch(arguments.limit))
    print(f"Webhook deliveries processed: {delivered}")


if __name__ == "__main__":
    main()
