"""
Closed, role-based activation.

There is no public registration. These tests pin the two rules that make the
access code safe:

1. The role and module come from the code, never from the request payload.
2. A code is usable a bounded number of times, and a six-digit code is usable
   once, for ten minutes, with at most five wrong attempts.

They also cover the admin-only issue/revoke surface and the optional roster.
"""

import re

from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import (
    ActivationOTP,
    AllowedUserRoster,
    RoleAccessCode,
    StudentProfile,
    User,
)


def _token_for(user):
    return str(RefreshToken.for_user(user).access_token)


def _otp_from_outbox():
    """The six-digit code the request just mailed."""
    body = mail.outbox[-1].body
    match = re.search(r"\b(\d{6})\b", body)
    assert match is not None, f"no six-digit code in {body!r}"
    return match.group(1)


class ActivationFlowTest(TestCase):
    request_url = "/api/v1/auth/request-activation-otp/"
    verify_url = "/api/v1/auth/verify-activation-otp/"
    admin_codes_url = "/api/v1/admin/role-access-codes/"

    def setUp(self):
        cache.clear()
        mail.outbox.clear()
        self.client = APIClient()
        self.admin = User.objects.create_user(
            email="admin@example.com",
            password="pass12345",
            role=User.Role.ADMIN,
        )
        self.code = RoleAccessCode.objects.create(
            code="AEGIS-TEST0001",
            assigned_role=User.Role.STUDENT,
            max_uses=1,
        )

    def tearDown(self):
        cache.clear()

    def _request(self, email="learner@example.com", **extra):
        return self.client.post(
            self.request_url,
            {"email": email, "access_code": self.code.code, **extra},
            format="json",
        )

    def _verify(self, otp, email="learner@example.com", **extra):
        return self.client.post(
            self.verify_url,
            {
                "email": email,
                "otp": otp,
                "password": "brandnewpass1",
                "confirm_password": "brandnewpass1",
                "student_id": "AEGIS-QA-S0001",
                **extra,
            },
            format="json",
        )

    def test_requesting_emails_a_six_digit_code_and_stores_only_its_hash(self):
        response = self._request()

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(len(mail.outbox), 1)
        record = ActivationOTP.objects.get()
        self.assertNotIn(_otp_from_outbox(), record.otp_hash)

    def test_an_unusable_code_answers_the_same_and_sends_nothing(self):
        response = self.client.post(
            self.request_url,
            {"email": "learner@example.com", "access_code": "AEGIS-NOPE"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(ActivationOTP.objects.count(), 0)

    def test_verifying_creates_the_account_with_the_codes_role(self):
        self._request()
        otp = _otp_from_outbox()

        response = self._verify(otp)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        user = User.objects.get(email="learner@example.com")
        self.assertEqual(user.role, User.Role.STUDENT)
        self.assertTrue(user.is_verified)
        self.assertTrue(
            StudentProfile.objects.filter(
                user=user, student_id="AEGIS-QA-S0001"
            ).exists()
        )
        self.code.refresh_from_db()
        self.assertEqual(self.code.used_count, 1)
        self.assertIsNotNone(ActivationOTP.objects.get().used_at)

    def test_a_role_in_the_payload_is_ignored(self):
        self._request()
        response = self._verify(_otp_from_outbox(), assigned_role=User.Role.ADMIN)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            User.objects.get(email="learner@example.com").role,
            User.Role.STUDENT,
        )

    def test_five_wrong_attempts_close_the_record(self):
        self._request()
        otp = _otp_from_outbox()

        for _ in range(ActivationOTP.MAX_ATTEMPTS):
            refused = self._verify("000000")
            self.assertEqual(refused.status_code, status.HTTP_400_BAD_REQUEST)

        self.assertIsNotNone(ActivationOTP.objects.get().used_at)
        self.assertEqual(
            self._verify(otp).status_code, status.HTTP_400_BAD_REQUEST
        )

    def test_a_code_admits_only_its_max_uses(self):
        self._request()
        self.assertEqual(
            self._verify(_otp_from_outbox()).status_code,
            status.HTTP_201_CREATED,
        )

        # The one use is spent: a second person gets the generic answer and no
        # code at all.
        mail.outbox.clear()
        self.assertEqual(
            self._request(email="other@example.com").status_code,
            status.HTTP_202_ACCEPTED,
        )
        self.assertEqual(len(mail.outbox), 0)

    def test_a_revoked_code_is_not_usable(self):
        self.code.is_active = False
        self.code.save(update_fields=["is_active"])

        self.assertEqual(self._request().status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(len(mail.outbox), 0)

    def test_an_address_that_already_has_an_account_cannot_activate(self):
        User.objects.create_user(
            email="learner@example.com", password="pass12345", role="student"
        )

        self.assertEqual(self._request().status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(ActivationOTP.objects.count(), 0)

    def test_a_roster_entry_is_checked_and_claimed(self):
        AllowedUserRoster.objects.create(
            institutional_id="STU-001",
            full_name="Learner One",
            assigned_role=User.Role.STUDENT,
        )

        self._request()
        response = self._verify(
            _otp_from_outbox(), institutional_id="STU-001"
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        entry = AllowedUserRoster.objects.get()
        self.assertTrue(entry.is_claimed)
        self.assertEqual(entry.claimed_by.email, "learner@example.com")

    def test_only_an_admin_can_issue_a_code(self):
        student = User.objects.create_user(
            email="student@example.com", password="pass12345", role="student"
        )
        payload = {"assigned_role": User.Role.FACULTY, "max_uses": 1}

        refused = self.client.post(
            self.admin_codes_url,
            payload,
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {_token_for(student)}",
        )
        self.assertEqual(refused.status_code, status.HTTP_403_FORBIDDEN)

        created = self.client.post(
            self.admin_codes_url,
            payload,
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {_token_for(self.admin)}",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        self.assertTrue(created.json()["code"])
