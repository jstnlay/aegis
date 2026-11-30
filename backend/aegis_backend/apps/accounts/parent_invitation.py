"""
Parent invitations: nominating a parent, approving the nomination, and
turning the invitation into an account.

The shape of the flow, and why:

1. **A student invites a parent directly** (or an administrator does, on the
   child's behalf). The link goes only to the address the student names, so
   one student cannot ask for another family's child.
2. **The parent opens the link.** No account for that address: they choose a
   password and the parent account plus the child link are created in one
   transaction — a parent account without its child link grants nothing. An
   account already exists for the address: the parent signs in first and the
   same link attaches the child to that account.
3. **The nominated-and-approved flow remains** for an administrator who wants
   to review a nomination before any mail goes out (legacy compatibility).

A parent's account shows a child's grades, attendance, guidance records and
behavioural notes. That is why the token is mailed only to the named address
and accepted once: it is the credential, so a public request cannot choose
someone else's child.
"""

import hashlib
import logging
import secrets

from django.conf import settings
from django.core.mail import send_mail
from django.db import models, transaction
from django.utils import timezone

from apps.audit.services import record_audit

from .models import ParentInvitation, ParentProfile, ParentStudentLink, User

logger = logging.getLogger(__name__)

#: How long an invitation link stays usable. A parent may not open the mail
#: the same afternoon.
INVITATION_LIFETIME_DAYS = 7

#: The only scope issued. A parent reads their own child's record; they never
#: write grades, attendance or guidance notes.
ACCESS_SCOPE_VIEW_ONLY = "view_only"

SCHOOL_NAME = "His Care Christian Institute"


class ExistingAccountError(Exception):
    """The invited address already has an account; sign-in is required."""


class InvitationDeliveryError(Exception):
    """The invitation mail could not be sent; the caller may retry."""


def hash_token(raw_token: str) -> str:
    """The stored form of an invitation token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _split_name(full_name: str) -> tuple[str, str]:
    parts = (full_name or "").split()
    if not parts:
        return "", ""
    return parts[0][:150], " ".join(parts[1:])[:150]


@transaction.atomic
def invite_parent(
    *,
    email: str,
    full_name: str,
    relationship: str,
    student,
    invited_by: User | None = None,
) -> tuple[ParentInvitation | None, str]:
    """
    Issue an invitation immediately and mail the acceptance link.

    This is the direct flow: the student (or an administrator acting for the
    student) is the authority that names the parent. The link goes only to
    the address it names, and acceptance still creates the parent account and
    the child link in one transaction.

    Returns ``(invitation, raw_token)``, or ``(None, "")`` when a live
    invitation already exists for that address and child. An address that
    already has an account still gets an invitation; acceptance then requires
    that account to sign in first. Raises :class:`InvitationDeliveryError`
    when the mail cannot be sent, so the caller can retry.
    """
    email = email.strip().lower()
    live = ParentInvitation.objects.filter(
        email__iexact=email, student=student
    ).filter(
        status__in=[
            ParentInvitation.Status.PENDING,
            ParentInvitation.Status.APPROVED,
        ]
    ).exclude(
        expires_at__lte=timezone.now()
    ).first()
    if live is not None:
        return None, ""

    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_token(raw_token)
    invitation = ParentInvitation.objects.create(
        email=email,
        full_name=full_name,
        relationship=relationship,
        student=student,
        nominated_by=invited_by,
        status=ParentInvitation.Status.PENDING,
        token_hash=token_hash,
        invite_token=token_hash,
        access_scope=ACCESS_SCOPE_VIEW_ONLY,
        expires_at=timezone.now()
        + timezone.timedelta(days=INVITATION_LIFETIME_DAYS),
    )
    if not send_invitation_email(invitation, raw_token):
        # Keep the row transactional with its mail: a link the parent never
        # receives must not occupy the address as a live invitation.
        raise InvitationDeliveryError(
            "The invitation email could not be sent."
        )
    return invitation, raw_token


def nominate_parent(
    *,
    email: str,
    full_name: str,
    relationship: str,
    student,
    nominated_by: User | None = None,
) -> tuple[ParentInvitation | None, str]:
    """
    Record a nomination. Returns the invitation and the raw token, or
    ``(None, "")`` when one is already live for that address and child.
    """
    if User.objects.filter(email__iexact=email).exists():
        return None, ""

    live = ParentInvitation.objects.filter(
        email__iexact=email, student=student
    ).filter(
        status__in=[
            ParentInvitation.Status.PENDING,
            ParentInvitation.Status.APPROVED,
        ]
    ).first()
    if live is not None:
        return None, ""

    invitation = ParentInvitation.objects.create(
        email=email,
        full_name=full_name,
        relationship=relationship,
        student=student,
        nominated_by=nominated_by,
    )
    _notify_admins_of_nomination(invitation, nominated_by=nominated_by)
    return invitation, ""


def _notify_admins_of_nomination(invitation, *, nominated_by):
    """Put a new nomination in the administrator queue, in-app and by mail."""
    from apps.notifications.events import dispatch_event

    admins = list(User.objects.filter(role=User.Role.ADMIN, is_active=True))
    if nominated_by is not None:
        admins = [user for user in admins if user.pk != nominated_by.pk]
    dispatch_event(
        "PARENT_LINKED",
        recipients=admins,
        sender=nominated_by,
        title="Parent invitation awaiting approval",
        message=(
            f"{invitation.full_name} was nominated as the parent of "
            f"{invitation.student}."
        ),
        link="/app/admin/users",
        deduplication_key=f"parent_nomination:{invitation.pk}",
    )


def approve_invitation(
    invitation: ParentInvitation, *, reviewer: User
) -> tuple[ParentInvitation, str]:
    """
    Approve a nomination and issue the invitation link.

    The token is minted here, not at nomination: the link that reaches the
    parent's inbox is the one the school approved.
    """
    if invitation.status != ParentInvitation.Status.PENDING:
        raise ValueError("This invitation has already been decided.")

    raw_token = secrets.token_urlsafe(32)
    invitation.token_hash = hash_token(raw_token)
    invitation.expires_at = timezone.now() + timezone.timedelta(
        days=INVITATION_LIFETIME_DAYS
    )
    invitation.status = ParentInvitation.Status.APPROVED
    invitation.approved_by = reviewer
    invitation.approved_at = timezone.now()
    invitation.reviewed_at = invitation.approved_at
    invitation.save(
        update_fields=[
            "token_hash",
            "expires_at",
            "status",
            "approved_by",
            "approved_at",
            "reviewed_at",
            "updated_at",
        ]
    )

    try:
        record_audit(
            action="update",
            old_instance=invitation,
            new_instance=invitation,
            user=reviewer,
        )
    except Exception:
        logger.exception("PARENT_INVITATION audit record failed (invitation still issued)")

    send_invitation_email(invitation, raw_token)
    return invitation, raw_token


def reject_invitation(
    invitation: ParentInvitation, *, reviewer: User, note: str = ""
) -> ParentInvitation:
    """
    Close a nomination without issuing anything.

    A nomination that was never issued is *rejected*. One the school already
    approved and emailed is *revoked* -- the link the parent holds stops
    working -- so the record says which half of the pair happened. Either way
    the child may be nominated again.
    """
    issued = invitation.status == ParentInvitation.Status.APPROVED
    invitation.status = (
        ParentInvitation.Status.REVOKED
        if issued
        else ParentInvitation.Status.REJECTED
    )
    invitation.reviewed_at = timezone.now()
    invitation.review_note = note
    invitation.save(
        update_fields=["status", "reviewed_at", "review_note", "updated_at"]
    )
    try:
        record_audit(
            action="update",
            old_instance=invitation,
            new_instance=invitation,
            user=reviewer,
        )
    except Exception:
        logger.exception("PARENT_INVITATION audit record failed (nomination still closed)")
    return invitation


@transaction.atomic
def accept_invitation(
    *,
    raw_token: str,
    password: str = "",
    existing_user: User | None = None,
) -> tuple[User, ParentStudentLink] | None:
    """
    Redeem an invitation: create or link the parent account.

    Two paths, one rule: the account must match the invited address.

    * No account for the address: ``password`` creates it (PARENT role only).
    * An account already exists: ``existing_user`` must be that account and
      already signed in. The invitation links it to the child.

    Returns the user and the link, or ``None`` when the token is unknown,
    already used or expired. Raises :class:`ExistingAccountError` when the
    address has an account but the caller did not sign in as it.
    """
    if not raw_token:
        return None

    token_hash = hash_token(raw_token)
    invitation = (
        ParentInvitation.objects.select_for_update()
        .select_related("student")
        .filter(
            models.Q(token_hash=token_hash) | models.Q(invite_token=token_hash)
        )
        .first()
    )
    if invitation is None or invitation.status not in (
        ParentInvitation.Status.PENDING,
        ParentInvitation.Status.APPROVED,
    ):
        return None
    if invitation.expires_at and invitation.expires_at <= timezone.now():
        invitation.status = ParentInvitation.Status.EXPIRED
        invitation.save(update_fields=["status", "updated_at"])
        return None

    account = User.objects.filter(email__iexact=invitation.email).first()
    if account is not None:
        if existing_user is None or existing_user.pk != account.pk:
            raise ExistingAccountError(
                "An account already exists for this address. Sign in and "
                "open the invitation link again."
            )
        if account.role != User.Role.PARENT:
            raise ValueError("That account is not a parent account.")
        user = account
        profile, _created = ParentProfile.objects.get_or_create(
            user=user,
            defaults={"relationship_to_student": invitation.relationship},
        )
        link, _created = ParentStudentLink.objects.get_or_create(
            parent=profile, student=invitation.student
        )
    else:
        if not password:
            raise ValueError("A password is required to create the account.")
        with transaction.atomic():
            first, last = _split_name(invitation.full_name)
            user = User(
                email=invitation.email,
                username="",
                first_name=first,
                last_name=last,
                role=User.Role.PARENT,
                is_active=True,
                is_verified=True,
                must_change_password=False,
            )
            user.set_password(password)
            user.save()

            profile = ParentProfile.objects.create(
                user=user,
                relationship_to_student=invitation.relationship,
            )
            link = ParentStudentLink.objects.create(
                parent=profile, student=invitation.student
            )

    invitation.status = ParentInvitation.Status.ACCEPTED
    invitation.parent_user = user
    invitation.access_scope = ACCESS_SCOPE_VIEW_ONLY
    if not invitation.invite_token:
        invitation.invite_token = invitation.token_hash
    invitation.reviewed_at = timezone.now()
    invitation.save(
        update_fields=[
            "status",
            "parent_user",
            "access_scope",
            "invite_token",
            "reviewed_at",
            "updated_at",
        ]
    )

    try:
        record_audit(action="create", instance=user)
        record_audit(
            action="update",
            old_instance=invitation,
            new_instance=invitation,
            user=user,
        )
    except Exception:
        logger.exception("PARENT_INVITATION audit record failed (account still created)")

    # In-app notification only for the student and the new parent. The parent
    # has just proved control of the invited address, so the message carries
    # no credential; it waits for the invite transaction to commit. Mailed
    # notifications are deliberately not sent, so this path needs no HTTPS
    # mail provider and cannot fail the acceptance.
    transaction.on_commit(
        lambda: _notify_linked_parent(invitation, user), robust=True
    )
    return user, link


def _notify_linked_parent(invitation, parent_user):
    """Tell the child, the new parent and the administrators the link is live."""
    from apps.notifications.events import dispatch_event

    recipients = list(
        User.objects.filter(role=User.Role.ADMIN, is_active=True)
    )
    student_user = getattr(invitation.student, "user", None)
    if student_user is not None:
        recipients.append(student_user)
    # The parent is told too: it is their first landing notification, and it
    # carries no token (the raw token existed only in the mail they received).
    recipients.append(parent_user)
    dispatch_event(
        "PARENT_LINKED",
        recipients=recipients,
        sender=None,
        title="Parent account linked",
        message=(
            f"{invitation.full_name} is now linked to "
            f"{invitation.student}."
        ),
        link="/app/dashboard",
        deduplication_key=f"parent_linked:{invitation.pk}",
    )


def invitation_url(raw_token: str) -> str:
    base = settings.AEGIS_FRONTEND_URL.rstrip("/")
    # The required parent acceptance path. `/accept-invitation` remains as a
    # legacy alias in the frontend router, so links already in inboxes work.
    return f"{base}/parent/accept-invite?token={raw_token}"


def send_invitation_email(invitation: ParentInvitation, raw_token: str) -> bool:
    """Mail the invitation link."""
    subject = f"{SCHOOL_NAME} — your parent account invitation"
    body = (
        f"Hello {invitation.full_name},\n\n"
        f"{invitation.student} has invited you to follow their academic "
        "record in AEGIS. Open the link below to set a password and see your "
        "child's record. If you already have an AEGIS account, sign in first "
        "and open the same link.\n\n"
        f"{invitation_url(raw_token)}\n\n"
        f"The link stops working in {INVITATION_LIFETIME_DAYS} days and can "
        "only be used once.\n\n"
        f"— {SCHOOL_NAME}"
    )
    try:
        send_mail(
            subject,
            body,
            settings.DEFAULT_FROM_EMAIL,
            [invitation.email],
            fail_silently=False,
        )
    except Exception:
        logger.exception("Parent invitation email could not be sent")
        return False
    return True
