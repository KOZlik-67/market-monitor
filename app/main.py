import argparse
import asyncio
import logging
import os
from contextlib import AsyncExitStack

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation
from aiogram.utils.token import TokenValidationError
from sqlalchemy.engine import URL

from app.bot.handlers import router
from app.bot.keyboards import configure_commands
from app.config import Settings
from app.db import create_database, initialize_schema
from app.monitor import run_monitor
from app.sources.parser import MarketSource, Transport

logger = logging.getLogger(__name__)


async def main(settings: Settings, check: bool) -> None:
    url = settings.database_url.get_secret_value()
    if host := os.environ.get("DB_HOST"):
        url = URL.create(
            "postgresql+asyncpg", username=os.environ["POSTGRES_USER"],
            password=os.environ["POSTGRES_PASSWORD"], host=host, database=os.environ["POSTGRES_DB"],
        )
    engine, sessions = create_database(url)
    try:
        await initialize_schema(engine)
        async with AsyncExitStack() as stack:
            transport = Transport(settings, stack)
            await transport.open()
            source = MarketSource(settings, transport)
            if check:
                from app.analytics import market_stats
                from app.sources.demo import demo_listings

                stats = market_stats(demo_listings("Проверка"))
                if stats is None or stats.count != 6:
                    raise RuntimeError("Demo analytics check failed")
                logger.info("Database, transport initialization and local demo analytics OK")
                return

            dispatcher = Dispatcher(storage=MemoryStorage(), events_isolation=SimpleEventIsolation())
            dispatcher.include_router(router)
            async with Bot(settings.bot_token.get_secret_value()) as bot:
                # Detect invalid credentials before starting the background worker.
                await bot.get_me()
                try:
                    await configure_commands(bot)
                except TelegramAPIError as exc:
                    logger.warning("Could not register Telegram commands: %s", type(exc).__name__)
                await bot.delete_webhook(drop_pending_updates=False)
                async with asyncio.TaskGroup() as tasks:
                    worker = tasks.create_task(run_monitor(bot, sessions, settings, source))
                    try:
                        await dispatcher.start_polling(
                            bot, sessions=sessions, source=source, close_bot_session=False,
                            allowed_updates=dispatcher.resolve_used_update_types(),
                            tasks_concurrency_limit=32, tasks_shutdown_timeout=15,
                        )
                    finally:
                        worker.cancel()
    finally:
        await engine.dispose()


def run():
    from pydantic import ValidationError

    cli = argparse.ArgumentParser(description="Market Monitor")
    cli.add_argument("--check", action="store_true", help="Check startup without external requests")
    args = cli.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        settings = Settings()
    except (ValidationError, ValueError):
        logger.error("Invalid .env configuration. See .env.example.")
        raise SystemExit(2) from None

    logging.getLogger().setLevel(settings.log_level)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    try:
        asyncio.run(main(settings, args.check))
    except TokenValidationError:
        logger.error("BOT_TOKEN must contain the token from BotFather.")
        raise SystemExit(2) from None
    except KeyboardInterrupt:
        logger.info("Service stopped")


if __name__ == "__main__":
    run()
