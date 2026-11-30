"""
Closed, role-based account activation.

There is no public registration. A person gets an account only in one of two
ways:

1. an administrator provisions it and the person redeems a set-password link
   (``password_reset.py``), or
2. the school issues a :class:`RoleAccessCode`; the person requests a
   six-digit one-time code to their email, then verifies it and chooses a
   password here.

The role, the module and the school's own number for the person are properties
of the access code, never of the request payload. That is what keeps a
self-service activation from choosing its own privilege.

An imported student already has an account with a password nobody knows, so a
code for them cannot create a second account. It *claims* the one that exists
instead -- but only when that account was school-provisioned and never finished
onboarding, and the code carries that same person's own number. A code is safe
to hand to one student because it can only ever reach that student's account.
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


def _role_member_id(user: User, role: str) -> str | None:
    """The school's own number for ``user`` in ``role``, or None."""
    try:
        if role == User.Role.STUDENT:
            return user.student_profile.student_id
        if role == User.Role.FACULTY:
            return user.faculty_profile.employee_id
        if role == User.Role.GUIDANCE:
            return user.guidance_profile.employee_id
    except Exception:
        return None
    return None


def _is_claimable(user: User, code: RoleAccessCode) -> bool:
    """
    Whether ``code`` may take over an account that already exists.

    Only a school-provisioned account whose onboarding was never finished
    (``must_change_password`` still set) qualifies, and only when the code
    carries that same person's own number. So a code handed to one student
    cannot reach a different student's account, and an account the person has
    already made their own is never taken over.
    """
    if not user.is_active or not user.must_change_password:
        return False
    if user.role != code.assigned_role:
        return False
    number = (code.member_number or "").strip()
    if not number:
        return False
    own = _role_member_id(user, code.assigned_role)
    return bool(own) and own.strip().casefold() == number.casefold()



def issue_activation_otp(
    *,
    email: str,
    access_code: str,
    full_name: str = "",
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
    existing = User.objects.filter(email__iexact=email).first()
    if existing is not None and not _is_claimable(existing, code):
        return None

    now = timezone.now()
    ActivationOTP.objects.filter(
        email__iexact=email, used_at__isnull=True
    ).update(used_at=now)

    otp = _six_digits()
    record = ActivationOTP.objects.create(
        email=email,
        full_name=full_name.strip()[:150],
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
) -> User | None:
    """
    Redeem the newest code for ``email`` and create the account.

    A wrong code increments the attempt count; the fifth wrong attempt closes
    the record. Every other failure returns ``None`` without saying which
    check failed.
    """
    email = email.strip().lower()
    now = timezone.now()
    claimed = False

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

        role = code.assigned_role

        # Re-check under the lock: two OTPs for the same address may race, and
        # the loser must not create a second account for one email. A
        # school-provisioned account that never finished onboarding is the one
        # case where the address may already exist; it is claimed, not
        # duplicated, and only by the code carrying that person's own number.
        existing = (
            User.objects.select_for_update().filter(email__iexact=email).first()
        )
        if existing is not None:
            if not _is_claimable(existing, code):
                return None
            user = existing
            claimed = True
            user.set_password(password)
            user.is_verified = True
            user.must_change_password = False
            user.save(
                update_fields=[
                    "password",
                    "is_verified",
                    "must_change_password",
                    "updated_at",
                ]
            )
        else:
            resolved_full_name = (full_name or record.full_name).strip()
            first_name, last_name = _split_name(resolved_full_name)

            # The school's own number for this person rides on the code, so
            # the person activating never types it and it cannot drift from
            # the school's record.
            employee_id = student_id = ""
            if role in (User.Role.FACULTY, User.Role.GUIDANCE):
                employee_id = code.member_number.strip()
                if not employee_id:
                    raise ActivationError(
                        "This code is missing the employee ID it must carry."
                    )
                model = (
                    FacultyProfile
                    if role == User.Role.FACULTY
                    else GuidanceProfile
                )
                if model.objects.filter(
                    employee_id__iexact=employee_id
                ).exists():
                    raise ActivationError("That employee ID is already in use.")

            if role == User.Role.STUDENT:
                student_id = code.member_number.strip()
                if not student_id:
                    raise ActivationError(
                        "This code is missing the student number it must carry."
                    )
                if StudentProfile.objects.filter(
                    student_id__iexact=student_id
                ).exists():
                    raise ActivationError(
                        "That student number is already in use."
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
                GuidanceProfile.objects.create(
                    user=user, employee_id=employee_id
                )
            elif role == User.Role.ADMIN:
                AdminProfile.objects.create(user=user)
            elif role == User.Role.STUDENT:
                StudentProfile.objects.create(
                    user=user,
                    student_id=student_id,
                    enrollment_date=timezone.localdate(),
                )
            elif role == User.Role.PARENT:
                # The relationship to the child is not knowable here; the
                # invitation flow sets it on the link that actually names a
                # child.
                ParentProfile.objects.create(
                    user=user,
                    relationship_to_student=ParentProfile.RelationshipType.OTHER,
                )

        code.used_count = F("used_count") + 1
        code.save(update_fields=["used_count", "updated_at"])

        record.used_at = now
        record.save(update_fields=["used_at", "updated_at"])

    try:
        if claimed:
            record_audit(action="update", new_instance=user, user=user)
        else:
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
