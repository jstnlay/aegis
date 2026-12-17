"""
Guidance-facing intervention strategy recommendations.

The deterministic strategy engine in ``apps.chatbot.interventions`` already
turns a student's recorded patterns into fixed strategies. This module exposes
that engine as a ranked list for the counselor's intervention-strategies page.

Only students with a substantive recorded need are listed: an open moderate or
high risk alert, a weak finalized grade, a behavioral warning or incident, or an
active intervention. Attendance alone does not qualify, because a single
absence would otherwise put almost every student on the list; attendance still
appears as supporting evidence on a student who qualified some other way.

Read-only: nothing here writes to the database.
"""

from __future__ import annotations

from typing import Any

from django.db.models import Q

from ai_engine.config import PASSING_GRADE, WEAK_SUBJECT_THRESHOLD
from apps.chatbot.interventions import student_intervention_plan

from .models import BehavioralNote, Intervention, RiskAlert
from .student_directory import OPEN_ALERT_STATUSES

#: Alert levels that make a student a recommendation candidate on their own.
_CANDIDATE_ALERT_LEVELS = (
    RiskAlert.RiskLevel.MODERATE,
    RiskAlert.RiskLevel.HIGH,
)

#: Any subject average below either threshold is weak in the strategy engine,
#: so a single grade below this ceiling is enough to bring the student forward.
_WEAK_GRADE_CEILING = max(WEAK_SUBJECT_THRESHOLD, PASSING_GRADE)

_RISK_SCORE = {"high": 30, "moderate": 20, "low": 0}
_PRIORITY_WEIGHT = {"high": 3, "moderate": 2, "monitor": 1}
_REVIEW_DAYS = {"high": 7, "moderate": 14, "monitor": 21}


def _scoped_notes(notes, term):
    if term is None:
        return notes
    if term.start_date is not None:
        notes = notes.filter(date_recorded__gte=term.start_date)
    if term.end_date is not None:
        notes = notes.filter(date_recorded__lte=term.end_date)
    return notes


def _scoped_interventions(rows, term):
    if term is None:
        return rows
    if term.start_date is not None:
        rows = rows.filter(plan_start_date__gte=term.start_date)
    if term.end_date is not None:
        rows = rows.filter(plan_start_date__lte=term.end_date)
    return rows


def _candidate_student_ids(term) -> set:
    from apps.academics.models import Grade

    alerts = RiskAlert.objects.filter(
        status__in=OPEN_ALERT_STATUSES,
        risk_level__in=_CANDIDATE_ALERT_LEVELS,
    )
    if term is not None:
        alerts = alerts.filter(Q(term=term) | Q(term__isnull=True))

    notes = BehavioralNote.objects.filter(
        note_type__in=(
            BehavioralNote.NoteType.WARNING,
            BehavioralNote.NoteType.INCIDENT,
        )
    )

    grades = Grade.objects.filter(
        status="finalized",
        score__isnull=False,
        score__lt=_WEAK_GRADE_CEILING,
    )
    if term is not None:
        grades = grades.filter(term=term)

    interventions = Intervention.objects.filter(status=Intervention.Status.ACTIVE)

    ids = set(alerts.values_list("student_id", flat=True))
    ids |= set(_scoped_notes(notes, term).values_list("student_id", flat=True))
    ids |= set(grades.values_list("student_id", flat=True))
    ids |= set(
        _scoped_interventions(interventions, term).values_list(
            "student_id", flat=True
        )
    )
    return ids


def _priority(patterns: dict[str, dict[str, Any]]) -> str:
    risk = patterns.get("risk")
    academic = patterns.get("academic")
    behavior = patterns.get("behavior")

    if (
        (risk and risk.get("level") == "high")
        or (academic and academic.get("failing"))
        or (behavior and behavior.get("incidents", 0) > 0)
    ):
        return "high"
    if (
        (risk and risk.get("level") == "moderate")
        or academic
        or (behavior and behavior.get("warnings", 0) > 0)
    ):
        return "moderate"
    return "monitor"


def _urgency(patterns: dict[str, dict[str, Any]], priority: str) -> int:
    branch = patterns.get("risk")
    academic = patterns.get("academic")
    behavior = patterns.get("behavior")

    score = _PRIORITY_WEIGHT[priority] * 100
    if branch:
        score += _RISK_SCORE.get(branch.get("level"), 0)
    if academic:
        score += 15 * len(academic.get("failing", ())) + len(
            academic.get("subjects", ())
        )
    if behavior:
        score += 12 * behavior.get("incidents", 0) + 5 * behavior.get(
            "warnings", 0
        )
    return score


def intervention_recommendations(term=None) -> dict[str, Any]:
    """Ranked strategy recommendations for students with a substantive need."""
    from apps.accounts.models import StudentProfile

    students = list(
        StudentProfile.objects.filter(
            id__in=_candidate_student_ids(term),
            user__is_active=True,
        ).select_related("user", "section", "grade_level")
    )

    rows = []
    for student in students:
        plan = student_intervention_plan(student, term=term)
        patterns = plan["patterns"]
        strategies = plan["strategies"]

        substantive = any(
            pattern["kind"] in ("risk", "academic", "behavior")
            for pattern in patterns
        )
        reviews_existing = any(
            strategy.get("pattern") == "existing_intervention"
            for strategy in strategies
        )
        if not strategies or not (substantive or reviews_existing):
            continue

        by_kind = {pattern["kind"]: pattern for pattern in patterns}
        priority = _priority(by_kind)

        rows.append(
            {
                "id": str(student.id),
                "student_id": student.student_id,
                "name": student.user.get_full_name(),
                "section": student.section.name if student.section else None,
                "grade_level": (
                    student.grade_level.name if student.grade_level else None
                ),
                "priority": priority,
                "goal": plan["goal"],
                "review_in_days": _REVIEW_DAYS[priority],
                "patterns": patterns,
                "strategies": strategies,
                "_score": _urgency(by_kind, priority),
            }
        )

    rows.sort(
        key=lambda row: (
            -row["_score"],
            (row["name"] or "").lower(),
            row["student_id"] or "",
        )
    )
    for row in rows:
        row.pop("_score")

    return {
        "term": term.name if term is not None else None,
        "recommendations": rows,
    }
