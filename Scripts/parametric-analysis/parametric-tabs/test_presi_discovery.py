"""Verify the supplied PreSi workbook takes precedence over a stale same-week copy."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import build_parametric_tabs as builder


class PreSiDiscoveryTests(unittest.TestCase):
    def test_prefers_root_workbook_to_same_week_parameters_copy(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            parameters = root / "PreSi Parameters"
            parameters.mkdir()
            name = "Copy of NVL_AX_PARAMETRIC_DATA_26WW46.xlsx"
            preferred = root / name
            preferred.touch()
            (parameters / name).touch()
            with mock.patch.object(builder, "PRESI_MODELS_DIR", root), mock.patch.object(builder, "PRESI_PARAMS_DIR", parameters):
                models = builder.discover_presi_models()

        self.assertEqual(len(models), 1)
        self.assertEqual(models[0]["id"], "WW46")
        self.assertEqual(models[0]["vf"], preferred)
        self.assertEqual(models[0]["sicc"], preferred)


if __name__ == "__main__":
    unittest.main()
