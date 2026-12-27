from __future__ import annotations

import unittest

from pptx import Presentation

import tracking_slides as ts


def _blank_slide(prs, title):
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = title
    return slide


def _vmin(domain, corner, flow, f, pre, post, gap, nvls=None, interp=False):
    return {"d": domain, "c": corner, "fl": flow, "f": f, "pre": pre, "post": post, "gap": gap,
            "gb": 50.0, "lim": "LIM", "nvls": nvls, "nvls_interp": interp}


def _records(n_domains=3):
    vmin = [_vmin(f"D{i}", c, fl, 1.0 + j, 0.5, 0.52, 0.04, 0.53, j == 1)
            for i in range(n_domains) for j, (c, fl) in enumerate([("LFM", "F1"), ("HFM", "F2"), ("TFM", "F7")])]
    sicc = [{"d": "CR", "pre": 2.0, "post": 2.5, "gap": 0.25, "s2t": 1.1, "nvls": 4.0}]
    cdyn = [{"d": "CR", "pre": 6.0, "post": 5.9, "gap": -0.02, "s2t": 0.7, "nvls": None}]
    return {"Vmin": vmin, "SICC": sicc, "CDYN": cdyn}


def _tables(slide):
    return [s.table for s in slide.shapes if s.has_table]


class InterpInRangeTests(unittest.TestCase):
    def test_exact_interpolated_and_outside(self):
        pts = [(1.0, 0.5), (2.0, 0.7)]
        self.assertEqual(ts.interp_in_range(pts, 1.0), (0.5, "exact"))
        value, method = ts.interp_in_range(pts, 1.5)
        self.assertAlmostEqual(value, 0.6)
        self.assertEqual(method, "interpolated")
        self.assertEqual(ts.interp_in_range(pts, 2.5), (None, ""))


class TrackingSlidesTests(unittest.TestCase):
    def build(self, records, cmp_label="NVLS"):
        prs = Presentation()
        pages = ts.add_tracking_slides(prs, _blank_slide, records, ax_label="NVLAX", cmp_label=cmp_label, footnote="foot")
        return prs, pages

    def test_vmin_merges_domain_and_adds_one_sicc_cdyn_slide(self):
        prs, pages = self.build(_records(3))
        self.assertEqual(pages, {"Vmin": 1, "SICC_CDYN": 1})
        self.assertEqual(len(prs.slides), 2)
        table = _tables(prs.slides[0])[0]
        self.assertEqual(len(table.rows), 1 + 9)
        self.assertEqual(len(table.columns), 10)
        self.assertTrue(table.cell(1, 0).is_merge_origin)
        self.assertEqual(table.cell(1, 0).text, "D0")
        self.assertEqual(table.cell(1, 1).text.replace("\u00a0", " ").split()[0], "LFM")
        self.assertEqual(len(_tables(prs.slides[1])[0].columns), 9)

    def test_vmin_paginates_at_nine_domains(self):
        prs, pages = self.build(_records(10))
        self.assertEqual(pages["Vmin"], 2)
        self.assertEqual(len(prs.slides), 3)

    def test_no_comparison_drops_the_column(self):
        prs, _ = self.build(_records(2), cmp_label=None)
        self.assertEqual(len(_tables(prs.slides[0])[0].columns), 9)
        self.assertEqual(len(_tables(prs.slides[1])[0].columns), 8)

    def test_pre_si_cells_carry_no_markers_and_note_is_present(self):
        prs, _ = self.build(_records(1))
        table = _tables(prs.slides[0])[0]
        for r in range(1, len(table.rows)):
            self.assertNotIn("*", table.cell(r, 2).text)
        texts = [s.text_frame.text for s in prs.slides[0].shapes if s.has_text_frame]
        self.assertTrue(any(t.startswith("Note: Pre-Si values are interpolated") for t in texts))


if __name__ == "__main__":
    unittest.main()
