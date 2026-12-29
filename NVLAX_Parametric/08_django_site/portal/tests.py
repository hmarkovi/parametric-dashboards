import json
import tempfile
from pathlib import Path

import pandas as pd
from django.test import TestCase, override_settings

from . import data
from .models import AccessRequest, AllowedUser, Comment


def _store():
    root = Path(tempfile.mkdtemp())
    part = root / "parquet" / "TP=NVLAXTEST1"
    part.mkdir(parents=True)
    n = 1000
    pd.DataFrame({
        "VISUAL_ID": [f"U{i:05d}" for i in range(n)],
        "LOTFROMFS": [f"LOT{i % 4}" for i in range(n)],
        "VMIN_X": [0.5 + (i % 50) / 1000 for i in range(n)],
    }).to_parquet(part / "data.parquet")
    return root


ROOT = _store()


def cfg(**access):
    base = {"OWNERS": ["boss"], "VIEWERS": ["viewer1"], "AGS_ENFORCE": False,
            "AGS_GROUPS": [], "AGS_CACHE_SECONDS": 1}
    base.update(access)
    return {
        "PARQUET_ROOT": str(ROOT), "PUBLISHED_DIR": str(ROOT), "LATEST_NAME": "x.html",
        "ACCESS": base,
        "LIMITS": {"PAGE_SIZE_MAX": 50, "SCATTER_MAX_POINTS": 100, "UNIT_COLUMNS_MAX": 5},
    }


def as_user(user):
    return {"REMOTE_USER": f"GER\\{user}"}


@override_settings(NVLAX=cfg(), SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class SiteTests(TestCase):
    def setUp(self):
        data.clear_cache()
        for name in ("x.html", "PET_SICC_LATEST.html"):
            path = ROOT / name
            path.write_text("<html>test report</html>", encoding="utf-8")
            self.addCleanup(path.unlink, missing_ok=True)

    def get(self, url, user="viewer1", **kw):
        return self.client.get(url, **as_user(user) if user else {}, **kw)

    def test_no_identity_is_401(self):
        self.assertEqual(self.get("/", user=None).status_code, 401)

    def test_unlisted_user_denied_everywhere(self):
        for url in ("/", "/api/tps/", "/api/units/?tp=NVLAXTEST1", "/health/", "/report/latest/", "/report/pet-sicc/", "/report/sort-cdyn/"):
            self.assertEqual(self.get(url, user="stranger").status_code, 403, url)

    def test_domain_prefix_and_case_ignored(self):
        r = self.client.get("/api/tps/", REMOTE_USER="INTEL\\Viewer1")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["tps"][0]["rows"], 1000)

    def test_units_paging_and_caps(self):
        r = self.get("/api/units/?tp=NVLAXTEST1&columns=VMIN_X&page_size=9999&page=2").json()
        self.assertEqual(r["page_size"], 50)
        self.assertEqual(len(r["rows"]), 50)
        self.assertEqual(r["total"], 1000)
        r = self.get("/api/units/?tp=NVLAXTEST1&lot=LOT1&page_size=10").json()
        self.assertEqual(r["total"], 250)

    def test_tp_and_column_whitelisting(self):
        self.assertEqual(self.get("/api/units/?tp=..\\..\\secret").status_code, 400)
        self.assertEqual(self.get("/api/units/?tp=OTHER").status_code, 400)
        self.assertEqual(self.get("/api/summary/?tp=NVLAXTEST1&metric=NOPE").status_code, 400)
        r = self.get("/api/units/?tp=NVLAXTEST1&columns=NOPE,VMIN_X").json()
        self.assertEqual(r["columns"], ["VISUAL_ID", "LOTFROMFS", "VMIN_X"])

    def test_summary_and_scatter_cap(self):
        s = self.get("/api/summary/?tp=NVLAXTEST1&metric=VMIN_X").json()
        self.assertEqual(s["count"], 1000)
        self.assertEqual(s["lot_count"], 4)
        sc = self.get("/api/scatter/?tp=NVLAXTEST1&metric=VMIN_X&max_points=999999").json()
        self.assertLessEqual(sc["returned"], 100)
        self.assertEqual(sc["total"], 1000)

    def test_comments_owner_only_write(self):
        body = json.dumps({"tp": "NVLAXTEST1", "metric": "VMIN_X", "text": "shift in LOT2"})
        r = self.client.post("/api/comments/", body, content_type="application/json", **as_user("viewer1"))
        self.assertEqual(r.status_code, 403)
        r = self.client.post("/api/comments/", body, content_type="application/json", **as_user("boss"))
        self.assertEqual(r.status_code, 201)
        self.assertEqual(Comment.objects.get().author, "boss")
        listed = self.get("/api/comments/?tp=NVLAXTEST1").json()["comments"]
        self.assertEqual(len(listed), 1)
        pk = listed[0]["id"]
        self.assertEqual(self.client.delete(f"/api/comments/{pk}/", **as_user("viewer1")).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/comments/{pk}/", **as_user("boss")).status_code, 200)

    def test_api_responses_not_cacheable(self):
        self.assertIn("no-store", self.get("/api/tps/")["Cache-Control"])

    def test_ppt_variant_owner_only(self):
        self.assertEqual(self.get("/report/latest-ppt/", user="viewer1").status_code, 403)

    def test_landing_page_buttons_for_owner(self):
        html = self.get("/", user="boss").content.decode()
        self.assertIn('class="btn btn-green" href="/report/latest/"', html)
        self.assertIn('class="btn btn-black" href="/report/latest-ppt/"', html)
        self.assertIn("Owners only", html)

    def test_landing_page_ppt_button_disabled_for_viewer(self):
        html = self.get("/", user="viewer1").content.decode()
        self.assertIn('class="btn btn-green" href="/report/latest/"', html)
        self.assertIn("btn btn-black disabled", html)
        self.assertNotIn('href="/report/latest-ppt/"', html)
        self.assertIn("Owners only", html)

    def test_landing_page_explore_is_in_its_own_tab(self):
        html = self.get("/").content.decode()
        self.assertIn('data-tab="explore"', html)
        home, explore = html.split('<main id="explore"', 1)
        self.assertNotIn('id="units"', home)
        self.assertIn('id="units"', explore)
        self.assertIn('id="comments"', explore)

    def test_landing_page_static_assets_exist(self):
        from django.conf import settings as dj

        root = Path(dj.BASE_DIR) / "portal" / "static" / "portal"
        html = self.get("/").content.decode()
        import re

        for src in re.findall(r'(?:src|href)="/static/portal/([^"]+)"', html):
            self.assertTrue((root / src).is_file(), src)

    @override_settings(NVLAX=cfg(OWNER_LISTS=["team@example.com"]), LOCAL_DEV=True)
    def test_owner_mailing_list_member_is_owner(self):
        from unittest import mock

        with mock.patch.dict("os.environ", {"NVLAX_DEV_GROUPS": "team@example.com"}):
            self.assertEqual(self.get("/health/", user="teammate").status_code, 200)
            html = self.get("/", user="teammate").content.decode()
        self.assertIn('class="btn btn-black" href="/report/latest-ppt/"', html)
        with mock.patch.dict("os.environ", {"NVLAX_DEV_GROUPS": "other@example.com"}):
            self.assertEqual(self.get("/", user="teammate").status_code, 403)

    def test_pet_sicc_report_is_available_to_approved_viewers(self):
        pet = ROOT / "PET_SICC_LATEST.html"
        pet.write_text("<html>PET test</html>", encoding="utf-8")
        response = self.get("/report/pet-sicc/")
        try:
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"PET test", b"".join(response.streaming_content))
        finally:
            response.close()

    def test_sort_cdyn_report_is_available_to_approved_viewers(self):
        sort = ROOT / "SORT_CDYN_LATEST.html"
        sort.write_text("<html>Sort CDYN test</html>", encoding="utf-8")
        self.addCleanup(sort.unlink, missing_ok=True)
        response = self.get("/report/sort-cdyn/")
        try:
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"Sort CDYN test", b"".join(response.streaming_content))
        finally:
            response.close()

    def test_sort_cdyn_report_missing_is_404(self):
        (ROOT / "SORT_CDYN_LATEST.html").unlink(missing_ok=True)
        self.assertEqual(self.get("/report/sort-cdyn/").status_code, 404)

    def test_health_owner_only(self):
        self.assertEqual(self.get("/health/", user="viewer1").status_code, 403)
        self.assertEqual(self.get("/health/", user="boss").status_code, 200)

    def test_health_sanitizes_share_errors_for_owner(self):
        from unittest import mock

        error = PermissionError("sensitive share path")
        error.winerror = 5
        with mock.patch("portal.views.data.list_tps", side_effect=error):
            response = self.get("/health/", user="boss")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["checks"]["parquet"], {
            "ok": False, "error": "PermissionError", "winerror": 5,
        })
        self.assertNotContains(response, "sensitive share path", status_code=503)
        self.assertEqual(self.get("/health/", user="viewer1").status_code, 403)

    def test_health_checks_both_shares_independently(self):
        from unittest import mock

        error = OSError("private report location")
        with mock.patch("portal.views._report_file", side_effect=error):
            response = self.get("/health/", user="boss")
        self.assertEqual(response.status_code, 503)
        self.assertTrue(response.json()["checks"]["parquet"]["ok"])
        self.assertFalse(response.json()["checks"]["published"]["ok"])
        self.assertNotContains(response, "private report location", status_code=503)

    def test_missing_published_report_is_404(self):
        (ROOT / "x.html").unlink(missing_ok=True)
        self.assertEqual(self.get("/report/latest/").status_code, 404)

    def test_health_fails_when_a_published_artifact_is_missing(self):
        (ROOT / "PET_SICC_LATEST.html").unlink(missing_ok=True)
        response = self.get("/health/", user="boss")
        self.assertEqual(response.status_code, 503)
        self.assertFalse(response.json()["checks"]["pet_sicc"]["ok"])


class AgsTests(TestCase):
    def test_ags_off_by_default_denies(self):
        from .access import resolve_role

        with override_settings(NVLAX=cfg(AGS_GROUPS=["Some Group"])):
            self.assertIsNone(resolve_role("member"))

    def test_ags_on_uses_group_lookup(self):
        from unittest import mock

        from . import access

        access._cache.clear()
        with override_settings(NVLAX=cfg(AGS_ENFORCE=True, AGS_GROUPS=["Some Group"])):
            with mock.patch.object(access, "_query_ad_groups", return_value={"Some Group"}):
                self.assertEqual(access.resolve_role("member"), "viewer")
            access._cache.clear()
            with mock.patch.object(access, "_query_ad_groups", return_value=None):
                self.assertIsNone(access.resolve_role("member"))

    def test_bad_username_never_reaches_powershell(self):
        from unittest import mock

        from . import access

        with mock.patch.object(access, "_query_ad_groups") as q:
            self.assertFalse(access.is_ags_member("a;rm -rf", ["G"], 60))
            q.assert_not_called()


@override_settings(NVLAX=cfg(), SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class AccessListTests(TestCase):
    def setUp(self):
        from unittest import mock

        data.clear_cache()
        p = mock.patch("portal.views.classify_email", return_value="person")
        p.start()
        self.addCleanup(p.stop)

    def as_owner(self):
        return {"REMOTE_USER": "GER\\boss"}

    def post(self, url, body, user="boss"):
        return self.client.post(url, json.dumps(body), content_type="application/json",
                                REMOTE_USER=f"GER\\{user}")

    def test_owner_adds_emails_and_email_binds_on_first_signin(self):
        from unittest import mock

        r = self.post("/api/access/add/", {"entries": "Jane.Doe@intel.com, bad@@x, jdoe2"}).json()
        self.assertEqual(r["added"], ["jane.doe@intel.com", "jdoe2"])
        self.assertEqual(r["invalid"], ["bad@@x"])
        with mock.patch("portal.access.lookup_mail", return_value="jane.doe@intel.com"):
            self.assertEqual(self.client.get("/api/tps/", REMOTE_USER="GER\\jdoe").status_code, 200)
        self.assertTrue(AllowedUser.objects.filter(email="jane.doe@intel.com", idsid="jdoe").exists())
        # bound: no further mail lookup needed
        with mock.patch("portal.access.lookup_mail", side_effect=AssertionError):
            self.assertEqual(self.client.get("/api/tps/", REMOTE_USER="GER\\jdoe").status_code, 200)
        self.assertEqual(self.client.get("/api/tps/", REMOTE_USER="GER\\jdoe2").status_code, 200)

    def test_typed_person_grant_requires_and_verifies_exact_kind(self):
        response = self.post("/api/access/add/", {
            "entries": "jane.doe@intel.com", "expected_kind": "person",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["added"], ["jane.doe@intel.com"])
        entry = AllowedUser.objects.get(email="jane.doe@intel.com")
        self.assertEqual(entry.kind, "person")
        self.assertFalse(hasattr(entry, "name"))

    def test_typed_person_rejects_group_and_unknown_classification(self):
        from unittest import mock

        with mock.patch("portal.views.classify_email", return_value="group"):
            response = self.post("/api/access/add/", {
                "entries": "team@intel.com", "expected_kind": "person",
            })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(AllowedUser.objects.filter(email="team@intel.com").exists())
        with mock.patch("portal.views.classify_email", return_value="unknown"):
            response = self.post("/api/access/add/", {
                "entries": "new@intel.com", "expected_kind": "person",
            })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(AllowedUser.objects.filter(email="new@intel.com").exists())

    def test_group_requires_explicit_confirmation_and_directory_match(self):
        from unittest import mock

        response = self.post("/api/access/add/", {
            "entries": "team@intel.com", "expected_kind": "group",
        })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(AllowedUser.objects.filter(email="team@intel.com").exists())
        with mock.patch("portal.views.classify_email", return_value="person"):
            response = self.post("/api/access/add/", {
                "entries": "person@intel.com", "expected_kind": "group", "confirm_group": True,
            })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(AllowedUser.objects.filter(email="person@intel.com").exists())
        with mock.patch("portal.views.classify_email", return_value="group"):
            response = self.post("/api/access/add/", {
                "entries": "team@intel.com", "expected_kind": "group", "confirm_group": True,
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(AllowedUser.objects.get(email="team@intel.com").kind, "group")

    def test_bulk_email_groups_and_unverified_addresses_are_not_granted(self):
        from unittest import mock

        with mock.patch("portal.views.classify_email", side_effect=["group", None]):
            response = self.post("/api/access/add/", {
                "entries": "team@intel.com unknown@intel.com",
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["groups"], ["team@intel.com"])
        self.assertEqual(response.json()["unverified"], ["unknown@intel.com"])
        self.assertEqual(response.json()["added"], [])
        self.assertFalse(AllowedUser.objects.filter(email__in=[
            "team@intel.com", "unknown@intel.com",
        ]).exists())

    def test_other_email_stays_blocked(self):
        from unittest import mock

        self.post("/api/access/add/", {"entries": "jane.doe@intel.com"})
        with mock.patch("portal.access.lookup_mail", return_value="someone.else@intel.com"):
            self.assertEqual(self.client.get("/api/tps/", REMOTE_USER="GER\\mallory").status_code, 403)

    def test_blocked_user_can_request_and_owner_approves(self):
        from unittest import mock

        with mock.patch("portal.views.lookup_mail", return_value="eve@intel.com"):
            r = self.client.post("/request-access/", {"message": "need it"}, REMOTE_USER="GER\\eve")
        self.assertEqual(r.status_code, 403)
        self.assertContains(r, "request was sent", status_code=403)
        req = AccessRequest.objects.get(idsid="eve")
        self.assertEqual(req.status, "pending")
        self.assertEqual(self.client.get("/api/tps/", REMOTE_USER="GER\\eve").status_code, 403)
        self.assertEqual(self.post("/api/access/decide/", {"id": req.id, "decision": "approve"}).status_code, 200)
        self.assertEqual(self.client.get("/api/tps/", REMOTE_USER="GER\\eve").status_code, 200)
        self.post("/api/access/decide/", {"id": req.id, "decision": "deny"})
        self.assertEqual(self.client.get("/api/tps/", REMOTE_USER="GER\\eve").status_code, 403)

    def test_unlisted_user_cannot_post_elsewhere(self):
        r = self.client.post("/api/comments/", "{}", content_type="application/json", REMOTE_USER="GER\\eve")
        self.assertEqual(r.status_code, 403)
        r = self.post("/api/access/add/", {"entries": "x@intel.com"}, user="eve")
        self.assertEqual(r.status_code, 403)

    def test_viewer_cannot_manage_access(self):
        self.assertEqual(self.client.get("/api/access/", REMOTE_USER="GER\\viewer1").status_code, 403)
        self.assertEqual(self.post("/api/access/add/", {"entries": "x@intel.com"}, user="viewer1").status_code, 403)
        self.assertEqual(self.client.get("/access/", REMOTE_USER="GER\\viewer1").status_code, 302)

    def test_owner_removes_entry(self):
        self.post("/api/access/add/", {"entries": "x@intel.com"})
        pk = AllowedUser.objects.get(email="x@intel.com").pk
        self.assertEqual(self.post("/api/access/remove/", {"id": pk}).status_code, 200)
        self.assertEqual(self.post("/api/access/remove/", {"id": pk}).status_code, 400)


class ReleaseTests(TestCase):
    def test_pointer_selects_release_and_survives_bad_pointer(self):
        from . import release

        root = Path(tempfile.mkdtemp())
        rel = root / "releases" / "20260101_050000"
        (rel / "parquet").mkdir(parents=True)
        (rel / "report").mkdir()
        (rel / "report" / "PET_SICC_LATEST.html").write_text("pet report", encoding="utf-8")
        (root / "CURRENT.json").write_text(json.dumps({"release": "20260101_050000", "rows": 5}))
        c = cfg()
        c["DATA_ROOT"] = str(root)
        with override_settings(NVLAX=c):
            release.clear_cache()
            cur = release.current()
            self.assertEqual(cur["id"], "20260101_050000")
            self.assertEqual(cur["parquet"], rel / "parquet")
            self.assertEqual(cur["pet_file"], rel / "report" / "PET_SICC_LATEST.html")
            (root / "CURRENT.json").write_text(json.dumps({"release": "../../evil"}))
            release.clear_cache()
            self.assertEqual(release.current()["id"], "none")
            (root / "CURRENT.json").write_text("not json")
            release.clear_cache()
            self.assertEqual(release.current()["id"], "none")


class PublishToolTests(TestCase):
    def _sources(self):
        base = Path(tempfile.mkdtemp())
        pub, store = base / "pub", base / "store"
        (pub / "PPT-enabled").mkdir(parents=True)
        (pub / "NVLAX_Parametric_Tracking_LATEST.html").write_text("<html>report</html>")
        (pub / "PET_SICC_LATEST.html").write_text("<html>pet</html>")
        (pub / "PPT-enabled" / "NVLAX_Parametric_Tracking_LATEST_PPT.html").write_text("<html>ppt</html>")
        part = store / "parquet" / "TP=A"
        part.mkdir(parents=True)
        pd.DataFrame({"VISUAL_ID": list("abcde")}).to_parquet(part / "data.parquet")
        return base, pub, store

    def run_tool(self, base, pub, store, *extra):
        import sys

        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
        import publish_to_site

        return publish_to_site.main(
            ["--site-data", str(base / "site"), "--published", str(pub), "--store", str(store), *extra]
        )

    def test_publish_gate_retention_and_rollback(self):
        base, pub, store = self._sources()
        self.assertEqual(self.run_tool(base, pub, store, "--dry-run"), 0)
        self.assertFalse((base / "site").exists())
        self.assertEqual(self.run_tool(base, pub, store), 0)
        cur = json.loads((base / "site" / "CURRENT.json").read_text())
        rel = base / "site" / "releases" / cur["release"]
        self.assertTrue((rel / "parquet" / "TP=A" / "data.parquet").is_file())
        self.assertTrue((rel / "report" / "PET_SICC_LATEST.html").is_file())
        self.assertTrue((rel / "manifest.json").is_file())
        self.assertEqual(cur["rows"], 5)
        # a big row drop is refused and the pointer is unchanged
        pd.DataFrame({"VISUAL_ID": ["a"]}).to_parquet(store / "parquet" / "TP=A" / "data.parquet")
        self.assertEqual(self.run_tool(base, pub, store), 2)
        self.assertEqual(json.loads((base / "site" / "CURRENT.json").read_text())["release"], cur["release"])
        # stale report refused
        import os
        import time

        old = time.time() - 100 * 3600
        os.utime(pub / "NVLAX_Parametric_Tracking_LATEST.html", (old, old))
        self.assertEqual(self.run_tool(base, pub, store, "--force"), 2)
        # rollback to a missing release is refused
        self.assertEqual(self.run_tool(base, pub, store, "--rollback", "20200101_000000"), 2)
        self.assertEqual(self.run_tool(base, pub, store, "--rollback", cur["release"]), 0)

    def test_stale_pet_report_blocks_snapshot(self):
        import os
        import time

        base, pub, store = self._sources()
        old = time.time() - 100 * 3600
        os.utime(pub / "PET_SICC_LATEST.html", (old, old))
        self.assertEqual(self.run_tool(base, pub, store, "--dry-run"), 2)
        self.assertFalse((base / "site" / "CURRENT.json").exists())


@override_settings(NVLAX=cfg(), SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"])
class DistributionListTests(TestCase):
    def setUp(self):
        from . import access

        data.clear_cache()
        access._list_cache.clear()
        access._mail_cache.clear()
        AllowedUser.objects.create(email="team-x@intel.com", kind="group", role="viewer")

    def test_list_member_allowed_nonmember_blocked_and_cached(self):
        from unittest import mock

        from . import access

        ok = ["STATUS=FOUND", "MEMBER=team-x@intel.com"]
        with mock.patch.object(access, "_run_ps", return_value=ok) as run:
            self.assertEqual(self.client.get("/api/tps/", REMOTE_USER="GER\\amy").status_code, 200)
            self.assertEqual(self.client.get("/api/tps/", REMOTE_USER="GER\\amy").status_code, 200)
            self.assertEqual(run.call_count, 1)  # cached
        with mock.patch.object(access, "_run_ps", return_value=["STATUS=FOUND"]) as run:
            for _ in range(3):
                self.assertEqual(self.client.get("/api/tps/", REMOTE_USER="GER\\bob").status_code, 403)
            self.assertEqual(run.call_count, 1)  # negative cached too

    def test_ad_error_denies_and_is_not_cached(self):
        from unittest import mock

        from . import access

        with mock.patch.object(access, "_run_ps", side_effect=RuntimeError("boom")):
            self.assertEqual(self.client.get("/api/tps/", REMOTE_USER="GER\\amy").status_code, 403)
        with mock.patch.object(access, "_run_ps", return_value=["STATUS=FOUND", "MEMBER=team-x@intel.com"]):
            self.assertEqual(self.client.get("/api/tps/", REMOTE_USER="GER\\amy").status_code, 200)

    def test_group_address_is_not_treated_as_a_person_email(self):
        from unittest import mock

        from . import access

        # someone whose own mail equals the list address must not be bound as that "person"
        with mock.patch.object(access, "lookup_mail", return_value="team-x@intel.com"), \
                mock.patch.object(access, "_run_ps", return_value=["STATUS=FOUND"]):
            self.assertEqual(self.client.get("/api/tps/", REMOTE_USER="GER\\mallory").status_code, 403)
        self.assertFalse(AllowedUser.objects.filter(idsid="mallory").exists())

    def test_powershell_never_sees_unvalidated_input(self):
        from unittest import mock

        from . import access

        with mock.patch.object(access, "_run_ps") as run:
            self.assertFalse(access.member_of_lists("a;calc", ["team-x@intel.com"], 60))
            self.assertFalse(access.member_of_lists("amy", ["x') -or (1=1"], 60))
            run.assert_not_called()
            self.assertIsNone(access.classify_email("not an email"))
            run.assert_not_called()

    def test_add_box_stores_group_kind(self):
        from unittest import mock

        with mock.patch("portal.views.classify_email", return_value="group"):
            r = self.client.post("/api/access/add/", json.dumps({
                "entries": "other-list@intel.com", "expected_kind": "group", "confirm_group": True,
            }),
                                 content_type="application/json", REMOTE_USER="GER\\boss").json()
        self.assertEqual(r["groups"], ["other-list@intel.com"])
        self.assertEqual(AllowedUser.objects.get(email="other-list@intel.com").kind, "group")


class ImportCommandTests(TestCase):
    def test_import_csv_classifies_dedupes_and_reports(self):
        from io import StringIO
        from unittest import mock

        from django.core.management import call_command

        f = Path(tempfile.mkdtemp()) / "list.csv"
        f.write_text("A.One@intel.com\nteam-x@intel.com\r\na.one@intel.com;ghost@intel.com\nheader\n",
                     encoding="utf-8")
        kinds = {"a.one@intel.com": "person", "team-x@intel.com": "group", "ghost@intel.com": "unknown"}
        out = StringIO()
        with mock.patch("portal.management.commands.import_access_list.classify_email",
                        side_effect=lambda e: kinds[e]):
            call_command("import_access_list", str(f), stdout=out)
            call_command("import_access_list", str(f), stdout=StringIO())  # idempotent
        self.assertEqual(AllowedUser.objects.count(), 3)
        self.assertEqual(AllowedUser.objects.get(email="team-x@intel.com").kind, "group")
        self.assertEqual(AllowedUser.objects.get(email="ghost@intel.com").kind, "person")
        text = out.getvalue()
        self.assertIn("3 unique emails", text)
        self.assertIn("not resolved in AD", text)

    def test_dry_run_stores_nothing_and_xlsx_rejected(self):
        from io import StringIO
        from unittest import mock

        from django.core.management import CommandError, call_command

        f = Path(tempfile.mkdtemp()) / "list.csv"
        f.write_text("a@intel.com", encoding="utf-8")
        with mock.patch("portal.management.commands.import_access_list.classify_email", return_value="person"):
            call_command("import_access_list", str(f), "--dry-run", stdout=StringIO())
        self.assertEqual(AllowedUser.objects.count(), 0)
        with self.assertRaises(CommandError):
            call_command("import_access_list", str(f.with_suffix(".xlsx")), stdout=StringIO())
