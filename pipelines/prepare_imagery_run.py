"""Convert exported per-cell imagery measurements into a Doorstep import.

Input records carry a cell polygon, baselineCounts aligned to baselineYears,
and earlier/recent built fractions. The two Sentinel-2 windows describe
cloud-masked composites and include the number of scenes used by each one.
"""
from argparse import ArgumentParser, FileType
from datetime import date
import json
import math


def season(window):
    start, end = (date.fromisoformat(piece) for piece in window.split("/"))
    if end <= start:
        raise ValueError("The window end must be after its start.")
    return start, end, ((start.month, start.day), (end.month, end.day))


def prepare(data, baseline_threshold, recent_threshold, min_scenes):
    years = data["baselineYears"]
    baseline = len(set(years)) >= 2
    earlier, recent = data["earlier"], data["recent"]
    e_start, e_end, e_season = season(earlier["interval"])
    r_start, _, r_season = season(recent["interval"])
    if e_end > r_start or e_season != r_season:
        raise ValueError("Choose separate intervals with matching calendar dates.")
    recent_ran = earlier["sceneCount"] >= min_scenes and recent["sceneCount"] >= min_scenes
    cells = []
    for measure in data["cells"]:
        counts = measure.get("baselineCounts")
        if baseline and counts and len(counts) != len(years):
            raise ValueError("Each baseline series must align with baselineYears.")
        delta = counts[-1] - counts[0] if baseline and counts else None
        score = None
        a, b = measure.get("earlierBuiltFraction"), measure.get("recentBuiltFraction")
        if recent_ran and a is not None and b is not None:
            if not (0 <= a <= 1 and 0 <= b <= 1):
                raise ValueError("Built fractions must be between zero and one.")
            score = b - a
        matches = [name for name, value, threshold in (("baseline", delta, baseline_threshold),
                   ("recent", score, recent_threshold)) if value is not None and abs(value) >= threshold]
        if matches:
            rank = len(matches) + math.atan(max(abs(value) for value in (delta, score) if value is not None)) / math.pi
            cells.append({"cell": measure["cell"], "signals": matches, "baselineDelta": delta,
                          "recentScore": score, "rank": rank})
    return {"zoneId": data["zoneId"], "runKey": data["runKey"], "baseline": {"years": years, "ran": baseline},
            "recent": {"ran": recent_ran, "recentWindow": recent["interval"], "earlierWindow": earlier["interval"],
                       "season": r_start.strftime("%m-%d"), "skippedReason": None if recent_ran else "too few cloud-free scenes"},
            "cells": sorted(cells, key=lambda cell: -cell["rank"])}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("measurements", type=FileType(encoding="utf-8"))
    parser.add_argument("--baseline-threshold", type=float, default=1.0)
    parser.add_argument("--recent-threshold", type=float, default=0.15)
    parser.add_argument("--min-scenes", type=int, default=3)
    args = parser.parse_args()
    if not (args.baseline_threshold > 0 and args.recent_threshold > 0 and args.min_scenes >= 1):
        parser.error("Use positive thresholds and a positive minimum scene count.")
    try:
        result = prepare(json.load(args.measurements), args.baseline_threshold, args.recent_threshold, args.min_scenes)
    except (ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
