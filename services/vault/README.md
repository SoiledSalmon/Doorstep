# Doorstep consent vault

[FastAPI entry point](app/main.py) implements the [internal vault contract](../../api/vault.yaml). The core API uses a service token over the internal Compose network. The vault uses its own PostgreSQL instance and credentials. It identifies the unit by opaque ID and stores synthetic occupant identities, consent by scope and disclosure audit.

Dispatch disclosures require current consent. Withdrawal changes subsequent reads, and the core API continues dispatch with empty occupant context during a vault outage. Use the [development guide](../../docs/development.md) to seed synthetic data and the [handoff](../../docs/handoff.md) for current acceptance evidence.
