# Local quality gate and helpers. `make check` is the same gate CI runs
# (infrastructure-design/cicd-pipeline.md): steps 1-9 in order, first failure stops.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help
MAKEFLAGS += --no-print-directory

# Scanner images run as containers pinned by digest (not installed on the host).
GITLEAKS_IMAGE := ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f
OSV_IMAGE := ghcr.io/google/osv-scanner:v2.7.1@sha256:a70ffffc2bfd33482953e5d6b64c6fcdb30239717a07b0f0d3ab2859ce3e4cde

UV ?= uv
PY := $(UV) run --locked python
CPP_SOURCES := $(shell find supla/src supla/tests -type f \( -name '*.h' -o -name '*.cc' \) 2>/dev/null)
CPP_BUILD_DIR := build/supla
AUDIT_DIR := build/audit

GATEWAY_IMAGE_TAG ?= dev
# Layer cache for `make image`. CI sets these to type=gha (cicd-pipeline.md);
# locally they stay empty and buildx uses its local cache.
IMAGE_CACHE_FROM ?=
IMAGE_CACHE_TO ?=
GATEWAY_DATA_HOST_DIR ?= ./data
BACKUP_DIR ?= .
BACKUP_IMAGE ?= gateway:$(GATEWAY_IMAGE_TAG)
HOST_UID := $(shell id -u)
HOST_GID := $(shell id -g)

.PHONY: help check check-online repo lint typecheck deps secrets audit test cov-python \
        cov-cpp image image-export e2e e2e-cloud backup-data restore-data

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

check: ## Full local gate (steps 1-9)
	@echo "== 1/9 repository";      $(MAKE) repo
	@echo "== 2/9 lint and format"; $(MAKE) lint
	@echo "== 3/9 types";           $(MAKE) typecheck
	@echo "== 4/9 dependencies";    $(MAKE) deps
	@echo "== 5/9 secrets";         $(MAKE) secrets
	@echo "== 6/9 vulnerabilities"; $(MAKE) audit
	@echo "== 7/9 tests";           $(MAKE) cov-python cov-cpp
	@echo "== 8/9 image";           $(MAKE) image
	@echo "== 9/9 end-to-end";      $(MAKE) e2e
	@echo "make check: OK"

check-online: ## Verify the supla-device tag upstream (needs network)
	$(PY) tools/check_submodule.py --online

repo: ## Step 1: helpers/ untracked, no brand names in identifiers
	$(PY) tools/check_helpers_untracked.py
	$(PY) tools/check_forbidden_identifiers.py

lint: ## Step 2: Ruff, clang-format, clang-tidy, workflow and Dockerfile pins
	$(UV) run --locked ruff check .
	$(UV) run --locked ruff format --check .
ifeq ($(strip $(CPP_SOURCES)),)
	@echo "lint: no C++ sources yet; clang-format and clang-tidy skipped"
else
	clang-format --dry-run --Werror $(CPP_SOURCES)
	cmake -S supla -B $(CPP_BUILD_DIR) -DCMAKE_BUILD_TYPE=Debug -DCMAKE_EXPORT_COMPILE_COMMANDS=ON >/dev/null
	clang-tidy -p $(CPP_BUILD_DIR) --quiet $(filter %.cc,$(CPP_SOURCES))
endif
	$(PY) tools/check_workflow_pins.py
	$(PY) tools/check_dockerfile_pins.py

typecheck: ## Step 3: mypy --strict
	$(UV) run --locked mypy --strict

deps: ## Step 4: locked environment, submodule pin, third-party notices
	$(UV) sync --locked
	$(PY) tools/check_submodule.py
	$(PY) tools/check_notices.py

secrets: ## Step 5: gitleaks on the full history and on staged changes
	@if git rev-parse --verify --quiet HEAD >/dev/null; then \
	  $(call gitleaks,git --log-opts=--all /repo); \
	else echo "secrets: no commits yet; history scan skipped"; fi
	$(call gitleaks,git --pre-commit --staged /repo)

define gitleaks
docker run --rm -v "$(CURDIR)":/repo:ro \
  -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/repo \
  $(GITLEAKS_IMAGE) $(1) --config /repo/.gitleaks.toml --redact --no-banner --exit-code 1
endef

audit: ## Step 6: pip-audit and OSV-Scanner under the SD7 policy
	@mkdir -p $(AUDIT_DIR)
	$(UV) run --locked pip-audit --local --skip-editable --progress-spinner off \
	  --format json --output $(AUDIT_DIR)/pip-audit.json || [ $$? -eq 1 ]
	# nlohmann-json/docs holds that project's own mkdocs requirements; nothing
	# here installs or ships them, so they are left out of the scan.
	docker run --rm -v "$(CURDIR)":/src:ro \
	  -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0='*' \
	  $(OSV_IMAGE) scan source --recursive --format json --verbosity error \
	  --x-exclude helpers --x-exclude .venv --x-exclude build --x-exclude aidlc --x-exclude .kiro \
	  --x-exclude 'r:third_party/nlohmann-json/docs' \
	  /src > $(AUDIT_DIR)/osv.json || [ $$? -eq 1 ]
	$(PY) tools/audit_vulnerabilities.py --pip-audit $(AUDIT_DIR)/pip-audit.json \
	  --osv $(AUDIT_DIR)/osv.json --security-md SECURITY.md

test: ## Unit and integration tests without coverage thresholds
	$(UV) run --locked pytest --ignore=tests/e2e
ifneq ($(strip $(CPP_SOURCES)),)
	cmake -S supla -B $(CPP_BUILD_DIR) -DCMAKE_BUILD_TYPE=Debug
	cmake --build $(CPP_BUILD_DIR) --target u1_tests
	ctest --test-dir $(CPP_BUILD_DIR) --output-on-failure
endif

cov-python: ## Step 7a: pytest with the 80% line-coverage floor
	$(UV) run --locked pytest --ignore=tests/e2e --cov=gateway --cov-report=term-missing \
	  --cov-report=xml:coverage-python.xml --cov-fail-under=80

cov-cpp: ## Step 7b: GoogleTest with the 80% line-coverage floor (gcovr)
ifeq ($(strip $(CPP_SOURCES)),)
	@echo "cov-cpp: no C++ sources yet; reported as no sources, not blocking (BR9.3)"
else
	cmake -S supla -B $(CPP_BUILD_DIR) -DCMAKE_BUILD_TYPE=Debug -DGATEWAY_COVERAGE=ON
	cmake --build $(CPP_BUILD_DIR) --target u1_tests
	ctest --test-dir $(CPP_BUILD_DIR) -R "^u1_" --output-on-failure
	gcovr --root supla --filter supla/src --fail-under-line 80 $(CPP_BUILD_DIR)
endif

image: ## Step 8: build the image, check its files and scan it (plan Step 23)
	@echo "image: not yet available (walking skeleton, plan Step 23)"

image-export: ## Save the image as dist/gateway-<sha>.tar.gz (plan Step 23)
	@echo "image-export: not yet available (walking skeleton, plan Step 23)"

e2e: ## Step 9: end-to-end test in the container (plan Step 24)
	@echo "e2e: not yet available (walking skeleton, plan Step 24)"

e2e-cloud: ## Manual end-to-end test against SUPLA Cloud (plan Step 24)
	@echo "e2e-cloud: not yet available (walking skeleton, plan Step 24)"

backup-data: ## Archive the data directory (owner and modes kept) into BACKUP_DIR
	@mkdir -p "$(BACKUP_DIR)"
	@name="data-backup-$$(date +%Y%m%d-%H%M%S)-$(GATEWAY_IMAGE_TAG).tar.gz"; \
	docker run --rm --user 0 --entrypoint /bin/sh \
	  -v "$$(realpath "$(GATEWAY_DATA_HOST_DIR)")":/data:ro \
	  -v "$$(realpath "$(BACKUP_DIR)")":/backup \
	  $(BACKUP_IMAGE) -c "tar -C /data --numeric-owner -cpzf /backup/$$name . \
	    && chown $(HOST_UID):$(HOST_GID) /backup/$$name && chmod 0600 /backup/$$name"; \
	echo "backup-data: wrote $(BACKUP_DIR)/$$name (contains GUID and AUTHKEY: keep it private)"

restore-data: ## Replace the data directory with BACKUP=<file> (stop the container first)
	@if [ -z "$(BACKUP)" ]; then echo "restore-data: set BACKUP=<file>" >&2; exit 2; fi
	@if [ ! -f "$(BACKUP)" ]; then echo "restore-data: $(BACKUP) not found" >&2; exit 2; fi
	docker run --rm --user 0 --entrypoint /bin/sh \
	  -v "$$(realpath "$(GATEWAY_DATA_HOST_DIR)")":/data \
	  -v "$$(realpath "$$(dirname "$(BACKUP)")")":/backup:ro \
	  $(BACKUP_IMAGE) -c "find /data -mindepth 1 -delete \
	    && tar -C /data --numeric-owner -xpzf /backup/$$(basename "$(BACKUP)")"
	@echo "restore-data: restored $(BACKUP) into $(GATEWAY_DATA_HOST_DIR)"
