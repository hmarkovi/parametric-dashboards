import unittest

import numpy as np

import tracking_manager_v2 as v2


CURVES = {"AT": [(1.75, 0.51), (2.0, 0.55), (3.0, 0.80), (4.0, 1.10), (4.5, 1.25)]}
FLOORS = {"AT": 0.52}


class PreSiResolutionTests(unittest.TestCase):
    def test_exact_interpolated_floor_extrapolated_and_missing(self):
        self.assertEqual(v2.resolve_presi_vmin(CURVES, "AT", 3.0, FLOORS), (0.80, "exact"))
        value, method = v2.resolve_presi_vmin(CURVES, "AT", 2.5, FLOORS)
        self.assertEqual(method, "interpolated")
        self.assertAlmostEqual(value, 0.675)
        value, method = v2.resolve_presi_vmin(CURVES, "AT", 4.9, FLOORS)
        self.assertEqual(method, "extrapolated")
        self.assertGreater(value, 1.25)
        self.assertEqual(v2.resolve_presi_vmin(CURVES, "SAVPU", 1.0, FLOORS), (None, "no_curve"))

    def test_below_curve_start_is_the_floor_not_the_curve_start(self):
        self.assertEqual(v2.resolve_presi_vmin(CURVES, "AT", 1.2, FLOORS), (0.52, "floor"))
        self.assertEqual(v2.resolve_presi_vmin(CURVES, "AT", 1.2, {"AT": 0.45}), (0.45, "floor"))
        self.assertEqual(v2.resolve_presi_vmin(CURVES, "AT", 1.2, {}), (None, "no_curve"))

    def test_in_curve_values_are_truncated_at_the_floor(self):
        self.assertEqual(v2.resolve_presi_vmin(CURVES, "AT", 1.75, FLOORS), (0.52, "floor"))
        self.assertEqual(v2.resolve_presi_vmin(CURVES, "AT", 1.8, FLOORS), (0.52, "floor"))
        value, method = v2.resolve_presi_vmin(CURVES, "AT", 1.9, FLOORS)
        self.assertEqual(method, "interpolated")
        self.assertAlmostEqual(value, 0.534)

    def test_saioc_uses_the_builder_mapping(self):
        curves = {"SAN": [(0.6, 0.5), (1.0, 0.6)]}
        self.assertEqual(v2.resolve_presi_vmin(curves, "SAIOC", 0.8, {"SAN": 0.502})[1], "interpolated")
        self.assertEqual(v2.resolve_presi_vmin(curves, "SAIOC", 0.4, {"SAN": 0.502}), (0.502, "floor"))

    def test_gap_is_signed_relative(self):
        self.assertAlmostEqual(v2.gap_of(0.5, 0.55), 0.1)
        self.assertAlmostEqual(v2.gap_of(0.5, 0.45), -0.1)
        self.assertIsNone(v2.gap_of(None, 0.5))
        self.assertIsNone(v2.gap_of(0.0, 0.5))


class NormaliseTests(unittest.TestCase):
    def test_log_linear_fit_is_evaluated_at_the_target(self):
        x = np.linspace(0.9, 1.1, 50)
        y = np.exp(0.8 * x + 0.2)
        value, method, r2 = v2.normalise(y, x, 1.0)
        self.assertEqual(method, "UPM fit")
        self.assertAlmostEqual(value, float(np.exp(1.0)), places=6)
        self.assertGreater(r2, 0.99)

    def test_weak_fit_falls_back_to_median(self):
        rng = np.random.default_rng(1)
        x = np.linspace(0.9, 1.1, 200)
        y = 5 + rng.normal(0, 0.5, 200)
        value, method, _ = v2.normalise(y, x, 1.0)
        self.assertTrue(method.startswith("median (weak R2"))
        self.assertAlmostEqual(value, float(np.median(y)))

    def test_missing_upm_uses_median(self):
        value, method, _ = v2.normalise(np.array([1.0, 2.0, 3.0]), None, None)
        self.assertEqual((value, method), (2.0, "median (UPM unavailable)"))


class RenderTests(unittest.TestCase):
    def test_gap_cell_states(self):
        self.assertIn("gap hi", v2.gap_cell({"gap": 0.2, "gap_mv": None}))
        self.assertIn("gap lo", v2.gap_cell({"gap": -0.2, "gap_mv": None}))
        self.assertIn("gap ok", v2.gap_cell({"gap": 0.05, "gap_mv": 12.0}))
        self.assertNotIn("<b>", v2.gap_cell({"gap": None}))

    def test_missing_pre_si_is_labelled(self):
        self.assertIn("No Pre-Si", v2.pre_cell({"pre": None, "pre_method": "no_curve", "section": "Vmin"}))
        self.assertIn("Pre-Si blank", v2.pre_cell({"pre": None, "pre_method": "blank", "section": "SICC"}))
        self.assertIn("<sup", v2.pre_cell({"pre": 0.5, "pre_method": "floor", "section": "Vmin"}))

    def test_page_has_no_removed_columns_and_one_table_per_panel(self):
        rows = [{"section": "Vmin", "domain": "CR", "desc": "1.2G LFM [V]", "corner": "LFM", "pre": 0.5, "pre_method": "exact", "post": 0.52,
                 "post_method": "UPM fit", "gap": 0.04, "gap_mv": 20.0, "limiter": "FUN", "gb": 30.0, "s2t": None},
                {"section": "SICC", "domain": "CR", "desc": "", "pre": None, "pre_method": "blank", "post": 2.9, "post_method": "UPM fit",
                 "gap": None, "gap_mv": None, "limiter": "", "gb": None, "s2t": 1.08},
                {"section": "CDYN", "domain": "CR", "desc": "", "pre": 6.2, "pre_method": "model", "post": 7.0, "post_method": "UPM fit",
                 "gap": 0.13, "gap_mv": None, "limiter": "", "gb": None, "s2t": 0.72}]
        page = v2.render_html(rows, {"program": "TP", "model_id": "WW46", "stamp": "note"})
        self.assertEqual(page.count("<table>"), 2)
        self.assertNotIn("Frequency", page)
        self.assertNotIn(">Corner<", page)
        self.assertIn("S2T", page)
        self.assertIn("1.08", page)
        self.assertEqual(page.count("<input class='note'"), 6)
        self.assertIn("data-k='Vmin|CR|LFM'", page)
        self.assertIn("data-k='SICC|CR'", page)
        self.assertIn("localStorage", page)


if __name__ == "__main__":
    unittest.main()
