"""Validate the frozen GMSC plan without opening compressed member payloads."""

from __future__ import annotations

from creditshield.adapters.datasets.preregistration import main

if __name__ == "__main__":
    raise SystemExit(main())
