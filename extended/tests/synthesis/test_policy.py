"""Check the rank tuple, length limit, and per-mask archive coverage."""
from collections import defaultdict
from pathlib import Path
import unittest

from synth.cli import read_json, select_candidate

ROOT = Path(__file__).resolve().parents[2]


def candidate(identity, length, demand):
    return {"candidate_id": identity, "instruction_count": length,
            "register_demand_by_preservation_mask": {"0": demand[0], "1": demand[1]}}


class SelectionTests(unittest.TestCase):
    def test_stable_ties_and_inclusive_length_limit(self):
        shortest = candidate("a", 5, (2, 3))
        tied = candidate("b", 5, (2, 3))
        higher_demand = candidate("0", 5, (2, 4))
        same_demand = candidate("c", 6, (2, 3))
        lower_demand = candidate("d", 7, (2, 2))
        pool = [tied, lower_demand, same_demand, higher_demand, shortest]
        self.assertEqual(select_candidate(pool, 1), shortest)
        self.assertEqual(select_candidate(pool, 1, "synth-regs", 0), shortest)
        self.assertEqual(select_candidate(pool, 1, "synth-regs", 1), shortest)
        self.assertEqual(select_candidate(pool, 1, "synth-regs", 2), lower_demand)
        self.assertEqual(select_candidate(pool, 0, "synth-regs", 2), higher_demand)
        with self.assertRaises(ValueError):
            select_candidate(pool, 1, "synth-regs", -1)

    def test_active_pool_preserves_each_archived_frontier(self):
        archive = read_json(ROOT / "recipes/week3-alternatives.json")
        pool = read_json(ROOT / "recipes/generated/pool.json")
        groups = defaultdict(list)
        for entry in pool["candidates"]:
            groups[entry["operation_key"]].append(entry)
        self.assertEqual(set(groups), set(archive["frontiers_by_preservation_mask"]))
        for key, masks in archive["frontiers_by_preservation_mask"].items():
            for mask, expected in masks.items():
                with self.subTest(key=key, mask=mask):
                    points = {(c["instruction_count"], c["register_demand_by_preservation_mask"][mask])
                              for c in groups[key]}
                    frontier = sorted((length, demand) for length, demand in points
                                      if not any((l, r) != (length, demand) and l <= length and r <= demand
                                                 for l, r in points))
                    self.assertEqual(frontier, [tuple(point) for point in expected])
                    self.assertEqual(select_candidate(groups[key], mask),
                                     select_candidate(groups[key], mask, "synth-regs", 0))
