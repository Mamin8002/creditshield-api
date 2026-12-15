"""Executable worker process with SIGINT/SIGTERM handling."""

import argparse
import asyncio
import logging
import signal

from creditshield.adapters.config import get_settings
from creditshield.adapters.database import SQLAlchemyDatabase
from creditshield.adapters.logging import configure_logging, log_event
from creditshield.worker.core_executor import CoreJobExecutor
from creditshield.worker.maintenance import run_worker_maintenance
from creditshield.worker.runtime import run_worker


async def _run(check_only: bool) -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    database = SQLAlchemyDatabase.from_settings(settings, role="worker")
    try:
        if check_only:
            await database.check()
            log_event(
                logging.getLogger("creditshield.worker"),
                "worker_database_check_passed",
                dependency="postgresql",
            )
            return

        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()
        for handled_signal in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(handled_signal, stop_event.set)
        await asyncio.gather(
            run_worker(
                database,
                stop_event,
                executor=CoreJobExecutor(),
                worker_id="creditshield-core-worker",
                service_name=settings.service_name,
                environment=settings.environment,
            ),
            run_worker_maintenance(database, stop_event),
        )
    finally:
        await database.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="CreditShield background worker")
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="verify PostgreSQL connectivity and exit without starting the standby process",
    )
    args = parser.parse_args()
    asyncio.run(_run(check_only=args.check_only))


if __name__ == "__main__":
    main()
