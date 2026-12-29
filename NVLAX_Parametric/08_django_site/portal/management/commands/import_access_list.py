"""Seed the viewer allow-list from a CSV / text file of Intel emails (one or many per line).

    python manage.py import_access_list "<path>\\2026_49_approved_emails_list.csv" [--dry-run] [--no-ad]

Every email-looking token is taken, de-duplicated and looked up in Active Directory under the account
running the command: a distribution list / group is stored as kind=group (its members, nested ones too,
are checked live at sign-in); a person is stored as kind=person and bound to their IDSID on first
sign-in. Emails AD cannot resolve are still stored as persons and reported, so check that list: a
dynamic or external distribution list cannot be expanded from AD and would need its members listed.
The source file is only read; it is never copied into the site.
"""
import re
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from portal.access import classify_email, normalize_email
from portal.models import AllowedUser

TOKEN_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


class Command(BaseCommand):
    help = "Import approved viewer emails (persons and distribution lists) from a CSV/text file."

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("--dry-run", action="store_true", help="classify and report; store nothing")
        parser.add_argument("--no-ad", action="store_true", help="skip AD lookups; store everything as persons")
        parser.add_argument("--added-by", default="import")

    def handle(self, *args, **opts):
        path = Path(opts["path"])
        if path.suffix.lower() in (".xlsx", ".xls"):
            raise CommandError("save the sheet as CSV first (File > Save As > CSV)")
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError as exc:
            raise CommandError(f"cannot read {path}: {exc}")
        emails = sorted({normalize_email(m) for m in TOKEN_RE.findall(text)} - {""})
        if not emails:
            raise CommandError("no email addresses found")
        for ln in text.splitlines():
            if "@" in ln and not TOKEN_RE.search(ln):
                self.stdout.write(self.style.WARNING(f"  skipped, not a valid email: {ln.strip()[:80]}"))

        added, existing, groups, unresolved = [], [], [], []
        for em in emails:
            if AllowedUser.objects.filter(email=em).exists():
                existing.append(em)
                continue
            kind = "unknown" if opts["no_ad"] else classify_email(em)
            if kind == "group":
                groups.append(em)
            elif kind != "person":
                unresolved.append((em, kind or "AD error"))
            if not opts["dry_run"]:
                AllowedUser.objects.create(
                    email=em, kind="group" if kind == "group" else "person",
                    role="viewer", added_by=opts["added_by"],
                )
            added.append(em)

        verb = "would add" if opts["dry_run"] else "added"
        self.stdout.write(
            f"{len(emails)} unique emails: {verb} {len(added)} ({len(groups)} lists/groups), "
            f"{len(existing)} already listed"
        )
        for em in groups:
            self.stdout.write(f"  list/group: {em}")
        for em, why in unresolved:
            self.stdout.write(self.style.WARNING(f"  not resolved in AD ({why}): {em}"))
