# Walking-skeleton image (plan Step 23): tini -> gateway run (Python) -> supla-gateway (C++).
#
# Every base image is pinned by digest and every apt package by version
# (SD7, checked by tools/check_dockerfile_pins.py). The build needs no
# network for source repositories: supla-device and the libraries it uses
# come from the pinned submodules in the build context. Nothing secret is
# copied: .dockerignore keeps out helpers/, .env, data/ and key files (SD6).

# --- C++ toolchain shared by the image build and `make` (lint, tests, coverage)
FROM debian:bookworm@sha256:1d04200c2ece1d4d75a2a6f8e11ebce7d86a2ae28b34bb2c9cbb3ee9f4953e75 AS cpp-toolchain
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      build-essential=12.9 \
      cmake=3.25.1-1 \
      libssl-dev=3.0.22-1~deb12u2 \
      libyaml-cpp-dev=0.7.0+dfsg-8+b1 \
      ninja-build=1.11.1-2~deb12u1 \
 && rm -rf /var/lib/apt/lists/*

# --- C++ development tools used by `make lint` and `make cov-cpp` (not in the image)
FROM cpp-toolchain AS cpp-dev
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      clang-format=1:14.0-55.7~deb12u1 \
      clang-tidy=1:14.0-55.7~deb12u1 \
      gcovr=5.2-1 \
 && rm -rf /var/lib/apt/lists/*

# --- supla-gateway binary
FROM cpp-toolchain AS builder-cpp
WORKDIR /src
COPY third_party/supla-device third_party/supla-device
COPY third_party/nlohmann-json third_party/nlohmann-json
COPY third_party/cxxopts third_party/cxxopts
COPY third_party/mqtt-c third_party/mqtt-c
COPY supla supla
RUN cmake -S supla -B /build -G Ninja -DCMAKE_BUILD_TYPE=Release -DGATEWAY_BUILD_TESTS=OFF \
 && cmake --build /build --target supla-gateway \
 && strip /build/supla-gateway

# --- Python environment from uv.lock (hash-checked)
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS builder-python
COPY --from=ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12
WORKDIR /app
COPY pyproject.toml uv.lock LICENSE ./
RUN uv sync --locked --no-dev --no-install-project --no-cache
COPY gateway gateway
COPY contracts contracts
COPY profiles profiles
# The brand name list read by the profile id check (gateway/profiles/names.py, BR3.7).
COPY tools/forbidden-identifiers.txt tools/forbidden-identifiers.txt
# The gateway is installed editable, so uv compiles only its dependencies. Without
# bytecode every `gateway health` (each 5 s) would compile its modules again.
RUN uv sync --locked --no-dev --no-cache \
 && python -m compileall -q --invalidation-mode unchecked-hash gateway

# --- runtime
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS runtime
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libssl3=3.0.22-1~deb12u2 \
      libyaml-cpp0.7=0.7.0+dfsg-8+b1 \
      tini=0.19.0-1+b3 \
 && rm -rf /var/lib/apt/lists/* /var/cache/apt/*.bin /var/log/apt /var/log/dpkg.log \
 && groupadd --gid 10001 gateway \
 && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent \
      --shell /usr/sbin/nologin gateway \
 && mkdir -p /data /run/gateway /config \
 && chown 10001:10001 /data /run/gateway \
 && chmod 0700 /data /run/gateway
# The base image has no bytecode of the standard library: compile what a start loads.
RUN cd /usr/local/lib/python3.12 \
 && python -m compileall -q -l --invalidation-mode unchecked-hash \
      . asyncio collections concurrent/futures ctypes email encodings http importlib \
      importlib/metadata importlib/resources json logging re sqlite3 urllib
COPY --from=builder-python /app /app
COPY --from=builder-cpp /build/supla-gateway /opt/gateway/bin/supla-gateway
# Licence texts travel with the binaries (U8 M4). supla-gateway as a whole is
# GPL-3.0-or-later: supla-device (GPL-2.0-or-later) linked with OpenSSL 3 (Apache-2.0).
COPY LICENSE THIRD_PARTY_NOTICES.md /usr/share/doc/supla-tuya-gateway/
COPY LICENSES /usr/share/doc/supla-tuya-gateway/LICENSES
ENV PATH=/app/.venv/bin:/usr/local/bin:/usr/bin:/bin \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GATEWAY_CONFIG=/config/gateway.yaml \
    GATEWAY_DATA_DIR=/data \
    GATEWAY_RUN_DIR=/run/gateway \
    GATEWAY_PROFILES_DIR=/app/profiles \
    MALLOC_MMAP_THRESHOLD_=131072
# A fixed glibc mmap threshold keeps the panel's short-lived buffers from
# growing the heap (U7, M6); the SUPLA process does not get this variable.
# The local panel listens on GATEWAY_PANEL_BIND:GATEWAY_PANEL_PORT (default
# 0.0.0.0:9040). With network_mode: host this line only documents the port.
EXPOSE 9040
USER 10001:10001
WORKDIR /app
# Release metadata (U8 M4), set by make image; the defaults mark a build
# outside make. Kept last so a new commit does not rebuild any layer.
ARG RELEASE_VERSION=0.0.0-dev
ARG VCS_REF=unknown
ARG BUILD_DATE=1970-01-01T00:00:00Z
# Repository URL; set by the release workflow so ghcr.io links the package.
ARG SOURCE_URL=
LABEL org.opencontainers.image.title="supla-tuya-gateway" \
      org.opencontainers.image.description="Local SUPLA gateway for Tuya air conditioners" \
      org.opencontainers.image.licenses="MIT AND GPL-3.0-or-later" \
      org.opencontainers.image.version="${RELEASE_VERSION}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.source="${SOURCE_URL}"
# Start period 60 s as in the health evaluation (NFR8.10, gateway/observability/health.py).
HEALTHCHECK --interval=5s --timeout=3s --retries=3 --start-period=60s CMD ["gateway", "health"]
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["gateway", "run"]
