"""
Give the client school's existing accounts usable credentials for a test.

The import pipeline creates the client's learner accounts, and
``provision_client_school`` creates the adviser accounts.  Neither leaves a
credential a tester can use: the students importer generates a random password
and discards the plaintext, and the adviser accounts only get a password when
``QA_SHARED_PASSWORD`` is set.  The accounts also exist already, so creating
them again through *Admin -> Users -> Add student* would fail on the duplicate
email.

This command prepares the accounts that already exist for an on-site test:

* every learner in the four client sections gets a fresh random password and
  keeps their profile, section and enrollment;
* each of their advisers gets one too;
* one parent account per learner is created and linked to that learner, so the
  parent module shows the client's own data;
* with ``--finalize-grades``, the imported grades are published, so the risk
  and recommendation surfaces read them (the risk engine ignores drafts).

Every password is generated with ``secrets`` and validated by the project's
configured password validators.  Nothing is printed: the credentials are
written to a CSV file that the operator hands out and deletes.  Running the
command again rotates every password and keeps one parent per learner.

With ``--email-base`` the command also points every prepared account at a real
mailbox, so the app's own email (notifications, password resets, invitations,
risk alerts) can be shown working end to end.  Each account gets a Gmail
plus-address of the one base -- ``base+student-<LRN>@gmail.com`` and so on --
so one inbox receives every role's mail.  The original addresses are saved next
to the CSV, and ``--restore-emails`` puts them back.  The learner's
``student_id`` (LRN) never changes, so grades, attendance and risk still
resolve to the right learner while redirected.

This is a test-prep command, not a provisioning step: it clears the forced
initial-password change and makes the accounts sign-in ready.  Do not run it
against a production cohort.  Do not leave the redirect in place after a demo.

Usage:
    python manage.py provision_client_access
    python manage.py provision_client_access --finalize-grades
    python manage.py provision_client_access --output C:\\temp\\client.csv
    python manage.py provision_client_access --email-base school@gmail.com
    python manage.py provision_client_access --restore-emails
"""

import csv
import json
import secrets
from pathlib import Path

from django.contrib.auth import get_user_model, password_validation
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.management.commands.provision_client_school import (
    CLIENT_SECTIONS,
)
from apps.accounts.management.commands.seed_qa_dataset import ACADEMIC_YEAR_NAME
from apps.accounts.models import (
    ParentProfile,
    ParentStudentLink,
    StudentProfile,
)
from apps.academics.models import Grade, Section

#: Not routable, and never shared with the staff or learner domains.
PARENT_EMAIL_DOMAIN = "parents.aegis.local"

#: How many times to retry a generated password the validators reject.
PASSWORD_ATTEMPTS = 5

#: The file the operator hands out.  Never commit it; the command writes
#: plaintext passwords by design.
DEFAULT_OUTPUT = "client-credentials.csv"

CSV_HEADERS = ("role", "name", "email", "password", "section", "student_id")


def plus_address(base, tag):
    """``local+tag@domain`` for one account, from the operator's one inbox."""
    local, sep, domain = base.partition("@")
    if not sep or not local or not domain:
        raise CommandError(f"--email-base {base!r} is not an email address.")
    return f"{local}+{tag}@{domain}"


def as_tag(value):
    """A plus-tag Gmail accepts: letters and digits only, lowercased."""
    return "".join(ch for ch in value if ch.isalnum()).lower()


class Command(BaseCommand):
    help = (
        "Set usable test credentials on the client school's existing learner "
        "and adviser accounts, and create a linked parent login per learner."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--output",
            default=DEFAULT_OUTPUT,
            help=(
                "Where to write the credentials CSV. Defaults to "
                f"{DEFAULT_OUTPUT} in the current directory."
            ),
        )
        parser.add_argument(
            "--finalize-grades",
            action="store_true",
            help=(
                "Publish the imported client grades (draft -> finalized) so "
                "the risk and recommendation surfaces read them. Bypasses the "
                "normal admin finalize action; use it for a test deployment."
            ),
        )
        parser.add_argument(
            "--email-base",
            default="",
            help=(
                "Point every prepared account at this real inbox, plus-"
                "addressed per account (base+student-<LRN>@..., base+parent-"
                "<LRN>@..., base+faculty-<name>@...), so the app's email can be "
                "shown working. The originals are saved next to the CSV."
            ),
        )
        parser.add_argument(
            "--restore-emails",
            action="store_true",
            help=(
                "Put the saved original addresses back and remove the backup. "
                "Use after the demo; nothing else is changed."
            ),
        )

    def handle(self, *args, **options):
        User = get_user_model()

        # The backup lives beside the CSV, so `--restore-emails` needs the same
        # `--output` the redirect was run with.
        self._email_base = options["email_base"]
        output = Path(options["output"])
        self._backup_path = output.with_name(output.stem + ".emails.json")

        if options["restore_emails"]:
            self._restore_emails(required=True)
            return

        self._redirects = self._load_backup()

        sections = self._client_sections()
        students = list(
            StudentProfile.objects.filter(section__in=sections)
            .select_related("user", "section", "grade_level")
            .order_by(
                "section__grade_level__level_number",
                "user__last_name",
                "user__first_name",
            )
        )
        if not students:
            raise CommandError(
                "The client sections hold no learners. Run "
                "`python manage.py import_client_datasets` first."
            )

        rows = []
        with transaction.atomic():
            for section in sections:
                adviser = section.adviser
                if adviser is None:
                    raise CommandError(
                        f"Section {section} has no adviser. Run "
                        "`python manage.py provision_client_school` first."
                    )
                password = self._assign(adviser.user)
                # The tag comes from the section, not the address: an address
                # the command has already rewritten must not feed the next tag.
                self._redirect(
                    adviser.user,
                    f"faculty-{section.grade_level.level_number}"
                    f"-{as_tag(section.name)}",
                )
                rows.append(
                    self._row(
                        "faculty",
                        adviser.user,
                        password,
                        section,
                        student_id="",
                    )
                )

            for student in students:
                password = self._assign(student.user)
                self._redirect(
                    student.user, f"student-{as_tag(student.student_id)}"
                )
                rows.append(
                    self._row(
                        "student",
                        student.user,
                        password,
                        student.section,
                        student_id=student.student_id,
                    )
                )

            for student in students:
                parent_user, password = self._ensure_parent(User, student)
                self._redirect(
                    parent_user, f"parent-{as_tag(student.student_id)}"
                )
                rows.append(
                    self._row(
                        "parent",
                        parent_user,
                        password,
                        student.section,
                        student_id=student.student_id,
                    )
                )

            finalized = 0
            if options["finalize_grades"]:
                finalized = (
                    Grade.objects.filter(subject_assignment__section__in=sections)
                    .exclude(status=Grade.StatusChoices.FINALIZED)
                    .update(status=Grade.StatusChoices.FINALIZED)
                )

        path = self._write(options["output"], rows)
        if self._email_base and self._redirects:
            self._write_backup()
        faculty = sum(1 for row in rows if row["role"] == "faculty")
        self.stdout.write(
            f"Wrote {len(rows)} credentials "
            f"({len(students)} students, {len(students)} parents, {faculty} faculty) "
            f"to {path}."
        )
        if self._email_base and self._redirects:
            self.stdout.write(
                f"Redirected {len(self._redirects)} account(s) to "
                f"{self._email_base} (+tags). Originals saved to "
                f"{self._backup_path}; restore with --restore-emails."
            )
        self.stdout.write(
            "The file contains plaintext passwords: hand it out, then delete it."
        )
        if options["finalize_grades"]:
            self.stdout.write(f"Finalized {finalized} client grade row(s).")

    # ------------------------------------------------------------------
    # Accounts
    # ------------------------------------------------------------------

    def _client_sections(self):
        """
        The four client classes, or a refusal.

        A missing section means the school structure was never provisioned;
        continuing would prepare three classes and silently skip the fourth.
        """
        sections = []
        missing = []
        for name, level_number, *_rest in CLIENT_SECTIONS:
            section = (
                Section.objects.filter(
                    name=name,
                    grade_level__level_number=level_number,
                    academic_year__name=ACADEMIC_YEAR_NAME,
                )
                .select_related("adviser__user", "grade_level")
                .first()
            )
            if section is None:
                missing.append(f"Grade {level_number} - {name}")
            else:
                sections.append(section)
        if missing:
            raise CommandError(
                "Missing client section(s): "
                + ", ".join(missing)
                + ". Run `python manage.py provision_client_school` first."
            )
        return sections

    def _assign(self, user):
        """Set a fresh random password and clear the forced-change gate."""
        password = self._new_password(user)
        user.set_password(password)
        user.must_change_password = False
        user.is_active = True
        user.save(
            update_fields=[
                "password",
                "must_change_password",
                "is_active",
                "updated_at",
            ]
        )
        return password

    def _ensure_parent(self, User, student):
        """One parent login per learner, linked to that learner."""
        # The link is the durable identity. The email may have been rewritten
        # to the demo inbox, so it can no longer be the lookup key: matching on
        # it would create a second parent on every redirect run.
        link = (
            ParentStudentLink.objects.filter(student=student)
            .select_related("parent__user")
            .first()
        )
        if link is not None:
            user = link.parent.user
            if user.role != User.Role.PARENT:
                raise CommandError(
                    f"The account linked to learner {student.student_id} has "
                    f"role '{user.role}'; expected a parent account. Refusing "
                    "to change an existing role."
                )
        else:
            email = f"parent.{student.student_id}@{PARENT_EMAIL_DOMAIN}"
            user = User.objects.filter(email=email).first()
            if user is None:
                user = User.objects.create(
                    email=email,
                    username="",
                    first_name=f"Parent of {student.user.first_name}".strip(),
                    last_name=student.user.last_name,
                    role=User.Role.PARENT,
                    is_active=True,
                )
            elif user.role != User.Role.PARENT:
                raise CommandError(
                    f"{email} already exists with role '{user.role}'; expected "
                    "a parent account. Refusing to change an existing role."
                )

        password = self._assign(user)
        profile, _created = ParentProfile.objects.get_or_create(
            user=user,
            defaults={
                "relationship_to_student": ParentProfile.RelationshipType.GUARDIAN
            },
        )
        ParentStudentLink.objects.update_or_create(
            parent=profile,
            student=student,
            defaults={"is_primary": True},
        )
        return user, password

    # ------------------------------------------------------------------
    # Demo email redirect
    # ------------------------------------------------------------------

    def _redirect(self, user, tag):
        """
        Point one account at the operator's real inbox, plus-addressed.

        No-op unless ``--email-base`` was given. The original address is
        recorded once -- the first redirect's value -- so a later
        ``--restore-emails`` puts the school's own address back even after
        several redirect runs.
        """
        if not self._email_base:
            return
        self._redirects.setdefault(str(user.pk), user.email)
        user.email = plus_address(self._email_base, tag)
        user.save(update_fields=["email", "updated_at"])

    def _load_backup(self):
        """The originals from a previous redirect, or nothing."""
        if not self._backup_path.exists():
            return {}
        try:
            data = json.loads(self._backup_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise CommandError(
                f"The email backup at {self._backup_path} is not readable "
                "JSON. Fix or remove it before rerunning."
            )
        return data.get("emails", {})

    def _write_backup(self):
        payload = {"base": self._email_base, "emails": self._redirects}
        self._backup_path.write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )

    def _restore_emails(self, required):
        """Put the saved original addresses back and remove the backup."""
        if not self._backup_path.exists():
            if required:
                raise CommandError(
                    f"No email backup at {self._backup_path}; nothing to "
                    "restore. Pass the same --output the redirect used."
                )
            return
        data = json.loads(self._backup_path.read_text(encoding="utf-8"))
        User = get_user_model()
        restored = 0
        with transaction.atomic():
            for user_id, original in data.get("emails", {}).items():
                user = User.objects.filter(pk=user_id).first()
                if user is None or user.email == original:
                    continue
                user.email = original
                user.save(update_fields=["email", "updated_at"])
                restored += 1
        self._backup_path.unlink()
        self.stdout.write(
            f"Restored {restored} email address(es) from {self._backup_path}."
        )

    # ------------------------------------------------------------------
    # Credentials
    # ------------------------------------------------------------------

    def _new_password(self, user):
        for _attempt in range(PASSWORD_ATTEMPTS):
            candidate = secrets.token_urlsafe(12)
            try:
                password_validation.validate_password(candidate, user=user)
            except ValidationError:
                continue
            return candidate
        raise CommandError(
            "A password the project's validators accept could not be generated."
        )

    def _row(self, role, user, password, section, student_id):
        return {
            "role": role,
            "name": user.get_full_name().strip() or user.email,
            "email": user.email,
            "password": password,
            "section": f"{section.grade_level.name} - {section.name}",
            "student_id": student_id,
        }

    def _write(self, output, rows):
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_HEADERS)
            writer.writeheader()
            writer.writerows(rows)
        return path.resolve()
