"""
Bulk onboarding for a term's imported students, and the rule that lets an
access code reach an account that already exists.

An imported student arrives with an account and a password nobody knows, so a
code for them must claim that account rather than create a second one. These
tests pin both halves: the claim is narrow, and the two bulk endpoints act on
exactly the cohort that needs onboarding.
"""

import re
from datetime import date

from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.academics.models import (
    AcademicTerm,
    AcademicYear,
    GradeLevel,
    Section,
)

from .models import (
    ActivationOTP,
    PasswordResetToken,
    RoleAccessCode,
    StudentProfile,
    User,
)


def _token_for(user):
    return str(RefreshToken.for_user(user).access_token)


def _otp_from_outbox():
    match = re.search(r"\b(\d{6})\b", mail.outbox[-1].body)
    assert match is not None, f"no six-digit code in {mail.outbox[-1].body!r}"
    return match.group(1)


class _BulkBase(TestCase):
    request_url = "/api/v1/auth/request-activation-otp/"
    verify_url = "/api/v1/auth/verify-activation-otp/"
    email_url = "/api/v1/admin/student-invites/email/"
    codes_url = "/api/v1/admin/student-invites/codes/"

    def setUp(self):
        cache.clear()
        mail.outbox.clear()
        self.client = APIClient()
        self.admin = User.objects.create_user(
            email="admin@example.com",
            password="pass12345",
            role=User.Role.ADMIN,
        )
        self.term = AcademicTerm.objects.create(
            name="First Term", academic_year="2026-2027", is_active=True
        )

    def tearDown(self):
        cache.clear()

    def auth(self):
        return f"Bearer {_token_for(self.admin)}"

    def imported_student(self, number, email, term=None, section=None):
        """A student an importer created: an account with an unknown password."""
        user = User.objects.create_user(
            email=email,
            password="unknown-temporary-password",
            first_name="Imported",
            last_name=number,
            role=User.Role.STUDENT,
            is_active=True,
        )
        user.must_change_password = True
        user.save(update_fields=["must_change_password"])
        return StudentProfile.objects.create(
            user=user,
            student_id=number,
            enrollment_date=timezone.localdate(),
            term=term or self.term,
            section=section,
        )

    def request_otp(self, email, code):
        return self.client.post(
            self.request_url,
            {"email": email, "access_code": code},
            format="json",
        )

    def verify_otp(self, email, password="brandnewpass1"):
        return self.client.post(
            self.verify_url,
            {
                "email": email,
                "otp": _otp_from_outbox(),
                "password": password,
                "confirm_password": password,
            },
            format="json",
        )


class CodeClaimTest(_BulkBase):
    def make_code(self, number, code):
        return RoleAccessCode.objects.create(
            code=code,
            assigned_role=User.Role.STUDENT,
            member_number=number,
            max_uses=1,
        )

    def test_a_code_claims_the_imported_account_it_names(self):
        profile = self.imported_student("LRN-1001", "learner@example.com")
        code = self.make_code("LRN-1001", "AEGIS-CLAIM01")

        self.assertEqual(self.request_otp("learner@example.com", code.code).status_code, 202)
        self.assertEqual(len(mail.outbox), 1)

        before = User.objects.count()
        response = self.verify_otp("learner@example.com")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        # The account is taken over, not duplicated.
        self.assertEqual(User.objects.count(), before)
        self.assertEqual(StudentProfile.objects.count(), 1)
        profile.user.refresh_from_db()
        self.assertFalse(profile.user.must_change_password)
        self.assertTrue(profile.user.is_verified)
        self.assertTrue(profile.user.check_password("brandnewpass1"))
        code.refresh_from_db()
        self.assertEqual(code.used_count, 1)

    def test_a_code_cannot_claim_a_different_students_account(self):
        self.imported_student("LRN-2002", "learner@example.com")
        code = self.make_code("LRN-9999", "AEGIS-CLAIM02")

        self.assertEqual(self.request_otp("learner@example.com", code.code).status_code, 202)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(ActivationOTP.objects.count(), 0)

    def test_an_account_that_finished_onboarding_is_never_claimed(self):
        profile = self.imported_student("LRN-3003", "learner@example.com")
        profile.user.must_change_password = False
        profile.user.save(update_fields=["must_change_password"])
        code = self.make_code("LRN-3003", "AEGIS-CLAIM03")

        self.request_otp("learner@example.com", code.code)
        self.assertEqual(len(mail.outbox), 0)


class BulkEmailTest(_BulkBase):
    def test_mails_every_unonboarded_student_of_the_term(self):
        self.imported_student("LRN-1", "s1@example.com")
        self.imported_student("LRN-2", "s2@example.com")
        done = self.imported_student("LRN-3", "s3@example.com")
        done.user.must_change_password = False
        done.user.save(update_fields=["must_change_password"])

        response = self.client.post(
            self.email_url,
            {"term_id": str(self.term.id)},
            format="json",
            HTTP_AUTHORIZATION=self.auth(),
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["sent"], 2)
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(PasswordResetToken.objects.count(), 2)

    def test_a_second_run_skips_students_who_still_hold_a_link(self):
        self.imported_student("LRN-1", "s1@example.com")

        self.client.post(
            self.email_url,
            {"term_id": str(self.term.id)},
            format="json",
            HTTP_AUTHORIZATION=self.auth(),
        )
        mail.outbox.clear()

        response = self.client.post(
            self.email_url,
            {"term_id": str(self.term.id)},
            format="json",
            HTTP_AUTHORIZATION=self.auth(),
        )

        self.assertEqual(response.json()["sent"], 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_only_an_admin_may_mail_the_cohort(self):
        student = User.objects.create_user(
            email="s@example.com", password="pass12345", role=User.Role.STUDENT
        )

        response = self.client.post(
            self.email_url,
            {},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {_token_for(student)}",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class BulkCodesTest(_BulkBase):
    def download(self, file_format="csv", body=None):
        return self.client.post(
            f"{self.codes_url}?file_format={file_format}",
            body or {"term_id": str(self.term.id)},
            format="json",
            HTTP_AUTHORIZATION=self.auth(),
        )

    def test_codes_carry_each_students_number(self):
        self.imported_student("LRN-1", "s1@example.com")
        self.imported_student("LRN-2", "s2@example.com")

        response = self.download()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        body = response.content.decode("utf-8-sig")
        self.assertIn("access_code", body)
        self.assertIn("LRN-1", body)
        self.assertIn("LRN-2", body)
        self.assertEqual(RoleAccessCode.objects.count(), 2)
        self.assertEqual(
            set(RoleAccessCode.objects.values_list("member_number", flat=True)),
            {"LRN-1", "LRN-2"},
        )
        self.assertTrue(
            all(code.max_uses == 1 for code in RoleAccessCode.objects.all())
        )

    def test_xlsx_handout_carries_the_school_letterhead(self):
        """The printed handout is a school document, not a bare grid."""
        self.imported_student("LRN-1", "s1@example.com")

        response = self.download("xlsx")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        import io

        from openpyxl import load_workbook

        ws = load_workbook(io.BytesIO(response.content)).active
        self.assertEqual(ws["A1"].value, "His Care Christian Institute")
        self.assertEqual(ws["A3"].value, "Student Activation Codes")
        self.assertIn("Access Code", [c.value for c in ws[7]])

    def test_the_handout_names_each_learners_section(self):
        """A section column joins the number, for handing the slips out in class."""
        year = AcademicYear.objects.create(
            name="2026-2027",
            start_date=date(2026, 6, 1),
            end_date=date(2027, 3, 31),
        )
        grade = GradeLevel.objects.create(name="Grade 7", level_number=7)
        section = Section.objects.create(
            name="Timothy", grade_level=grade, academic_year=year
        )
        self.imported_student("LRN-1", "s1@example.com", section=section)

        body = self.download().content.decode("utf-8-sig")

        self.assertIn("section", body)
        self.assertIn("Timothy", body)

    def test_running_twice_reuses_the_same_codes(self):
        self.imported_student("LRN-1", "s1@example.com")

        first = self.download()
        second = self.download()

        self.assertEqual(RoleAccessCode.objects.count(), 1)
        self.assertEqual(first.content, second.content)

    def test_xlsx_and_pdf_are_offered(self):
        self.imported_student("LRN-1", "s1@example.com")

        xlsx = self.download("xlsx")
        pdf = self.download("pdf")

        self.assertEqual(xlsx.status_code, status.HTTP_200_OK)
        self.assertIn("spreadsheetml", xlsx["Content-Type"])
        self.assertEqual(pdf.status_code, status.HTTP_200_OK)
        self.assertIn("application/pdf", pdf["Content-Type"])

    def test_an_unsupported_format_is_rejected(self):
        self.imported_student("LRN-1", "s1@example.com")

        self.assertEqual(
            self.download("doc").status_code, status.HTTP_400_BAD_REQUEST
        )

    def test_a_malformed_term_id_is_ignored_not_a_500(self):
        self.imported_student("LRN-1", "s1@example.com")

        response = self.download(body={"term_id": "not-a-uuid"})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("LRN-1", response.content.decode("utf-8-sig"))

    def test_term_filter_keeps_other_terms_out(self):
        other = AcademicTerm.objects.create(
            name="Second Term", academic_year="2026-2027"
        )
        self.imported_student("LRN-A", "a@example.com", term=self.term)
        self.imported_student("LRN-B", "b@example.com", term=other)

        body = self.download().content.decode("utf-8-sig")

        self.assertIn("LRN-A", body)
        self.assertNotIn("LRN-B", body)

    def test_an_empty_cohort_answers_with_a_message(self):
        response = self.download()

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("No students", response.json()["detail"])

    def test_only_an_admin_may_download_codes(self):
        self.imported_student("LRN-1", "s1@example.com")
        student = User.objects.create_user(
            email="s@example.com", password="pass12345", role=User.Role.STUDENT
        )

        response = self.client.post(
            f"{self.codes_url}?file_format=csv",
            {},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {_token_for(student)}",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
