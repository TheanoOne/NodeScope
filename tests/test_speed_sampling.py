from __future__ import annotations

import unittest

from nodescope.benchmark import (
    SPEED_SAMPLE_INTERVAL_SECONDS,
    _SpeedSampleCollector,
)


class SpeedSamplingTests(unittest.TestCase):
    def test_default_four_second_test_produces_sixteen_samples(self) -> None:
        collector = _SpeedSampleCollector(100.0)
        for index in range(1, 17):
            collector.add(1_000_000, 100.0 + index * 0.25)

        samples = collector.finish(104.0)

        self.assertEqual(SPEED_SAMPLE_INTERVAL_SECONDS, 0.25)
        self.assertEqual(len(samples), 16)
        for sample in samples:
            self.assertAlmostEqual(sample, 4.0)

    def test_one_second_test_produces_four_samples(self) -> None:
        collector = _SpeedSampleCollector(200.0)
        for index in range(1, 5):
            collector.add(2_000_000, 200.0 + index * 0.25)

        samples = collector.finish(201.0)

        self.assertEqual(len(samples), 4)
        self.assertEqual(max(samples), 8.0)

    def test_trailing_fragment_is_kept_only_when_long_enough(self) -> None:
        kept = _SpeedSampleCollector(300.0)
        kept.add(500_000, 300.1)
        self.assertEqual(len(kept.finish(300.3)), 1)
        self.assertAlmostEqual(kept.samples[0], 0.5 / 0.3)

        ignored = _SpeedSampleCollector(300.0)
        ignored.add(500_000, 300.1)
        self.assertEqual(ignored.finish(300.15), [])


if __name__ == "__main__":
    unittest.main()
