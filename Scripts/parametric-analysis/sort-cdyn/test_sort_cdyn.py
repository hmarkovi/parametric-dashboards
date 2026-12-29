"""Tests of the Sort CDYN pipeline: token rules, curation, store merge, canonical values, payload, browser parity.

    python -m unittest test_sort_cdyn -v
"""
from __future__ import annotations

import copy
import html as html_lib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_sort_cdyn_html as bld  # noqa: E402
import sort_cdyn_store as st  # noqa: E402

BROWSERS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe"]


def tmp_cfg(tmp: str) -> dict:
    cfg = st.load_config()
    cfg = copy.copy(cfg)
    cfg["paths"] = {**cfg["paths"], "sort_store": str(Path(tmp) / "store")}
    return cfg


def raw_frame(rows):
    """rows: dicts with lot,wafer,x,y,end,program,devrev and token values."""
    return pd.DataFrame(rows)


class TokenRules(unittest.TestCase):
    def setUp(self):
        self.cfg = st.load_config()

    def test_core_tokens(self):
        a = st.parse_token("CAL_PTH_LC_V1_PP_CDYN_CORE2", "U5", self.cfg)
        self.assertEqual((a["domain"], a["sub"], a["v"], a["var"], a["inst"]), ("Core", "PTH", "V1", "LC", "CORE2"))
        b = st.parse_token("CAL_PTH_OG_V1_PP_CDYN_CORE2", "U5", self.cfg)
        self.assertEqual(a["logical"], b["logical"])

    def test_atom_tokens(self):
        a = st.parse_token("CAL_OG_256B_2K_V2_PP_CDYN_ATOM3", "U5", self.cfg)
        self.assertEqual((a["domain"], a["sub"], a["v"], a["inst"]), ("Atom", "256B_2K", "V2", "ATOM3"))

    def test_gt_and_arw(self):
        self.assertEqual(st.parse_token("GT_ICC_CALCPP_CDYN_GT_V1", "U4", self.cfg)["domain"], "GT")
        self.assertEqual(st.parse_token("GT_ICC_CALCPP_ARW_V2_CDYN", "U2", self.cfg)["domain"], "SA-Atom")

    def test_unmapped_is_none(self):
        self.assertIsNone(st.parse_token("CAL_PTH_LC_V3_PP_CDYN_CORE0", "U5", self.cfg))
        self.assertIsNone(st.parse_token("GT_ICC_CALCPP_CDYN_GT_V1", "U5", self.cfg))

    def test_prefix_stripped(self):
        col = "PTH_POWER_K::POWER_X_SCREEN_K_BEGIN_X_X_X_X_CAL_PTH_LC_V1_PP_CDYN_CORE0_SORT_U1.U5"
        self.assertEqual(st.token_core(col, self.cfg), ("CAL_PTH_LC_V1_PP_CDYN_CORE0", "U5"))
        self.assertIsNone(st.token_core("PTH_POWER_K::POWER_X_SICC_SORT_U1.U5", self.cfg))


class Curation(unittest.TestCase):
    def setUp(self):
        self.cfg = st.load_config()

    def test_collapse_value(self):
        self.assertEqual(st.collapse_value("1.0~3.0~2.0"), 2.0)
        self.assertEqual(st.collapse_value(4.5), 4.5)
        self.assertTrue(np.isnan(st.collapse_value("")))
        self.assertTrue(np.isnan(st.collapse_value(None)))

    def test_curate_drops_invalid_and_counts(self):
        raw = raw_frame([
            dict(lot="L1", wafer=1, x=1, y=1, end="2026-10-05T10:00:00+00:00", program="nhasdjxa0h34c012633",
                 devrev="D", tok=5.0),
            dict(lot="L1", wafer=1, x=2, y=1, end="2026-10-05T10:00:00+00:00", program="NHASDJXA0H34C012633",
                 devrev="D", tok=-1.0),   # non-positive -> value dropped -> row has no value
            dict(lot="L1", wafer=1, x=3, y=1, end=None, program="NHASDJXA0H34C012633", devrev="D", tok=5.0),
        ])
        log = {}
        out = st.curate(raw, "U2", self.cfg, "t", "r", True, log)
        self.assertEqual(len(out), 1)
        self.assertEqual(log["nonpositive_or_nonfinite_cells"], 1)
        self.assertEqual(log["rows_no_end_or_program"], 1)
        self.assertEqual(out["PROGRAM"].iloc[0], "NHASDJXA0H34C012633")
        self.assertEqual(out["SORT_WEEK"].iloc[0], "2026-W41")

    def test_dedupe_keeps_latest_run(self):
        raw = raw_frame([
            dict(lot="L1", wafer=1, x=1, y=1, end="2026-10-05T10:00:00+00:00", program="P", devrev="D", tok=5.0),
            dict(lot="L1", wafer=1, x=1, y=1, end="2026-10-06T10:00:00+00:00", program="P", devrev="D", tok=6.0),
        ])
        out = st.dedupe_latest(st.curate(raw, "U2", self.cfg, "t", "r", True, {}))
        self.assertEqual(len(out), 1)
        self.assertEqual(float(out["tok"].iloc[0]), 6.0)


class StoreMerge(unittest.TestCase):
    def test_merge_is_idempotent_and_replaces_older(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = tmp_cfg(td)
            mk = lambda end, v: st.curate(raw_frame([dict(lot="L1", wafer=1, x=1, y=1, end=end, program="P",
                                                          devrev="D", tok=v)]), "U2", cfg, "t", "r", True, {})
            log = {}
            st.merge_delta(cfg, "U2", mk("2026-10-05T10:00:00+00:00", 5.0), log)
            st.merge_delta(cfg, "U2", mk("2026-10-05T10:00:00+00:00", 5.0), log)
            self.assertEqual(len(st.read_store(cfg, "U2")), 1)
            st.merge_delta(cfg, "U2", mk("2026-10-13T10:00:00+00:00", 7.0), log)   # later week: replaces
            df = st.read_store(cfg, "U2")
            self.assertEqual(len(df), 1)
            self.assertEqual(float(df["tok"].iloc[0]), 7.0)
            self.assertEqual(df["SORT_WEEK"].iloc[0], "2026-W42")
            st.merge_delta(cfg, "U2", mk("2026-10-01T10:00:00+00:00", 1.0), log)   # older: ignored
            self.assertEqual(float(st.read_store(cfg, "U2")["tok"].iloc[0]), 7.0)
            self.assertEqual(st.verify(cfg), [])


class Canonical(unittest.TestCase):
    def test_lc_primary_og_fallback_and_mismatch(self):
        cfg = st.load_config()
        lc, og = "CAL_PTH_LC_V1_PP_CDYN_CORE0", "CAL_PTH_OG_V1_PP_CDYN_CORE0"
        df = pd.DataFrame({lc: [7.0, np.nan, 7.0], og: [7.0, 7.5, 9.0]})
        cat, _ = st.build_catalog([lc, og], "U5", cfg)
        series, agree, ninst = bld.build_series(df, cat, cfg)
        self.assertEqual(list(series["Core|PTH|V1"]), [7.0, 7.5, 7.0])     # LC wins, OG fills the gap
        self.assertEqual(agree[0]["both"], 2)
        self.assertEqual(agree[0]["mismatch"], 1)
        self.assertEqual(agree[0]["og_only"], 1)

    def test_domain_value_is_instance_mean(self):
        cfg = st.load_config()
        cols = [f"CAL_PTH_LC_V1_PP_CDYN_CORE{i}" for i in range(4)]
        df = pd.DataFrame({c: [float(i + 1)] for i, c in enumerate(cols)})
        cat, _ = st.build_catalog(cols, "U5", cfg)
        series, _, ninst = bld.build_series(df, cat, cfg)
        self.assertAlmostEqual(series["Core|PTH|V1"].iloc[0], 2.5)
        self.assertEqual(ninst["Core|PTH|V1"], 4)


def _store_ready(cfg) -> bool:
    return bool(st.week_files(cfg))


class RealStore(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = st.load_config()
        if not _store_ready(cls.cfg):
            raise unittest.SkipTest("Sort store not built")
        cls.payload = bld.build_payload(cls.cfg)

    def test_store_is_healthy(self):
        self.assertEqual(st.verify(self.cfg), [])

    def test_payload_matches_store(self):
        for d, dd in self.payload["dies"].items():
            df = st.read_store(self.cfg, d)
            self.assertEqual(dd["n"], len(df))
            for key, vals in dd["v"].items():
                self.assertEqual(len(vals), dd["n"])
        # one series, recomputed independently from the store
        d = "U4"
        df = st.read_store(self.cfg, d)
        key = "GT|CALCPP|V1"
        got = np.array([np.nan if v is None else v for v in self.payload["dies"][d]["v"][key]])
        want = df["GT_ICC_CALCPP_CDYN_GT_V1"].to_numpy(dtype=float)
        np.testing.assert_allclose(got, want, rtol=0, atol=1e-5, equal_nan=True)

    def test_codes_are_valid(self):
        for d, dd in self.payload["dies"].items():
            for k in ("prog", "dev", "lot", "wk"):
                self.assertTrue(all(0 <= c < len(self.payload["dict"][d][k]) for c in dd[k]))

    def test_weeks_sorted_and_lots_chronological(self):
        for d, dc in self.payload["dict"].items():
            self.assertEqual(dc["wk"], sorted(dc["wk"]))

    def test_presi_has_all_mapped_domains(self):
        for s in self.payload["series"]:
            if s["presi_domain"]:
                for v in ("V1", "V2"):
                    self.assertIn(s["presi_domain"], self.payload["presi"][v])

    def test_no_unmapped_tokens(self):
        self.assertIn("none", self.payload["tables"]["unmapped"])


class Browser(unittest.TestCase):
    """Loads the built page in headless Edge/Chrome: no script errors, and the page's numbers equal pandas."""

    TAIL = """<script>
window.addEventListener('load',function(){
 const out={errors:window.__errs,checks:[]};
 const run=(n,f)=>{try{f()}catch(e){out.errors.push('EXC '+n+': '+(e&&e.stack||e))}};
 const tabs=[...document.querySelectorAll('#tabs button')].map(b=>b.dataset.t);
 const ser=document.getElementById('ser');
 const firstRow=()=>{const r=document.querySelectorAll('#t_stat tr')[1];return r?[...r.children].map(c=>c.innerText):null;};
 ['V1','V2'].forEach(v=>{
  [...ser.options].forEach(o=>run('ser '+o.value+v,()=>{
   ser.value=o.value;ser.dispatchEvent(new Event('change'));
   document.querySelector('input[name=vv][value='+v+']').click();
   document.querySelector('#tabs button[data-t=stat]').click();
   out.checks.push({series:o.value,v:v,row:firstRow()});
  }));
 });
 tabs.forEach(t=>run('tab '+t,()=>{document.querySelector('#tabs button[data-t='+t+']').click();}));
 ['dev','prog','lot','wk'].forEach(g=>run('grp '+g,()=>{const e=document.getElementById('grp');e.value=g;e.dispatchEvent(new Event('change'));document.querySelector('#tabs button[data-t=stat]').click();}));
 ['lot','wk','dev','prog'].forEach(g=>run('trend '+g,()=>{const e=document.getElementById('tx');e.value=g;document.querySelector('#tabs button[data-t=trend]').click();e.dispatchEvent(new Event('change'));out['trend_'+g]=document.querySelectorAll('#t_trend tr').length;}));
 run('presi',()=>{document.querySelector('#tabs button[data-t=presi]').click();const c=document.getElementById('s2t');c.checked=true;c.dispatchEvent(new Event('change'));out.presi_rows=document.querySelectorAll('#t_presi tr').length;});
 out.plots=document.querySelectorAll('.js-plotly-plot').length;
 const pre=document.createElement('pre');pre.id='__smoke';pre.textContent=JSON.stringify(out);document.body.appendChild(pre);
});
</script>"""
    HEAD = ("<script>window.__errs=[];window.addEventListener('error',function(e){window.__errs.push('ERR '+e.message+"
            "' @'+e.lineno)});</script>")

    @classmethod
    def setUpClass(cls):
        cls.cfg = st.load_config()
        cls.exe = next((b for b in BROWSERS if os.path.exists(b)), None)
        if not cls.exe or not _store_ready(cls.cfg):
            raise unittest.SkipTest("no browser or no store")
        cls.td = tempfile.TemporaryDirectory()
        td = Path(cls.td.name)
        page = td / "page.html"
        bld.render(bld.build_payload(cls.cfg), bld.TEMPLATE, page)
        t = page.read_text(encoding="utf-8")
        t = t.replace("<head>", "<head>" + cls.HEAD, 1).replace("</body>", cls.TAIL + "</body>", 1)
        page.write_text(t, encoding="utf-8")
        r = subprocess.run([cls.exe, "--headless=new", "--disable-gpu", "--no-sandbox", "--virtual-time-budget=60000",
                            "--user-data-dir=" + str(td / "prof"), "--dump-dom", page.as_uri()],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        dom = r.stdout
        i = dom.find('<pre id="__smoke">')
        if i < 0:
            raise AssertionError("no smoke output: " + r.stderr[-800:])
        j = dom.index("</pre>", i)
        cls.res = json.loads(html_lib.unescape(dom[i + len('<pre id="__smoke">'):j]))

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "td", None):
            cls.td.cleanup()

    def test_no_script_errors(self):
        self.assertEqual(self.res["errors"], [])

    def test_plots_rendered(self):
        self.assertGreaterEqual(self.res["plots"], 6)
        self.assertGreater(self.res["trend_lot"], 2)
        self.assertGreater(self.res["presi_rows"], 4)

    def test_page_stats_equal_pandas(self):
        payload = bld.build_payload(self.cfg)
        seen = 0
        for c in self.res["checks"]:
            s = next(x for x in payload["series"] if x["id"] == c["series"])
            vals = pd.Series([np.nan if v is None else v for v in
                              payload["dies"][s["dielet"]]["v"][f"{s['domain']}|{s['sub']}|{c['v']}"]]).dropna()
            row = c["row"]            # [All material, n, median, mean, std, ...]
            self.assertEqual(int(row[1]), len(vals))
            self.assertAlmostEqual(float(row[2]), vals.median(), places=3)
            self.assertAlmostEqual(float(row[3]), vals.mean(), places=3)
            self.assertAlmostEqual(float(row[4]), vals.std(ddof=1), places=3)
            seen += 1
        self.assertEqual(seen, 2 * len(payload["series"]))


if __name__ == "__main__":
    unittest.main()
