# Doorstep

Doorstep is an offline-first address registry and simulated emergency dispatch system. Mappers record buildings and entrances on Android, reviewers issue stable codes, and dispatchers use those codes to route responders to the correct doorway. Failed dispatches, public reports and imagery changes feed back into field verification.

The integrated app runs on one laptop with Docker Compose. Synthetic fixtures exercise the main workflows without real residents or emergency calls. RV College of Engineering (RVCE), Bengaluru, is the selected pilot campus. Its boundary and routing data are still drafts.

## Start here

For a click-by-click test, follow the [website, staff console and Android walkthrough](docs/manual-tests/README.md). It includes test accounts, sample codes and known blockers.

1. [Run and test Doorstep](docs/development.md) from a fresh checkout.
2. [Read the architecture and data flow](docs/architecture.md) to find the implementation and storage boundaries.
3. [Check the handoff](docs/handoff.md) for verified work, open tasks, decisions and owners.
4. [Review the repository audit](docs/audit.md) for release risks.
5. [Use the RVCE field checklist](docs/campus/rvce/README.md) when preparing the campus pilot.

## Repository

| Directory | Responsibility |
|---|---|
| [apps/mobile](apps/mobile/README.md) | Android mapper and resident workflows, device queues and GPS capture |
| [apps/console](apps/console/README.md) | Staff console and browser pages for responders, callers and public reports |
| [packages/shared](packages/shared) | Generated API types, typed client, code normalization and error messages |
| [services/api](services/api/README.md) | Registry, sync, live dispatch, access control and graph worker |
| [services/vault](services/vault/README.md) | Consent, occupant identities and disclosure audit on a separate database |
| [pipelines](pipelines/README.md) | Footprint import, graph evaluation and imagery preprocessing |
| [fixtures](fixtures/README.md) | Synthetic registry and vault data, code vectors and test scenarios |
| [api](api) | [Core contract](api/openapi.yaml) and [internal vault contract](api/vault.yaml) |

The [product design](docs/specs/design.md) defines intended behavior. The [edge-case catalogue](docs/specs/edge-cases.md) defines acceptance cases, and the [work split](docs/specs/work-split.md) links the original task IDs to owners. The [original PRD](docs/prd.md) provides background. Follow [CONTRIBUTING](CONTRIBUTING.md) when preparing changes.

## License

Application code is licensed under [MIT](LICENSE). The [RVCE mapping data](docs/campus/rvce/README.md) includes OpenStreetMap data under the Open Database License.
