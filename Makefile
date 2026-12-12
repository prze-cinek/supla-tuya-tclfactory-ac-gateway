# Local quality gate and helpers. `make check` is the same gate CI runs
# (infrastructure-design/cicd-pipeline.md): steps 1-9 in order, first failure stops;
# step 10 (resources) only reports and never fails the gate.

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
HOST_UID := $(shell id -u)
HOST_GID := $(shell id -g)

# C++ tools (CMake, compiler, clang-format, clang-tidy, gcovr) run in the
# `cpp-dev` stage of the Dockerfile, so the host and CI use the same pinned
# versions. The stage needs no build context, so it is built from stdin.
CPP_DEV_IMAGE := gateway-cpp-dev:local
CPP_RUN := docker run --rm --user $(HOST_UID):$(HOST_GID) -v "$(CURDIR)":/src -w /src $(CPP_DEV_IMAGE)
CPP_CONFIGURE := cmake -S supla -B $(CPP_BUILD_DIR) -G Ninja -DCMAKE_BUILD_TYPE=Debug -DGATEWAY_COVERAGE=ON
CPP_BUILD := cmake --build $(CPP_BUILD_DIR) --target u1_tests u5_tests u6_tests supla-gateway

GATEWAY_IMAGE_TAG ?= dev
GIT_SHA := $(shell git rev-parse --short=12 HEAD 2>/dev/null || echo nogit)
IMAGE_DIR := build/image
# Layer cache for `make image`. CI sets these to type=gha (cicd-pipeline.md);
# locally they stay empty and buildx uses its local cache.
IMAGE_CACHE_FROM ?=
IMAGE_CACHE_TO ?=
GATEWAY_DATA_HOST_DIR ?= ./data
BACKUP_DIR ?= .
BACKUP_IMAGE ?= gateway:$(GATEWAY_IMAGE_TAG)
# Target of make diagnostics-export; the end-to-end test points it at its own directory.
DIAGNOSTICS_EXPORT_DIR ?= build/diagnostics

.PHONY: help check check-online repo research-check lint typecheck deps secrets audit test \
        cov-python cov-cpp test-slow cpp-dev-image image image-export e2e e2e-cloud resources \
        resources-quick backup-data restore-data diagnostics-export

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

check: ## Full local gate (steps 1-9 block, step 10 reports)
	@echo "== 1/10 repository";      $(MAKE) repo
	@echo "== 2/10 lint and format"; $(MAKE) lint
	@echo "== 3/10 types";           $(MAKE) typecheck
	@echo "== 4/10 dependencies";    $(MAKE) deps
	@echo "== 5/10 secrets";         $(MAKE) secrets
	@echo "== 6/10 vulnerabilities"; $(MAKE) audit
	@echo "== 7/10 tests";           $(MAKE) cov-python cov-cpp
	@echo "== 8/10 image";           $(MAKE) image
	@echo "== 9/10 end-to-end";      $(MAKE) e2e
	@echo "== 10/10 resources (report only)"; \
	  $(MAKE) resources-quick || echo "resources: no result (report only, not blocking)"
	@echo "make check: OK"

check-online: ## Verify the supla-device tag upstream (needs network)
	$(PY) tools/check_submodule.py --online

repo: ## Step 1: helpers/ untracked, no brand names in identifiers, no ids in research docs, EN/PL sections
	$(PY) tools/check_helpers_untracked.py
	$(PY) tools/check_forbidden_identifiers.py
	$(PY) tools/check_research_docs.py
	$(PY) tools/check_doc_sections.py

research-check: ## No device or account identifiers in docs/research/ and profiles/ (NFR3.21)
	$(PY) tools/check_research_docs.py

lint: ## Step 2: Ruff, clang-format, clang-tidy, workflow and Dockerfile pins
	$(UV) run --locked ruff check .
	$(UV) run --locked ruff format --check .
ifeq ($(strip $(CPP_SOURCES)),)
	@echo "lint: no C++ sources yet; clang-format and clang-tidy skipped"
else
	@$(MAKE) cpp-dev-image
	$(CPP_RUN) clang-format --dry-run --Werror $(CPP_SOURCES)
	$(CPP_RUN) sh -c '$(CPP_CONFIGURE) >/dev/null && clang-tidy -p $(CPP_BUILD_DIR) --quiet $(filter %.cc,$(CPP_SOURCES))'
endif
	$(PY) tools/check_workflow_pins.py
	$(PY) tools/check_dockerfile_pins.py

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
	@$(MAKE) cpp-dev-image
	$(CPP_RUN) sh -c '$(CPP_CONFIGURE) >/dev/null && $(CPP_BUILD) \
	  && ctest --test-dir $(CPP_BUILD_DIR) -R "^(u1|u5|u6)_" --output-on-failure'
endif

cov-python: ## Step 7a: pytest with the 80% line-coverage floor
	$(UV) run --locked pytest --ignore=tests/e2e --cov=gateway --cov-report=term-missing \
	  --cov-report=xml:coverage-python.xml --cov-fail-under=80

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

test-slow: ## Slow U6 tests with the real clock and disk (u6slow_, not in make check)
	@$(MAKE) cpp-dev-image
	$(CPP_RUN) sh -c '$(CPP_CONFIGURE) >/dev/null && cmake --build $(CPP_BUILD_DIR) --target u6_slow_tests \
	  && ctest --test-dir $(CPP_BUILD_DIR) -R "^u6slow_" --output-on-failure'

image: ## Step 8: pin check, build the image, check its files and scan it for secrets
	$(PY) tools/check_submodule.py
	docker buildx build --load \
	  $(if $(IMAGE_CACHE_FROM),--cache-from $(IMAGE_CACHE_FROM)) \
	  $(if $(IMAGE_CACHE_TO),--cache-to $(IMAGE_CACHE_TO)) \
	  --label org.opencontainers.image.revision=$(GIT_SHA) \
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

image-export: ## Save the image as dist/gateway-<sha>.tar.gz (copy to the NAS, docker load -i)
	@mkdir -p dist
	docker save gateway:$(GIT_SHA) | gzip > dist/gateway-$(GIT_SHA).tar.gz
	@echo "image-export: wrote dist/gateway-$(GIT_SHA).tar.gz"

e2e: ## Step 9: end-to-end test in the container (fake transport, no SUPLA Cloud)
	$(UV) run --locked pytest tests/e2e/test_container.py

e2e-cloud: ## Manual end-to-end test against SUPLA Cloud with the author's .env (not in make check)
	$(PY) tools/e2e_cloud.py

resources-quick: ## Step 10: 8 simulated devices, 60 s of RSS and CPU into build/resources.json (report)
	$(PY) tools/measure_resources.py --quick --image gateway:$(GATEWAY_IMAGE_TAG)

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
	echo "backup-data: wrote $(BACKUP_DIR)/$$name (contains GUID and AUTHKEY, and secrets/store.enc with secrets/store.key that decrypts it: keep it private)"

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
