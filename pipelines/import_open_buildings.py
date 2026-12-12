"""Import Open Buildings v3 features with stable IDs into a Doorstep zone.

Accepts a GeoJSON FeatureCollection with 'source_id' and 'confidence' properties.
Authentication is supplied through DOORSTEP_BOOTSTRAP_TOKEN.
"""
import argparse
import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("api_root", help="Doorstep API root, including /api/v1")
    parser.add_argument("zone_id")
    parser.add_argument("geojson", type=argparse.FileType(encoding="utf-8"))
    args = parser.parse_args()
    token = os.environ.get("DOORSTEP_BOOTSTRAP_TOKEN")
    if not token:
        parser.error("Set DOORSTEP_BOOTSTRAP_TOKEN to a staff administrator access token.")
    features = json.load(args.geojson)
    if features.get("type") != "FeatureCollection":
        parser.error("Use a GeoJSON FeatureCollection.")
    fixtures = [{"sourceId": str(feature["properties"]["source_id"]), "footprint": feature["geometry"],
                 "confidence": float(feature["properties"]["confidence"])} for feature in features["features"]]
    if len({item["sourceId"] for item in fixtures}) != len(fixtures):
        parser.error("Each source_id must appear only once.")
    totals = {"createdIds": [], "existingSourceIds": [], "outsideSourceIds": []}
    for start in range(0, len(fixtures), 500):
        request = Request(f"{args.api_root.rstrip('/')}/zones/{args.zone_id}/bootstrap-imports",
                          json.dumps({"footprints": fixtures[start:start + 500]}).encode(), method="POST",
                          headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
        try:
            with urlopen(request, timeout=30) as response:
                result = json.load(response)
        except HTTPError as failure:
            parser.exit(1, f"Import request failed with HTTP {failure.code}. Re-run to resume earlier batches.\n")
        for key in totals:
            totals[key].extend(result[key])
    print(json.dumps(totals))


if __name__ == "__main__":
    main()
