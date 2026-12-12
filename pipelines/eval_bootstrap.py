"""Print Open Buildings bootstrap outcomes, including retired rejections."""
import argparse
import json
import os
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("api_root", help="Doorstep API root, including /api/v1")
    parser.add_argument("zone_id")
    args = parser.parse_args()
    token = os.environ.get("DOORSTEP_BOOTSTRAP_TOKEN")
    if not token:
        parser.error("Set DOORSTEP_BOOTSTRAP_TOKEN to a staff administrator access token.")
    url = f"{args.api_root.rstrip('/')}/zones/{args.zone_id}/bootstrap-outcomes"
    with urlopen(Request(url, headers={"Authorization": "Bearer " + token}), timeout=30) as response:
        counts = json.load(response)
    total = sum(counts.values())
    print(json.dumps({key: {"count": count, "share": count / total if total else 0}
                      for key, count in counts.items()}, indent=2))


if __name__ == "__main__":
    main()
