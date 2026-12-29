"""Unit tests for the generic tracking table module (Pre-Si resolution, gap, FV parsing, corners, CDYN flags)."""
import math
import unittest

import numpy as np
import pandas as pd

import tracking_table as tt


class PreSiResolution(unittest.TestCase):
    PTS = [(1.0, 0.50), (2.0, 0.70), (3.0, 0.90)]

    def test_exact_interpolated_extrapolated(self):
        self.assertEqual(tt.resolve_presi_vmin(self.PTS, 2.0, None), (0.70, "exact"))
        v, m = tt.resolve_presi_vmin(self.PTS, 2.5, None)
        self.assertEqual(m, "interpolated")
        self.assertAlmostEqual(v, 0.80)
        v, m = tt.resolve_presi_vmin(self.PTS, 4.0, None)
        self.assertEqual(m, "extrapolated")
        self.assertAlmostEqual(v, 1.10)

    def test_floor_truncates_and_replaces_below_start(self):
        self.assertEqual(tt.resolve_presi_vmin(self.PTS, 1.0, 0.55), (0.55, "floor"))
        self.assertEqual(tt.resolve_presi_vmin(self.PTS, 0.5, 0.55), (0.55, "floor"))
        self.assertEqual(tt.resolve_presi_vmin(self.PTS, 0.5, None), (None, "no_curve"))

    def test_no_curve(self):
        self.assertEqual(tt.resolve_presi_vmin([], 1.0, 0.5), (None, "no_curve"))


class Gap(unittest.TestCase):
    def test_gap(self):
        self.assertAlmostEqual(tt.gap_of(0.5, 0.55), 0.1)
        self.assertIsNone(tt.gap_of(None, 0.5))
        self.assertIsNone(tt.gap_of(0.0, 0.5))


class ParseFv(unittest.TestCase):
    def test_sentinel_and_agreement(self):
        self.assertEqual(tt.parse_fv("1.2^0.55%2.0^0.70"), {1.2: 0.55, 2.0: 0.70})
        self.assertEqual(tt.parse_fv("1.2^0.55%2.0^-9999"), {1.2: 0.55})
        self.assertEqual(tt.parse_fv("1.2^0.55~1.2^0.55"), {1.2: 0.55})
        self.assertEqual(tt.parse_fv("1.2^0.55~1.2^0.60"), {})   # segments disagree: frequency dropped

    def test_bad_input(self):
        for bad in (None, "", float("nan"), "abc", "1.2^x"):
            self.assertEqual(tt.parse_fv(bad), {})


class Corners(unittest.TestCase):
    def test_lfm_tfm_hfm(self):
        recs = [{"f": 1.0, "med": 0.50}, {"f": 2.0, "med": 0.648}, {"f": 3.0, "med": 0.66}, {"f": 4.0, "med": 0.90}]
        c = tt.pick_corners(recs)
        self.assertEqual(c["LFM"]["f"], 1.0)
        self.assertEqual(c["TFM"]["f"], 4.0)
        self.assertEqual(c["HFM"]["f"], 2.0)


class Flow(unittest.TestCase):
    def test_release_and_fallback(self):
        rel = {"freqs": {"IAA00": {"F1": [1.2], "F2": [3.3], "FMIN": [0.4]}}}
        self.assertEqual(tt.flow_label(rel, ["IAA00"], 3.3, [1.2, 3.3]), "F2")
        self.assertEqual(tt.flow_label(None, ["IAA00"], 3.3, [1.2, 3.3]), "F2")


class DomainsAndRows(unittest.TestCase):
    def test_only_requested_rows(self):
        self.assertNotIn("SAVPU", tt.DOMAIN_ORDER)
        self.assertIn("SADPU", tt.DOMAIN_ORDER)
        self.assertEqual(set(tt.CDYN_ROWS), {"CR", "Atom", "GT", "SA-Atom"})
        self.assertEqual(abs(tt.TOLERANCE - 0.10) < 1e-12, True)


class CdynFlags(unittest.TestCase):
    CFG = {"min_n": 30, "sicc_gap_pct": 10}

    def test_flags_only_real_gaps_and_skip_cross(self):
        programs = [{"name": "A"}, {"name": "B", "cross": True}]
        cs = [
            {"d": "CR", "p": 0, "n": 100, "v": 6.2, "pr": 5.0, "rt": 1.24, "pu": "U1PU5"},
            {"d": "GT", "p": 0, "n": 100, "v": 5.1, "pr": 5.0, "rt": 1.02, "pu": "U1PU4"},
            {"d": "Atom", "p": 0, "n": 10, "v": 9.0, "pr": 5.0, "rt": 1.8, "pu": "U1PU5"},
            {"d": "CR", "p": 1, "n": 100, "v": 6.2, "pr": 5.0, "rt": 1.24, "pu": "U1PU5"},
        ]
        flags = tt.cdyn_flags(cs, programs, self.CFG, "WW46")
        self.assertEqual([(f["d"], f["p"], f["par"], f["c"], f["m"]) for f in flags], [("CR", 0, "CDYN", 1, "WW46")])


class Normalise(unittest.TestCase):
    def test_median_without_upm(self):
        v, m, r2 = tt.normalise(np.array([1.0, 2.0, 3.0]), None, None, lambda *a, **k: None, 0.3)
        self.assertAlmostEqual(v, 2.0)
        self.assertTrue(math.isfinite(v))


class GuardbandCoreIndex(unittest.TestCase):
    def test_one_based_column_suffix_maps_to_fv_cores_and_single_core_domains_work(self):
        n = 3
        frame = pd.DataFrame({
            "u1": [0.60] * n, "u4": [0.70] * n, "g1": [0.50] * n,
            "VA-NA-IAA00-FV_MODEL_FINAL[SSE]_CLASSHOT": ["1.0^0.80"] * n,   # FV core 0 = last position (suffix 4)
            "VA-NA-IAA03-FV_MODEL_FINAL[SSE]_CLASSHOT": ["1.0^0.90"] * n,   # FV core 3 = first position (suffix 1)
            "VA-NA-GT-FV_MODEL_FINAL[GTVPG]_CLASSHOT": ["1.0^0.60"] * n,
        })
        cols = [("u1", "U1PU5", "CR", 1.0, 1), ("u4", "U1PU5", "CR", 1.0, 4), ("g1", "U1PU4", "GT", 1.0, 1)]
        gb, with_fv = tt.guardband(frame, np.zeros(n, int), cols, lambda t: t)
        self.assertAlmostEqual(gb[(0, "CR", 1.0)][0], 200.0)   # 300 mV (suffix 1) and 100 mV (suffix 4), 3 units each
        self.assertAlmostEqual(gb[(0, "GT", 1.0)][0], 100.0)
        self.assertEqual(with_fv, {0})


class SidecarMergeAndCoverage(unittest.TestCase):
    COL = "VA-NA-CR-FV_MODEL_FINAL[F1]_CLASSHOT"

    def test_merge_fills_only_empty_cells(self):
        frame = pd.DataFrame({"u": ["a", "b", "c"], self.COL: ["0.7", "", None]})
        side = pd.DataFrame({self.COL: ["0.9", "0.8", "0.6"], "VA-NA-GT-FV_MODEL_FINAL[F1]_CLASSHOT": ["1", "2", "3"]})
        out = tt.merge_sidecars(frame, side)
        self.assertEqual(list(out[self.COL]), ["0.7", "0.8", "0.6"])
        self.assertEqual(list(out["VA-NA-GT-FV_MODEL_FINAL[F1]_CLASSHOT"]), ["1", "2", "3"])

    def test_coverage_counts_units_with_any_fv_value(self):
        frame = pd.DataFrame({self.COL: ["0.7", "", None, "0.5"], "other": ["x"] * 4})
        cov = tt.fv_coverage(frame, np.array([0, 0, 1, 1]), 2)
        self.assertEqual(cov, {0: [1, 2], 1: [1, 2]})

    def test_coverage_without_fv_columns_is_zero(self):
        cov = tt.fv_coverage(pd.DataFrame({"other": [1, 2]}), np.array([0, 0]), 1)
        self.assertEqual(cov, {0: [0, 2]})


if __name__ == "__main__":
    unittest.main()
