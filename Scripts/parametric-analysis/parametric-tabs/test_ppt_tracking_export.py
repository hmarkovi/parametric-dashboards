from __future__ import annotations

import datetime as dt
import tempfile
import unittest
from pathlib import Path

from pptx import Presentation

import ppt_builder

TEMPLATE = Path(r"R:\Products\NVL\NVL-AX\Parametric tools automation\2026_42_NVL-AX_Parametric_rollup.pptx")


def _rows():
    rows = []
    for dom in ("CR", "Atom"):
        for corner, flow, f in (("LFM", "F1", 1.2), ("HFM", "F2", 3.3)):
            rows.append({"p": 1, "s": "Vmin", "d": dom, "c": corner, "fl": flow, "f": f, "pre": 0.5, "post": 0.52, "gap": 0.04,
                         "gb": 70, "lim": "FUN_X"})
    rows.append({"p": 1, "s": "SICC", "d": "CR", "pre": 2.0, "post": 2.5, "gap": 0.25, "s2t": 1.1})
    rows.append({"p": 1, "s": "CDYN", "d": "CR", "pre": 6.0, "post": 5.9, "gap": -0.02, "s2t": 0.7})
    return rows


@unittest.skipUnless(TEMPLATE.exists(), "rollup template not reachable")
class TrackingExportTests(unittest.TestCase):
    def test_export_adds_native_tracking_slides_after_overview(self):
        payload = {"meta": {"programs": [{"name": "NVLAX62A0H25M0", "tag": "x"}]}, "overview": {}, "domains": [], "sicc": {},
                   "tracking": {"program": "NVLAX62A0H25M0", "preSiModel": "WW46", "tolerance": 0.1, "rows": _rows()}}
        with tempfile.TemporaryDirectory() as tmp:
            out = ppt_builder.build_deck(payload, TEMPLATE, Path(tmp), dt.datetime(2026, 12, 21))
            prs = Presentation(str(out))
        titles = [s.shapes.title.text for s in prs.slides if s.shapes.title is not None]
        self.assertIn("Parametric dashboard - Vmin", titles)
        self.assertIn("Parametric dashboard - SICC & CDYN", titles)

    def test_export_without_tracking_payload_is_unchanged(self):
        payload = {"meta": {"programs": []}, "overview": {}, "domains": [], "sicc": {}}
        with tempfile.TemporaryDirectory() as tmp:
            out = ppt_builder.build_deck(payload, TEMPLATE, Path(tmp), dt.datetime(2026, 12, 21))
            prs = Presentation(str(out))
        titles = [s.shapes.title.text for s in prs.slides if s.shapes.title is not None]
        self.assertNotIn("Parametric dashboard - Vmin", titles)


if __name__ == "__main__":
    unittest.main()
