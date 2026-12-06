import unittest
from logstats import percentile, summarize

LOG = """2026-12-03T21:00:01 GET /api/v1/models 200 10ms
2026-12-03T21:00:02 POST /api/v1/chat/completions 200 20ms
2026-12-03T21:00:03 POST /api/v1/chat/completions 400 5ms
2026-12-03T21:00:04 GET /api/v1/health 200 30ms
garbage line
2026-12-03T21:00:05 POST /api/v1/chat/completions 500 7ms
2026-12-03T21:00:06 GET /api/v1/models 200 40ms""".splitlines()


class T(unittest.TestCase):
    def test_percentile_bounds(self):
        self.assertEqual(percentile([1, 2, 3, 4], 100), 4)
        self.assertEqual(percentile([1, 2, 3, 4], 0), 1)

    def test_percentile_mid(self):
        self.assertEqual(percentile([10, 20, 30, 40], 50), 20)

    def test_summary(self):
        s = summarize(LOG)
        self.assertEqual(s["requests"], 6)
        self.assertEqual(s["errors"], 2)
        self.assertEqual(s["p50_ms"], 20)
        self.assertEqual(s["p95_ms"], 40)


if __name__ == "__main__":
    unittest.main()
