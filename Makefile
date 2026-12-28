# Local quality gate and helpers. `make check` is the same gate CI runs
# (infrastructure-design/cicd-pipeline.md): steps 1-9 in order, first failure stops;
# step 10 (resources) only reports and never fails the gate.
# `make check-changed` is the quick gate while working: the same steps, only
# those the changed files need (tools/changed_scope.py), without step 10.
# `make check` stays the gate before a commit to main and a release.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help
MAKEFLAGS += --no-print-directory

# Scanner images run as containers pinned by digest (not installed on the host).
GITLEAKS_IMAGE := ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f
OSV_IMAGE := ghcr.io/google/osv-scanner:v2.7.1@sha256:a70ffffc2bfd33482953e5d6b64c6fcdb30239717a07b0f0d3ab2859ce3e4cde
# Panel tools (U7, decision 1B): Node.js runs npm ci, tsc and node --test; the
# Playwright image has Chromium and its system libraries. Its tag version must
# equal the playwright version in uv.lock (test in tests/test_tools.py).
NODE_IMAGE := node:22.24.0-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070
PLAYWRIGHT_IMAGE := mcr.microsoft.com/playwright/python:v1.66.0-noble@sha256:3bf4f79ee1a783259b966e0b6f5ec2275c50090afdcb08b12bb4cc03d53396d0
PANEL_BROWSER_WS_PORT ?= 3711

UV ?= uv
PY := $(UV) run --locked python
CPP_SOURCES := $(shell find supla/src supla/tests supla/probe -type f \( -name '*.h' -o -name '*.cc' \) 2>/dev/null)
CPP_BUILD_DIR := build/supla
AUDIT_DIR := build/audit
HOST_UID := $(shell id -u)
HOST_GID := $(shell id -g)

# C++ tools (CMake, compiler, clang-format, clang-tidy, gcovr) run in the
# `cpp-dev` stage of the Dockerfile, so the host and CI use the same pinned
# versions. The stage needs no build context, so it is built from stdin.
CPP_DEV_IMAGE := gateway-cpp-dev:local
CPP_RUN := docker run --rm --user $(HOST_UID):$(HOST_GID) -v "$(CURDIR)":/src -w /src $(CPP_DEV_IMAGE)
CPP_CONFIGURE := cmake -S supla -B $(CPP_BUILD_DIR) -G Ninja -DCMAKE_BUILD_TYPE=Debug -DGATEWAY_COVERAGE=ON -DGATEWAY_BUILD_PROBE=ON
CPP_BUILD := cmake --build $(CPP_BUILD_DIR) --target u1_tests u5_tests u6_tests supla-gateway
NODE_RUN := docker run --rm --user $(HOST_UID):$(HOST_GID) -e HOME=/tmp \
  -e npm_config_cache=/tmp/.npm -e npm_config_update_notifier=false \
  -v "$(CURDIR)":/src -w /src $(NODE_IMAGE)
PANEL_TSC := tools/panel-ci/node_modules/.bin/tsc -p tools/panel-ci/tsconfig.json

GATEWAY_IMAGE_TAG ?= dev
GIT_SHA := $(shell git rev-parse --short=12 HEAD 2>/dev/null || echo nogit)
# Image labels (U8 M4): version from pyproject.toml, full commit, commit time
# (not the build time, so the same commit gives the same labels).
RELEASE_VERSION = $(shell sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -n 1)
VCS_REF = $(shell git rev-parse HEAD 2>/dev/null || echo unknown)
SOURCE_URL ?=
BUILD_DATE = $(shell TZ=UTC git log -1 --date=format-local:%Y-%m-%dT%H:%M:%SZ --format=%cd 2>/dev/null || echo 1970-01-01T00:00:00Z)
IMAGE_DIR := build/image
# Layer cache for `make image`. CI sets these to type=gha (cicd-pipeline.md);
# locally they stay empty and buildx uses its local cache.
IMAGE_CACHE_FROM ?=
IMAGE_CACHE_TO ?=
GATEWAY_DATA_HOST_DIR ?= ./data
BACKUP_DIR ?= build/backups
GATEWAY_IMAGE ?=
BACKUP_IMAGE ?= $(or $(GATEWAY_IMAGE),gateway:$(GATEWAY_IMAGE_TAG))
# Target of make diagnostics-export; the end-to-end test points it at its own directory.
DIAGNOSTICS_EXPORT_DIR ?= build/diagnostics

.PHONY: help check check-changed check-scope check-online repo research-check lint lint-python \
        lint-cpp typecheck deps secrets audit test \
        cov-python cov-cpp test-slow cpp-dev-image image image-export e2e e2e-cloud resources \
        resources-quick backup-data restore-data diagnostics-export panel-ci-deps panel-js \
        panel-browser suplan-probe

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

# Targets that need the panel tool containers (NODE_IMAGE, PLAYWRIGHT_IMAGE).
# GATEWAY_CHECK_NOT_VERIFIED="panel-js panel-browser" make check skips them
# with a NOT VERIFIED line, and then make check ends with exit code 1: such a
# run is never a green make check (U7 cicd-pipeline.md § 1). CI never sets it.
NOT_VERIFIABLE := panel-js panel-browser
GATEWAY_CHECK_NOT_VERIFIED ?=
NOT_VERIFIED_TARGETS := $(strip $(GATEWAY_CHECK_NOT_VERIFIED))
UNKNOWN_NOT_VERIFIED := $(filter-out $(NOT_VERIFIABLE),$(NOT_VERIFIED_TARGETS))

# One step of make check: its label, the targets it runs, and its time in seconds.
define check_step
@start=$$(date +%s); echo "== $(1)"; $(MAKE) $(2); \
  echo "-- $(1): $$(( $$(date +%s) - start )) s"
endef

check: ## Full local gate (steps 1-9 block, step 10 reports)
ifneq ($(UNKNOWN_NOT_VERIFIED),)
	@echo "make check: GATEWAY_CHECK_NOT_VERIFIED may name only $(NOT_VERIFIABLE), not: $(UNKNOWN_NOT_VERIFIED)" >&2; exit 2
endif
	$(call check_step,1/10 repository,repo)
	$(call check_step,2/10 lint and format,lint panel-js)
	$(call check_step,3/10 types,typecheck)
	$(call check_step,4/10 dependencies,deps)
	$(call check_step,5/10 secrets,secrets)
	$(call check_step,6/10 vulnerabilities,audit)
	$(call check_step,7/10 tests,cov-python cov-cpp panel-browser)
	$(call check_step,8/10 image,image)
	$(call check_step,9/10 end-to-end,e2e)
	@start=$$(date +%s); echo "== 10/10 resources (report only)"; \
	  $(MAKE) resources-quick || echo "resources: no result (report only, not blocking)"; \
	  echo "-- 10/10 resources: $$(( $$(date +%s) - start )) s"
ifneq ($(NOT_VERIFIED_TARGETS),)
	@echo "NOT VERIFIED: $(NOT_VERIFIED_TARGETS)"; exit 1
else
	@echo "make check: OK"
endif

# Scopes of make check-changed; CHECK_BASE=<ref> compares with another ref
# than the upstream branch, CHECK_SCOPES="..." sets them by hand.
CHECK_BASE ?=
CHECK_SCOPES ?= $(shell $(PY) tools/changed_scope.py $(if $(CHECK_BASE),--base $(CHECK_BASE)) 2>/dev/null || echo python cpp panel audit image e2e)
in_scope = $(filter $(1),$(CHECK_SCOPES))
# One step of make check-changed: skipped with a line when no changed file needs it.
define changed_step
@if [ -n "$(strip $(3))" ]; then \
  start=$$(date +%s); echo "== $(1)"; $(MAKE) $(2); \
  echo "-- $(1): $$(( $$(date +%s) - start )) s"; \
  else echo "== $(1): skipped (no change needs it)"; fi
endef

check-scope: ## Show which make check-changed steps the changed files need
	@$(PY) tools/changed_scope.py $(if $(CHECK_BASE),--base $(CHECK_BASE)) --explain

check-changed: ## Quick gate: only the steps the changed files need, no resources step
	@echo "check-changed: scopes: $(or $(strip $(CHECK_SCOPES)),none)"
	$(call check_step,1/9 repository,repo)
	$(call check_step,2a/9 lint Python and panel checks,lint-python)
	$(call changed_step,2b/9 lint C++,lint-cpp,$(call in_scope,cpp))
	$(call changed_step,2c/9 panel JS,panel-js,$(call in_scope,panel))
	$(call changed_step,3/9 types,typecheck,$(call in_scope,python))
	$(call check_step,4/9 dependencies,deps)
	$(call check_step,5/9 secrets,secrets)
	$(call changed_step,6/9 vulnerabilities,audit,$(call in_scope,audit))
	$(call changed_step,7a/9 Python tests,cov-python,$(call in_scope,python))
	$(call changed_step,7b/9 C++ tests,cov-cpp,$(call in_scope,cpp))
	$(call changed_step,7c/9 browser tests,panel-browser,$(call in_scope,panel))
	$(call changed_step,8/9 image,image,$(call in_scope,image e2e))
	$(call changed_step,9/9 end-to-end,e2e,$(call in_scope,e2e))
	@echo "make check-changed: OK (not a full make check: run it before a release)"

check-online: ## Verify the supla-device tag upstream (needs network)
	$(PY) tools/check_submodule.py --online

repo: ## Step 1: helpers/ untracked, no brand names in identifiers, no ids in research docs, EN/PL sections
	$(PY) tools/check_helpers_untracked.py
	$(PY) tools/check_forbidden_identifiers.py
	$(PY) tools/check_research_docs.py
	$(PY) tools/check_doc_sections.py

research-check: ## No device or account identifiers in docs/research/ and profiles/ (NFR3.21)
	$(PY) tools/check_research_docs.py

lint: lint-python lint-cpp ## Step 2: Ruff, clang-format, clang-tidy, panel HTML APIs, workflow and image pins

lint-python: ## Step 2 without C++: Ruff, panel HTML APIs, workflow and image pins
	$(UV) run --locked ruff check .
	$(UV) run --locked ruff format --check .
	$(PY) tools/check_panel_js.py
	$(PY) tools/check_workflow_pins.py
	$(PY) tools/check_dockerfile_pins.py

# clang-tidy checks one file at a time and took most of step 2, so the files
# run in parallel (CLANG_TIDY_JOBS, default: the number of CPUs). The files
# and the checks are the same and any warning still fails (WarningsAsErrors);
# xargs ends with a non-zero code when one file fails.
CLANG_TIDY_JOBS ?= $(shell nproc 2>/dev/null || echo 4)

lint-cpp: ## Step 2, C++ part: clang-format and clang-tidy (parallel)
ifeq ($(strip $(CPP_SOURCES)),)
	@echo "lint: no C++ sources yet; clang-format and clang-tidy skipped"
else
	@$(MAKE) cpp-dev-image
	$(CPP_RUN) clang-format --dry-run --Werror $(CPP_SOURCES)
	$(CPP_RUN) sh -c '$(CPP_CONFIGURE) >/dev/null && printf "%s\n" $(filter %.cc,$(CPP_SOURCES)) \
	  | xargs -P $(CLANG_TIDY_JOBS) -n 1 clang-tidy -p $(CPP_BUILD_DIR) --quiet'
endif

cpp-dev-image: ## Build the pinned C++ tool image (Dockerfile stage cpp-dev)
	docker build --quiet --target cpp-dev --tag $(CPP_DEV_IMAGE) - < Dockerfile >/dev/null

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
	# here installs or ships them, so they are left out of the scan. The panel
	# tools' package-lock.json is scanned; its installed node_modules are not.
	docker run --rm -v "$(CURDIR)":/src:ro \
	  -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0='*' \
	  $(OSV_IMAGE) scan source --recursive --format json --verbosity error \
	  --x-exclude helpers --x-exclude .venv --x-exclude build --x-exclude aidlc --x-exclude .kiro \
	  --x-exclude node_modules --x-exclude 'r:third_party/nlohmann-json/docs' \
	  /src > $(AUDIT_DIR)/osv.json || [ $$? -eq 1 ]
	$(PY) tools/audit_vulnerabilities.py --pip-audit $(AUDIT_DIR)/pip-audit.json \
	  --osv $(AUDIT_DIR)/osv.json --security-md SECURITY.md

test: ## Unit and integration tests without coverage thresholds (no browser tests)
	$(UV) run --locked pytest --ignore=tests/e2e -m "not browser"
ifneq ($(strip $(CPP_SOURCES)),)
	@$(MAKE) cpp-dev-image
	$(CPP_RUN) sh -c '$(CPP_CONFIGURE) >/dev/null && $(CPP_BUILD) \
	  && ctest --test-dir $(CPP_BUILD_DIR) -R "^(u1|u5|u6)_" --output-on-failure'
endif

cov-python: ## Step 7a: pytest with the 80% line-coverage floor (whole gateway and gateway/panel)
	$(UV) run --locked pytest --ignore=tests/e2e -m "not browser" --cov=gateway \
	  --cov-report=term-missing --cov-report=xml:coverage-python.xml --cov-fail-under=80
	@echo "cov-python: gateway/panel/ on its own (NFR4.2, floor 80%)"
	$(UV) run --locked coverage report --include='gateway/panel/*' --fail-under=80

cov-cpp: ## Step 7b: GoogleTest with the 80% line-coverage floor (gcovr)
ifeq ($(strip $(CPP_SOURCES)),)
	@echo "cov-cpp: no C++ sources yet; reported as no sources, not blocking (BR9.3)"
else
	@$(MAKE) cpp-dev-image
	$(CPP_RUN) sh -c '$(CPP_CONFIGURE) >/dev/null && $(CPP_BUILD) \
	  && find $(CPP_BUILD_DIR) -name "*.gcda" -delete \
	  && ctest --test-dir $(CPP_BUILD_DIR) -R "^(u1|u5|u6)_" --output-on-failure \
	  && gcovr --root supla --filter supla/src --fail-under-line 80 $(CPP_BUILD_DIR)'
endif

panel-ci-deps: ## npm ci for the panel tools (tools/panel-ci) in NODE_IMAGE
	$(NODE_RUN) npm ci --prefix tools/panel-ci --ignore-scripts --no-audit --no-fund

panel-js: ## tsc --noEmit --checkJs --strict on the panel JS and node --test, in NODE_IMAGE
ifneq ($(filter panel-js,$(NOT_VERIFIED_TARGETS)),)
	@echo "panel-js: NOT VERIFIED (GATEWAY_CHECK_NOT_VERIFIED)"
else
	@$(MAKE) panel-ci-deps
	$(NODE_RUN) sh -c 'n=$$($(PANEL_TSC) --listFilesOnly | grep -c "gateway/panel/static/js/") \
	  && test "$$n" -gt 0 || { echo "panel-js: tsc found 0 panel files"; exit 1; }'
	$(NODE_RUN) $(PANEL_TSC)
	$(NODE_RUN) sh -c 'out=$$(node --test --test-reporter=tap "tests/panel_js/**/*.test.mjs"); \
	  rc=$$?; printf "%s\n" "$$out"; test "$$rc" -eq 0 || exit "$$rc"; \
	  printf "%s\n" "$$out" | grep -q "^# tests [1-9]" \
	  || { echo "panel-js: node --test ran 0 tests"; exit 1; }'
endif

panel-browser: ## Playwright browser tests (axe-core, CSP, XSS); the browser runs in PLAYWRIGHT_IMAGE
ifneq ($(filter panel-browser,$(NOT_VERIFIED_TARGETS)),)
	@echo "panel-browser: NOT VERIFIED (GATEWAY_CHECK_NOT_VERIFIED)"
else
	bash tools/panel_browser_server.sh start $(PLAYWRIGHT_IMAGE) $(PANEL_BROWSER_WS_PORT)
	@rc=0; $(UV) run --locked pytest -m browser tests/panel_browser \
	  --browser-ws-endpoint=ws://127.0.0.1:$(PANEL_BROWSER_WS_PORT)/ || rc=$$?; \
	  bash tools/panel_browser_server.sh stop $(PLAYWRIGHT_IMAGE) $(PANEL_BROWSER_WS_PORT); \
	  exit $$rc
endif

test-slow: ## Slow U6 tests with the real clock and disk (u6slow_, not in make check)
	@$(MAKE) cpp-dev-image
	$(CPP_RUN) sh -c '$(CPP_CONFIGURE) >/dev/null && cmake --build $(CPP_BUILD_DIR) --target u6_slow_tests \
	  && ctest --test-dir $(CPP_BUILD_DIR) -R "^u6slow_" --output-on-failure'

image: ## Step 8: pin check, build the image, check its files and scan it for secrets
	$(PY) tools/check_submodule.py
	docker buildx build --load \
	  $(if $(IMAGE_CACHE_FROM),--cache-from $(IMAGE_CACHE_FROM)) \
	  $(if $(IMAGE_CACHE_TO),--cache-to $(IMAGE_CACHE_TO)) \
	  --build-arg RELEASE_VERSION=$(RELEASE_VERSION) \
	  --build-arg VCS_REF=$(VCS_REF) \
	  --build-arg BUILD_DATE=$(BUILD_DATE) \
	  --build-arg SOURCE_URL=$(SOURCE_URL) \
	  --tag gateway:$(GATEWAY_IMAGE_TAG) --tag gateway:$(GIT_SHA) .
	@mkdir -p $(IMAGE_DIR)
	@cid=$$(docker create gateway:$(GATEWAY_IMAGE_TAG)); \
	  docker export "$$cid" > $(IMAGE_DIR)/export.tar; status=$$?; \
	  docker rm "$$cid" >/dev/null; exit $$status
	$(PY) tools/check_image_files.py $(IMAGE_DIR)/export.tar
	rm -rf $(IMAGE_DIR)/rootfs && mkdir -p $(IMAGE_DIR)/rootfs
	tar -xf $(IMAGE_DIR)/export.tar -C $(IMAGE_DIR)/rootfs --no-same-owner --no-same-permissions --exclude=dev
	docker run --rm -v "$(CURDIR)":/repo:ro $(GITLEAKS_IMAGE) dir /repo/$(IMAGE_DIR)/rootfs \
	  --config /repo/.gitleaks.toml --redact --no-banner --exit-code 1
	rm -rf $(IMAGE_DIR)/rootfs $(IMAGE_DIR)/export.tar
	@echo "image: gateway:$(GATEWAY_IMAGE_TAG) and gateway:$(GIT_SHA) built and checked"
	@echo "image: size $$(docker image inspect --format '{{.Size}}' gateway:$(GATEWAY_IMAGE_TAG)) bytes"

image-export: ## Save the image as dist/gateway-<sha>.tar.gz (copy to the NAS, docker load -i)
	@mkdir -p dist
	docker save gateway:$(GIT_SHA) | gzip > dist/gateway-$(GIT_SHA).tar.gz
	@echo "image-export: wrote dist/gateway-$(GIT_SHA).tar.gz"

e2e: ## Step 9: end-to-end test in the container (fake transport, no SUPLA Cloud)
	$(UV) run --locked pytest tests/e2e/test_container.py

e2e-cloud: ## Manual end-to-end test against SUPLA Cloud with the author's .env (not in make check)
	$(PY) tools/e2e_cloud.py

suplan-probe: ## SupLAN test device: ROLE=reader CHANNEL=<id> [VIA=lan|server], or ROLE=source
	$(PY) -m tools.suplan_probe --role "$(ROLE)" $(if $(CHANNEL),--channel "$(CHANNEL)") \
	  $(if $(VIA),--via "$(VIA)") $(if $(ENV_FILE),--env-file "$(ENV_FILE)")

resources-quick: ## Step 10: 8 simulated devices, 60 s windows, panel A/B with 2 SSE clients (report)
	$(PY) tools/measure_resources.py --quick --panel-ab --image gateway:$(GATEWAY_IMAGE_TAG)

resources: ## Full NFR2.10 measurement: 60 s warm-up, 5 minutes of RSS and CPU (report)
	$(PY) tools/measure_resources.py --image gateway:$(GATEWAY_IMAGE_TAG)

backup-data: ## Archive the data directory (owner and modes kept) into BACKUP_DIR
	@mkdir -p "$(BACKUP_DIR)"
	@name="data-backup-$$(date +%Y%m%d-%H%M%S)-$(GATEWAY_IMAGE_TAG).tar.gz"; \
	docker run --rm --user 0 --entrypoint /bin/sh \
	  -v "$$(realpath "$(GATEWAY_DATA_HOST_DIR)")":/data:ro \
	  -v "$$(realpath "$(BACKUP_DIR)")":/backup \
	  $(BACKUP_IMAGE) -c "tar -C /data --numeric-owner -cpzf /backup/$$name . \
	    && chown $(HOST_UID):$(HOST_GID) /backup/$$name && chmod 0600 /backup/$$name"; \
	echo "backup-data: wrote $(BACKUP_DIR)/$$name (contains GUID and AUTHKEY, secrets/store.enc with secrets/store.key that decrypts it, and the panel session key panel/jwt.key: keep it private)"

restore-data: ## Replace the data directory with BACKUP=<file> (stop the container first)
	@if [ -z "$(BACKUP)" ]; then echo "restore-data: set BACKUP=<file>" >&2; exit 2; fi
	@if [ ! -f "$(BACKUP)" ]; then echo "restore-data: $(BACKUP) not found" >&2; exit 2; fi
	docker run --rm --user 0 --entrypoint /bin/sh \
	  -v "$$(realpath "$(GATEWAY_DATA_HOST_DIR)")":/data \
	  -v "$$(realpath "$$(dirname "$(BACKUP)")")":/backup:ro \
	  $(BACKUP_IMAGE) -c "find /data -mindepth 1 -delete \
	    && tar -C /data --numeric-owner -xpzf /backup/$$(basename "$(BACKUP)")"
	@echo "restore-data: restored $(BACKUP) into $(GATEWAY_DATA_HOST_DIR)"

diagnostics-export: ## Copy /data/diagnostics into build/diagnostics/ (owned by you) for offline work
	@mkdir -p "$(DIAGNOSTICS_EXPORT_DIR)"
	docker run --rm --user 0 --entrypoint /bin/sh \
	  -v "$$(realpath "$(GATEWAY_DATA_HOST_DIR)")":/data:ro \
	  -v "$$(realpath "$(DIAGNOSTICS_EXPORT_DIR)")":/out $(BACKUP_IMAGE) \
	  -c "cp -r /data/diagnostics/. /out/ && chown -R $(HOST_UID):$(HOST_GID) /out \
	    && chmod -R u+rwX,go-rwx /out"
	@echo "diagnostics-export: copied $(GATEWAY_DATA_HOST_DIR)/diagnostics into $(DIAGNOSTICS_EXPORT_DIR)/"
