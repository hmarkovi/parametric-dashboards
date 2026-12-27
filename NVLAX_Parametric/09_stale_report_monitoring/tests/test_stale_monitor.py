import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import notifier  # noqa: E402
import ensure_site_current as esc  # noqa: E402
import stale_common as sc  # noqa: E402
import triage_and_fix as tf  # noqa: E402

HOUR = 3600


def cfg_for(tmp: Path) -> dict:
    cfg = sc.deep_merge(sc.DEFAULT_CONFIG, {})
    cfg["state_dir"] = str(tmp / "state")
    Path(cfg["state_dir"]).mkdir(parents=True, exist_ok=True)
    return cfg


def probes(**over) -> dict:
    base = {"site_reachable": True, "output_reachable": True, "published_reachable": True,
            "pointer": {"release": "r1"}, "site_release": "r1", "site_rows": 10,
            "site_built_age_h": 5.0, "pull_file": "Vmin_20261218.csv", "pull_age_h": 5.0,
            "report_age_h": 5.0, "pet_age_h": 5.0, "site_behind_report_h": 0.5}
    base.update(over)
    return base


class EvaluateTests(unittest.TestCase):
    def setUp(self):
        self.cfg = sc.deep_merge(sc.DEFAULT_CONFIG, {})

    def test_fresh(self):
        self.assertEqual(sc.evaluate(probes(), self.cfg), [])

    def test_site_stale_while_report_fresh(self):
        f = sc.evaluate(probes(site_built_age_h=70.0, site_behind_report_h=65.0), self.cfg)
        self.assertIn("SITE_STALE", sc.codes(f))

    def test_site_behind_report(self):
        f = sc.evaluate(probes(site_behind_report_h=10.0), self.cfg)
        self.assertEqual(sc.codes(f), ["SITE_BEHIND_REPORT"])

    def test_report_and_pull_stale(self):
        f = sc.evaluate(probes(report_age_h=172.0, pull_age_h=50.0), self.cfg)
        self.assertEqual(sc.codes(f), ["PULL_STALE", "REPORT_STALE"])

    def test_unreachable_share(self):
        f = sc.evaluate(probes(output_reachable=False, pull_age_h=None), self.cfg)
        self.assertEqual(sc.codes(f), ["OUTPUT_SHARE_UNREACHABLE"])


class NotifierTests(unittest.TestCase):
    def test_dedup_reminder_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = cfg_for(Path(d))
            sent = []
            tr = [lambda c, s, b: sent.append(s) or "fake"]
            finding = [sc.finding("SITE_STALE", "critical", "x")]
            t0 = time.time()
            self.assertEqual(notifier.process(finding, cfg, transports=tr, now=t0)["kind"], "ALERT")
            self.assertFalse(notifier.process(finding, cfg, transports=tr, now=t0 + HOUR)["sent"])
            self.assertEqual(notifier.process(finding, cfg, transports=tr, now=t0 + 7 * HOUR)["kind"], "REMINDER")
            self.assertEqual(notifier.process([], cfg, transports=tr, now=t0 + 8 * HOUR)["kind"], "RECOVERED")
            self.assertEqual(len(sent), 3)

    def test_spool_when_no_channel(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = cfg_for(Path(d))
            res = notifier.process([sc.finding("PULL_STALE", "critical", "x")], cfg, transports=[lambda c, s, b: None])
            self.assertTrue(res["channel"].startswith("spool:"))
            self.assertTrue(list((Path(cfg["state_dir"]) / "outbox").glob("alert_*.json")))


class TriageTests(unittest.TestCase):
    def test_unreachable_needs_human(self):
        cfg = sc.deep_merge(sc.DEFAULT_CONFIG, {})
        f = [sc.finding("OUTPUT_SHARE_UNREACHABLE", "critical", "x")]
        self.assertEqual(tf.plan_and_act(f, probes(), cfg, True, False)["result"], "needs_human")

    def test_pull_stale_not_rerun_without_flag(self):
        cfg = sc.deep_merge(sc.DEFAULT_CONFIG, {})
        f = [sc.finding("PULL_STALE", "critical", "x")]
        self.assertEqual(tf.plan_and_act(f, probes(), cfg, False, False)["result"], "needs_human")

    def test_report_stale_dry_run_plans_rebuild(self):
        cfg = sc.deep_merge(sc.DEFAULT_CONFIG, {})
        f = [sc.finding("REPORT_STALE", "critical", "x")]
        self.assertEqual(tf.plan_and_act(f, probes(), cfg, True, False)["action"], "rebuild_report")

    def test_last_json(self):
        self.assertEqual(tf.last_json('log\n{"status": "blocked", "reason": "r"}\n'), {"status": "blocked", "reason": "r"})

    def test_signature_match_by_reason(self):
        sig = tf.known_cause(["SITE_STALE"], [{"dry_probe": "parquet_row_shrink_gate"}])
        self.assertEqual(sig["id"], "SIG-NO-SCHEDULED-REFRESH")


class RefreshChannelTests(unittest.TestCase):
    """12-19 regression: refresh_snapshot prints BLOCKED json to stderr (rc 2); triage read stdout only and gave up."""

    BLOCKED = '{"dry_run": true, "reason": "parquet_row_shrink_gate", "status": "blocked"}\n'

    def patched(self, out, err, rc):
        orig = tf.run
        tf.run = lambda cmd, timeout: {"rc": rc, "out": out, "err": err}
        self.addCleanup(setattr, tf, "run", orig)

    def test_blocked_json_on_stderr_is_parsed(self):
        self.patched("", self.BLOCKED, 2)
        res = tf.refresh(sc.deep_merge(sc.DEFAULT_CONFIG, {}), dry=True)
        self.assertEqual(res["reason"], "parquet_row_shrink_gate")

    def test_shrink_gate_on_stderr_routes_to_stage(self):
        self.patched("", self.BLOCKED, 2)
        step = tf.act_refresh_site(sc.deep_merge(sc.DEFAULT_CONFIG, {}), True)
        self.assertEqual(step["result"], "would_stage_and_refresh")

    def test_no_json_is_explicit_not_silent(self):
        self.patched("", "Traceback boom", 1)
        res = tf.refresh(sc.deep_merge(sc.DEFAULT_CONFIG, {}), dry=True)
        self.assertEqual(res["reason"], "refresh_no_json_rc1")


class EnsureSiteCurrentTests(unittest.TestCase):
    def decide(self, *codes):
        return esc.decide([sc.finding(c, "warning", "x") for c in codes])

    def test_current_when_no_site_finding(self):
        self.assertEqual(self.decide(), "current")

    def test_publish_when_site_behind_and_upstream_fresh(self):
        self.assertEqual(self.decide("SITE_BEHIND_REPORT"), "publish")
        self.assertEqual(self.decide("SITE_STALE"), "publish")

    def test_skip_when_upstream_stale(self):
        self.assertEqual(self.decide("SITE_STALE", "REPORT_STALE"), "skip_upstream")
        self.assertEqual(self.decide("SITE_BEHIND_REPORT", "PULL_STALE"), "skip_upstream")

    def test_skip_when_unreachable(self):
        self.assertEqual(self.decide("SITE_STALE", "SITE_SHARE_UNREACHABLE"), "skip_unreachable")


class WatchdogFilterTests(unittest.TestCase):
    def test_daily_file_pattern_excludes_helper_csv(self):
        pattern = re.compile(r"^Vmin_\d{8}\.csv$")
        self.assertTrue(pattern.match("Vmin_20261218.csv"))
        self.assertFalse(pattern.match("Vmin_health.csv"))
        script = (Path(__file__).resolve().parents[3] / "Scripts" / "data-pulling" / "weekly-aqua-pull" / "watch_nvlax62a0h25_daily_health.ps1")
        if script.exists():
            self.assertIn(r"'^Vmin_\d{8}\.csv$'", script.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
