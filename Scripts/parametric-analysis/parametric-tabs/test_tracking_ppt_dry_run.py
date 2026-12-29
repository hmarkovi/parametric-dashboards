from __future__ import annotations

import unittest

import tracking_ppt_dry_run as dry_run


class NvlsInterpolationTests(unittest.TestCase):
    def test_exact_frequency_is_not_marked_interpolated(self):
        value, method = dry_run._interp_with_method([(1.0, 0.5), (2.0, 0.7)], 1.0)
        self.assertEqual(value, 0.5)
        self.assertEqual(method, "exact")

    def test_between_points_is_linearly_interpolated(self):
        value, method = dry_run._interp_with_method([(1.0, 0.5), (2.0, 0.7)], 1.5)
        self.assertAlmostEqual(value, 0.6)
        self.assertEqual(method, "interpolated")

    def test_outside_curve_range_is_not_extrapolated(self):
        for frequency in (0.9, 2.1):
            with self.subTest(frequency=frequency):
                value, method = dry_run._interp_with_method([(1.0, 0.5), (2.0, 0.7)], frequency)
                self.assertIsNone(value)
                self.assertEqual(method, "outside measured range")


if __name__ == "__main__":
    unittest.main()
