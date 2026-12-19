"""
Deterministic intervention strategies for a guidance counselor (6.3.4).

This module proposes next steps; it never writes to the database and never sends
an identifying value to Gemini. Every strategy carries the pattern that
triggered it, and a student with no recorded pattern gets no manufactured plan.

The steps and their plan logistics are fixed and reviewed by Guidance. Two
wordings are available, mirroring the assessment feature: the deterministic one
fills each step's reason from the student's own recorded values, and the
optional Gemini one asks the assistant to reword those same steps from a
de-identified summary (counts, levels and subject names - never a name, a
student number, a note text or a date). Gemini may reword a step, never add one,
and the deterministic wording is the fallback when it fails. ``source`` says
which was used so a surface can label it.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from django.db.models import Count, Q
from django.utils import timezone

from ai_engine.config import PASSING_GRADE, WEAK_SUBJECT_THRESHOLD
from apps.chatbot import gemini_client

#: Statuses that make an alert still open. Shared with the directory so the two
#: surfaces agree on what "open" means.
from apps.guidance.student_directory import OPEN_ALERT_STATUSES

logger = logging.getLogger(__name__)

_RISK_RANK = {"high": 2, "moderate": 1, "low": 0}

#: A student number or a word: used to look for an exact student id first.
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-]{2,}")

#: The strategies the school has reviewed, keyed by the strategy rule. Each
#: rule names the reviewed title and its plan logistics (owner, timeframe).
#: The rule decides *which* step applies; the student's recorded values decide
#: how the step is worded, so every line cites a real number, subject or note
#: count instead of a generic sentence.
_REVIEWED_STEPS = {
    "risk": (
        "Same-week check-in and family contact",
        "Guidance counselor",
        "Within 7 days",
    ),
    "attendance": (
        "Attendance monitoring",
        "Guidance counselor and adviser",
        "Weekly for 4 weeks",
    ),
    "academic_referral": (
        "Subject-teacher referral",
        "Subject teacher and adviser",
        "Within 2 weeks",
    ),
    "academic_tutoring": (
        "Tutoring or a study-skills plan",
        "Adviser and guardian",
        "Weekly for 4 weeks",
    ),
    "behavior_contract": (
        "Classroom check-in/check-out and a behavior contract",
        "Adviser and guardian",
        "Within 7 days",
    ),
    "behavior_follow_up": (
        "Counselor follow-up",
        "Guidance counselor",
        "Within 14 days",
    ),
    "existing_intervention": (
        "Review the existing active intervention first",
        "Assigned counselor",
        "Before next review",
    ),
}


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
    """Add the display order. Owner and timeframe come with each strategy."""
    return [
        {**strategy, "order": order}
        for order, strategy in enumerate(strategies, start=1)
    ]


def student_intervention_plan(
    student, term=None, today=None, *, use_gemini: bool = False
) -> dict[str, Any]:
    """
    The recorded patterns for one student and the strategies they support.

    ``term`` scopes the reads to one academic term. ``None`` reads every
    recorded row: a record written before term tagging, or not tagged at all,
    would otherwise be invisible to a counselor who needs it.

    ``use_gemini`` is off by default because the guidance page builds this plan
    for many students at once and must not make one model call per student. The
    chat path, which asks about one student on demand, turns it on. The plan's
    ``source`` says whether the model worded the steps or the deterministic
    text did.
    """
    today = today or timezone.localdate()

    patterns: list[dict[str, Any]] = []
    patterns.extend(_risk_patterns(student, term, today))
    patterns.extend(_academic_patterns(student, term))
    patterns.extend(_attendance_patterns(student, term))
    patterns.extend(_behavior_patterns(student, term))

    active = _active_interventions(student, term)

    steps = _strategies_for(patterns, active)
    source = "deterministic"
    if use_gemini and steps:
        generated = _gemini_steps(steps, patterns, len(active))
        if generated is not None:
            steps = generated
            source = "gemini"

    return {
        "student": {
            "id": str(student.id),
            "name": student.user.get_full_name(),
            "student_id": student.student_id,
        },
        "term": term.name if term is not None else None,
        "source": source,
        "goal": _plan_goal(patterns),
        "patterns": patterns,
        "strategies": _plan_steps(steps),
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

def _reviewed_step(rule: str, reason: str, pattern: str, title: str | None = None):
    """One reviewed strategy, worded with the values that triggered it."""
    reviewed_title, owner, timeframe = _REVIEWED_STEPS[rule]
    return {
        "title": title or reviewed_title,
        "reason": reason,
        "pattern": pattern,
        "rule": rule,
        "source": "deterministic",
        "owner": owner,
        "timeframe": timeframe,
    }


def _count_phrase(pairs: list[tuple[int, str]]) -> str:
    """`2 absence(s) and 1 late(s)` from the counts actually recorded."""
    parts = [f"{count} {label}" for count, label in pairs if count]
    if len(parts) > 1:
        return " and ".join(parts)
    return parts[0] if parts else ""


def _strategies_for(patterns, active_interventions) -> list[dict[str, Any]]:
    """
    One entry per recorded pattern class, each naming the pattern it answers.

    The step set and its logistics come from the reviewed table; the sentence
    after each step comes from the student's own numbers, so the counselor
    reads "3 recorded absence(s) and 1 late(s)" rather than a generic phrase.
    Nothing here is invented and nothing is generated by a language model.
    """
    by_kind = {pattern["kind"]: pattern for pattern in patterns}
    risk = by_kind.get("risk")
    attendance = by_kind.get("attendance")
    academic = by_kind.get("academic")
    behavior = by_kind.get("behavior")

    strategies: list[dict[str, Any]] = []

    if risk:
        reason = (
            f"an open {risk['level']} risk alert open {risk['days_open']} day(s)"
        )
        if attendance:
            reason += (
                f" and {attendance['absences']} recorded absence(s)"
                if attendance["absences"]
                else f" and {attendance['lates']} late(s)"
            )
        strategies.append(
            _reviewed_step(
                "risk",
                reason,
                "risk+attendance" if attendance else "risk",
            )
        )

    if attendance:
        recorded = _count_phrase(
            [
                (attendance["absences"], "recorded absence(s)"),
                (attendance["lates"], "late(s)"),
            ]
        )
        strategies.append(
            _reviewed_step(
                "attendance",
                f"the {recorded} out of {attendance['recorded_days']} "
                "recorded day(s)",
                "attendance",
            )
        )

    if academic is not None:
        names = ", ".join(academic["subjects"])
        detail = academic["detail"]
        reason = (
            f"the {names} average below the passing mark ({detail})"
            if academic["failing"]
            else f"the {names} average below the target ({detail})"
        )
        strategies.append(
            _reviewed_step(
                "academic_referral",
                reason,
                "academic",
                title=f"Subject-teacher referral for {names}",
            )
        )
        strategies.append(
            _reviewed_step(
                "academic_tutoring",
                f"the weak subject averages to practise: {detail}",
                "academic",
            )
        )

    if behavior:
        recorded = _count_phrase(
            [
                (behavior["warnings"], "behavioral warning(s)"),
                (behavior["incidents"], "incident(s)"),
            ]
        )
        strategies.append(
            _reviewed_step(
                "behavior_contract", f"the {recorded}", "behavior"
            )
        )
        strategies.append(
            _reviewed_step(
                "behavior_follow_up",
                f"the {recorded} on record",
                "behavior",
            )
        )

    if active_interventions:
        strategies.append(
            _reviewed_step(
                "existing_intervention",
                f"{len(active_interventions)} active intervention plan(s) "
                "already exist",
                "existing_intervention",
            )
        )

    return strategies


# ---------------------------------------------------------------------------
# Optional Gemini wording (the assistant's version of the same steps)
# ---------------------------------------------------------------------------

def _gemini_evidence(patterns: list[dict[str, Any]], active_count: int) -> str:
    """
    The de-identified summary of a student's recorded patterns.

    Exactly these fields leave the server: counts, a risk level and subject
    names. There is no name, student number, email, note text, session date,
    term name or identifier of any kind. The client cannot enforce that, so
    this function is the one place the payload is built and it is tested.
    """
    by_kind = {pattern["kind"]: pattern for pattern in patterns}
    lines: list[str] = []

    risk = by_kind.get("risk")
    if risk:
        lines.append(
            f"- open risk alert: level {risk['level']}, "
            f"open {risk['days_open']} day(s)"
        )

    academic = by_kind.get("academic")
    if academic:
        lines.append(
            f"- weak subjects: {', '.join(academic['subjects'])}; "
            f"{len(academic['failing'])} below the passing mark"
        )

    attendance = by_kind.get("attendance")
    if attendance:
        lines.append(
            f"- attendance: {attendance['absences']} absence(s), "
            f"{attendance['lates']} late(s) over "
            f"{attendance['recorded_days']} recorded day(s)"
        )

    behavior = by_kind.get("behavior")
    if behavior:
        lines.append(
            f"- behavior: {behavior['warnings']} warning(s), "
            f"{behavior['incidents']} incident(s)"
        )

    if active_count:
        lines.append(f"- active intervention plans already open: {active_count}")

    return "\n".join(lines)


def _gemini_steps(
    steps: list[dict[str, Any]],
    patterns: list[dict[str, Any]],
    active_count: int,
) -> list[dict[str, Any]] | None:
    """
    Reword the reviewed steps with Gemini, when it is configured.

    Returns the same steps with the model's ``reason`` text and
    ``source: "gemini"``, or ``None`` when Gemini is off, fails or returns
    nothing usable. The step set is never changed: a rule the model returns
    that the records did not justify is dropped, so it cannot add a step the
    school did not agree to. A rule it omits keeps the deterministic reason.
    """
    if not gemini_client.configured():
        return None

    evidence = _gemini_evidence(patterns, active_count)
    if not evidence:
        return None

    rules = [step["rule"] for step in steps]
    schema = {
        "type": "object",
        "properties": {
            "strategies": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "rule": {"type": "string", "enum": rules},
                        "reason": {"type": "string"},
                    },
                    "required": ["rule", "reason"],
                },
            }
        },
        "required": ["strategies"],
    }
    prompt = (
        "Recorded patterns for one student. The summary is de-identified: "
        "there is no name, student number, note or date.\n"
        f"{evidence}\n\n"
        "For each rule below, write one short sentence that says why that step "
        "applies to this student, citing the numbers given. Do not add facts "
        "the summary does not state.\n"
        f"Rules: {', '.join(rules)}"
    )

    try:
        result = gemini_client.generate_json(
            prompt=prompt,
            schema=schema,
            system_instruction=(
                "You brief a school guidance counselor. Return only a short "
                "reason per rule, citing the numbers supplied. Never diagnose, "
                "never invent a fact, and never name a person."
            ),
        )
    except Exception as exc:
        logger.warning(
            "Gemini intervention wording failed: %s", type(exc).__name__
        )
        return None

    reasons: dict[str, str] = {}
    for item in result.get("strategies") or []:
        rule = str(item.get("rule") or "")
        reason = str(item.get("reason") or "").strip()
        if rule in rules and reason:
            reasons[rule] = reason[:300]
    if not reasons:
        return None

    return [
        {
            **step,
            "reason": reasons.get(step["rule"], step["reason"]),
            "source": "gemini" if step["rule"] in reasons else "deterministic",
        }
        for step in steps
    ]


def _normalized_name(user) -> str:
    return " ".join((user.get_full_name() or "").lower().split())
