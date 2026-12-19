"""
Guidance ViewSets.

Provides scoped querysets per role and enforces both role-level
and data-scope permissions for guidance records.

BehavioralNote: Faculty creates (immutable); Guidance/Student/Parent read.
ConsultationRecord: Guidance CRUD; Student/Parent read.
RiskAlert: Guidance CRUD with status transitions; scoped read.
Intervention: Guidance CRUD with nested steps and notes.
GuidanceReportView: JSON report for a specific student.
"""

from uuid import UUID

from django.db.models import Count
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.access import record_object_access

from core.permissions import (
    IsFacultyUser,
    IsGuidanceUser,
)

from .models import (
    BehavioralNote,
    ConsultationRecord,
    Intervention,
    InterventionStep,
    ProgressNote,
    RiskAlert,
)
from .intervention_strategies import intervention_recommendations
from .student_directory import student_directory
from .serializers import (
    BehavioralNoteSerializer,
    ConsultationRecordSerializer,
    GuidanceReportSerializer,
    InterventionSerializer,
    InterventionStepSerializer,
    ProgressNoteSerializer,
    RiskAlertSerializer,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_faculty_profile(user):
    """Return the FacultyProfile for the given user, or None."""
    try:
        return user.faculty_profile
    except Exception:
        return None


def _get_guidance_profile(user):
    """Return the GuidanceProfile for the given user, or None."""
    try:
        return user.guidance_profile
    except Exception:
        return None


def _get_student_profile(user):
    """Return the StudentProfile for the given user, or None."""
    try:
        return user.student_profile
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


def _get_all_guidance_users():
    """Return all User objects with role='guidance'."""
    from django.contrib.auth import get_user_model

    User = get_user_model()
    return list(User.objects.filter(role="guidance"))


def _get_linked_parent_users(student_profile):
    """Return User objects of parents linked to this student."""
    from apps.accounts.models import ParentStudentLink

    links = ParentStudentLink.objects.filter(
        student=student_profile
    ).select_related("parent__user")
    return [link.parent.user for link in links]


def _faculty_section_ids(faculty_profile):
    """Return the set of Section IDs that a faculty member has access to."""
    from apps.academics.models import AcademicYear, Section, SubjectAssignment

    current_ay = AcademicYear.objects.filter(is_current=True).first()
    if current_ay is None:
        return set()

    section_ids = set()

    # Sections where this faculty is the adviser
    section_ids.update(
        Section.objects.filter(
            adviser=faculty_profile, academic_year=current_ay
        ).values_list("id", flat=True)
    )

    # Sections where this faculty has a subject assignment
    section_ids.update(
        SubjectAssignment.objects.filter(
            faculty=faculty_profile, academic_year=current_ay
        ).values_list("section_id", flat=True)
    )

    return section_ids


# ---------------------------------------------------------------------------
# BehavioralNote ViewSet
# ---------------------------------------------------------------------------


class BehavioralNoteViewSet(viewsets.ModelViewSet):
    """
    BehavioralNote endpoints.

    - Faculty: create within their scope (own sections). Immutable after creation.
    - Guidance: read all notes.
    - Student: read own notes only.
    - Parent: read linked children's notes only.

    No PUT/PATCH/DELETE — BehavioralNote is immutable after creation.

    Sensitive read: ``retrieve`` emits one PH10.8 ACCESS audit event per
    successful authorized retrieval (behavioral narrative content).
    """

    serializer_class = BehavioralNoteSerializer
    http_method_names = ["get", "post", "head", "options"]

    def get_permissions(self):
        if self.action == "create":
            return [IsFacultyUser()]
        from rest_framework.permissions import IsAuthenticated

        return [IsAuthenticated()]

    def get_queryset(self):
        user = self.request.user
        qs = BehavioralNote.objects.select_related(
            "student__user",
            "recorded_by__user",
        ).all()

        if user.role == "guidance":
            return qs
        if user.role == "faculty":
            fp = _get_faculty_profile(user)
            if fp is None:
                return BehavioralNote.objects.none()
            section_ids = _faculty_section_ids(fp)
            if not section_ids:
                return BehavioralNote.objects.none()
            from django.db.models import Subquery
            from apps.academics.models import Enrollment

            enrolled_student_ids = Enrollment.objects.filter(
                section_id__in=section_ids,
                academic_year__is_current=True,
                is_active=True,
            ).values_list("student_id", flat=True)
            return qs.filter(student_id__in=Subquery(enrolled_student_ids))
        if user.role == "student":
            sp = _get_student_profile(user)
            if sp is None:
                return BehavioralNote.objects.none()
            return qs.filter(student=sp)
        if user.role == "parent":
            student_ids = _get_linked_student_ids(user)
            if not student_ids:
                return BehavioralNote.objects.none()
            return qs.filter(student_id__in=student_ids)
        return BehavioralNote.objects.none()

    def retrieve(self, request, *args, **kwargs):
        """Authorized sensitive read — emits one ACCESS audit event."""
        instance = self.get_object()
        record_object_access(instance)
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    def create(self, request, *args, **kwargs):
        """Create a behavioral note. Faculty only."""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data
        fp = _get_faculty_profile(request.user)
        if fp is None:
            return Response(
                {"detail": "No faculty profile found."},
                status=status.HTTP_403_FORBIDDEN,
            )

        student = data["student"]

        # Validate student enrollment in a section
        from apps.academics.models import AcademicYear, Enrollment

        current_ay = AcademicYear.objects.filter(is_current=True).first()
        if current_ay is None:
            return Response(
                {"detail": "No current academic year configured."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        enrollment = Enrollment.objects.filter(
            student=student,
            academic_year=current_ay,
            is_active=True,
        ).first()
        if enrollment is None:
            return Response(
                {"detail": "Student is not actively enrolled in any section."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        section = enrollment.section

        # Validate faculty has access to this section
        from apps.academics.models import SubjectAssignment

        faculty_has_section_access = (
            section.adviser_id == fp.id
            or SubjectAssignment.objects.filter(
                faculty=fp, section=section, academic_year=current_ay
            ).exists()
        )
        if not faculty_has_section_access:
            return Response(
                {"detail": "You do not have access for this student's section."},
                status=status.HTTP_403_FORBIDDEN,
            )

        note = BehavioralNote.objects.create(
            student=student,
            recorded_by=fp,
            note_type=data["note_type"],
            note_text=data["note_text"],
            date_recorded=data["date_recorded"],
        )

        # Dispatch notifications for warning and incident types
        if note.note_type in ("warning", "incident"):
            from apps.notifications.events import dispatch_event

            event_type = (
                "BEHAVIORAL_WARNING"
                if note.note_type == "warning"
                else "BEHAVIORAL_INCIDENT"
            )
            # Guidance staff own the follow-up; the linked parents are the
            # audience FR-026/TC-PAR-06 is about. Without them the parent
            # support page shows the note but nobody is ever told it exists.
            recipients = set(_get_all_guidance_users())
            recipients.update(_get_linked_parent_users(student))

            dispatch_event(
                event_type,
                recipients=recipients,
                sender=request.user,
                title=f"Behavioral {note.get_note_type_display()}",
                message=(
                    f"{student.user.get_full_name()} — "
                    f"{note.get_note_type_display()} recorded."
                ),
                link=f"/guidance/behavioral-notes/{note.id}",
            )

        output = BehavioralNoteSerializer(note, context={"request": request})
        return Response(output.data, status=status.HTTP_201_CREATED)


# ---------------------------------------------------------------------------
# ConsultationRecord ViewSet
# ---------------------------------------------------------------------------


class ConsultationRecordViewSet(viewsets.ModelViewSet):
    """
    ConsultationRecord endpoints.

    - Guidance: CRUD own consultation records.
    - Student: read consultations where they are the subject.
    - Parent: read consultations for linked children.
    - Faculty/Admin: no access.

    Sensitive read: ``retrieve`` emits one PH10.8 ACCESS audit event per
    successful authorized retrieval (session notes / recommendations).
    """

    serializer_class = ConsultationRecordSerializer

    #: Every mutating verb, including ``destroy``. ``destroy`` was previously
    #: left on the read-only branch, which let any authenticated user whose
    #: queryset contained the row delete it - a parent could delete their own
    #: child's counseling record. Guidance records are counselor-owned: only
    #: the counselor role may write them.
    WRITE_ACTIONS = ("create", "update", "partial_update", "destroy")

    def get_permissions(self):
        if self.action in self.WRITE_ACTIONS:
            return [IsGuidanceUser()]
        from rest_framework.permissions import IsAuthenticated

        return [IsAuthenticated()]

    def get_queryset(self):
        user = self.request.user
        qs = ConsultationRecord.objects.select_related(
            "student__user",
            "counselor__user",
        ).all()

        if user.role == "guidance":
            gp = _get_guidance_profile(user)
            if gp is None:
                return ConsultationRecord.objects.none()
            return qs.filter(counselor=gp)
        if user.role == "student":
            sp = _get_student_profile(user)
            if sp is None:
                return ConsultationRecord.objects.none()
            return qs.filter(student=sp)
        if user.role == "parent":
            student_ids = _get_linked_student_ids(user)
            if not student_ids:
                return ConsultationRecord.objects.none()
            return qs.filter(student_id__in=student_ids)
        return ConsultationRecord.objects.none()

    def retrieve(self, request, *args, **kwargs):
        """Authorized sensitive read — emits one ACCESS audit event."""
        instance = self.get_object()
        record_object_access(instance)
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    def perform_create(self, serializer):
        gp = _get_guidance_profile(self.request.user)
        serializer.save(counselor=gp)

    def create(self, request, *args, **kwargs):
        """Create a consultation record. Guidance only."""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        gp = _get_guidance_profile(request.user)
        if gp is None:
            return Response(
                {"detail": "No guidance profile found."},
                status=status.HTTP_403_FORBIDDEN,
            )

        consultation = ConsultationRecord.objects.create(
            student=serializer.validated_data["student"],
            counselor=gp,
            session_date=serializer.validated_data["session_date"],
            session_time=serializer.validated_data["session_time"],
            session_type=serializer.validated_data["session_type"],
            concern_categories=serializer.validated_data["concern_categories"],
            session_notes=serializer.validated_data["session_notes"],
            recommendations=serializer.validated_data.get("recommendations"),
            next_session_date=serializer.validated_data.get("next_session_date"),
            priority_level=serializer.validated_data["priority_level"],
            status=serializer.validated_data.get(
                "status", ConsultationRecord.Status.ONGOING
            ),
        )

        # CONSULTATION_SCHEDULED notification (EVT-10)
        if consultation.next_session_date is not None:
            from apps.notifications.events import dispatch_event

            student = consultation.student
            recipients = [student.user]
            recipients.extend(_get_linked_parent_users(student))

            dispatch_event(
                "CONSULTATION_SCHEDULED",
                recipients=recipients,
                sender=request.user,
                title="Consultation Scheduled",
                message=(
                    f"A consultation session for {student.user.get_full_name()} "
                    f"is scheduled on {consultation.next_session_date}."
                ),
                link=f"/guidance/consultations/{consultation.id}",
            )

        output = ConsultationRecordSerializer(
            consultation, context={"request": request}
        )
        return Response(output.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        """Update a consultation record. Guidance only, own records."""
        instance = self.get_object()
        if instance.counselor.user != request.user:
            return Response(
                {"detail": "You can only update your own consultation records."},
                status=status.HTTP_403_FORBIDDEN,
            )
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        consultation = serializer.save()

        # CONSULTATION_SCHEDULED notification if next_session_date changed
        if consultation.next_session_date is not None:
            from apps.notifications.events import dispatch_event

            student = consultation.student
            recipients = [student.user]
            recipients.extend(_get_linked_parent_users(student))

            dispatch_event(
                "CONSULTATION_SCHEDULED",
                recipients=recipients,
                sender=request.user,
                title="Consultation Scheduled",
                message=(
                    f"A consultation session for {student.user.get_full_name()} "
                    f"is scheduled on {consultation.next_session_date}."
                ),
                link=f"/guidance/consultations/{consultation.id}",
            )

        return Response(serializer.data)


# ---------------------------------------------------------------------------
# RiskAlert ViewSet
# ---------------------------------------------------------------------------


class RiskAlertViewSet(viewsets.ModelViewSet):
    """
    RiskAlert endpoints.

    - Guidance: CRUD all alerts. Source forced to 'manual'.
    - Faculty: read alerts for advisory/subject students.
    - Student: read own alerts.
    - Parent: read linked children's alerts.

    Custom actions: acknowledge, escalate, resolve.

    Sensitive read: ``retrieve`` emits one PH10.8 ACCESS audit event per
    successful authorized retrieval (risk factors / risk level).  The
    state-transition actions are WRITES (already audited by PH10.5
    signals), not reads, so they emit no ACCESS event.
    """

    serializer_class = RiskAlertSerializer

    #: Every mutating verb and every custom status transition. The transitions
    #: are writes, not reads: ``acknowledge``/``escalate``/``resolve`` change
    #: the alert's status and were previously reachable by any authenticated
    #: user whose queryset contained the row, so a parent could move their
    #: child's alert through the guidance workflow. Only the counselor role may
    #: drive a risk alert.
    WRITE_ACTIONS = (
        "create",
        "update",
        "partial_update",
        "destroy",
        "acknowledge",
        "escalate",
        "resolve",
    )

    def get_permissions(self):
        if self.action in self.WRITE_ACTIONS:
            return [IsGuidanceUser()]
        from rest_framework.permissions import IsAuthenticated

        return [IsAuthenticated()]

    def get_queryset(self):
        user = self.request.user
        qs = RiskAlert.objects.select_related(
            "student__user",
            "assigned_counselor__user",
        ).all()

        if user.role == "guidance":
            return qs
        if user.role == "faculty":
            fp = _get_faculty_profile(user)
            if fp is None:
                return RiskAlert.objects.none()
            section_ids = _faculty_section_ids(fp)
            if not section_ids:
                return RiskAlert.objects.none()
            from django.db.models import Subquery
            from apps.academics.models import Enrollment

            enrolled_student_ids = Enrollment.objects.filter(
                section_id__in=section_ids,
                academic_year__is_current=True,
                is_active=True,
            ).values_list("student_id", flat=True)
            return qs.filter(student_id__in=Subquery(enrolled_student_ids))
        if user.role == "student":
            sp = _get_student_profile(user)
            if sp is None:
                return RiskAlert.objects.none()
            return qs.filter(student=sp)
        if user.role == "parent":
            student_ids = _get_linked_student_ids(user)
            if not student_ids:
                return RiskAlert.objects.none()
            return qs.filter(student_id__in=student_ids)
        return RiskAlert.objects.none()

    def retrieve(self, request, *args, **kwargs):
        """Authorized sensitive read — emits one ACCESS audit event."""
        instance = self.get_object()
        record_object_access(instance)
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    def perform_create(self, serializer):
        alert = serializer.save(
            source=RiskAlert.Source.MANUAL,
            generated_at=timezone.now(),
        )

        # A manual alert is a counselor's decision about a real student, so
        # the same people must be told as for an automatic one: guidance
        # always, plus the section adviser, and the linked parents on HIGH.
        # The counselor who raised it already knows; a self-notification is
        # noise, so the sender is removed from every recipient set.
        from apps.notifications.events import dispatch_event

        recipients = set(_get_all_guidance_users())
        adviser = (
            alert.student.section.adviser if alert.student.section_id else None
        )
        if adviser is not None:
            recipients.add(adviser.user)
        if alert.risk_level == "high":
            recipients.update(_get_linked_parent_users(alert.student))
        recipients.discard(self.request.user)

        if recipients:
            dispatch_event(
                "RISK_ALERT_GENERATED",
                recipients=recipients,
                sender=self.request.user,
                title=(
                    f"Risk Alert: {alert.student.user.get_full_name()} — "
                    f"{alert.risk_level.upper()}"
                ),
                message=(
                    f"A counselor flagged "
                    f"{alert.student.user.get_full_name()} as "
                    f"{alert.risk_level.upper()} risk."
                ),
                link="/guidance/risk-alerts",
                deduplication_key=(
                    f"risk_alert:{alert.student.id}:{alert.risk_level}:"
                    f"{alert.generated_at.date()}"
                ),
            )

    @action(detail=True, methods=["post"], url_path="acknowledge")
    def acknowledge(self, request, pk=None):
        """Transition risk alert status to 'under_monitoring'."""
        alert = self.get_object()
        if alert.status != RiskAlert.Status.ACTIVE:
            return Response(
                {"detail": "Only active alerts can be acknowledged."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        alert.status = RiskAlert.Status.UNDER_MONITORING
        alert.save(update_fields=["status", "last_updated"])
        return Response(RiskAlertSerializer(alert).data)

    @action(detail=True, methods=["post"], url_path="escalate")
    def escalate(self, request, pk=None):
        """Transition risk alert status to 'escalated'."""
        alert = self.get_object()
        if alert.status not in (
            RiskAlert.Status.ACTIVE,
            RiskAlert.Status.UNDER_MONITORING,
        ):
            return Response(
                {"detail": "Only active or under-monitoring alerts can be escalated."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        alert.status = RiskAlert.Status.ESCALATED
        alert.save(update_fields=["status", "last_updated"])
        return Response(RiskAlertSerializer(alert).data)

    @action(detail=True, methods=["post"], url_path="resolve")
    def resolve(self, request, pk=None):
        """Transition risk alert status to 'resolved'."""
        alert = self.get_object()
        if alert.status not in (
            RiskAlert.Status.ACTIVE,
            RiskAlert.Status.UNDER_MONITORING,
        ):
            return Response(
                {"detail": "Only active or under-monitoring alerts can be resolved."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        alert.status = RiskAlert.Status.RESOLVED
        alert.save(update_fields=["status", "last_updated"])
        return Response(RiskAlertSerializer(alert).data)


# ---------------------------------------------------------------------------
# Intervention ViewSet
# ---------------------------------------------------------------------------


class InterventionViewSet(viewsets.ModelViewSet):
    """
    Intervention endpoints.

    - Guidance: CRUD own interventions. Nested steps and notes.

    Custom actions:
    - GET/POST /interventions/{id}/steps/
    - GET/PATCH /interventions/{id}/steps/{step_id}/
    - GET/POST /interventions/{id}/notes/
    - POST /interventions/{id}/complete/

    Sensitive read: ``retrieve`` emits one PH10.8 ACCESS audit event per
    successful authorized retrieval (the intervention plan).  The nested
    ``steps`` / ``notes`` list reads are list-style reads of the same
    canonical resource and are deliberately NOT separately audited, so a
    single navigation to an intervention produces exactly one event.
    """

    serializer_class = InterventionSerializer
    permission_classes = [IsGuidanceUser]

    def get_queryset(self):
        user = self.request.user
        gp = _get_guidance_profile(user)
        if gp is None:
            return Intervention.objects.none()
        return Intervention.objects.select_related(
            "student__user",
            "assigned_counselor__user",
            "risk_alert",
        ).filter(assigned_counselor=gp)

    def retrieve(self, request, *args, **kwargs):
        """Authorized sensitive read — emits one ACCESS audit event."""
        instance = self.get_object()
        record_object_access(instance)
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    def perform_create(self, serializer):
        gp = _get_guidance_profile(self.request.user)
        if gp is None:
            # Same guard and same message as BehavioralNoteViewSet.create and
            # ConsultationRecordViewSet.create. Without it a guidance account
            # with no GuidanceProfile row produced assigned_counselor=None and
            # the model's full_clean() raised a Django ValidationError, which
            # DRF does not handle - surfacing as HTTP 500.
            raise PermissionDenied("No guidance profile found.")
        serializer.save(assigned_counselor=gp, status=Intervention.Status.ACTIVE)

    @action(detail=True, methods=["get", "post"], url_path="steps")
    def steps(self, request, pk=None):
        """List or create intervention steps."""
        intervention = self.get_object()

        if request.method == "GET":
            steps = intervention.steps.all().order_by("order")
            serializer = InterventionStepSerializer(steps, many=True)
            return Response(serializer.data)

        serializer = InterventionStepSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        step = serializer.save(intervention=intervention)
        return Response(
            InterventionStepSerializer(step).data,
            status=status.HTTP_201_CREATED,
        )

    @action(
        detail=True,
        methods=["get", "patch"],
        url_path=r"steps/(?P<step_id>[^/.]+)",
    )
    def step_detail(self, request, pk=None, step_id=None):
        """Retrieve or update a specific intervention step."""
        intervention = self.get_object()
        step = get_object_or_404(
            InterventionStep, id=step_id, intervention=intervention
        )

        if request.method == "GET":
            return Response(InterventionStepSerializer(step).data)

        previous_status = step.status
        serializer = InterventionStepSerializer(
            step, data=request.data, partial=True
        )
        serializer.is_valid(raise_exception=True)
        step = serializer.save()

        # INTERVENTION_UPDATE notification if status changed
        if previous_status != step.status:
            from apps.notifications.events import dispatch_event

            gp = _get_guidance_profile(request.user)
            if gp is not None:
                dispatch_event(
                    "INTERVENTION_UPDATE",
                    recipients=[gp.user],
                    sender=request.user,
                    title="Intervention Step Updated",
                    message=(
                        f"Step '{step.title}' status changed from "
                        f"{previous_status} to {step.status}."
                    ),
                    link=f"/guidance/interventions/{intervention.id}",
                )

        return Response(InterventionStepSerializer(step).data)

    @action(detail=True, methods=["get", "post"], url_path="notes")
    def notes(self, request, pk=None):
        """List or create progress notes for an intervention."""
        intervention = self.get_object()

        if request.method == "GET":
            notes = intervention.progress_notes.all()
            serializer = ProgressNoteSerializer(notes, many=True)
            return Response(serializer.data)

        serializer = ProgressNoteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        gp = _get_guidance_profile(request.user)
        if gp is None:
            return Response(
                {"detail": "No guidance profile found."},
                status=status.HTTP_403_FORBIDDEN,
            )
        note = serializer.save(intervention=intervention, recorded_by=gp)
        return Response(
            ProgressNoteSerializer(note).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"], url_path="complete")
    def complete(self, request, pk=None):
        """Complete an intervention and resolve linked risk alert if present."""
        intervention = self.get_object()

        if intervention.status != Intervention.Status.ACTIVE:
            return Response(
                {"detail": "Only active interventions can be completed."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        intervention.status = Intervention.Status.COMPLETED
        intervention.save(update_fields=["status", "updated_at"])

        # Resolve linked risk alert if present and not already resolved
        if (
            intervention.risk_alert is not None
            and intervention.risk_alert.status != RiskAlert.Status.RESOLVED
        ):
            intervention.risk_alert.status = RiskAlert.Status.RESOLVED
            intervention.risk_alert.save(
                update_fields=["status", "last_updated"]
            )

        return Response(InterventionSerializer(intervention).data)


# ---------------------------------------------------------------------------
# GuidanceReportView
# ---------------------------------------------------------------------------


def guidance_report_rows(report_data: dict) -> list[dict]:
    """
    Flatten a compiled guidance report into rows for the CSV/XLSX renderer
    (FR-032 / TC-GUI-09).

    Takes the report dict rather than the models on purpose: this is the same
    structure the JSON branch serializes, so the file and the screen cannot
    disagree. Rendering the document twice, once from the dict and once from
    fresh queries, is exactly how the two quietly come to differ.

    Every section is represented even when it is empty, and says so. A report
    with no consultations section looks identical to one from a system that
    does not track consultations, and those mean very different things to a
    counselor reading it.
    """
    counts = report_data["behavioral_note_counts"]
    consultations = report_data["consultation_summary"]
    interventions = report_data["intervention_summary"]
    name = report_data["student_name"]

    rows = [
        {
            "section": "Student",
            "item": name,
            "detail": f"Student ID {report_data['student_id_code']}",
            "date": "",
        },
    ]

    rows.append(
        {
            "section": "Behavioral notes",
            "item": "Summary",
            "detail": (
                f"{counts['positive']} positive, {counts['warning']} warning, "
                f"{counts['incident']} incident"
            ),
            "date": "",
        }
    )

    rows.append(
        {
            "section": "Consultations",
            "item": "Total consultations",
            "detail": consultations["total"],
            "date": "",
        }
    )
    for status_key, count in sorted(consultations["by_status"].items()):
        rows.append(
            {
                "section": "Consultations",
                "item": f"By status: {status_key}",
                "detail": count,
                "date": "",
            }
        )
    for priority, count in sorted(consultations["by_priority"].items()):
        rows.append(
            {
                "section": "Consultations",
                "item": f"By priority: {priority}",
                "detail": count,
                "date": "",
            }
        )

    for label, key in (
        ("Total", "total"),
        ("Active", "active"),
        ("Completed", "completed"),
        ("Cancelled", "cancelled"),
    ):
        rows.append(
            {
                "section": "Interventions",
                "item": label,
                "detail": interventions[key],
                "date": "",
            }
        )

    history = report_data["risk_alert_history"]
    if history:
        for alert in history:
            rows.append(
                {
                    "section": "Risk alerts",
                    "item": alert["risk_level"],
                    "detail": f"{alert['status']} · {alert['source']}",
                    "date": alert["generated_at"],
                }
            )
    else:
        rows.append(
            {
                "section": "Risk alerts",
                "item": "History",
                "detail": "No risk alerts recorded",
                "date": "",
            }
        )

    assessment_results = report_data.get("assessment_results", [])
    if assessment_results:
        for result in assessment_results:
            score = (
                f"{result['percentage']:.2f}%"
                if result["percentage"] is not None
                else "No score"
            )
            rows.append(
                {
                    "section": "Assessments",
                    "item": result["assessment_title"],
                    "detail": (
                        f"{result['assessment_type']} · "
                        f"{result['status']} · {score}"
                    ),
                    "date": result["completed_at"] or result["started_at"],
                }
            )
    else:
        rows.append(
            {
                "section": "Assessments",
                "item": "Results",
                "detail": "No assessment results recorded",
                "date": "",
            }
        )

    return rows


class GuidanceReportView(APIView):
    """
    GET /guidance/reports/student/{student_id}/

    Returns structured JSON guidance report for a student.
    Guidance counselors only.

    Sensitive read: a successful report generation for a student emits
    one PH10.8 ACCESS audit event targeting the StudentProfile (the
    report aggregates behavioral notes, consultations, interventions and
    risk alerts for the student).
    """

    permission_classes = [IsGuidanceUser]

    def get(self, request, student_id=None):
        from apps.accounts.models import StudentProfile

        student = get_object_or_404(StudentProfile, id=student_id)
        record_object_access(student)

        # Behavioral note counts by type
        behavioral_counts = dict(
            BehavioralNote.objects.filter(student=student)
            .values_list("note_type")
            .annotate(count=Count("id"))
            .values_list("note_type", "count")
        )
        behavioral_note_counts = {
            "positive": behavioral_counts.get("positive", 0),
            "warning": behavioral_counts.get("warning", 0),
            "incident": behavioral_counts.get("incident", 0),
        }

        # Consultation summary
        consultations = ConsultationRecord.objects.filter(student=student)
        consultation_total = consultations.count()
        consultation_by_status = dict(
            consultations.values_list("status")
            .annotate(count=Count("id"))
            .values_list("status", "count")
        )
        consultation_by_priority = dict(
            consultations.values_list("priority_level")
            .annotate(count=Count("id"))
            .values_list("priority_level", "count")
        )

        # Intervention summary
        interventions = Intervention.objects.filter(student=student)
        intervention_total = interventions.count()
        intervention_by_status = dict(
            interventions.values_list("status")
            .annotate(count=Count("id"))
            .values_list("status", "count")
        )

        # Risk alert history
        alerts = RiskAlert.objects.filter(student=student).order_by(
            "-generated_at"
        )
        risk_alert_history = [
            {
                "id": str(a.id),
                "risk_level": a.risk_level,
                "status": a.status,
                "source": a.source,
                "generated_at": a.generated_at.isoformat(),
            }
            for a in alerts
        ]

        # Assessment results. Guidance owns both the wellness and behavioral
        # types, and one report carries both, so a counselor downloads a single
        # document instead of a per-type export that would exist for only one.
        # Academic results belong to faculty and are not part of this report,
        # matching the Assessments block, which shows only guidance-authored
        # assessments.
        from apps.assessments.models import AssessmentResult

        assessment_results = [
            {
                "id": str(result.id),
                "assessment": str(result.assessment_id),
                "assessment_title": result.assessment.title,
                "assessment_type": result.assessment.assessment_type,
                "status": result.status,
                "score": (
                    float(result.score) if result.score is not None else None
                ),
                "total_possible": (
                    float(result.total_possible)
                    if result.total_possible is not None
                    else None
                ),
                "percentage": (
                    float(result.percentage)
                    if result.percentage is not None
                    else None
                ),
                "started_at": result.started_at.isoformat(),
                "completed_at": (
                    result.completed_at.isoformat()
                    if result.completed_at is not None
                    else None
                ),
            }
            for result in AssessmentResult.objects.filter(
                student=student,
                assessment__assessment_type__in=["wellness", "behavioral"],
            )
            .select_related("assessment")
            .order_by("-started_at")
        ]

        report_data = {
            "student": student.id,
            "student_name": student.user.get_full_name(),
            "student_id_code": student.student_id,
            "behavioral_note_counts": behavioral_note_counts,
            "consultation_summary": {
                "total": consultation_total,
                "by_status": consultation_by_status,
                "by_priority": consultation_by_priority,
            },
            "intervention_summary": {
                "total": intervention_total,
                "active": intervention_by_status.get("active", 0),
                "completed": intervention_by_status.get("completed", 0),
                "cancelled": intervention_by_status.get("cancelled", 0),
            },
            "risk_alert_history": risk_alert_history,
            "assessment_results": assessment_results,
        }

        # FR-032 / TC-GUI-09: the same report, as a file. No `file_format`
        # means JSON, so the endpoint's original contract is untouched.
        file_format = (request.query_params.get("file_format") or "").lower()
        if file_format:
            return self._render_file(
                request, student, report_data, file_format
            )

        serializer = GuidanceReportSerializer(report_data)
        return Response(serializer.data)

    def _render_file(self, request, student, report_data, file_format):
        """
        Render the compiled report as CSV or XLSX (TC-GUI-09).

        Delegates the bytes to `data_import.exports`, which already owns the
        CSV/XLSX renderers, the empty-scope rule and the audit hook. The only
        thing this adds is the flattening below, and it flattens `report_data`
        - the very dict the JSON branch returns - so the file and the screen
        are two renderings of one structure and cannot drift apart.
        """
        from django.http import HttpResponse

        from apps.audit.import_export_hooks import audit_successful_export
        from apps.data_import.constants import (
            ExportErrorCode,
            ExportFormat,
            ExportType,
        )
        from apps.data_import.views import EXPORT_DOMAIN_MODELS
        from apps.data_import.exports import (
            build_content_disposition,
            build_export_payload,
            safe_export_filename,
        )

        if file_format not in ExportFormat.ALL:
            return Response(
                {
                    "success": False,
                    "error": {
                        "code": ExportErrorCode.UNSUPPORTED_FORMAT,
                        "message": "Unsupported file format. Use 'csv', 'xlsx' or 'pdf'.",
                    },
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        rows = guidance_report_rows(report_data)
        if not rows:
            # Mirrors TC-FAC-19: an authorised-but-empty scope answers with a
            # message, not a header-only file.
            return Response(
                {
                    "success": False,
                    "error": {
                        "code": ExportErrorCode.EXPORT_EMPTY,
                        "message": "No data is available for this report.",
                    },
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            from django.utils import timezone

            from apps.data_import.report_templates import (
                report_context,
                template_for,
            )

            payload = build_export_payload(
                ExportType.GUIDANCE_REPORT,
                rows,
                file_format,
                template=template_for(ExportType.GUIDANCE_REPORT),
                context=report_context(
                    role=request.user.role,
                    scope=(
                        f"{report_data['student_name']} · "
                        f"Student ID {report_data['student_id_code']}"
                    ),
                    prepared_by=(
                        request.user.get_full_name().strip()
                        or request.user.email
                    ),
                    generated_at=timezone.localtime(),
                ),
            )
        except Exception:
            return Response(
                {
                    "success": False,
                    "error": {
                        "code": ExportErrorCode.INTERNAL_EXPORT_ERROR,
                        "message": "The report could not be generated.",
                    },
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        # The student ID comes from the database, never from the request, and
        # `safe_export_filename` sanitises it the same way it sanitises every
        # other server-generated name.
        filename = safe_export_filename(
            f"guidance_report_{student.student_id}", file_format
        )
        content_type = (
            "text/csv; charset=utf-8"
            if file_format == ExportFormat.CSV
            else "application/pdf"
            if file_format == ExportFormat.PDF
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        response = HttpResponse(payload, content_type=content_type)
        response["Content-Disposition"] = build_content_disposition(filename)

        audit_successful_export(EXPORT_DOMAIN_MODELS[ExportType.GUIDANCE_REPORT])
        return response


class GuidanceStudentDirectoryView(APIView):
    """
    GET /api/v1/guidance/students/ - the caseload directory.

    One row per student with guidance activity, computed on the server.
    The page used to download five complete lists and add them up in the
    browser; the payload grew with the caseload and the arithmetic was
    repeated in every browser on every load.

    The visibility rules are the ones the individual endpoints already
    enforce, so a counselor sees exactly what those endpoints would show.
    """

    permission_classes = [IsGuidanceUser]

    def get(self, request):
        return Response({"students": student_directory(request.user)})


def _intervention_term(request):
    """
    The academic term named by ``?term_id=``, or ``(None, None)``.

    Returns ``(term, error)``; when ``error`` is set it is the ready-made
    response to return. Shared by the strategies list and the AI-draft view so
    both reject a bad filter the same way.
    """
    raw_term = request.query_params.get("term_id")
    if not raw_term:
        return None, None

    from apps.academics.models import AcademicTerm

    try:
        term_pk = UUID(str(raw_term))
    except (TypeError, ValueError):
        return None, Response(
            {"detail": "Invalid term filter."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    term = AcademicTerm.objects.filter(pk=term_pk).first()
    if term is None:
        return None, Response(
            {"detail": "Unknown term."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return term, None


class GuidanceInterventionStrategiesView(APIView):
    """
    GET /api/v1/guidance/intervention-strategies/ - ranked strategy advice.

    Deterministic recommendations from recorded risk, academic, attendance and
    behavioral patterns. Optional ``term_id`` scopes the reads to one term;
    omitting it reads every recorded term. Read-only: no strategy is saved.
    """

    permission_classes = [IsGuidanceUser]

    def get(self, request):
        term, error = _intervention_term(request)
        if error is not None:
            return error
        return Response(intervention_recommendations(term=term))


class GuidanceInterventionDraftView(APIView):
    """
    POST /api/v1/guidance/intervention-strategies/{student}/draft/

    The assistant's version of the same reviewed steps: identical titles, owners
    and timeframes, with each reason reworded from a de-identified summary of
    the student's recorded patterns. The payload is built only by
    ``interventions._gemini_evidence`` - counts, levels and subject names, never
    a name, student number, note text or date. When the assistant is
    unavailable the deterministic wording comes back instead, and ``source``
    says which was used.

    Read-only: nothing is saved, and the counselor still creates the plan
    through the normal intervention endpoint.
    """

    permission_classes = [IsGuidanceUser]

    def post(self, request, student_id):
        from apps.accounts.models import StudentProfile
        from apps.chatbot.interventions import student_intervention_plan

        term, error = _intervention_term(request)
        if error is not None:
            return error

        student = (
            StudentProfile.objects.filter(pk=student_id, user__is_active=True)
            .select_related("user")
            .first()
        )
        if student is None:
            return Response(
                {"detail": "Student not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(
            student_intervention_plan(student, term=term, use_gemini=True)
        )
