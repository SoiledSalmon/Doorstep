"""Compare mounted HTTP and WebSocket routes to the Doorstep contracts."""
import argparse
import re
import sys
from pathlib import Path

import yaml
from fastapi.routing import APIWebSocketRoute


ROOT = Path(__file__).resolve().parents[1]
METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}


def canonical(path):
    return re.sub(r"\{[^}]+\}", "{}", path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=("api", "vault"))
    target = parser.parse_args().service
    sys.path.insert(0, str(ROOT / "services" / target))
    from app.main import app

    contract_name, prefix = ("openapi.yaml", "/api/v1") if target == "api" else ("vault.yaml", "/v1")
    with (ROOT / "api" / contract_name).open(encoding="utf-8") as stream:
        paths = yaml.safe_load(stream)["paths"]
    expected = {
        (method, canonical(prefix + path))
        for path, operations in paths.items() for method in operations if method in METHODS
    }
    mounted = {
        (method.lower(), canonical(route.path))
        for route in app.routes for method in getattr(route, "methods", set())
    }
    mounted |= {("get", canonical(route.path)) for route in app.routes if isinstance(route, APIWebSocketRoute)}

    for method, path in sorted(expected - mounted):
        print(f"Missing {method.upper()} {path}")
    print(f"{len(expected & mounted)}/{len(expected)} contract operations mounted")
    return int(bool(expected - mounted))


if __name__ == "__main__":
    sys.exit(main())
