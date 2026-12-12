import unittest

from benchmarks.verification import quality, summary


class BenchmarkTests(unittest.TestCase):
    def test_fixture_pair(self):
        off, on = quality()
        self.assertEqual(off["calls"], 0)
        self.assertGreater(on["useful"], off["useful"])
        self.assertEqual(on["useful"], 5)
        for key in ("missed", "duplicates", "false_saves", "wrong_category", "attribution_errors", "failures"):
            self.assertEqual(on[key], 0, key)

    def test_nearest_rank(self):
        self.assertEqual(summary(list(range(1, 21))), {"median_ms": 10.5, "p95_ms": 19})
        self.assertIsNone(summary([]))
