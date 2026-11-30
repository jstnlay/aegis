"""
Bulk onboarding for a term's imported students.

A student import creates one account per row with a password nobody knows and
``must_change_password`` set, so an imported student cannot sign in until they
set a password of their own. Sending the set-password link one student at a
time from Admin -> Users does not scale to a class, let alone a school, so this
module does the two things an administrator actually needs for the whole
cohort:

* email every not-yet-onboarded student the same one-time set-password link,
  and
* mint one activation code per student, carrying that student's own number, to
  hand out on paper or download as CSV/XLSX/PDF.

Both operate on the same cohort: school-provisioned student accounts that never
finished onboarding.
"""

import logging

from django.db.models import F, Q
from django.utils import timezone

from .activation import generate_access_code
from .models import RoleAccessCode, StudentProfile, User
from .password_reset import (
    SET_PASSWORD_LINK_MINUTES,
    issue_reset_token,
    send_set_password_email,
)

logger = logging.getLogger(__name__)

#: How long a bulk-issued code stays usable. Long enough to print, hand out and
#: have the student act on it; short enough that a lost slip stops working.
BULK_CODE_LIFETIME_DAYS = 30

#: How many set-password mails one request sends before it stops and reports
#: the rest as remaining. Each mail is a synchronous call to the provider, so
#: an unbounded run would hold the request open for the whole school.
BULK_EMAIL_BATCH = 50

#: The columns of a bulk code handout, in order. The renderers read each row by
#: these same keys, so the list is both the header and the row schema.
CODE_EXPORT_COLUMNS = [
    "student_name",
    "section",
    "student_number",
    "email",
    "access_code",
    "expires_at",
]


def onboarding_students(term_id=None):
    """
    The students a bulk run may act on: school-provisioned accounts that never
    finished onboarding.

    ``must_change_password`` is the signal both the importer and administrator
    provisioning set and the person's own password change clears, so it means
    exactly "has an account they cannot use yet".

    ``term_id`` narrows the cohort to one term. A profile carries the term it
    was last imported into, and a re-import may leave the enrollment term
    blank, so both links are checked.
    """
    students = StudentProfile.objects.select_related("user", "section").filter(
        user__is_active=True,
        user__must_change_password=True,
    )
    if term_id:
        students = students.filter(
            Q(term_id=term_id) | Q(enrollments__term_id=term_id)
        ).distinct()
    return students.order_by("student_id")


def _already_has_a_link(students, now):
    """Drop students who still hold a live set-password link."""
    return students.exclude(
        user__password_reset_tokens__used_at__isnull=True,
        user__password_reset_tokens__expires_at__gt=now,
    )


def email_set_password_links(term_id=None) -> dict:
    """
    Mail a fresh one-time set-password link to the next batch of students.

    A student who still holds a live link is skipped, so running this again
    continues the cohort instead of mailing the same people twice. Returns how
    many were sent, how many could not be (no address, or the mail backend
    refused), and how many are still waiting for a later batch.
    """
    now = timezone.now()
    pending = _already_has_a_link(onboarding_students(term_id), now)
    batch = list(pending[:BULK_EMAIL_BATCH])

    sent = failed = 0
    for profile in batch:
        user = profile.user
        if not user.email:
            failed += 1
            continue
        raw_token, _record = issue_reset_token(user, SET_PASSWORD_LINK_MINUTES)
        if send_set_password_email(user, raw_token):
            sent += 1
        else:
            failed += 1
    return {
        "sent": sent,
        "failed": failed,
        "remaining": max(pending.count() - sent, 0),
    }


def issue_bulk_codes(term_id=None) -> list[dict]:
    """
    One activation code per onboardable student, carrying their own number.

    Idempotent: an existing usable code for the same student number is reused,
    so pressing the button twice hands out the same slips rather than a second
    set. Returns the rows the download renders.
    """
    now = timezone.now()
    rows = []
    for profile in onboarding_students(term_id):
        number = profile.student_id
        code = (
            RoleAccessCode.objects.filter(
                assigned_role=User.Role.STUDENT,
                member_number__iexact=number,
                is_active=True,
                used_count__lt=F("max_uses"),
                expires_at__gt=now,
            )
            .order_by("-created_at")
            .first()
        )
        if code is None:
            code = RoleAccessCode.objects.create(
                code=generate_access_code(),
                assigned_role=User.Role.STUDENT,
                member_number=number,
                max_uses=1,
                expires_at=now
                + timezone.timedelta(days=BULK_CODE_LIFETIME_DAYS),
            )
        rows.append(
            {
                "student_name": profile.user.get_full_name() or profile.user.email,
                "section": profile.section.name if profile.section else "",
                "student_number": number,
                "email": profile.user.email,
                "access_code": code.code,
                "expires_at": code.expires_at.date().isoformat(),
            }
        )
    return rows
