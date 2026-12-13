"""Infrastructure ports consumed by application and transport layers."""

from typing import Protocol


class DatabaseHealthPort(Protocol):
    """Minimal readiness contract; it exposes no SQLAlchemy types to callers."""

    async def check(self) -> None:
        """Return normally when the required database is reachable."""


class AsyncClosePort(Protocol):
    """Resource lifecycle contract for adapters owned by a process."""

    async def close(self) -> None:
        """Release adapter resources."""
