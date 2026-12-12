# Doorstep core API and graph worker

[FastAPI entry point](app/main.py) mounts the [core contract](../../api/openapi.yaml) at `/api/v1`. The service owns staff accounts, field sync, structures and codes, graph versions, dispatch, tasks, feedback and imagery imports. It persists registry data to PostgreSQL with PostGIS and images to a local volume. The [worker](app/worker.py) processes graph jobs from the registry database.

Registry behavior, scope boundaries and adjacent services are described in [architecture](../../docs/architecture.md). Use the [development guide](../../docs/development.md) for Compose, migrations, seed, backup and test commands. The [handoff](../../docs/handoff.md) records where coverage ends, including upgrades from the pre-Alembic ORM schema.
