.PHONY: help check lint format typecheck llm-default-check test test-equivalence equivalence-report equivalence-surface-floor-check test-behavior test-targets test-spring-smoke test-llm-e2e test-llm-gemini-e2e harvest-equivalence harvest-run harvest-gemini harvest-triage harvest-suggest-targets harvest-prune harvest-queue harvest-promote harvest-promote-issues harvest-promote-dry harvest-pipeline harvest-llm perf-baseline test-cov test-ci-py311 test-ci-py312 \
	corpus-list-presets corpus-clone-all corpus-hotspots \
	corpus-spring corpus-spring-smoke corpus-spring-update-baseline \
	corpus-petclinic corpus-petclinic-clone corpus-petclinic-check corpus-petclinic-dense-check corpus-petclinic-update-baseline \
	corpus-spring-dense corpus-spring-dense-check corpus-spring-dense-update-baseline corpus-spring-broad \
	corpus-spring-app-dense corpus-spring-app-dense-check corpus-spring-app-dense-update-baseline \
	corpus-openjdk-java-base \
	corpus-guava-dense corpus-guava-dense-check corpus-guava-dense-update-baseline \
	corpus-commons-lang-dense corpus-commons-lang-dense-check corpus-commons-lang-dense-update-baseline \
	corpus-jackson-dense corpus-jackson-dense-check corpus-jackson-dense-update-baseline \
	corpus-caffeine-dense corpus-caffeine-dense-check corpus-caffeine-dense-update-baseline \
	agent-worktree agent-clean agent-evacuate \
	clean clean-dist ci-local-pr ci-local-pr-full ci-local-governance build sdist-hygiene-check dist-check \
	lock-check version-check import-smoke release-test release-check

CORPUS := uv run python tools/corpus/translate_corpus.py

# Legacy alias kept for docs/CI that still reference explicit args.
SPRING_DENSE_BASELINE := tests/fixtures/corpus/spring-dense-baseline.json
SPRING_DENSE_ARGS := --preset spring-dense

# ── Help ─────────────────────────────────────────────────────────────────────

help:  ## Show grouped target help
	@printf "Library gates:\n"
	@printf "  %-34s %s\n" "check" "lint + typecheck + tests"
	@printf "  %-34s %s\n" "lint" "ruff lint and format check"
	@printf "  %-34s %s\n" "format" "ruff format"
	@printf "  %-34s %s\n" "typecheck" "mypy over j2py/"
	@printf "  %-34s %s\n" "test" "normal pytest suite"
	@printf "  %-34s %s\n" "test-equivalence" "literal-oracle equivalence tests"
	@printf "  %-34s %s\n" "ci-local-pr" "local required CI gate"
	@printf "\nCorpus operations:\n"
	@printf "  %-34s %s\n" "corpus-list-presets" "list pinned external corpus presets"
	@printf "  %-34s %s\n" "corpus-clone-all" "clone or refresh all pinned checkouts"
	@printf "  %-34s %s\n" "corpus-hotspots" "rank cross-corpus gaps"
	@printf "  %-34s %s\n" "corpus-<name>-dense-check" "compare a dense preset with its baseline"
	@printf "  %-34s %s\n" "corpus-<name>-dense-update-baseline" "refresh a dense preset baseline intentionally"
	@printf "\nHarvest operations:\n"
	@printf "  %-34s %s\n" "harvest-queue" "build or refresh the Tier A queue"
	@printf "  %-34s %s\n" "harvest-promote-dry" "prune, triage, and draft issues without LLM calls"
	@printf "  %-34s %s\n" "harvest-promote" "queue + Gemini batch + triage + issue drafts"
	@printf "  %-34s %s\n" "harvest-run" "run a local Gemini harvest preset"
	@printf "  %-34s %s\n" "harvest-triage" "summarize local harvest records"
	@printf "\nPackaging, release, and utilities:\n"
	@printf "  %-34s %s\n" "build" "build wheel and sdist"
	@printf "  %-34s %s\n" "release-check" "release readiness gate"
	@printf "  %-34s %s\n" "agent-worktree" "create a locked agent worktree"
	@printf "  %-34s %s\n" "agent-clean" "report and clean merged worktrees"
	@printf "  %-34s %s\n" "clean" "remove local build/test artifacts"

# ── Library gates ────────────────────────────────────────────────────────────

check: lint typecheck test  ## Run the normal local gate: lint + typecheck + test

lint:  ## Lint with ruff (includes format check)
	uv run --extra validate ruff check j2py/ tests/ tools/ scripts/equivalence/ scripts/perf/
	uv run --extra validate ruff format --check j2py/ tests/ tools/ scripts/equivalence/ scripts/perf/ --exclude tests/fixtures/python

format:  ## Format with ruff
	uv run --extra validate ruff format j2py/ tests/ tools/ scripts/equivalence/ scripts/perf/ --exclude tests/fixtures/python

typecheck:  ## Type-check with mypy (strict)
	uv run --extra validate mypy j2py/

test:  ## Run test suite
	uv run --extra test pytest -m "not behavior and not live_llm and not target_translation and not spring_smoke"

test-equivalence:  ## Run runtime equivalence gate (rule-layer translations vs literal-oracle assertions; no JDK, no LLM)
	uv run --extra test pytest tests/equivalence -m equivalence -v

equivalence-report:  ## Run equivalence gate and print the verified-surface metric table
	mkdir -p corpus-reports
	J2PY_EQUIVALENCE_SURFACE_JSON=corpus-reports/equivalence-surface.json uv run --extra test pytest tests/equivalence -m equivalence -q
	uv run --extra test python scripts/equivalence/surface_report.py corpus-reports/equivalence-surface.json
	uv run --extra test python scripts/equivalence/check_surface_floor.py corpus-reports/equivalence-surface.json

equivalence-surface-floor-check:  ## Check the latest equivalence report against the committed ratchet floor
	uv run --extra test python scripts/equivalence/check_surface_floor.py corpus-reports/equivalence-surface.json

test-behavior:  ## Run Java/Python behavior-equivalence tests (requires a local JDK)
	uv run --extra test pytest tests/behavior -m behavior

test-targets:  ## Run future Java-to-Python roadmap xfail targets only
	uv run --extra test pytest tests/targets -m target_translation -rxXs; status=$$?; if [ $$status -eq 5 ]; then exit 0; fi; exit $$status

test-spring-smoke:  ## Run optional Spring PetClinic translate -> wire -> FastAPI smoke tests
	uv run --extra spring --extra test pytest tests/integration/test_petclinic_smoke.py -m spring_smoke -v

test-llm-e2e:  ## Run the on-demand live-LLM exploratory test (requires ANTHROPIC_API_KEY or `ant auth login`)
	@echo "Running live LLM exploratory test. This is excluded from normal make check."
	@if [ -z "$$ANTHROPIC_API_KEY" ] && [ -f .env ]; then \
		set -a; . ./.env; set +a; \
	fi; \
	if [ -z "$$ANTHROPIC_API_KEY" ]; then \
		_key=$$(zsh -lic 'print -r -- $${ANTHROPIC_API_KEY}' 2>/dev/null || true); \
		if [ -n "$$_key" ]; then export ANTHROPIC_API_KEY="$$_key"; fi; \
	fi; \
	if [ -z "$$ANTHROPIC_API_KEY" ] && ! uv run python -c "from j2py.llm.client import anthropic_credentials_available as a; raise SystemExit(0 if a() else 1)"; then \
		echo "ERROR: no Anthropic credentials are visible to make/pytest." >&2; \
		echo "  Run: ant auth login   (uses an Anthropic CLI profile, no key file needed)" >&2; \
		echo "  Or export ANTHROPIC_API_KEY=sk-... (in ~/.zshrc it must be exported)," >&2; \
		echo "  or copy .env.example to .env." >&2; \
		exit 1; \
	fi; \
	uv run --extra dev pytest -m live_llm tests/llm/test_e2e_llm.py -v -s -rs

test-llm-gemini-e2e:  ## Run the on-demand live Gemini LLM exploratory test (requires GEMINI_API_KEY)
	@echo "Running live Gemini LLM exploratory test. This is excluded from normal make check."
	@if [ -z "$$GEMINI_API_KEY" ] && [ -f .env ]; then \
		set -a; . ./.env; set +a; \
	fi; \
	if [ -z "$$GEMINI_API_KEY" ]; then \
		_key=$$(zsh -lic 'print -r -- $${GEMINI_API_KEY}' 2>/dev/null || true); \
		if [ -n "$$_key" ]; then export GEMINI_API_KEY="$$_key"; fi; \
	fi; \
	if [ -z "$$GEMINI_API_KEY" ]; then \
		echo "ERROR: GEMINI_API_KEY is not visible to make/pytest." >&2; \
		echo "  If the key is in ~/.zshrc, it must be exported:" >&2; \
		echo "    export GEMINI_API_KEY=..." >&2; \
		echo "  Or copy .env.example to .env, or run: source ~/.zshrc" >&2; \
		exit 1; \
	fi; \
	uv run --extra dev pytest -m live_llm tests/llm/test_e2e_llm.py -v -s -rs -k gemini

# ── Harvest operations ───────────────────────────────────────────────────────

harvest-llm:  ## Summarize local LLM harvest records for rule-layer triage
	uv run python tools/harvest/aggregate_llm_harvest.py

harvest-triage: harvest-llm  ## Alias for harvest-llm

harvest-equivalence:  ## Draft literal-oracle pytest from upstream JUnit (TEST_SOURCE=... TARGET_CLASS=... JAVA_FIXTURE=... [WRITE=...])
	uv run --extra dev python tools/harvest/harvest_equivalence_tests.py \
		--test-source $(TEST_SOURCE) \
		--target-class $(TARGET_CLASS) \
		--java-fixture $(JAVA_FIXTURE) \
		$(if $(WRITE),--write $(WRITE),)

# Prefer checkout .env, then $J2PY_CORPUS_ROOT/.env (git worktrees), then login shell.
LOAD_GEMINI_ENV = \
	if [ -f .env ]; then set -a; . ./.env; set +a; \
	elif [ -n "$$J2PY_CORPUS_ROOT" ] && [ -f "$$J2PY_CORPUS_ROOT/.env" ]; then set -a; . "$$J2PY_CORPUS_ROOT/.env"; set +a; \
	elif [ -z "$$GEMINI_API_KEY" ]; then \
		_key=$$(zsh -lic 'print -r -- $${GEMINI_API_KEY}' 2>/dev/null || true); \
		[ -n "$$_key" ] && export GEMINI_API_KEY="$$_key"; \
	fi

harvest-run:  ## Translate local harvest preset with Gemini and append records (requires GEMINI_API_KEY)
	@$(LOAD_GEMINI_ENV); \
	uv run --extra gemini python tools/harvest/run_llm_harvest.py --preset local --llm-provider gemini

harvest-gemini:  ## Batch harvest from FILE_LIST queue (Gemini; default LIMIT=10, use LIMIT=2 on free tier)
	@$(LOAD_GEMINI_ENV); \
	uv run --extra gemini python tools/harvest/run_llm_harvest.py \
		--llm-provider gemini \
		--file-list $(or $(FILE_LIST),.j2py/harvest/queue.txt) \
		--offset $(or $(OFFSET),0) \
		--limit $(or $(LIMIT),10) \
		--sleep-seconds $(or $(SLEEP),6) \
		--skip-temp-paths \
		--skip-package-info

harvest-suggest-targets:  ## Draft FUTURE_TARGETS snippets from coverage-gap harvest records
	uv run python tools/harvest/suggest_future_targets.py

harvest-prune:  ## Dedupe harvest jsonl (latest row per source; drop resolved)
	uv run python tools/harvest/prune_llm_harvest.py

harvest-queue:  ## Build/refresh Tier A queue from corpus-reports/ (coverage==1.0, syntax fail)
	uv run python tools/harvest/build_harvest_queue.py $(if $(REFRESH),--force,)

harvest-promote:  ## Queue + Gemini batch + prune + triage + draft top pattern issues (LIMIT=2)
	@$(LOAD_GEMINI_ENV); \
	uv run --extra gemini python tools/harvest/run_harvest_promotion.py \
		--limit $(or $(LIMIT),2) \
		--issues $(or $(ISSUES),3)

harvest-promote-issues:  ## Same as harvest-promote but create GitHub issues via gh
	@$(LOAD_GEMINI_ENV); \
	uv run --extra gemini python tools/harvest/run_harvest_promotion.py \
		--limit $(or $(LIMIT),2) \
		--issues $(or $(ISSUES),3) \
		--create-issues

harvest-promote-dry:  ## Prune, triage, and draft issues only (no LLM calls)
	uv run python tools/harvest/run_harvest_promotion.py --skip-harvest --skip-local --issues $(or $(ISSUES),3)

harvest-pipeline:  ## Run harvest preset, triage report, and FUTURE_TARGETS draft suggestions
	$(MAKE) harvest-run
	$(MAKE) harvest-triage
	$(MAKE) harvest-suggest-targets
	$(MAKE) harvest-prune

perf-baseline:  ## Generate reproducible local performance baseline JSON and Markdown
	uv run --extra validate python scripts/perf/run_baseline.py \
		--json-out corpus-reports/perf/baseline.json \
		--markdown-out corpus-reports/perf/PERFORMANCE_BASELINE.md

# ── CI local presets ─────────────────────────────────────────────────────────

test-cov:  ## Run tests with coverage report
	uv run --extra test pytest --cov=j2py --cov-branch --cov-report=term-missing --cov-report=xml --cov-fail-under=0
	uv run python scripts/packaging/check_coverage_floor.py coverage.xml

test-ci-py311:  ## Run the Python 3.11 CI test leg: tests, coverage floors, and equivalence surface floor
	mkdir -p corpus-reports
	J2PY_EQUIVALENCE_SURFACE_JSON=corpus-reports/equivalence-surface.json uv run --python 3.11 --extra test pytest --cov=j2py --cov-branch --cov-report=term-missing --cov-report=xml --cov-fail-under=0
	uv run --python 3.11 python scripts/packaging/check_coverage_floor.py coverage.xml
	uv run --python 3.11 python scripts/equivalence/surface_report.py corpus-reports/equivalence-surface.json
	uv run --python 3.11 python scripts/equivalence/check_surface_floor.py corpus-reports/equivalence-surface.json

test-ci-py312:  ## Run the Python 3.12 CI test leg
	uv run --python 3.12 --extra test pytest --tb=short -m "not behavior and not live_llm and not target_translation"

# ── Corpus operations ────────────────────────────────────────────────────────

corpus-list-presets:  ## List pinned external Java corpus presets
	$(CORPUS) --list-presets

corpus-hotspots:  ## Rank cross-corpus unhandled/syntax gaps from committed baselines
	uv run python tools/corpus/aggregate_hotspots.py

corpus-clone-all:  ## Clone or refresh all pinned corpus preset checkouts under .corpus/
	@for preset in $$(PYTHONPATH=tools/corpus uv run python -c "from corpus_presets import CLONE_PRESET_NAMES; print(' '.join(CLONE_PRESET_NAMES))"); do \
		echo "=== $$preset ==="; \
		$(CORPUS) --preset $$preset --clone --limit 1 || exit $$?; \
	done
	@echo "Done. Checkouts are under .corpus/ (or \$$J2PY_CORPUS_ROOT/.corpus/ when set)."

corpus-spring:  ## Compare the legacy Spring lexical preset against its committed baseline
	$(CORPUS) --preset spring-lexical --compare-baseline

corpus-spring-smoke:  ## Run a quick 25-file legacy Spring lexical smoke sample
	$(CORPUS) --limit 25

corpus-spring-update-baseline:  ## Regenerate the legacy Spring lexical baseline intentionally
	$(CORPUS) --preset spring-lexical --update-baseline --compare-baseline

corpus-spring-dense:  ## Run spring-dense + construct fixtures without baseline comparison
	$(CORPUS) $(SPRING_DENSE_ARGS)

corpus-spring-dense-check:  ## Compare spring-dense + construct fixtures against its baseline
	$(CORPUS) $(SPRING_DENSE_ARGS) --compare-baseline --fail-on-regression

corpus-spring-dense-update-baseline:  ## Regenerate the spring-dense + construct baseline intentionally
	$(CORPUS) $(SPRING_DENSE_ARGS) --update-baseline

corpus-spring-broad:  ## Exploratory spring-context sample + constructs (no committed baseline)
	$(CORPUS) --preset spring-broad

corpus-spring-app-dense:  ## Run spring-app-dense REST/JPA/transactional samples without baseline comparison
	$(CORPUS) --preset spring-app-dense

corpus-spring-app-dense-check:  ## Compare spring-app-dense against its baseline
	$(CORPUS) --preset spring-app-dense --compare-baseline --fail-on-regression

corpus-spring-app-dense-update-baseline:  ## Regenerate the spring-app-dense baseline intentionally
	$(CORPUS) --preset spring-app-dense --update-baseline

corpus-petclinic:  ## Run Spring PetClinic without baseline comparison
	$(CORPUS) --preset petclinic

corpus-petclinic-clone:  ## Clone or refresh Spring PetClinic at its pinned ref
	$(CORPUS) --preset petclinic --clone --limit 1

corpus-petclinic-dense-check:  ## Compare Spring PetClinic against its committed baseline
	$(CORPUS) --preset petclinic --compare-baseline --fail-on-regression

corpus-petclinic-check: corpus-petclinic-dense-check  ## Alias for corpus-petclinic-dense-check

corpus-petclinic-update-baseline:  ## Regenerate the Spring PetClinic baseline intentionally
	$(CORPUS) --preset petclinic --update-baseline

corpus-openjdk-java-base:  ## Exploratory OpenJDK java.base scoreboard sample (external checkout, no baseline)
	$(CORPUS) --preset openjdk-java-base --clone

corpus-guava-dense:  ## Run the Guava dense corpus without baseline comparison
	$(CORPUS) --preset guava-dense

corpus-guava-dense-check:  ## Compare Guava dense corpus against its baseline
	$(CORPUS) --preset guava-dense --compare-baseline --fail-on-regression

corpus-guava-dense-update-baseline:  ## Regenerate the Guava dense corpus baseline intentionally
	$(CORPUS) --preset guava-dense --update-baseline

corpus-commons-lang-dense:  ## Run the Commons Lang dense corpus without baseline comparison
	$(CORPUS) --preset commons-lang-dense

corpus-commons-lang-dense-check:  ## Compare Commons Lang dense corpus against its baseline
	$(CORPUS) --preset commons-lang-dense --compare-baseline --fail-on-regression

corpus-commons-lang-dense-update-baseline:  ## Regenerate the Commons Lang dense corpus baseline intentionally
	$(CORPUS) --preset commons-lang-dense --update-baseline

corpus-jackson-dense:  ## Run the Jackson databind dense corpus without baseline comparison
	$(CORPUS) --preset jackson-dense

corpus-jackson-dense-check:  ## Compare Jackson databind dense corpus against its baseline
	$(CORPUS) --preset jackson-dense --compare-baseline --fail-on-regression

corpus-jackson-dense-update-baseline:  ## Regenerate the Jackson databind dense corpus baseline intentionally
	$(CORPUS) --preset jackson-dense --update-baseline

corpus-caffeine-dense:  ## Run the Caffeine dense corpus without baseline comparison
	$(CORPUS) --preset caffeine-dense

corpus-caffeine-dense-check:  ## Compare Caffeine dense corpus against its baseline
	$(CORPUS) --preset caffeine-dense --compare-baseline --fail-on-regression

corpus-caffeine-dense-update-baseline:  ## Regenerate the Caffeine dense corpus baseline intentionally
	$(CORPUS) --preset caffeine-dense --update-baseline

# ── CI aggregate gates ───────────────────────────────────────────────────────
# ci-local-pr mirrors the required Python 3.11 GitHub Actions gate.
# ci-local-pr-full also runs the remote Python 3.12 test matrix leg.

ci-local-pr: import-smoke lint typecheck test-ci-py311  ## For code/test/docs PRs — local required CI gate

ci-local-pr-full: ci-local-pr test-ci-py312  ## Run the full remote CI Python matrix locally

ci-local-governance: ci-local-pr  ## For CI/tooling/dependency PRs — same gates, explicit label

# ── Agent and utility targets ────────────────────────────────────────────────

agent-worktree:  ## Create a locked agent worktree from origin/main (AGENT=codex|claude SLUG=name [ISSUE=123])
	python3 scripts/agents/worktree_hygiene.py worktree --agent "$(AGENT)" --slug "$(SLUG)" $(if $(ISSUE),--issue "$(ISSUE)",)

agent-clean:  ## Report worktree hygiene and delete only clean, unlocked, merged local worktrees/branches
	python3 scripts/agents/worktree_hygiene.py clean

agent-evacuate:  ## Move dirty main changes to a locked agent worktree (AGENT=codex|claude SLUG=name [ISSUE=123])
	python3 scripts/agents/worktree_hygiene.py evacuate --agent "$(AGENT)" --slug "$(SLUG)" $(if $(ISSUE),--issue "$(ISSUE)",)

clean: clean-dist  ## Remove build artifacts and caches
	rm -rf .mypy_cache*/ .ruff_cache*/ .pytest_cache*/ htmlcov/ .coverage coverage.xml corpus-reports/
	find . -type d -name '__pycache__*' -not -path './.venv/*' -exec rm -rf {} +

clean-dist:  ## Remove release distribution artifacts
	rm -rf dist/

build: clean-dist  ## Build wheel and sdist from a fresh dist/ directory
	uv build

sdist-hygiene-check: build  ## Fail if source distributions contain local/generated state
	uv run python scripts/packaging/check_sdist_hygiene.py dist/*.tar.gz

dist-check: build sdist-hygiene-check  ## Validate built distributions with twine
	uv run --extra dev twine check dist/*.whl dist/*.tar.gz

lock-check:  ## Fail when uv.lock is out of date with pyproject.toml
	uv lock --check

version-check:  ## Fail when pyproject.toml and j2py.__version__ disagree
	uv run python scripts/packaging/check_release_versions.py

llm-default-check:  ## Release prep: report newer Sonnet/GPT Sol models than the built-in LLM defaults (calls provider APIs)
	uv run --extra openai python scripts/packaging/check_llm_defaults.py

import-smoke:  ## Verify core imports and CLI entry point
	uv run python -c "import j2py; import j2py.parse.java_ast; import j2py.translate.rules.types"
	uv run j2py --help > /dev/null

release-test: lock-check check test-targets test-behavior test-spring-smoke version-check import-smoke  ## Release tests without building dist

release-check: release-test dist-check  ## Run beta/pre-release readiness checks
