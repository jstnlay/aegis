import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone
from django.db.models import Q

from .managers import UserManager
from core.models import UUIDModel, TimestampedModel


class User(AbstractUser):
    """
    Custom User model for AEGIS.

    Uses email as the primary identifier.
    Role-based access control via the 'role' field.
    """

    class Role(models.TextChoices):
        STUDENT = "student", "Student"
        PARENT = "parent", "Parent"
        FACULTY = "faculty", "Faculty"
        GUIDANCE = "guidance", "Guidance Counselor"
        ADMIN = "admin", "Administrator"

    objects = UserManager()

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    username = models.CharField(max_length=150, blank=True, default="")
    email = models.EmailField(unique=True)
    role = models.CharField(max_length=20, choices=Role.choices)
    profile_photo = models.ImageField(upload_to="profile_photos/", blank=True, null=True)
    phone_number = models.CharField(max_length=20, blank=True, null=True)
    address = models.CharField(max_length=255, blank=True, null=True)
    language_preference = models.CharField(max_length=10, blank=True, null=True)
    privacy_policy_accepted = models.BooleanField(default=False)
    privacy_policy_accepted_at = models.DateTimeField(blank=True, null=True)
    must_change_password = models.BooleanField(
        default=False,
        help_text=(
            "True until the user completes the required initial "
            "password change (provisioned temporary credentials)."
        ),
    )
    is_verified = models.BooleanField(
        default=True,
        help_text=(
            "False for an administrator-provisioned account until the person "
            "redeems the set-password link or completes access-code activation."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["first_name", "last_name", "role"]

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "user"
        verbose_name_plural = "users"
        # Every role-scoped queryset in the project filters on
        # ``role`` ("student", "faculty", ...), and the account list the
        # administrator screen reads is ordered by creation date.
        indexes = [
            models.Index(fields=["role"], name="user_role_idx"),
        ]

    def __str__(self):
        return f"{self.get_full_name()} ({self.get_role_display()})"

    @property
    def full_name(self):
        return self.get_full_name()


class StudentProfile(TimestampedModel):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="student_profile")
    student_id = models.CharField(max_length=20, unique=True, help_text="School-assigned student ID")
    grade_level = models.ForeignKey("academics.GradeLevel", on_delete=models.PROTECT, null=True, blank=True)
    section = models.ForeignKey("academics.Section", on_delete=models.PROTECT, null=True, blank=True)
    date_of_birth = models.DateField(blank=True, null=True)
    guardian_contact = models.CharField(max_length=255, blank=True, null=True)
    enrollment_date = models.DateField()
    is_active = models.BooleanField(default=True)
    #: The term this student's current record is tagged with. A student keeps
    #: one profile across terms; imports upsert by student number and set this
    #: to the selected term.
    term = models.ForeignKey(
        "academics.AcademicTerm",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="students",
    )

    class Meta:
        verbose_name = "student profile"
        verbose_name_plural = "student profiles"

    def __str__(self):
        return f"{self.user.get_full_name()} ({self.student_id})"


class ParentProfile(TimestampedModel):
    class RelationshipType(models.TextChoices):
        MOTHER = "mother", "Mother"
        FATHER = "father", "Father"
        GUARDIAN = "guardian", "Guardian"
        OTHER = "other", "Other"

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="parent_profile")
    relationship_to_student = models.CharField(max_length=20, choices=RelationshipType.choices)

    class Meta:
        verbose_name = "parent profile"
        verbose_name_plural = "parent profiles"

    def __str__(self):
        return f"{self.user.get_full_name()} ({self.get_relationship_to_student_display()})"


class ParentStudentLink(UUIDModel):
    parent = models.ForeignKey(ParentProfile, on_delete=models.CASCADE, related_name="student_links")
    student = models.ForeignKey(StudentProfile, on_delete=models.CASCADE, related_name="parent_links")
    is_primary = models.BooleanField(default=False)

    class Meta:
        unique_together = ("parent", "student")
        verbose_name = "parent-student link"
        verbose_name_plural = "parent-student links"

    def __str__(self):
        return f"{self.parent} -> {self.student}"


class FacultyProfile(TimestampedModel):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="faculty_profile")
    employee_id = models.CharField(max_length=20, unique=True, help_text="School-assigned employee ID")
    department = models.CharField(max_length=100, blank=True, null=True)
    is_adviser = models.BooleanField(default=False)
    advisory_section = models.ForeignKey(
        "academics.Section", on_delete=models.SET_NULL, null=True, blank=True, related_name="faculty_adviser"
    )

    class Meta:
        verbose_name = "faculty profile"
        verbose_name_plural = "faculty profiles"

    def __str__(self):
        return f"{self.user.get_full_name()} ({self.employee_id})"


class GuidanceProfile(TimestampedModel):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="guidance_profile")
    employee_id = models.CharField(max_length=20, unique=True, help_text="School-assigned employee ID")
    specialization = models.CharField(max_length=100, blank=True, null=True)
    license_number = models.CharField(max_length=50, blank=True, null=True)

    class Meta:
        verbose_name = "guidance profile"
        verbose_name_plural = "guidance profiles"

    def __str__(self):
        return f"{self.user.get_full_name()} ({self.employee_id})"


class AdminProfile(TimestampedModel):
    class AdminLevel(models.TextChoices):
        SUPERADMIN = "superadmin", "Super Admin"
        ADMIN = "admin", "Admin"

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="admin_profile")
    admin_level = models.CharField(max_length=20, choices=AdminLevel.choices, default=AdminLevel.ADMIN)

    class Meta:
        verbose_name = "admin profile"
        verbose_name_plural = "admin profiles"

    def __str__(self):
        return f"{self.user.get_full_name()} ({self.get_admin_level_display()})"


class ConsentRecordManager(models.Manager):
    def active(self):
        """Consents currently in force. A revoked consent stays on record."""
        return self.filter(revoked_at__isnull=True)


class ConsentRecord(TimestampedModel):
    """
    A family's permission for administrators to view a student's identifiable
    records (NFR-010, TC-ADM-17).

    NFR-010 reads *"Admins shall view student data in aggregated/anonymized
    form unless consent is given."* This is the "unless": one row saying the
    family of `student` permits identifiable viewing by administrators. Its
    absence is the default, and the default is anonymous - the grades endpoint
    withholds `student_name`/`student_id` for every student with no active row
    here.

    Two ways to grant, and the difference is provenance, not power:

    * a linked parent grants in-app (`granted_by` is that parent, `note` is
      empty), or
    * an administrator records a signed paper form received offline
      (`granted_by` is the administrator, `note` names the form on file).

    Revocation never deletes. `revoked_at`/`revoked_by` close the row so the
    history answers "who permitted what, when" after the fact - which is the
    only reason a consent table is worth having over a boolean on the profile.

    `created_at` is the grant time; no separate `granted_at` column, because
    two timestamps that can never differ are one timestamp with an alias.
    """

    student = models.ForeignKey(
        StudentProfile, on_delete=models.CASCADE, related_name="consent_records"
    )
    # PROTECT, not CASCADE: deleting a user must not silently erase the history
    # of what they permitted.
    granted_by = models.ForeignKey(
        "accounts.User", on_delete=models.PROTECT, related_name="granted_consents"
    )
    note = models.TextField(
        blank=True,
        help_text="Provenance, e.g. the signed form on file. Required when an administrator records offline consent.",
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="revoked_consents",
    )

    objects = ConsentRecordManager()

    class Meta:
        verbose_name = "consent record"
        verbose_name_plural = "consent records"
        constraints = [
            # Exactly one live consent per student. History rows (revoked) may
            # accumulate freely.
            models.UniqueConstraint(
                fields=["student"],
                condition=Q(revoked_at__isnull=True),
                name="one_active_consent_per_student",
            ),
        ]

    def __str__(self):
        state = "active" if self.revoked_at is None else "revoked"
        return f"Consent for {self.student} ({state})"

    @property
    def is_active(self):
        return self.revoked_at is None


class PasswordResetToken(TimestampedModel):
    """
    A single-use password-reset token.

    The token itself is never stored. What is stored is its SHA-256 hash, so a
    database leak does not hand out password resets: the raw value exists only
    in the email that was sent.

    One live token per account. Issuing a new one closes the previous, so an
    older link in an old inbox cannot be used after a newer request. Using a
    token closes it too.

    The row is kept after it is used rather than deleted, so the audit trail
    can answer "a reset was requested for this account, and here is when it
    was redeemed" without the audit table having to hold credentials.
    """

    user = models.ForeignKey(
        "accounts.User",
        on_delete=models.CASCADE,
        related_name="password_reset_tokens",
    )
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "password reset token"
        verbose_name_plural = "password reset tokens"
        indexes = [
            models.Index(fields=["user", "expires_at"], name="pwd_reset_user_time_idx"),
        ]

    def __str__(self):
        # Deliberately says nothing about the account or the token.
        return "Password reset token"

    @property
    def is_used(self):
        return self.used_at is not None

    @property
    def is_expired(self):
        return self.expires_at <= timezone.now()


class RegistrationRequest(TimestampedModel):
    """
    A student's request for an account.

    A request is not an account. It has no role, no permissions and no
    session: a student who registers has asked for access, and an
    administrator grants it. That separation is what keeps the role model
    intact — there is no code path from this table to a role.

    The password is hashed on submission, so a request never holds a
    plaintext password, and it is carried into the account only when an
    administrator approves.

    The email must be verified before an administrator spends time on it, so
    the request proves the applicant owns the address.

    Retained for history only: public registration was withdrawn, so no
    endpoint writes this table any more. Accounts are created by an
    administrator.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending verification"
        VERIFIED = "verified", "Verified, awaiting approval"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    email = models.EmailField()
    full_name = models.CharField(max_length=150)
    password_hash = models.CharField(max_length=128)
    student_code = models.CharField(
        max_length=20,
        blank=True,
        help_text="The student number from the school's records, if the applicant knows it.",
    )
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    verification_token_hash = models.CharField(max_length=64, unique=True)
    verification_expires_at = models.DateTimeField()
    reviewed_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_registrations",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)
    notice_version = models.CharField(
        max_length=40,
        blank=True,
        default="",
        help_text="Version of the student chatbot notice the applicant accepted.",
    )
    notice_accepted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "registration request"
        verbose_name_plural = "registration requests"
        ordering = ["-created_at"]
        constraints = [
            # One live request per address. Approved and rejected requests stay
            # on record; they just stop blocking a new one.
            models.UniqueConstraint(
                fields=["email"],
                condition=Q(status__in=["pending", "verified"]),
                name="one_live_registration_per_email",
            ),
        ]

    def __str__(self):
        return f"{self.full_name} ({self.status})"

    @property
    def is_verified(self):
        return self.status in (self.Status.VERIFIED, self.Status.APPROVED)


class RoleAccessCode(TimestampedModel):
    """
    A school-issued code that lets one person create one account.

    This is the closed alternative to public registration. The code carries
    the role and module the account will receive, so the applicant never
    chooses either; they only prove control of the email address and finish
    the account. A code is single-use by default and can be revoked by an
    administrator at any time.

    ``assigned_module`` is the landing module the account is routed to. It is
    kept separate from ``assigned_role`` because a school may run more than
    one module for the same role (for example a faculty account scoped to
    grades only); when blank, the role's default module is used.
    """

    class Module(models.TextChoices):
        STUDENT = "student", "Student"
        PARENT = "parent", "Parent"
        FACULTY = "faculty", "Faculty"
        GUIDANCE = "guidance", "Guidance"
        ADMIN = "admin", "Administration"

    code = models.CharField(max_length=64, unique=True)
    assigned_role = models.CharField(max_length=20, choices=User.Role.choices)
    assigned_module = models.CharField(
        max_length=32, choices=Module.choices, blank=True, default=""
    )
    max_uses = models.PositiveIntegerField(default=1)
    used_count = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = "role access code"
        verbose_name_plural = "role access codes"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.code} ({self.get_assigned_role_display()})"

    @property
    def is_expired(self):
        return self.expires_at is not None and self.expires_at <= timezone.now()

    @property
    def uses_left(self):
        return max(self.max_uses - self.used_count, 0)

    @property
    def is_usable(self):
        return self.is_active and not self.is_expired and self.uses_left > 0

    def save(self, *args, **kwargs):
        # A module is the role's default when the issuer does not name one.
        if not self.assigned_module:
            self.assigned_module = self.assigned_role
        super().save(*args, **kwargs)


class ActivationOTP(TimestampedModel):
    """
    A one-time code proving the applicant owns the address.

    The six-digit code is never stored. What is stored is a salted hash, so a
    database leak does not let someone finish an activation. It expires after
    ten minutes and accepts at most five wrong attempts, after which the row
    is closed and the applicant must request a new one.
    """

    MAX_ATTEMPTS = 5
    LIFETIME_MINUTES = 10

    email = models.EmailField(db_index=True)
    full_name = models.CharField(max_length=150, blank=True)
    institutional_id = models.CharField(max_length=32, blank=True)
    access_code = models.ForeignKey(
        RoleAccessCode,
        on_delete=models.PROTECT,
        related_name="activation_otps",
    )
    otp_hash = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "activation OTP"
        verbose_name_plural = "activation OTPs"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["email", "used_at"], name="otp_email_used_idx"),
        ]

    def __str__(self):
        return f"Activation code for {self.email}"

    @property
    def is_expired(self):
        return self.expires_at <= timezone.now()

    @property
    def is_used(self):
        return self.used_at is not None

    @property
    def is_locked(self):
        return self.attempts >= self.MAX_ATTEMPTS

    @property
    def is_valid(self):
        return not (self.is_used or self.is_expired or self.is_locked)


class AllowedUserRoster(TimestampedModel):
    """
    The optional master list a code activation can be checked against.

    A role access code proves the school issued an invitation; the roster is
    the second fact that the person named in it is on the school's list. It
    is optional because a deployment may issue codes directly, and it is
    matched on institutional id, not email, because the school knows its own
    student/employee number.
    """

    institutional_id = models.CharField(max_length=32, unique=True)
    full_name = models.CharField(max_length=150)
    assigned_role = models.CharField(max_length=20, choices=User.Role.choices)
    is_claimed = models.BooleanField(default=False)
    claimed_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="roster_claims",
    )
    claimed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "allowed user roster entry"
        verbose_name_plural = "allowed user roster"
        ordering = ["full_name"]

    def __str__(self):
        state = "claimed" if self.is_claimed else "available"
        return f"{self.full_name} ({self.institutional_id}, {state})"


class ParentInvitation(TimestampedModel):
    """
    A parent's invitation to have an account.

    A parent's account reveals a child's grades, attendance, guidance records
    and behavioural notes, so it is not something a stranger may ask for
    and have. The student (or an administrator) issues the invitation, and
    only the address it names can accept it.

    The token is stored only as a SHA-256 hash. ``invite_token`` therefore
    holds the hash, never the raw link value; the raw value exists only in the
    email.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved, invitation sent"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"
        EXPIRED = "expired", "Expired"
        REVOKED = "revoked", "Revoked"

    email = models.EmailField()
    full_name = models.CharField(max_length=150)
    relationship = models.CharField(
        max_length=20,
        choices=ParentProfile.RelationshipType.choices,
        default=ParentProfile.RelationshipType.OTHER,
    )
    student = models.ForeignKey(
        "accounts.StudentProfile",
        on_delete=models.CASCADE,
        related_name="parent_invitations",
    )
    nominated_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="nominated_parent_invitations",
        help_text="The student who nominated this parent, when a student did.",
    )
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    token_hash = models.CharField(max_length=64, null=True, blank=True, unique=True)
    #: Same value as ``token_hash``, exposed under the name the invitation
    #: contract uses. It is a hash, never the raw token.
    invite_token = models.CharField(max_length=64, null=True, blank=True, unique=True)
    parent_user = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="accepted_parent_invitations",
        help_text="The account created or linked when the invitation was accepted.",
    )
    access_scope = models.CharField(
        max_length=20,
        default="view_only",
        help_text="What the parent may do after acceptance. Only view-only is issued.",
    )
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_parent_invitations",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)

    class Meta:
        verbose_name = "parent invitation"
        verbose_name_plural = "parent invitations"
        ordering = ["-created_at"]
        constraints = [
            # One live invitation per address for the same child. An accepted
            # or rejected invitation stays on record and stops blocking.
            models.UniqueConstraint(
                fields=["email", "student"],
                condition=Q(status__in=["pending", "approved"]),
                name="one_live_parent_invitation_per_child",
            ),
        ]

    def __str__(self):
        return f"{self.full_name} for {self.student} ({self.status})"
