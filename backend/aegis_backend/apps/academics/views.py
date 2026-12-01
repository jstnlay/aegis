"""
Academics ViewSets.

Provides scoped querysets per role and enforces both role-level
and data-scope permissions as required by Phase 2 authorization rules.
"""

import logging

from django.db import transaction
from django.utils import timezone
from rest_framework import generics, viewsets, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from core.permissions import (
    IsAdminUser,
    IsAdminOrReadOnly,
    IsFacultyOrAdminUser,
    IsFacultyOwnerOfGrade,
    IsFacultyUser,
    IsFacultyOwnerOfAssignment,
    IsStudentUser,
    IsParentUser,
    IsParentOfStudent,
    IsStudentOwnData,
)

from .models import (
    AcademicTerm,
    AcademicYear,
    Enrollment,
    Grade,
    GradeLevel,
    GradingPeriod,
    Schedule,
    Section,
    Subject,
    SubjectAssignment,
)
from .serializers import (
    AcademicTermSerializer,
    AcademicYearSerializer,
    EnrollmentSerializer,
    GradeEncodeSerializer,
    GradeSerializer,
    GradeLevelSerializer,
    GradingPeriodSerializer,
    ScheduleSerializer,
    SectionSerializer,
    StudentProfileCreateSerializer,
    StudentProfileManageSerializer,
    SubjectAssignmentSerializer,
    SubjectSerializer,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_faculty_profile(user):
    """Return the FacultyProfile for the given user, or None."""
    try:
        return user.faculty_profile
    except Exception:
        return None


def _get_student_profile(user):
    """Return the StudentProfile for the given user, or None."""
    try:
        return user.student_profile
    except Exception:
        return None


def _get_parent_profile(user):
    """Return the ParentProfile for the given user, or None."""
    try:
        return user.parent_profile
    except Exception:
        return False
    except Exception:
        return None


def _get_linked_student_ids(user):
    """Return a set of StudentProfile IDs linked to this parent."""
    from apps.accounts.models import ParentStudentLink

    try:
        parent_profile = user.parent_profile
    except Exception:
        return set()
    return set(
        ParentStudentLink.objects.filter(parent=parent_profile).values_list(
            "student_id", flat=True
        )
    )


# ---------------------------------------------------------------------------
# AcademicYear ViewSet
# ---------------------------------------------------------------------------


class AcademicTermViewSet(viewsets.ModelViewSet):
    """
    Global term management.

    - Admin: full CRUD and `activate`.
    - Everyone else: read-only, so every dashboard can populate its term
      filter without being able to change the active term.
    """

    queryset = AcademicTerm.objects.all()
    serializer_class = AcademicTermSerializer
    permission_classes = [IsAdminOrReadOnly]

    def perform_create(self, serializer):
        # The first term is active by default: a fresh deployment must not
        # have an active-term filter with nothing to select.
        make_active = not AcademicTerm.objects.filter(is_active=True).exists()
        serializer.save(is_active=make_active or serializer.validated_data.get("is_active", False))

    @action(
        detail=True,
        methods=["post"],
        permission_classes=[IsAdminUser],
        url_path="activate",
    )
    def activate(self, request, pk=None):
        term = self.get_object()
        term.is_active = True
        term.save(update_fields=["is_active", "updated_at"])
        return Response(AcademicTermSerializer(term).data)


class AcademicYearViewSet(viewsets.ModelViewSet):
    """
    CRUD for AcademicYears.

    - Admin: full CRUD
    - Faculty/Guidance/Student/Parent: read-only (list/retrieve)
    """

    queryset = AcademicYear.objects.all()
    serializer_class = AcademicYearSerializer
    permission_classes = [IsAdminOrReadOnly]


# ---------------------------------------------------------------------------
# GradeLevel ViewSet
# ---------------------------------------------------------------------------


class GradeLevelViewSet(viewsets.ModelViewSet):
    """
    CRUD for GradeLevels.

    - Admin: full CRUD
    - Faculty/Guidance: read-only
    - Student/Parent: read-only
    """

    queryset = GradeLevel.objects.all()
    serializer_class = GradeLevelSerializer
    permission_classes = [IsAdminOrReadOnly]


# ---------------------------------------------------------------------------
# Section ViewSet
# ---------------------------------------------------------------------------


class SectionViewSet(viewsets.ModelViewSet):
    """
    CRUD for Sections.

    - Admin: full CRUD, sees all
    - Faculty: read-only, sees sections they advise or teach
    - Guidance: read-only, sees all sections
    - Student: read-only, sees own section only
    - Parent: read-only, sees linked children's sections
    """

    serializer_class = SectionSerializer
    permission_classes = [IsAdminOrReadOnly]

    def get_queryset(self):
        user = self.request.user
        qs = Section.objects.select_related("grade_level", "adviser__user", "academic_year").all()

        if user.role == "admin":
            return qs
        if user.role == "guidance":
            return qs
        if user.role == "faculty":
            fp = _get_faculty_profile(user)
            if fp is None:
                return Section.objects.none()
            return qs.filter(
                models_Q_or_faculty_sections(fp)
            ).distinct()
        if user.role == "student":
            sp = _get_student_profile(user)
            if sp is None:
                return Section.objects.none()
            return qs.filter(pk=sp.section_id) if sp.section_id else Section.objects.none()
        if user.role == "parent":
            student_ids = _get_linked_student_ids(user)
            if not student_ids:
                return Section.objects.none()
            from apps.accounts.models import StudentProfile
            section_ids = StudentProfile.objects.filter(
                pk__in=student_ids
            ).values_list("section_id", flat=True)
            return qs.filter(pk__in=section_ids).distinct()
        return Section.objects.none()

    def perform_create(self, serializer):
        section = serializer.save()
        self._notify_adviser(section, previous_adviser_id=None)

    def perform_update(self, serializer):
        previous_adviser_id = serializer.instance.adviser_id
        section = serializer.save()
        self._notify_adviser(section, previous_adviser_id=previous_adviser_id)

    def _notify_adviser(self, section, *, previous_adviser_id):
        """Tell a newly assigned adviser, once, without self-notification."""
        adviser = section.adviser
        if adviser is None or adviser.pk == previous_adviser_id:
            return
        if adviser.user_id == self.request.user.pk:
            return
        from apps.notifications.events import dispatch_event

        dispatch_event(
            "ADVISER_ASSIGNED",
            recipients=[adviser.user],
            sender=self.request.user,
            title=f"Advisory class assigned: {section.name}",
            message=(
                f"You are now the adviser of {section.name} "
                f"({section.grade_level.name})."
            ),
            link="/app/faculty/advisory",
            deduplication_key=f"adviser_assigned:{section.pk}:{adviser.pk}",
        )


def models_Q_or_faculty_sections(faculty_profile):
    """Build a Q object for sections a faculty is associated with."""
    from django.db.models import Q

    q = Q(adviser=faculty_profile)
    q |= Q(subject_assignments__faculty=faculty_profile)
    return q


# ---------------------------------------------------------------------------
# Subject ViewSet
# ---------------------------------------------------------------------------


class SubjectViewSet(viewsets.ModelViewSet):
    """
    CRUD for Subjects.

    - Admin: full CRUD
    - Faculty/Guidance: read-only
    - Student/Parent: read-only
    """

    queryset = Subject.objects.select_related("grade_level").all()
    serializer_class = SubjectSerializer
    permission_classes = [IsAdminOrReadOnly]


# ---------------------------------------------------------------------------
# SubjectAssignment ViewSet
# ---------------------------------------------------------------------------


class SubjectAssignmentViewSet(viewsets.ModelViewSet):
    """
    CRUD for SubjectAssignments.

    - Admin: full CRUD, sees all
    - Faculty: read-only, sees only own assignments
    - Guidance: read-only, sees all
    - Student/Parent: read-only, sees assignments for enrolled sections
    """

    serializer_class = SubjectAssignmentSerializer
    permission_classes = [IsAdminOrReadOnly]

    def get_queryset(self):
        user = self.request.user
        qs = SubjectAssignment.objects.select_related(
            "subject", "faculty__user", "section", "academic_year"
        ).all()

        if user.role == "admin":
            return qs
        if user.role == "guidance":
            return qs
        if user.role == "faculty":
            fp = _get_faculty_profile(user)
            if fp is None:
                return SubjectAssignment.objects.none()
            return qs.filter(faculty=fp)
        if user.role == "student":
            sp = _get_student_profile(user)
            if sp is None or sp.section_id is None:
                return SubjectAssignment.objects.none()
            return qs.filter(section_id=sp.section_id)
        if user.role == "parent":
            student_ids = _get_linked_student_ids(user)
            if not student_ids:
                return SubjectAssignment.objects.none()
            from apps.accounts.models import StudentProfile
            section_ids = StudentProfile.objects.filter(
                pk__in=student_ids
            ).values_list("section_id", flat=True)
            return qs.filter(section_id__in=section_ids).distinct()
        return SubjectAssignment.objects.none()


# ---------------------------------------------------------------------------
# Schedule ViewSet
# ---------------------------------------------------------------------------


class ScheduleViewSet(viewsets.ModelViewSet):
    """
    CRUD for Schedules.

    - Admin: full CRUD, sees all
    - Faculty: read-only, sees schedules for own assignments
    - Guidance: read-only, sees all
    - Student: read-only, sees schedules for own section
    - Parent: read-only, sees linked children's section schedules
    """

    serializer_class = ScheduleSerializer
    permission_classes = [IsAdminOrReadOnly]

    def get_queryset(self):
        user = self.request.user
        qs = Schedule.objects.select_related(
            "subject_assignment__subject",
            "subject_assignment__faculty__user",
            "subject_assignment__section",
            "subject_assignment__academic_year",
        ).all()

        if user.role == "admin":
            return qs
        if user.role == "guidance":
            return qs
        if user.role == "faculty":
            fp = _get_faculty_profile(user)
            if fp is None:
                return Schedule.objects.none()
            return qs.filter(subject_assignment__faculty=fp)
        if user.role == "student":
            sp = _get_student_profile(user)
            if sp is None or sp.section_id is None:
                return Schedule.objects.none()
            return qs.filter(subject_assignment__section_id=sp.section_id)
        if user.role == "parent":
            student_ids = _get_linked_student_ids(user)
            if not student_ids:
                return Schedule.objects.none()
            from apps.accounts.models import StudentProfile
            section_ids = StudentProfile.objects.filter(
                pk__in=student_ids
            ).values_list("section_id", flat=True)
            return qs.filter(
                subject_assignment__section_id__in=section_ids
            ).distinct()
        return Schedule.objects.none()


# ---------------------------------------------------------------------------
# GradingPeriod ViewSet
# ---------------------------------------------------------------------------


class GradingPeriodViewSet(viewsets.ModelViewSet):
    """
    CRUD for GradingPeriods.

    - Admin: full CRUD
    - Faculty/Guidance: read-only
    - Student/Parent: read-only
    """

    queryset = GradingPeriod.objects.select_related("academic_year").all()
    serializer_class = GradingPeriodSerializer
    permission_classes = [IsAdminOrReadOnly]


# ---------------------------------------------------------------------------
# Enrollment ViewSet
# ---------------------------------------------------------------------------


class EnrollmentViewSet(viewsets.ModelViewSet):
    """
    CRUD for Enrollments.

    - Admin: full CRUD, sees all
    - Faculty: read-only, sees enrollments for advisory/assigned sections
    - Guidance: read-only, sees all
    - Student: read-only, sees own enrollments
    - Parent: read-only, sees linked children's enrollments
    """

    serializer_class = EnrollmentSerializer
    permission_classes = [IsAdminOrReadOnly]

    def get_queryset(self):
        user = self.request.user
        qs = Enrollment.objects.select_related(
            "student__user", "section", "section__grade_level", "academic_year"
        ).all()

        surname_order = self.request.query_params.get("surname_order")
        if surname_order in ("asc", "desc"):
            from django.db.models.functions import Lower

            surname = Lower("student__user__last_name")
            qs = qs.order_by(
                surname.desc() if surname_order == "desc" else surname.asc(),
                Lower("student__user__first_name"),
                "student__student_id",
                "pk",
            )

        if user.role == "admin":
            return qs
        if user.role == "guidance":
            return qs
        if user.role == "faculty":
            fp = _get_faculty_profile(user)
            if fp is None:
                return Enrollment.objects.none()
            return qs.filter(
                models_Q_or_enrollment_sections(fp)
            ).distinct()
        if user.role == "student":
            sp = _get_student_profile(user)
            if sp is None:
                return Enrollment.objects.none()
            return qs.filter(student=sp)
        if user.role == "parent":
            student_ids = _get_linked_student_ids(user)
            if not student_ids:
                return Enrollment.objects.none()
            return qs.filter(student_id__in=student_ids)
        return Enrollment.objects.none()


def models_Q_or_enrollment_sections(faculty_profile):
    """Build a Q for enrollments visible to a faculty member."""
    from django.db.models import Q

    q = Q(section__adviser=faculty_profile)
    q |= Q(section__subject_assignments__faculty=faculty_profile)
    return q


def models_Q_or_advisory_student_profiles(faculty_profile):
    """
    Build a Q for the student profiles a faculty member may manage.

    Same scope as the roster: a student is in scope when they have an
    enrollment in a section the faculty advises or teaches.
    """
    from django.db.models import Q

    return (
        Q(enrollments__section__adviser=faculty_profile)
        | Q(enrollments__section__subject_assignments__faculty=faculty_profile)
    )


# ---------------------------------------------------------------------------
# Student profile management (FR-007)
# ---------------------------------------------------------------------------


class StudentProfileManageView(generics.RetrieveUpdateAPIView):
    """
    Retrieve / update an advisory student's profile (FR-007, TC-FAC-03/04).

    - GET   /api/v1/academics/student-profiles/{id}/ — the profile to fill
    - PATCH /api/v1/academics/student-profiles/{id}/ — save it

    Admin sees every profile; faculty sees only students enrolled in the
    sections they advise or teach. Every other role is outside this surface
    entirely, so an out-of-scope or unknown profile answers 404 rather than
    confirming that the record exists (TC-FAC-12's resource-hiding rule).
    """

    serializer_class = StudentProfileManageSerializer
    permission_classes = [IsFacultyOrAdminUser]

    def get_queryset(self):
        from apps.accounts.models import StudentProfile

        user = self.request.user
        qs = StudentProfile.objects.select_related("user", "grade_level", "section")

        if user.role == "admin":
            return qs
        if user.role == "faculty":
            fp = _get_faculty_profile(user)
            if fp is None:
                return StudentProfile.objects.none()
            return qs.filter(
                models_Q_or_advisory_student_profiles(fp)
            ).distinct()
        return StudentProfile.objects.none()


class StudentProfileCreateView(generics.CreateAPIView):
    """
    Create a student in a section (FR-007 / TC-FAC-03).

    The account, the profile, and the enrollment are one record for a student:
    a profile with no user cannot sign in, and a profile with no enrollment is
    not in any class. They are written in one transaction so a partial create
    cannot leave a student who is neither.

    A faculty member may add a student to a section they advise or teach. An
    administrator may add one to any section, because the administrator
    creates the school's accounts and is not attached to a class. That is the
    only difference: the scope check is filled with the caller's sections for
    faculty, and with every section (``None``) for an administrator.
    """

    serializer_class = StudentProfileCreateSerializer
    permission_classes = [IsFacultyOrAdminUser]

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if self.request.user.role == "admin":
            context["allowed_section_ids"] = None
            return context
        fp = _get_faculty_profile(self.request.user)
        if fp is None:
            context["allowed_section_ids"] = set()
        else:
            context["allowed_section_ids"] = set(
                Section.objects.filter(
                    models_Q_or_faculty_sections(fp)
                ).values_list("id", flat=True)
            )
        return context

    def create(self, request, *args, **kwargs):
        from apps.accounts.models import StudentProfile, User
        from apps.accounts.password_reset import (
            SET_PASSWORD_LINK_MINUTES,
            issue_reset_token,
            send_set_password_email,
        )
        from apps.audit.services import record_audit

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        with transaction.atomic():
            user = User(
                email=data["email"],
                username="",
                first_name=data["first_name"],
                last_name=data["last_name"],
                role=User.Role.STUDENT,
                is_active=True,
                must_change_password=True,
            )
            user.set_unusable_password()
            user.save()

            profile = StudentProfile.objects.create(
                user=user,
                student_id=data["student_id"],
                grade_level=data["grade_level"],
                section=data["section"],
                guardian_contact=data["guardian_contact"],
                date_of_birth=data["date_of_birth"],
                enrollment_date=timezone.localdate(),
                is_active=True,
            )
            Enrollment.objects.create(
                student=profile,
                section=data["section"],
                academic_year=data["section"].academic_year,
                date_enrolled=timezone.localdate(),
                is_active=True,
            )

        try:
            record_audit(action="create", instance=user, user=request.user)
        except Exception:
            logger.exception("STUDENT_CREATED audit record failed")

        try:
            raw_token, _record = issue_reset_token(
                user, lifetime_minutes=SET_PASSWORD_LINK_MINUTES
            )
            send_set_password_email(user, raw_token)
        except Exception:
            # The account exists; the student can still use "Forgot password".
            logger.exception("Set-password email failed for a new student")

        return Response(
            StudentProfileManageSerializer(profile).data,
            status=status.HTTP_201_CREATED,
        )


# ---------------------------------------------------------------------------
# Grade ViewSet
# ---------------------------------------------------------------------------


class GradeViewSet(viewsets.ModelViewSet):
    """
    CRUD + custom actions for Grades.

    - Admin: full CRUD, sees all
    - Faculty: create/update own grades; sees grades for own subject assignments
    - Guidance: read-only, sees all
    - Student: read-only, sees own grades only
    - Parent: read-only, sees linked children's grades only

    Custom actions:
    - POST /grades/encode/ — Faculty encodes a single grade
    - POST /grades/batch-import/ — Faculty batch-imports grades
    - POST /grades/{id}/finalize/ — Admin publishes a grade
    """

    serializer_class = GradeSerializer

    def get_serializer_context(self):
        """
        NFR-010 (TC-ADM-17): administrators read identity only with consent.

        The context carries the decision, not the data: `anonymize_students`
        is set only for the admin role, and `consented_student_ids` is the
        single query that resolves which students have an active
        `ConsentRecord`. The serializer withholds `student`/`student_name`/
        `student_id` for everyone else. One extra query per request against a
        table with at most one live row per student - cheaper than a per-row
        lookup, and computed once however many grades the page holds.
        """
        context = super().get_serializer_context()
        if getattr(self.request.user, "role", None) == "admin" and self.action in (
            "list",
            "retrieve",
        ):
            from apps.accounts.models import ConsentRecord

            context["anonymize_students"] = True
            context["consented_student_ids"] = set(
                ConsentRecord.objects.active().values_list(
                    "student_id", flat=True
                )
            )
        return context

    def get_permissions(self):
        if self.action in ("encode", "batch_import"):
            return [IsFacultyUser()]
        if self.action in ("update", "partial_update"):
            # FR-011 / TC-FAC-11: an encoder may revise their own grade.
            # TC-FAC-12: another faculty's grade is refused by the object
            # check, which requires the unscoped queryset below.
            return [IsFacultyOwnerOfGrade()]
        if self.action in ("finalize", "reopen", "publish"):
            return [IsAdminUser()]
        return [IsAdminOrReadOnly()]

    def get_queryset(self):
        user = self.request.user
        qs = Grade.objects.select_related(
            "student__user",
            "subject_assignment__subject",
            "subject_assignment__section",
            "subject_assignment__faculty__user",
            "grading_period",
            "encoded_by__user",
        ).all()

        # Query-parameter filtering (A6)
        student_id = self.request.query_params.get("student")
        subject_assignment_id = self.request.query_params.get("subject_assignment")
        grading_period_id = self.request.query_params.get("grading_period")
        grade_status = self.request.query_params.get("status")

        if student_id:
            qs = qs.filter(student_id=student_id)
        if subject_assignment_id:
            qs = qs.filter(subject_assignment_id=subject_assignment_id)
        if grading_period_id:
            qs = qs.filter(grading_period_id=grading_period_id)
        if grade_status:
            qs = qs.filter(status=grade_status)

        # An update is authorized per object, not by queryset, so the
        # unscoped rows must be reachable here for the object check to
        # answer at all (`IsFacultyOwnerOfGrade` denies the out-of-scope one).
        if self.action in ("update", "partial_update"):
            return qs

        if user.role == "admin":
            return qs
        if user.role == "guidance":
            return qs
        if user.role == "faculty":
            from django.db.models import Q

            fp = _get_faculty_profile(user)
            if fp is None:
                return Grade.objects.none()
            # A subject teacher sees grades they encoded; an adviser also sees
            # every subject grade of the students in their advisory section.
            return qs.filter(
                Q(subject_assignment__faculty=fp)
                | Q(student__section__adviser=fp)
            ).distinct()
        if user.role == "student":
            sp = _get_student_profile(user)
            if sp is None:
                return Grade.objects.none()
            return qs.filter(student=sp)
        if user.role == "parent":
            student_ids = _get_linked_student_ids(user)
            if not student_ids:
                return Grade.objects.none()
            return qs.filter(student_id__in=student_ids)
        return Grade.objects.none()

    def perform_create(self, serializer):
        fp = _get_faculty_profile(self.request.user)
        serializer.save(encoded_by=fp)

    def perform_update(self, serializer):
        """
        FR-011: faculty revise a grade's content, not its lifecycle.

        `status` (draft → submitted → finalized) is a workflow a faculty
        member does not own: finalizing is `POST /grades/{id}/finalize/`,
        an administrator action, and `encoded_by` never changes after the
        fact. Both stay writable for admin, whose edits go through the same
        serializer.
        """
        if self.request.user.role == "faculty":
            disputed = [
                field
                for field in ("status", "encoded_by")
                if field in serializer.validated_data
            ]
            if disputed:
                raise PermissionDenied(
                    "Changing "
                    + ", ".join(disputed)
                    + " is an administrator operation."
                )
            # `POST /grades/{id}/finalize/` is admin-only, so a finalized grade
            # is published: an encoder revising it after publication would
            # silently change a number students and parents already read.
            if serializer.instance.status == Grade.StatusChoices.FINALIZED:
                raise PermissionDenied(
                    "A finalized grade can no longer be changed."
                )
        serializer.save()

    @action(detail=False, methods=["post"], url_path="encode")
    def encode(self, request):
        """
        POST /grades/encode/
        Faculty encodes a single grade. Creates a new draft Grade, or updates
        the existing draft/submitted grade for the same student, subject
        assignment and grading period. A finalized grade is locked.
        """
        serializer = GradeEncodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data
        fp = _get_faculty_profile(request.user)
        if fp is None:
            return Response(
                {"detail": "No faculty profile found."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Validate the subject assignment belongs to this faculty
        try:
            sa = SubjectAssignment.objects.get(pk=data["subject_assignment"])
        except SubjectAssignment.DoesNotExist:
            return Response(
                {"detail": "Subject assignment not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        if sa.faculty_id != fp.id:
            return Response(
                {"detail": "You are not assigned to this subject assignment."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Validate the grading period exists
        try:
            gp = GradingPeriod.objects.get(pk=data["grading_period"])
        except GradingPeriod.DoesNotExist:
            return Response(
                {"detail": "Grading period not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        # Validate the student exists
        from apps.accounts.models import StudentProfile
        try:
            student = StudentProfile.objects.get(pk=data["student"])
        except StudentProfile.DoesNotExist:
            return Response(
                {"detail": "Student not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        # SEC-013: Grading period must belong to same academic year
        if gp.academic_year_id != sa.academic_year_id:
            return Response(
                {"detail": "Grading period does not belong to the same academic year as the subject assignment."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # SEC-013: Student must have valid enrollment for this section/academic year
        if not Enrollment.objects.filter(
            student=student,
            section=sa.section,
            academic_year=sa.academic_year,
            is_active=True,
        ).exists():
            return Response(
                {"detail": "Student is not enrolled in the section for this subject assignment's academic year."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Re-encoding the same key updates in place, matching GradeImporter.
        # A finalized grade is a signed record and stays locked.
        grade = Grade.objects.filter(
            student=student,
            subject_assignment=sa,
            grading_period=gp,
        ).first()
        if grade is not None and grade.status == Grade.StatusChoices.FINALIZED:
            return Response(
                {"detail": "This grade is finalized and can no longer be changed."},
                status=status.HTTP_409_CONFLICT,
            )
        if grade is None:
            created = True
            grade = Grade(
                student=student,
                subject_assignment=sa,
                grading_period=gp,
            )
        else:
            created = False
        grade.score = data.get("score")
        grade.letter_grade = data.get("letter_grade")
        grade.remarks = data.get("remarks")
        grade.encoded_by = fp
        grade.status = Grade.StatusChoices.DRAFT
        grade.save()

        output = GradeSerializer(grade, context={"request": request})
        if created:
            return Response(output.data, status=status.HTTP_201_CREATED)
        return Response(output.data)

    @action(detail=True, methods=["post"], url_path="finalize")
    @transaction.atomic
    def finalize(self, request, pk=None):
        """
        POST /grades/{id}/finalize/
        Admin finalizes a grade. Changes status from submitted to finalized.

        The status change and the notifications that announce it are one
        transaction. Two things go wrong without it:

        - The read-then-write was a race. Two administrators finalizing the
          same grade at the same time both read "submitted", both wrote
          "finalized", and both dispatched a notification set. The row is
          locked for the read now, so the second caller sees the finalized
          row and is told the grade is no longer finalizable.
        - A failure in the notification dispatch left the grade published
          and the family never told. Inside the transaction the rollback
          takes the status change with it, so the grade stays submitted and
          the admin can try again.
        """
        grade = self.get_object()
        locked = Grade.objects.select_for_update().get(pk=grade.pk)
        if locked.status != Grade.StatusChoices.SUBMITTED:
            return Response(
                {"detail": "Only submitted grades can be finalized."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        locked.status = Grade.StatusChoices.FINALIZED
        locked.save(update_fields=["status", "updated_at"])
        grade = locked

        # GRADE_POSTED notification (EVT-01)
        from apps.notifications.events import dispatch_event
        from apps.accounts.models import ParentStudentLink

        student_user = grade.student.user
        parent_links = ParentStudentLink.objects.filter(
            student=grade.student
        ).select_related("parent__user")
        recipients = [student_user] + [pl.parent.user for pl in parent_links]

        dispatch_event(
            "GRADE_POSTED",
            recipients=recipients,
            sender=None,
            title="Grade Posted",
            message=f"Your grade for {grade.subject_assignment.subject.name} has been finalized.",
            link=f"/academics/grades/{grade.id}",
        )

        # One published grade changes one learner's inputs, so only that
        # learner is rescored. Failures are logged, never raised: publishing
        # the grade must not depend on the risk engine.
        from ai_engine.risk_computation import safe_recompute_for_grade

        safe_recompute_for_grade(grade)

        output = GradeSerializer(grade, context={"request": request})
        return Response(output.data)

    @action(
        detail=False,
        methods=["post"],
        permission_classes=[IsAdminUser],
        url_path="reopen",
    )
    @transaction.atomic
    def reopen(self, request):
        """
        POST /grades/reopen/ — return finalized grades to draft.

        ``finalize`` had no inverse: an import that had already been published
        said "Reopen it before importing a change" and there was nothing to
        click, so the only way back was a shell on the host. The list filters
        scope the correction (``?term=...``, ``?grading_period=...``, ...), so
        an administrator reopens the term they are fixing, not the whole
        school. Reopening is silent by design: the rows leave the student and
        parent dashboards until they are finalized again.
        """
        qs = self.get_queryset().filter(status=Grade.StatusChoices.FINALIZED)
        term_id = request.query_params.get("term")
        if term_id:
            qs = qs.filter(term_id=term_id)
        reopened = qs.update(
            status=Grade.StatusChoices.DRAFT, updated_at=timezone.now()
        )
        return Response({"reopened": reopened})

    @action(
        detail=False,
        methods=["post"],
        permission_classes=[IsAdminUser],
        url_path="publish",
    )
    @transaction.atomic
    def publish(self, request):
        """
        POST /grades/publish/ — finalize every draft or submitted grade.

        The bulk half of ``finalize``, for a school that just imported its
        term. It mirrors ``provision_client_access --finalize-grades``: the
        status change only, with no GRADE_POSTED notifications, so a row a
        family must be told about still goes through the single-row action.
        The list filters scope it (``?term=...``); without one every
        unpublished grade is finalized.
        """
        base = self.get_queryset()
        term_id = request.query_params.get("term")
        if term_id:
            base = base.filter(term_id=term_id)
        published = (
            base.exclude(status=Grade.StatusChoices.FINALIZED).update(
                status=Grade.StatusChoices.FINALIZED, updated_at=timezone.now()
            )
        )
        # The terms that now hold published grades, read back from the same
        # scope. Taking them from the rows about to change would miss the case
        # where everything was already published and the admin only wants the
        # risk scores refreshed.
        term_ids = set(
            base.filter(
                status=Grade.StatusChoices.FINALIZED, score__isnull=False
            ).values_list("term_id", flat=True)
        )
        # Risk scores are derived from published grades. A deployment with no
        # shell had no way to refresh them, so the distribution stayed empty
        # however complete the import was. The recompute runs on a worker
        # thread: three terms of learners is longer than a request may stay open.
        from ai_engine.risk_computation import schedule_recompute_for_terms

        schedule_recompute_for_terms(term_ids)
        return Response({"published": published})

    @action(detail=False, methods=["post"], url_path="batch-import")
    def batch_import(self, request):
        """
        POST /academics/grades/batch-import/

        Convenience alias for ``POST /data-import/jobs/`` pinned to
        ``import_type="grades"``. The grades import pipeline already exists in
        the data_import app; this route only forces the import type so a caller
        cannot post a students file to a grades endpoint. Role authority,
        throttling, parsing, row processing and auditing are all still enforced
        by the data_import app.
        """
        raw = request._request
        raw.POST = raw.POST.copy()
        raw.POST["import_type"] = "grades"

        from apps.data_import.views import ImportJobViewSet

        return ImportJobViewSet.as_view({"post": "create"})(raw)
