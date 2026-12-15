"""Typed errors shared across the Qwen adapter components."""


class QwenUnavailable(RuntimeError):
    """Qwen is disabled, untrusted, unreachable, or returned an invalid response."""
