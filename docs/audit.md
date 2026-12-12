# Repository audit

Doorstep targets one pilot laptop with a small number of field mappers and dispatchers. The review covered root and package configuration, both apps, API and vault entry points, Compose and nginx, storage and migrations, the major write and replay paths, pipeline entry points, fixtures and tests. This snapshot records remaining risk at handoff. See [handoff](handoff.md) for ownership and [development](development.md) for commands.

## Release blockers

1. **A pre-Alembic registry cannot start on the current image.** A disposable database created with the original ORM failed when `001_initial` tried to create an existing enum. Its sync enum labels, three JSON columns and an incident actor constraint differ from the baseline. Person B should design and test a data-preserving conversion on an isolated copy before upgrading an installation with captures. Restarting without that work leaves the API unavailable.
2. **The pilot route has no field evidence yet.** The current graph smoke routes on synthetic walking traces. The RVCE outline and access points are still draft OpenStreetMap data. Person A needs to confirm the gate and walk the route before publishing a field graph or bundling an offline map. An unverified crossing can leave responders at a restricted or locked entry.
3. **Native capture and offline browser recovery need real execution.** The Android bundle and generated-client queues passed, but process death, interrupted upload, screen-off GPS, and responder replay in a browser still need manual runs. Record those outcomes before claiming end-to-end offline support.

## Follow-up

4. **Review the JavaScript dependency advisory paths.** The lockfile audit reported 30 advisories with development tooling and 22 with `--omit=dev`, including high findings through `image-size`, `postcss` and `tar`. These counts describe the installed dependency graph. They do not establish exposure in the built app. Person A should update transitive dependencies where the supported Expo toolchain allows it, confirm affected tools remain local during testing, and rerun the Android build and browser checks.
5. **Expand acceptance past route coverage.** All 111 core and six vault contract operations mount. The Docker smoke suite exercises representative authorization, idempotency and response checks. Add targeted cases for remaining role changes, backup restoration of both databases and photos, and public tunnel re-enrollment. Use stable edge-case IDs from the [catalogue](specs/edge-cases.md).

The cleanup replaced conflicting status pages and tool-specific notes with linked, repository-relative documentation. Contracts, migrations, generated client types, synthetic fixtures, and the campus draft are retained because each serves a separate purpose.

Review limits include physical Android behavior, live imagery acquisition, field navigation, tunnel rotation, and installations with legacy data. The audit uses representative paths and tests rather than every permutation of input or role.
