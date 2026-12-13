import asyncio

from creditshield.worker.runtime import run_worker_standby


class FakeDatabase:
    def __init__(self) -> None:
        self.checked = False

    async def check(self) -> None:
        self.checked = True


def test_worker_checks_database_and_exits_on_shutdown_signal() -> None:
    async def scenario() -> None:
        database = FakeDatabase()
        stop = asyncio.Event()
        task = asyncio.create_task(run_worker_standby(database, stop))
        await asyncio.sleep(0)
        assert database.checked is True
        assert not task.done()
        stop.set()
        await asyncio.wait_for(task, timeout=1)

    asyncio.run(scenario())
