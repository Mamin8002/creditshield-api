# Contributing

## Before changing code

Read `AGENTS.md`, `docs/TECHNICAL_SPECIFICATION.md`, the full `docs/production-readiness.md`, `HANDOFF.md`, `PROGRESS.md`, `DECISIONS.md` and `BLOCKERS.md`. Check branch, HEAD, diff and working tree. Make sure the requirement is registered in the single acceptance registry.

## Local development

Use Python 3.12 and uv 0.13.15. Install exact dependencies with `uv sync --frozen --all-groups`. Run `make ci`, and run `make test-postgres`/`make test-e2e` for changes that touch the database, worker or containers. Never skip or weaken an existing test to obtain a green result.

## Architecture rules

- Keep `domain` and `core` independent of HTTP frameworks, ORM/DB implementations, clocks and LLMs.
- Put use-case orchestration and ports in `application`; resource implementations belong in `adapters`.
- Keep FastAPI transport in `api` and long-running process lifecycle in `worker`.
- Do not create frontend, portal, billing, platform infrastructure or external bank adapters in this repository.
- Do not turn a risk-of-serious-delinquency estimate into an approval/decline probability or official bank reason.

## Pull requests

Use the established feature branch and one PR. Keep commits focused and authored as `mamin8002 <mamin8002@yandex.ru>` for project-owner work. Include test commands/results and limitations. Do not force-push, merge, release or deploy without explicit authorization. Never add `.env`, secrets, borrower records, source ZIP/CSV or model artifacts.
