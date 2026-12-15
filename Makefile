.PHONY: help sync ml-sync ml-env-check lock format format-check lint type-check test-core test-ml test-contract test-postgres test-e2e test-all test-load test-qwen-benchmark isolation-check docs-check contract-check worker-check gmsc-archive-audit gmsc-model-plan-check gmsc-bundle-check gmsc-registry-check model-report-check db-upgrade db-check db-current service-key security-check acceptance acceptance-focused acceptance-report acceptance-validate readiness-report handoff-check ci compose-up compose-down

UV ?= uv
PYTHON ?= 3.12
GMSC_ZIP ?= GiveMeSomeCredit.zip
GMSC_BUNDLE_MANIFEST ?=
ACCEPTANCE_RESULTS ?=
ACCEPTANCE_OUTPUT ?= artifacts/acceptance-report.json
ACCEPTANCE_FULL_OUTPUT ?= artifacts/acceptance/full-$(ID)-$(PROFILE).json
ACCEPTANCE_FOCUSED_OUTPUT ?= artifacts/acceptance/$(ID)-$(PROFILE).json
LOAD_PROFILE ?=
LOAD_BASE_URL ?=
LOAD_OUTPUT ?= artifacts/load-test.json
LOAD_EXTRA_ARGS ?=
QWEN_BENCHMARK_ARGS ?=

help:
	@printf '%s\n' \
	  'sync             Install the locked runtime and development dependencies' \
	  'ml-sync          Install the separately locked model-training toolchain' \
	  'ml-env-check     Verify pinned ML package versions and import surfaces' \
	  'lock             Refresh uv.lock (review the result before committing)' \
	  'format           Format Python sources' \
	  'format-check     Check formatting without modifying files' \
	  'lint             Run Ruff lint checks' \
	  'type-check       Run strict mypy checks' \
	  'test-core        Run offline unit and architecture tests' \
	  'test-ml          Run synthetic ML model and fold-isolation smoke tests' \
	  'test-contract    Validate the static OpenAPI contract and feature schema' \
	  'contract-check   Alias for the executable test-contract target' \
	  'test-all         Run the complete pytest suite in one invocation (PG tests skip without URLs; real PG/Compose E2E remain separate)' \
	  'test-postgres    Run integration checks against a real PostgreSQL URL' \
	  'test-e2e         Build and smoke-test the local Compose services' \
	  'test-load        Run only a predeclared synthetic load profile against an explicit safe target' \
	  'test-qwen-benchmark Run the frozen signed-GGUF 100-turn CPU technical benchmark' \
	  'db-upgrade       Apply versioned migrations using the protected migrator URL' \
	  'db-check         Check SQLAlchemy metadata against the live PostgreSQL schema' \
	  'db-current       Show the current Alembic revision' \
	  'service-key      Run protected service-key issue/rotate/revoke CLI (ARGS=...)' \
	  'docs-check       Check required documentation, local links and registry IDs' \
	  'worker-check     Check worker startup/shutdown lifecycle' \
	  'security-check   Run pinned-image, lock, vulnerability and SBOM checks' \
	  'isolation-check  Run synthetic-only Docker data-zone negative-access tests' \
	  'gmsc-archive-audit  Check the pinned GMSC ZIP hash and ZIP metadata only' \
	  'gmsc-model-plan-check  Validate the pre-registered GMSC model experiment plan only' \
	  'gmsc-bundle-check  Verify model bundle component hashes; never authorizes activation' \
	  'gmsc-registry-check  Verify the private experiment registry hash chain' \
	  'model-report-check  Fail-closed consistency check for model reports and registry status' \
	  'acceptance        Run the full normative acceptance suite for one ID/profile' \
	  'acceptance-focused Run diagnostic regression tests only (success is PARTIAL)' \
	  'acceptance-report  Generate the complete SHA-bound acceptance/readiness artifact' \
	  'acceptance-validate Validate an existing SHA-bound acceptance artifact' \
	  'readiness-report  Generate the acceptance and three-level readiness artifact' \
	  'handoff-check     Validate Git identity, branch, clean tree, assets, PR and CI for SUP-012' \
	  'ci               Run all available offline checks'

sync:
	$(UV) sync --frozen --group dev --python $(PYTHON)

ml-sync:
	$(UV) sync --frozen --group dev --group ml --python $(PYTHON)

ml-env-check:
	$(UV) run --frozen --group ml python scripts/check_ml_environment.py

lock:
	$(UV) lock --python $(PYTHON)

format:
	$(UV) run --frozen ruff format src tests scripts

format-check:
	$(UV) run --frozen ruff format --check src tests scripts

lint:
	$(UV) run --frozen ruff check src tests scripts

type-check:
	$(UV) run --frozen mypy

test-core:
	$(UV) run --frozen pytest -q tests/unit

test-ml:
	$(UV) run --frozen --group ml pytest -q tests/ml

test-contract:
	$(UV) run --frozen python scripts/generate_openapi.py --check
	$(UV) run --frozen pytest -q tests/contracts

contract-check: test-contract

test-all:
	$(UV) run --frozen pytest -q

test-postgres:
	@test -n "$$CREDITSHIELD_TEST_DATABASE_URL" || (echo 'Set CREDITSHIELD_TEST_DATABASE_URL to a real PostgreSQL database' >&2; exit 2)
	UV="$(UV)" $(UV) run --frozen python scripts/run_postgres_tests.py

db-upgrade:
	@test -n "$$CREDITSHIELD_MIGRATION_DATABASE_URL" || (echo 'Set CREDITSHIELD_MIGRATION_DATABASE_URL' >&2; exit 2)
	$(UV) run --frozen alembic upgrade head

db-check:
	@test -n "$$CREDITSHIELD_MIGRATION_DATABASE_URL" || (echo 'Set CREDITSHIELD_MIGRATION_DATABASE_URL' >&2; exit 2)
	$(UV) run --frozen alembic check

db-current:
	@test -n "$$CREDITSHIELD_MIGRATION_DATABASE_URL" || (echo 'Set CREDITSHIELD_MIGRATION_DATABASE_URL' >&2; exit 2)
	$(UV) run --frozen alembic current

service-key:
	$(UV) run --frozen python scripts/manage_service_api_key.py $(ARGS)

test-e2e: isolation-check
	bash scripts/compose_smoke.sh

docs-check:
	$(UV) run --frozen python scripts/check_docs.py

worker-check:
	$(UV) run --frozen pytest -q tests/unit/test_worker.py

security-check:
	$(UV) run --frozen python scripts/security_check.py

isolation-check:
	$(UV) run --frozen python scripts/check_data_isolation.py

gmsc-archive-audit:
	$(UV) run --frozen python scripts/audit_gmsc_archive.py --zip "$(GMSC_ZIP)"

gmsc-model-plan-check:
	$(UV) run --frozen python scripts/check_gmsc_preregistration.py

gmsc-bundle-check:
	@test -n "$(GMSC_BUNDLE_MANIFEST)" || (echo 'Set GMSC_BUNDLE_MANIFEST to a model bundle manifest' >&2; exit 2)
	$(UV) run --frozen python scripts/check_gmsc_model_bundle.py --manifest "$(GMSC_BUNDLE_MANIFEST)"

gmsc-registry-check:
	$(UV) run --frozen python scripts/check_gmsc_experiment_registry.py

model-report-check:
	$(UV) run --frozen python scripts/check_model_reports.py

acceptance:
	@test -n "$(ID)" || (echo 'Set ID=<acceptance-ID>' >&2; exit 2)
	@test -n "$(PROFILE)" || (echo 'Set PROFILE=<declared-profile>' >&2; exit 2)
	$(UV) run --frozen python scripts/acceptance_report.py --run-id "$(ID)" --profile "$(PROFILE)" --output "$(ACCEPTANCE_FULL_OUTPUT)"

acceptance-focused:
	@test -n "$(ID)" || (echo 'Set ID=<acceptance-ID>' >&2; exit 2)
	@test -n "$(PROFILE)" || (echo 'Set PROFILE=<declared-profile>' >&2; exit 2)
	$(UV) run --frozen python scripts/acceptance_report.py --run-id "$(ID)" --profile "$(PROFILE)" --focused --output "$(ACCEPTANCE_FOCUSED_OUTPUT)"

test-load:
	@test -n "$(LOAD_PROFILE)" || (echo 'Set LOAD_PROFILE to a predeclared JSON profile' >&2; exit 2)
	@test -n "$(LOAD_BASE_URL)" || (echo 'Set LOAD_BASE_URL to an approved loopback/private test target' >&2; exit 2)
	$(UV) run --frozen python scripts/load_test.py --profile "$(LOAD_PROFILE)" --base-url "$(LOAD_BASE_URL)" --output "$(LOAD_OUTPUT)" $(LOAD_EXTRA_ARGS)

test-qwen-benchmark:
	@test -n "$(QWEN_BENCHMARK_ARGS)" || (echo 'Set QWEN_BENCHMARK_ARGS with all signed GGUF, signer, frozen plan, dialogue, config, llama.cpp and report paths/hashes' >&2; exit 2)
	$(UV) run --frozen python scripts/qwen_benchmark.py $(QWEN_BENCHMARK_ARGS)

acceptance-report:
	$(UV) run --frozen python scripts/acceptance_report.py --output "$(ACCEPTANCE_OUTPUT)" $(if $(ACCEPTANCE_RESULTS),--results "$(ACCEPTANCE_RESULTS)")

acceptance-validate:
	$(UV) run --frozen python scripts/acceptance_report.py --validate "$(ACCEPTANCE_OUTPUT)"

readiness-report: acceptance-report

handoff-check:
	$(UV) run --frozen python scripts/handoff_check.py --repo . --output artifacts/handoff-check.json

ci: format-check lint type-check test-core test-ml test-contract docs-check worker-check gmsc-model-plan-check gmsc-registry-check
	@echo 'Local offline CI checks passed. PostgreSQL/Compose E2E are separate gates.'

compose-up:
	docker compose up --build --wait

compose-down:
	docker compose down
