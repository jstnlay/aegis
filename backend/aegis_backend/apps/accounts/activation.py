"""
Closed, role-based account activation.

There is no public registration. A person creates an account only in one of
two ways:

1. an administrator provisions it and the person redeems a set-password link
   (``password_reset.py``), or
2. the school issues a :class:`RoleAccessCode`; the person requests a
   six-digit one-time code to their email, then verifies it and chooses a
   password here.

The role and module are properties of the access code, never of the request
payload. That is what keeps a self-service activation from choosing its own
privilege.
"""

import hashlib
import logging
import secrets

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.audit.services import record_audit

from .models import (
    ActivationOTP,
    AdminProfile,
    AllowedUserRoster,
    FacultyProfile,
    GuidanceProfile,
    ParentProfile,
    RoleAccessCode,
    StudentProfile,
    User,
)

logger = logging.getLogger(__name__)

SCHOOL_NAME = "His Care Christian Institute"

#: Default module for a role. A code may narrow this, never widen it.
ROLE_MODULES = {
    User.Role.STUDENT: RoleAccessCode.Module.STUDENT,
    User.Role.PARENT: RoleAccessCode.Module.PARENT,
    User.Role.FACULTY: RoleAccessCode.Module.FACULTY,
    User.Role.GUIDANCE: RoleAccessCode.Module.GUIDANCE,
    User.Role.ADMIN: RoleAccessCode.Module.ADMIN,
}


class ActivationError(Exception):
    """A safe, human-readable reason activation could not finish."""


def generate_access_code() -> str:
    """A school-readable code, e.g. ``AEGIS-7F3A9C21``."""
    while True:
        code = f"AEGIS-{secrets.token_hex(4).upper()}"
        if not RoleAccessCode.objects.filter(code=code).exists():
            return code


def _hash_otp(email: str, otp: str) -> str:
    material = f"{settings.SECRET_KEY}:{email.strip().lower()}:{otp}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _six_digits() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def issue_activation_otp(
    *,
    email: str,
    access_code: str,
    full_name: str = "",
    institutional_id: str = "",
) -> ActivationOTP | None:
    """
    Mint and mail a six-digit code if the access code and address are usable.

    Returns ``None`` for every unusable case. The caller answers the same
    generic message either way, so this cannot be used to discover which
    addresses already have accounts or which codes are live.
    """
    email = email.strip().lower()
    code = (
        RoleAccessCode.objects.filter(code__iexact=access_code.strip())
        .first()
    )
    if code is None or not code.is_usable:
        return None
    if User.objects.filter(email__iexact=email).exists():
        return None

    now = timezone.now()
    ActivationOTP.objects.filter(
        email__iexact=email, used_at__isnull=True
    ).update(used_at=now)

    otp = _six_digits()
    record = ActivationOTP.objects.create(
        email=email,
        full_name=full_name.strip()[:150],
        institutional_id=institutional_id.strip()[:32],
        access_code=code,
        otp_hash=_hash_otp(email, otp),
        expires_at=now + timezone.timedelta(minutes=ActivationOTP.LIFETIME_MINUTES),
    )
    send_activation_otp_email(record, otp)
    return record


def verify_activation_otp(
    *,
    email: str,
    otp: str,
    password: str,
    full_name: str = "",
    institutional_id: str = "",
    student_id: str = "",
    employee_id: str = "",
    relationship: str = ParentProfile.RelationshipType.OTHER,
) -> User | None:
    """
    Redeem the newest code for ``email`` and create the account.

    A wrong code increments the attempt count; the fifth wrong attempt closes
    the record. Every other failure returns ``None`` without saying which
    check failed.
    """
    email = email.strip().lower()
    now = timezone.now()

    with transaction.atomic():
        record = (
            ActivationOTP.objects.select_for_update()
            .select_related("access_code")
            .filter(email__iexact=email, used_at__isnull=True)
            .order_by("-created_at")
            .first()
        )
        if record is None or not record.is_valid:
            return None

        if not secrets.compare_digest(record.otp_hash, _hash_otp(email, otp.strip())):
            record.attempts = F("attempts") + 1
            record.save(update_fields=["attempts", "updated_at"])
            record.refresh_from_db(fields=["attempts"])
            if record.attempts >= ActivationOTP.MAX_ATTEMPTS:
                record.used_at = now
                record.save(update_fields=["used_at", "updated_at"])
            return None

        code = RoleAccessCode.objects.select_for_update().get(
            pk=record.access_code_id
        )
        if not code.is_usable:
            return None
        # Re-check under the lock: two OTPs for the same address may race, and
        # the loser must not create a second account for one email.
        if User.objects.filter(email__iexact=email).exists():
            return None

        role = code.assigned_role
        resolved_full_name = (full_name or record.full_name).strip()
        first_name, last_name = _split_name(resolved_full_name)

        if role in (User.Role.FACULTY, User.Role.GUIDANCE):
            employee_id = (employee_id or "").strip()
            if not employee_id:
                raise ActivationError(
                    "An employee ID is required for this account."
                )
            model = (
                FacultyProfile
                if role == User.Role.FACULTY
                else GuidanceProfile
            )
            if model.objects.filter(employee_id__iexact=employee_id).exists():
                raise ActivationError("That employee ID is already in use.")

        if role == User.Role.STUDENT:
            student_id = (student_id or "").strip()
            if not student_id:
                raise ActivationError(
                    "A student number is required for this account."
                )
            if StudentProfile.objects.filter(
                student_id__iexact=student_id
            ).exists():
                raise ActivationError("That student number is already in use.")

        roster = None
        resolved_institutional_id = (
            institutional_id or record.institutional_id
        ).strip()
        if resolved_institutional_id:
            roster = (
                AllowedUserRoster.objects.select_for_update()
                .filter(institutional_id__iexact=resolved_institutional_id)
                .first()
            )
            if roster is not None:
                if roster.is_claimed:
                    raise ActivationError(
                        "That institutional ID has already been claimed."
                    )
                if roster.assigned_role != role:
                    raise ActivationError(
                        "That institutional ID is not on this role's roster."
                    )

        user = User(
            email=email,
            username="",
            first_name=first_name,
            last_name=last_name,
            role=role,
            is_active=True,
            is_verified=True,
            must_change_password=False,
        )
        user.set_password(password)
        user.save()

        if role == User.Role.FACULTY:
            FacultyProfile.objects.create(user=user, employee_id=employee_id)
        elif role == User.Role.GUIDANCE:
            GuidanceProfile.objects.create(user=user, employee_id=employee_id)
        elif role == User.Role.ADMIN:
            AdminProfile.objects.create(user=user)
        elif role == User.Role.STUDENT:
            StudentProfile.objects.create(
                user=user,
                student_id=student_id,
                enrollment_date=timezone.localdate(),
            )
        elif role == User.Role.PARENT:
            ParentProfile.objects.create(
                user=user, relationship_to_student=relationship
            )

        code.used_count = F("used_count") + 1
        code.save(update_fields=["used_count", "updated_at"])

        record.used_at = now
        record.save(update_fields=["used_at", "updated_at"])

        if roster is not None:
            roster.is_claimed = True
            roster.claimed_by = user
            roster.claimed_at = now
            roster.save(
                update_fields=[
                    "is_claimed",
                    "claimed_by",
                    "claimed_at",
                    "updated_at",
                ]
            )

    try:
        record_audit(action="create", instance=user, user=user)
    except Exception:
        logger.exception("ACTIVATION audit record failed (account still created)")

    send_welcome_email(user)
    return user


def _split_name(full_name: str) -> tuple[str, str]:
    parts = (full_name or "").split()
    if not parts:
        return "", ""
    return parts[0][:150], " ".join(parts[1:])[:150]


def send_activation_otp_email(record: ActivationOTP, otp: str) -> bool:
    """Mail the six-digit code. Never raises into the request."""
    subject = f"{SCHOOL_NAME} — your AEGIS activation code"
    body = (
        f"Hello,\n\n"
        f"Your AEGIS activation code is:\n\n    {otp}\n\n"
        f"It works once, for {ActivationOTP.LIFETIME_MINUTES} minutes, and "
        f"for {record.email} only. If you did not ask for this, ignore this "
        "message; the code cannot be used without this inbox.\n\n"
        f"— {SCHOOL_NAME}"
    )
    try:
        send_mail(
            subject,
            body,
            settings.DEFAULT_FROM_EMAIL,
            [record.email],
            fail_silently=False,
        )
    except Exception:
        logger.exception("Activation OTP email could not be sent")
        return False
    return True


def send_welcome_email(user: User) -> bool:
    """Confirm the account and name the module it lands in."""
    subject = f"{SCHOOL_NAME} — your AEGIS account is ready"
    module = ROLE_MODULES.get(user.role, user.role)
    body = (
        f"Hello {user.get_full_name() or user.email},\n\n"
        f"Your AEGIS {user.get_role_display()} account is ready. Sign in at "
        f"{settings.AEGIS_FRONTEND_URL.rstrip('/')}/login and you will land "
        f"in the {module} module.\n\n"
        "If you did not create this account, contact the school office.\n\n"
        f"— {SCHOOL_NAME}"
    )
    try:
        send_mail(
            subject,
            body,
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
            fail_silently=False,
        )
    except Exception:
        logger.exception("Welcome email could not be sent")
        return False
    return True
