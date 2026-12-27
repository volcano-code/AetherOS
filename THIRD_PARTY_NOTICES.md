# Third-party notices

## Historical repair studies and portable demonstration

The R4 benchmark uses snapshots and excerpts from boltons, click, humanize, more-itertools, packaging and python-dotenv. See the [notices for each pinned revision](docs/evidence/r4-25/LICENSES.md) and the [humanize](docs/evidence/r4-23/deliveries/H1-LICENSE.txt) and [python-dotenv](docs/evidence/r4-23/deliveries/D1-LICENSE.txt) delivery samples. The [portable candidate](docs/evidence/r4-26/CREDITS.md) includes a humanize excerpt and its corresponding license. Model weights, local test dependencies and container images are excluded.

## NousResearch Hermes Agent

AetherOS uses NousResearch Hermes Agent as a pinned Git submodule at vendor/hermes.

- Source: https://github.com/NousResearch/hermes-agent
- License observed in upstream root: MIT
- Copyright: Copyright (c) 2025 Nous Research
- Reference commit: f7e2898aaefc8f967dbf7345e3999a65672fe60e

The submodule retains its upstream LICENSE, copyright notices, and Git history. AetherOS does not relicense those files.

## Agnes Harness — architectural reference only

AetherOS references selected public architecture ideas from Agnes Harness (AgnesAI-Labs/agnes-harness): append-only execution ledgers, explicit unknown-effect reconciliation, capability-aware version pinning, and two-level learning/refinement.

- Source: https://github.com/AgnesAI-Labs/agnes-harness
- Upstream license: Apache-2.0
- Usage in AetherOS: architecture reference only
- Copied Agnes source/package/runtime: none
- Runtime dependency: none

AetherOS independently implements its own Python contracts. No Agnes code or assets are vendored, and the Agnes license does not apply to AetherOS original code.

## Dependency and asset audit

The control-plane core and approval application use Python standard-library
modules. The optional `web` extra installs Uvicorn 0.55.0, whose package metadata
declares BSD-3-Clause; its source is [Kludex/uvicorn](https://github.com/Kludex/uvicorn).
No Uvicorn source is copied into this repository. The compliance job installs the
extra and retains the resolved dependency audit, license inventory and SBOM.

The browser CI job uses Playwright for Python 1.65.3 (package metadata:
Apache-2.0; [upstream](https://github.com/microsoft/playwright-python)) and its
downloaded Chromium. They are CI dependencies rather than bundled application
assets, and their separate environment is not covered by the host compliance
SBOM. The approval HTML/CSS/JavaScript are original repository files and load no
third-party font, script or image from the network.

Selected Hermes extras/plugins, the Docker image and deployment/browser
environments retain separate dependency and asset-license release gates. See
[ADR 0004](docs/adr/0004-authenticated-approval-boundary.md#dependency-decision)
for the server pin and update policy.
