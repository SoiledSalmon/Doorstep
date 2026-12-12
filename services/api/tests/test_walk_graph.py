import unittest
from types import SimpleNamespace

from app.walk_graph import build_trace_graph, snap


BOUNDARY = {"type": "Polygon", "coordinates": [[[1, 1], [2, 1], [2, 2], [1, 2], [1, 1]]]}


def fix(lon, sec, accuracy=5, lat=1.5):
    return {"lon": lon, "lat": lat, "accuracyM": accuracy, "capturedAt": f"2026-01-01T00:00:{sec:02d}Z"}


class WalkGraphTest(unittest.TestCase):
    def test_GP01_and_GP03_never_bridge_weak_fixes_or_explicit_gaps(self):
        trace = SimpleNamespace(
            id="walk", complete=True, purpose="walk",
            fixes=[
                fix(1.50, 0), fix(1.50006, 3), fix(1.50012, 6, accuracy=40),
                fix(1.50018, 9), fix(1.50024, 12), fix(1.50030, 15), fix(1.50036, 18),
            ],
            gaps=[{"from": "2026-01-01T00:00:12Z", "to": "2026-01-01T00:00:15Z"}],
        )
        nodes, edges, stats = build_trace_graph([trace], BOUNDARY)
        self.assertEqual(len(nodes), 6)
        self.assertEqual(len(edges), 3)
        self.assertEqual(stats["fixesFilteredLowAccuracy"], 1)
        self.assertEqual(snap(nodes, {"coordinates": [1.50006, 1.5]})["distance"], 0)
        self.assertIsNone(snap(nodes, {"coordinates": [1.6, 1.5]})["nodeId"])

    def test_GP04_incomplete_walks_do_not_change_a_draft(self):
        trace = SimpleNamespace(id="killed", complete=False, purpose="walk", fixes=[fix(1.5, 0), fix(1.50005, 3)], gaps=[])
        nodes, edges, _ = build_trace_graph([trace], BOUNDARY)
        self.assertEqual((nodes, edges), ({}, {}))
