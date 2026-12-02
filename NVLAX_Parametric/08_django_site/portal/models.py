from django.db import models


class Comment(models.Model):
    """Owner comment on a TP / metric (optionally a lot or a single unit)."""

    tp = models.CharField(max_length=64, db_index=True)
    ww = models.CharField(max_length=8, blank=True, default="")
    metric = models.CharField(max_length=200, blank=True, default="")
    lot = models.CharField(max_length=64, blank=True, default="")
    visual_id = models.CharField(max_length=64, blank=True, default="")
    text = models.TextField(max_length=4000)
    author = models.CharField(max_length=64)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created"]
        indexes = [models.Index(fields=["tp", "metric"])]


class AllowedUser(models.Model):
    """Viewer allow-list entry: an Intel email and/or an IDSID.

    An email-only entry is bound to the IDSID the first time that person signs in (the email is
    read from AD for the Windows identity), so the list can be filled with plain email addresses.
    """

    email = models.CharField(max_length=200, blank=True, default="", db_index=True)
    idsid = models.CharField(max_length=32, blank=True, default="", db_index=True)
    role = models.CharField(max_length=10, default="viewer")
    # "person": an individual (email/IDSID). "group": a distribution list / AD group whose members
    # (nested too) are checked live in AD at sign-in; the email is then the list address.
    kind = models.CharField(max_length=10, default="person")
    added_by = models.CharField(max_length=64, blank=True, default="")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["email", "idsid"]


class AccessRequest(models.Model):
    """A blocked user asking the owners for access."""

    PENDING, APPROVED, DENIED = "pending", "approved", "denied"

    idsid = models.CharField(max_length=32, unique=True)
    email = models.CharField(max_length=200, blank=True, default="")
    message = models.CharField(max_length=500, blank=True, default="")
    status = models.CharField(max_length=10, default=PENDING, db_index=True)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    decided_by = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        ordering = ["-updated"]
