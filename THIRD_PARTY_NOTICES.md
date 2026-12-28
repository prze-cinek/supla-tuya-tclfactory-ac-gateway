# Third-party notices

This file lists every third-party component this repository depends on, with
its version, license and source. `tools/check_notices.py` (run by
`make check`) fails when a package from `uv.lock` has no row here or the
version differs. The license analysis is in `docs/research/licensing.md`;
license texts are in `LICENSES/`.

License identifiers are SPDX expressions taken from each package's published
metadata (`License-Expression`, or the license classifier when that field is
absent). They have not been reviewed by a lawyer; see the disclaimer in
`docs/research/licensing.md`.

## Runtime Python dependencies (shipped in the image)

| Component | Version | License | Source |
|---|---|---|---|
| pyyaml | 6.0.4 | MIT | https://pypi.org/project/PyYAML/ |
| jsonschema | 4.26.0 | MIT | https://pypi.org/project/jsonschema/ |
| jsonschema-specifications | 2025.9.1 | MIT | https://pypi.org/project/jsonschema-specifications/ |
| referencing | 0.37.0 | MIT | https://pypi.org/project/referencing/ |
| rpds-py | 2026.9.1 | MIT | https://pypi.org/project/rpds-py/ |
| attrs | 26.1.0 | MIT | https://pypi.org/project/attrs/ |
| typing-extensions | 4.16.0 | PSF-2.0 | https://pypi.org/project/typing-extensions/ |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause | https://pypi.org/project/cryptography/ |
| cffi | 2.1.1 | MIT-0 | https://pypi.org/project/cffi/ (dependency of cryptography) |
| pycparser | 3.12 | BSD-3-Clause | https://pypi.org/project/pycparser/ (dependency of cffi) |
| tinytuya | 1.21.1 | MIT | https://pypi.org/project/tinytuya/ (Tuya LAN transport, unit U3) |
| colorama | 0.4.6 | BSD-3-Clause | https://pypi.org/project/colorama/ (dependency of tinytuya) |
| requests | 2.34.2 | Apache-2.0 | https://pypi.org/project/requests/ (dependency of tinytuya) |
| urllib3 | 2.8.0 | MIT | https://pypi.org/project/urllib3/ (dependency of requests) |
| idna | 3.21 | BSD-3-Clause | https://pypi.org/project/idna/ (dependency of requests) |
| certifi | 2026.11.20 | MPL-2.0 | https://pypi.org/project/certifi/ (dependency of requests) |
| charset-normalizer | 3.5.3 | MIT | https://pypi.org/project/charset-normalizer/ (dependency of requests) |
| aiohttp | 3.14.5 | Apache-2.0 AND MIT | https://pypi.org/project/aiohttp/ (HTTP server of the local panel, unit U7) |
| aiohappyeyeballs | 2.7.1 | PSF-2.0 | https://pypi.org/project/aiohappyeyeballs/ (dependency of aiohttp) |
| aiosignal | 1.4.0 | Apache-2.0 | https://pypi.org/project/aiosignal/ (dependency of aiohttp) |
| frozenlist | 1.8.0 | Apache-2.0 | https://pypi.org/project/frozenlist/ (dependency of aiohttp) |
| multidict | 7.2.1 | Apache-2.0 | https://pypi.org/project/multidict/ (dependency of aiohttp) |
| propcache | 0.5.4 | Apache-2.0 | https://pypi.org/project/propcache/ (dependency of aiohttp) |
| yarl | 1.25.1 | Apache-2.0 | https://pypi.org/project/yarl/ (dependency of aiohttp) |
| pyjwt | 2.15.1 | MIT | https://pypi.org/project/PyJWT/ (panel session tokens, unit U7) |

The license texts of the runtime packages are in `LICENSES/`: `MIT.txt`,
`PSF-2.0.txt`, `Apache-2.0.txt` and `BSD-3-Clause.txt` (cryptography is
offered under either of the last two), `MIT-0.txt` (cffi) and `MPL-2.0.txt`
(certifi). TinyTuya and its dependencies came with unit U3; the gateway uses
only TinyTuya's local LAN protocol, never its cloud functions (which use
requests). The panel packages of unit U7 use the same texts: aiohttp
(`Apache-2.0.txt` and `MIT.txt`), aiohappyeyeballs (`PSF-2.0.txt`), aiosignal,
frozenlist, multidict, propcache and yarl (`Apache-2.0.txt`), PyJWT
(`MIT.txt`). The wheels in the image also carry their own license files in
`site-packages`.

## Development and CI Python dependencies (not shipped in the image)

| Component | Version | License | Source |
|---|---|---|---|
| ast-serialize | 0.13.1 | MIT | https://pypi.org/project/ast-serialize/ |
| boolean-py | 5.0 | BSD-2-Clause | https://pypi.org/project/boolean.py/ |
| cachecontrol | 0.15.0 | Apache-2.0 | https://pypi.org/project/CacheControl/ |
| coverage | 7.18.0 | Apache-2.0 | https://pypi.org/project/coverage/ |
| cyclonedx-python-lib | 11.14.0 | Apache-2.0 | https://pypi.org/project/cyclonedx-python-lib/ |
| defusedxml | 0.7.1 | PSF-2.0 | https://pypi.org/project/defusedxml/ |
| filelock | 4.4.2 | MIT | https://pypi.org/project/filelock/ |
| greenlet | 3.5.6 | MIT AND PSF-2.0 | https://pypi.org/project/greenlet/ (dependency of playwright) |
| hypothesis | 6.173.0 | MPL-2.0 | https://pypi.org/project/hypothesis/ (property-based tests, unit U5) |
| iniconfig | 2.3.1 | MIT | https://pypi.org/project/iniconfig/ |
| librt | 0.17.0 | MIT | https://pypi.org/project/librt/ |
| license-expression | 30.4.4 | Apache-2.0 | https://pypi.org/project/license-expression/ |
| markdown-it-py | 4.3.0 | MIT | https://pypi.org/project/markdown-it-py/ |
| mdurl | 0.1.2 | MIT | https://pypi.org/project/mdurl/ |
| msgpack | 1.2.4 | Apache-2.0 | https://pypi.org/project/msgpack/ |
| mypy | 2.4.1 | MIT | https://pypi.org/project/mypy/ |
| mypy-extensions | 1.2.0 | MIT | https://pypi.org/project/mypy-extensions/ |
| packageurl-python | 0.17.6 | MIT | https://pypi.org/project/packageurl-python/ |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | https://pypi.org/project/packaging/ |
| pathspec | 1.1.1 | MPL-2.0 | https://pypi.org/project/pathspec/ |
| pip | 26.3.1 | MIT | https://pypi.org/project/pip/ |
| pip-api | 0.0.35 | Apache-2.0 | https://pypi.org/project/pip-api/ |
| pip-audit | 2.10.1 | Apache-2.0 | https://pypi.org/project/pip-audit/ |
| pip-requirements-parser | 32.0.1 | MIT | https://pypi.org/project/pip-requirements-parser/ |
| platformdirs | 4.14.10 | MIT | https://pypi.org/project/platformdirs/ |
| playwright | 1.66.0 | Apache-2.0 | https://pypi.org/project/playwright/ (panel browser tests, unit U7; the browser runs in `PLAYWRIGHT_IMAGE`) |
| pluggy | 1.7.0 | MIT | https://pypi.org/project/pluggy/ |
| py-serializable | 2.2.0 | Apache-2.0 | https://pypi.org/project/py-serializable/ |
| pygments | 2.21.0 | BSD-2-Clause | https://pypi.org/project/Pygments/ |
| pyparsing | 3.3.3 | MIT | https://pypi.org/project/pyparsing/ |
| pytest | 9.2.0 | MIT | https://pypi.org/project/pytest/ |
| pytest-asyncio | 1.5.0 | Apache-2.0 | https://pypi.org/project/pytest-asyncio/ |
| pytest-cov | 7.1.0 | MIT | https://pypi.org/project/pytest-cov/ |
| rich | 15.0.0 | MIT | https://pypi.org/project/rich/ |
| ruff | 0.17.7 | MIT | https://pypi.org/project/ruff/ |
| sortedcontainers | 2.4.0 | Apache-2.0 | https://pypi.org/project/sortedcontainers/ |
| tomli | 2.5.0 | MIT | https://pypi.org/project/tomli/ |
| tomli-w | 1.2.0 | MIT | https://pypi.org/project/tomli-w/ |
| types-jsonschema | 4.26.0.20261006 | Apache-2.0 | https://pypi.org/project/types-jsonschema/ |
| types-pyyaml | 6.0.12.20261206 | Apache-2.0 | https://pypi.org/project/types-PyYAML/ |

## C++ components (linked into the SUPLA process binary, walking skeleton)

| Component | Version | License | Source |
|---|---|---|---|
| supla-device | v26.12 (1617de330c4f817887558d1abb4c9ae19451ea91) | GPL-2.0-or-later (file headers; LICENSE file is GPL-2.0, see docs/research/licensing.md) | https://github.com/SUPLA/supla-device (git submodule `third_party/supla-device`) |
| nlohmann-json | v3.12.0 (55f93686c01528224f448c19128836e7df245f72) | MIT, Copyright (c) 2013-2025 Niels Lohmann | https://github.com/nlohmann/json (git submodule `third_party/nlohmann-json`) |
| cxxopts | v3.2.0 (3bf268481da8208d171d8908e6491459de3651d7) | MIT, Copyright (c) 2014 Jarryd Beck | https://github.com/jarro2783/cxxopts (git submodule `third_party/cxxopts`) |
| mqtt-c | v1.1.6 (f69ce1e7fd54f3b1834c9c9137ce0ec5d703cb4d) | MIT, Copyright (c) 2018 Liam Bindle | https://github.com/LiamBindle/MQTT-C (git submodule `third_party/mqtt-c`) |

## C++ test components (not linked into the image binary)

| Component | Version | License | Source |
|---|---|---|---|
| googletest | v1.18.0 (063de7e9578f82b369302001269680b4b1553359) | BSD-3-Clause, Copyright 2008 Google Inc. | https://github.com/google/googletest (git submodule `third_party/googletest`) |

The program `supla-gateway` is linked with the components of the first table
and with OpenSSL 3, so it is distributed as a whole under GPL-3.0-or-later
(`LICENSES/GPL-3.0-or-later.txt`); supla-device itself is GPL-2.0-or-later
(`LICENSES/GPL-2.0-or-later.txt`). Its source is this repository at the tag of
the release, with the submodules pinned there; the release on GitHub has the
same source as one file, `supla-tuya-gateway-X.Y.Z-source.tar.gz`.

The image also contains unchanged Debian 12 packages, some under the GPL or
LGPL. Their licenses are in `/usr/share/doc/<package>/copyright` in the image;
`dpkg -l` lists the exact versions, whose source is at
https://snapshot.debian.org/.

supla-device declares nlohmann/json, cxxopts and MQTT-C with `FetchContent`.
The build gives CMake the pinned submodules above through
`FETCHCONTENT_SOURCE_DIR_<NAME>` with `FETCHCONTENT_FULLY_DISCONNECTED=ON`, so
nothing is downloaded at build time (SD7). The MIT license text is in
`LICENSES/MIT.txt`; the copyright lines are in the table. System libraries
from Debian: OpenSSL 3 (Apache-2.0), yaml-cpp (MIT).

## Panel interface files (shipped in the image, unit U7)

The local panel has no build step; these files are in the repository as
released, with their version and SHA-256 in
`gateway/panel/static/VENDORED.json` (`tools/check_notices.py` checks both).

| Component | Version | License | Source |
|---|---|---|---|
| Tabler Icons | 3.58.0 | MIT, Copyright (c) 2020-2026 Paweł Kuna | https://tabler.io/icons, https://registry.npmjs.org/@tabler/icons/-/icons-3.58.0.tgz (30 outline icons as the SVG sprite `gateway/panel/static/icons/sprite.svg`; license text in `gateway/panel/static/icons/LICENSE`) |

## Panel test and tool components (not shipped in the image, unit U7)

| Component | Version | License | Source |
|---|---|---|---|
| axe-core | 4.14.1 | MPL-2.0, Copyright (c) 2015 - 2026 Deque Systems, Inc. | https://github.com/dequelabs/axe-core, https://registry.npmjs.org/axe-core/-/axe-core-4.14.1.tgz (`tests/panel_browser/vendor/axe.min.js`, unchanged release file with its license header; version and SHA-256 in `tests/panel_browser/vendor/VENDORED.json`; browser tests only, never in the image) |
| typescript | 5.9.3 | Apache-2.0 | https://www.npmjs.com/package/typescript (`tsc --checkJs` on the panel JavaScript; `tools/panel-ci/package-lock.json`, installed by `npm ci --ignore-scripts` in `NODE_IMAGE`) |

The source code of axe-core, which the MPL-2.0 requires to be available, is
at the source address above; the license text is in `LICENSES/MPL-2.0.txt`.
The TypeScript license text is in `LICENSES/Apache-2.0.txt`.

## Tools run as containers (not shipped in the image)

| Component | Version | License | Source |
|---|---|---|---|
| gitleaks | v8.30.1 | MIT | https://github.com/gitleaks/gitleaks (image pinned by digest in `Makefile`) |
| osv-scanner | v2.7.1 | Apache-2.0 | https://github.com/google/osv-scanner (image pinned by digest in `Makefile`) |
| node (image `node:22.24.0-bookworm-slim`) | 22.24.0 | MIT (Node.js; the image also holds Debian packages under their own licenses) | https://hub.docker.com/_/node (`NODE_IMAGE`, pinned by digest in `Makefile`; runs `npm ci`, `tsc` and `node --test` for unit U7) |
| playwright/python (image `mcr.microsoft.com/playwright/python:v1.66.0-noble`) | v1.66.0 | Apache-2.0 (Playwright; Chromium and the Ubuntu packages in the image under their own licenses) | https://mcr.microsoft.com/en-us/artifact/mar/playwright/python (`PLAYWRIGHT_IMAGE`, pinned by digest in `Makefile`; the browser of `make panel-browser`, unit U7) |
