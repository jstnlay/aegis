"""
Deterministic intervention strategies for a guidance counselor (6.3.4).

This module proposes next steps; it never writes to the database and never sends
a student name, grade, note or attendance value to Gemini. Every strategy carries
the pattern that triggered it, and a student with no recorded pattern gets no
manufactured plan.

The strategy table is fixed and reviewed by Guidance. It is deliberately not
generated: a language model asked to advise on a real child's records is not a
boundary this system needs to cross to be useful.
"""

from __future__ import annotations

import re
from typing import Any

from django.db.models import Count, Q
from django.utils import timezone

from ai_engine.config import PASSING_GRADE, WEAK_SUBJECT_THRESHOLD

#: Statuses that make an alert still open. Shared with the directory so the two
#: surfaces agree on what "open" means.
from apps.guidance.student_directory import OPEN_ALERT_STATUSES

_RISK_RANK = {"high": 2, "moderate": 1, "low": 0}

#: A student number or a word: used to look for an exact student id first.
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-]{2,}")

#: Suggested owner and timeframe for each fixed strategy title prefix. These
#: are plan logistics, not new advice; the strategy table stays the source of
#: truth for what the school recommends.
_STEP_LOGISTICS = (
    (
        "Same-week check-in and family contact",
        ("Guidance counselor", "Within 7 days"),
    ),
    (
        "Attendance monitoring",
        ("Guidance counselor and adviser", "Weekly for 4 weeks"),
    ),
    (
        "Subject-teacher referral",
        ("Subject teacher and adviser", "Within 2 weeks"),
    ),
    (
        "Tutoring or a study-skills plan",
        ("Adviser and guardian", "Weekly for 4 weeks"),
    ),
    (
        "Classroom check-in/check-out and a behavior contract",
        ("Adviser and guardian", "Within 7 days"),
    ),
    ("Counselor follow-up", ("Guidance counselor", "Within 14 days")),
    (
        "Review the existing active intervention first",
        ("Assigned counselor", "Before next review"),
    ),
)


def _plan_goal(patterns: list[dict[str, Any]]) -> str:
    """One student-specific goal sentence built only from recorded patterns."""
    by_kind = {pattern["kind"]: pattern for pattern in patterns}
    parts: list[str] = []

    risk = by_kind.get("risk")
    if risk:
        level = risk.get("level") or "open"
        parts.append(f"address the {level} risk alert")

    academic = by_kind.get("academic")
    if academic:
        subjects = [name for name in academic.get("subjects", []) if name]
        shown = subjects[:3]
        if shown:
            suffix = " and others" if len(subjects) > len(shown) else ""
            parts.append(f"raise grades in {', '.join(shown)}{suffix}")
        else:
            parts.append("raise weak subject grades")

    if "attendance" in by_kind:
        parts.append("improve attendance")
    if "behavior" in by_kind:
        parts.append("reduce behavioral warnings or incidents")

    if not parts:
        return "Review the active intervention and update its next steps."
    return "Support the student to " + "; ".join(parts) + "."


def _plan_steps(
    strategies: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Add display order, owner and timeframe to each fixed strategy."""
    steps = []
    for order, strategy in enumerate(strategies, start=1):
        owner, timeframe = "Guidance counselor", "Within 14 days"
        title = strategy.get("title", "")
        for prefix, logistics in _STEP_LOGISTICS:
            if title.startswith(prefix):
                owner, timeframe = logistics
                break
        steps.append(
            {
                **strategy,
                "order": order,
                "owner": owner,
                "timeframe": timeframe,
            }
        )
    return steps


def student_intervention_plan(student, term=None, today=None) -> dict[str, Any]:
    """
    The recorded patterns for one student and the strategies they support.

    ``term`` scopes the reads to one academic term. ``None`` reads every
    recorded row: a record written before term tagging, or not tagged at all,
    would otherwise be invisible to a counselor who needs it.
    """
    today = today or timezone.localdate()

    patterns: list[dict[str, Any]] = []
    patterns.extend(_risk_patterns(student, term, today))
    patterns.extend(_academic_patterns(student, term))
    patterns.extend(_attendance_patterns(student, term))
    patterns.extend(_behavior_patterns(student, term))

    active = _active_interventions(student, term)

    return {
        "student": {
            "id": str(student.id),
            "name": student.user.get_full_name(),
            "student_id": student.student_id,
        },
        "term": term.name if term is not None else None,
        "goal": _plan_goal(patterns),
        "patterns": patterns,
        "strategies": _plan_steps(_strategies_for(patterns, active)),
    }


def resolve_student(message: str):
    """
    Resolve the student a counselor named.

    Returns ``(student, status)`` with status ``found``, ``ambiguous`` or
    ``none``. An exact student number wins first; then a unique full-name match.
    An ambiguous name returns ``(None, "ambiguous")`` so the reply can ask for
    the number rather than guess between two real children.
    """
    text = " ".join((message or "").lower().split())
    if not text:
        return None, "none"

    from apps.accounts.models import StudentProfile

    for token in _TOKEN.findall(text):
        profile = (
            StudentProfile.objects.filter(student_id__iexact=token)
            .select_related("user")
            .first()
        )
        if profile is not None:
            return profile, "found"

    matches = []
    for profile in StudentProfile.objects.select_related("user"):
        name = _normalized_name(profile.user)
        if name and re.search(rf"\b{re.escape(name)}\b", text):
            matches.append(profile)

    if len(matches) == 1:
        return matches[0], "found"
    if len(matches) > 1:
        return None, "ambiguous"
    return None, "none"


def top_intervention_candidates(limit: int = 3) -> list[dict[str, Any]]:
    """
    Students with the highest open need, one strategy each.

    Used when the counselor named nobody: it demonstrates the feature and still
    lets them ask for a specific student. Only students with at least one
    recorded pattern appear.
    """
    from apps.guidance.models import RiskAlert

    alerts = (
        RiskAlert.objects.filter(
            status__in=OPEN_ALERT_STATUSES,
            risk_level__in=(RiskAlert.RiskLevel.MODERATE, RiskAlert.RiskLevel.HIGH),
        )
        .select_related("student__user")
        .order_by("-generated_at")
    )

    rows: list[dict[str, Any]] = []
    seen: set = set()
    for alert in alerts:
        if alert.student_id in seen:
            continue
        seen.add(alert.student_id)
        plan = student_intervention_plan(alert.student)
        if not plan["patterns"] or not plan["strategies"]:
            continue
        rows.append(
            {
                "name": plan["student"]["name"],
                "student_id": plan["student"]["student_id"],
                "strategy": plan["strategies"][0]["title"],
            }
        )
        if len(rows) >= limit:
            break
    return rows


# ---------------------------------------------------------------------------
# Pattern readers
# ---------------------------------------------------------------------------

def _term_window(term) -> tuple:
    if term is None:
        return None, None
    return term.start_date, term.end_date


def _risk_patterns(student, term, today) -> list[dict[str, Any]]:
    from apps.guidance.models import RiskAlert

    alerts = [
        alert
        for alert in RiskAlert.objects.filter(
            student=student, status__in=OPEN_ALERT_STATUSES
        )
    ]
    if term is not None:
        alerts = [alert for alert in alerts if alert.term_id in (None, term.id)]

    if not alerts:
        return []

    alerts.sort(
        key=lambda alert: (_RISK_RANK.get(alert.risk_level, 0), alert.generated_at),
        reverse=True,
    )
    alert = alerts[0]
    days_open = max(0, (today - alert.generated_at.date()).days)
    return [
        {
            "kind": "risk",
            "detail": f"{alert.risk_level} alert open {days_open} day(s)",
            "level": alert.risk_level,
            "days_open": days_open,
            "status": alert.status,
        }
    ]


def _academic_patterns(student, term) -> list[dict[str, Any]]:
    from apps.academics.models import Grade

    grades = Grade.objects.filter(
        student=student, score__isnull=False, status="finalized"
    ).select_related("subject_assignment__subject")
    if term is not None:
        grades = grades.filter(term=term)

    scores: dict[str, list[float]] = {}
    for grade in grades:
        name = grade.subject_assignment.subject.name
        scores.setdefault(name, []).append(float(grade.score))

    averages = {
        name: sum(values) / len(values) for name, values in scores.items() if values
    }
    weak = {
        name: average
        for name, average in averages.items()
        if average < WEAK_SUBJECT_THRESHOLD or average < PASSING_GRADE
    }
    if not weak:
        return []

    ordered = sorted(weak, key=lambda name: weak[name])
    failing = [name for name in ordered if weak[name] < PASSING_GRADE]
    detail = ", ".join(f"{name} {weak[name]:.0f}" for name in ordered)
    return [
        {
            "kind": "academic",
            "detail": detail,
            "subjects": ordered,
            "failing": failing,
        }
    ]


def _attendance_patterns(student, term) -> list[dict[str, Any]]:
    from apps.attendance.models import AttendanceRecord

    records = AttendanceRecord.objects.filter(student=student)
    if term is not None:
        records = records.filter(term=term)

    counts = records.aggregate(
        absent=Count("id", filter=Q(status=AttendanceRecord.Status.ABSENT)),
        late=Count("id", filter=Q(status=AttendanceRecord.Status.LATE)),
        total=Count("id"),
    )
    if counts["absent"] == 0 and counts["late"] == 0:
        return []

    parts = []
    if counts["absent"]:
        parts.append(f"{counts['absent']} absence(s)")
    if counts["late"]:
        parts.append(f"{counts['late']} late(s)")
    return [
        {
            "kind": "attendance",
            "detail": ", ".join(parts),
            "absences": counts["absent"],
            "lates": counts["late"],
            "recorded_days": counts["total"],
        }
    ]


def _behavior_patterns(student, term) -> list[dict[str, Any]]:
    from apps.guidance.models import BehavioralNote

    notes = BehavioralNote.objects.filter(student=student)
    if term is not None:
        start, end = _term_window(term)
        if start is not None:
            notes = notes.filter(date_recorded__gte=start)
        if end is not None:
            notes = notes.filter(date_recorded__lte=end)

    counts = notes.aggregate(
        warnings=Count("id", filter=Q(note_type=BehavioralNote.NoteType.WARNING)),
        incidents=Count("id", filter=Q(note_type=BehavioralNote.NoteType.INCIDENT)),
    )
    if not counts["warnings"] and not counts["incidents"]:
        return []

    parts = []
    if counts["warnings"]:
        parts.append(f"{counts['warnings']} warning(s)")
    if counts["incidents"]:
        parts.append(f"{counts['incidents']} incident(s)")
    return [
        {
            "kind": "behavior",
            "detail": ", ".join(parts),
            "warnings": counts["warnings"],
            "incidents": counts["incidents"],
        }
    ]


def _active_interventions(student, term):
    from apps.guidance.models import Intervention

    rows = Intervention.objects.filter(
        student=student, status=Intervention.Status.ACTIVE
    )
    if term is not None:
        start, end = _term_window(term)
        if start is not None:
            rows = rows.filter(plan_start_date__gte=start)
        if end is not None:
            rows = rows.filter(plan_start_date__lte=end)
    return list(rows)


# ---------------------------------------------------------------------------
# The fixed strategy table
# ---------------------------------------------------------------------------

def _strategies_for(patterns, active_interventions) -> list[dict[str, Any]]:
    """
    One entry per recorded pattern class, each naming the pattern it answers.

    The table is fixed. It is not generated from the records, so it cannot
    invent a step that the school did not agree to.
    """
    kinds = {pattern["kind"] for pattern in patterns}
    academic = next(
        (pattern for pattern in patterns if pattern["kind"] == "academic"), None
    )

    strategies: list[dict[str, Any]] = []

    if "risk" in kinds and "attendance" in kinds:
        strategies.append(
            {
                "title": "Same-week check-in and family contact",
                "reason": "an open risk alert and recorded absences",
                "pattern": "risk+attendance",
                "source": "deterministic",
            }
        )
    elif "risk" in kinds:
        strategies.append(
            {
                "title": "Same-week check-in and family contact",
                "reason": "an open risk alert",
                "pattern": "risk",
                "source": "deterministic",
            }
        )

    if "attendance" in kinds:
        strategies.append(
            {
                "title": "Attendance monitoring",
                "reason": "the recorded absences or lates",
                "pattern": "attendance",
                "source": "deterministic",
            }
        )

    if academic is not None:
        names = ", ".join(academic["subjects"])
        reason = (
            f"the average in {names} is below the passing mark"
            if academic["failing"]
            else f"the average in {names} is below the target"
        )
        strategies.append(
            {
                "title": f"Subject-teacher referral for {names}",
                "reason": reason,
                "pattern": "academic",
                "source": "deterministic",
            }
        )
        strategies.append(
            {
                "title": "Tutoring or a study-skills plan",
                "reason": f"the weak subjects: {names}",
                "pattern": "academic",
                "source": "deterministic",
            }
        )

    if "behavior" in kinds:
        strategies.append(
            {
                "title": "Classroom check-in/check-out and a behavior contract",
                "reason": "a behavioral warning or incident",
                "pattern": "behavior",
                "source": "deterministic",
            }
        )
        strategies.append(
            {
                "title": "Counselor follow-up",
                "reason": "the behavioral pattern",
                "pattern": "behavior",
                "source": "deterministic",
            }
        )

    if active_interventions:
        strategies.append(
            {
                "title": "Review the existing active intervention first",
                "reason": "an active intervention plan already exists",
                "pattern": "existing_intervention",
                "source": "deterministic",
            }
        )

    return strategies


def _normalized_name(user) -> str:
    return " ".join((user.get_full_name() or "").lower().split())
