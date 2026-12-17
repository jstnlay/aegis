"""
Phase 9 analytics aggregation services.

Provides role-controlled backend aggregation APIs.
Admin gets aggregated/anonymized only.

PH9.12 boundary: Admin sees aggregated/anonymized data only unless
explicit approved access exists.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from django.db.models import Avg, Count, Q
from django.db.models.functions import TruncDate
from django.utils import timezone


def _scope_academic_year(academic_year_id=None):
    """Return academic year filter dict (or empty)."""
    if academic_year_id:
        return {"academic_year_id": academic_year_id}
    return {}


def _scope_term(term_id=None):
    """Return the global-term filter dict (or empty).

    Every aggregate that reads Grade, AttendanceRecord or RiskAlert takes
    this, so a caller can pin a dashboard to one term and no query can mix
    rows from two. Omitting it deliberately includes every term, which is what
    the "all terms" trend in the reports needs: Term 1 to Term 3 plus the
    previous school year.
    """
    if term_id:
        return {"term_id": term_id}
    return {}


def months_ago(months=None, today=None):
    """The first day of the month ``months`` months before ``today``.

    A calendar-month window, not a 30-day approximation: "last 6 months" on a
    trend chart must not drift by a few days depending on today's date.
    """
    if not months:
        return None
    anchor = today or timezone.localdate()
    month_index = anchor.year * 12 + (anchor.month - 1) - int(months)
    year, month = divmod(month_index, 12)
    return date(year, month + 1, 1)


def _scope_grade_months(months=None):
    """Filter finalized grades to grading periods ending inside the window."""
    cutoff = months_ago(months)
    if cutoff is None:
        return {}
    return {"grading_period__end_date__gte": cutoff}


def student_academic_metrics(student_profile, term_id=None) -> dict[str, Any]:
    """
    Aggregated academic metrics for a single student.

    Role-safe: caller must verify access before invoking.
    """
    from apps.academics.models import Grade

    grades = Grade.objects.filter(
        student=student_profile,
        score__isnull=False,
        status="finalized",
        **_scope_term(term_id),
    ).select_related("subject_assignment__subject", "grading_period")

    if not grades.exists():
        return {"student_id": str(student_profile.id), "has_data": False}

    avg_score = grades.aggregate(avg=Avg("score"))["avg"]
    total_subjects = grades.values("subject_assignment").distinct().count()
    latest_period = (
        grades.select_related("grading_period")
        .order_by("-grading_period__order")
        .first()
    )

    return {
        "student_id": str(student_profile.id),
        "student_name": student_profile.user.get_full_name(),
        "has_data": True,
        "overall_average": round(float(avg_score), 2) if avg_score is not None else None,
        "total_subjects": total_subjects,
        "latest_period": latest_period.grading_period.name if latest_period else None,
        "latest_period_average": avg_score is not None and round(float(avg_score), 2) or None,
    }


def student_period_trend(
    student_profile, term_id=None, months=None
) -> dict[str, Any]:
    """
    Real per-grading-period averages for one student.

    PH11.10. ``student_academic_metrics`` reports a single overall average and a
    ``latest_period_average`` that is computed from that *same* overall average —
    it is not a per-period figure, so it cannot stand in for a trend. This
    aggregates the actual finalized grades per period instead.

    Periods are ordered by ``GradingPeriod.order``, the field the academics app
    already orders by, rather than by name: "Second Term" sorts before "First
    Term" alphabetically. When more than one term is read, each bucket also
    carries its term and academic year so the same period name in two school
    years cannot be mistaken for one point.
    """
    from apps.academics.models import Grade

    rows = list(
        Grade.objects.filter(
            student=student_profile,
            status="finalized",
            **_scope_term(term_id),
            **_scope_grade_months(months),
        )
        .values(
            "grading_period__id",
            "grading_period__name",
            "grading_period__order",
            "grading_period__end_date",
            "grading_period__academic_term__name",
            "grading_period__academic_term__academic_year",
            "grading_period__academic_year__name",
            "score",
        )
        .order_by("grading_period__end_date", "grading_period__order")
    )

    return {
        "student_id": str(student_profile.id),
        "has_data": bool(rows),
        "periods": _period_buckets(rows),
    }


def _period_buckets(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Collapse per-grade rows into per-period averages, ordered by date then order.

    A period averages only the grades that carry a score; `grade_count` reports
    how many did, so a caller can tell a low-scoring period from an unscored
    one. `average` is None when nothing was scored.

    The term fields are passed through so an all-terms chart can label
    "1st Quarter · 2025-2026" and "1st Quarter · 2026-2027" as two points
    instead of drawing the same name twice.
    """
    buckets: dict[str, dict[str, Any]] = {}
    for row in rows:
        bucket = buckets.setdefault(
            row["grading_period__id"],
            {
                "period_id": str(row["grading_period__id"]),
                "period": row["grading_period__name"],
                "order": row["grading_period__order"],
                "end_date": (
                    row["grading_period__end_date"].isoformat()
                    if row.get("grading_period__end_date")
                    else None
                ),
                "term": row.get("grading_period__academic_term__name"),
                "academic_year": (
                    row.get("grading_period__academic_term__academic_year")
                    or row.get("grading_period__academic_year__name")
                ),
                "scores": [],
            },
        )
        if row["score"] is not None:
            bucket["scores"].append(float(row["score"]))

    return [
        {
            "period_id": bucket["period_id"],
            "period": bucket["period"],
            "order": bucket["order"],
            "end_date": bucket["end_date"],
            "term": bucket["term"],
            "academic_year": bucket["academic_year"],
            "average": (
                round(sum(bucket["scores"]) / len(bucket["scores"]), 2)
                if bucket["scores"]
                else None
            ),
            "grade_count": len(bucket["scores"]),
        }
        for bucket in sorted(
            buckets.values(),
            key=lambda entry: (entry["end_date"] or "", entry["order"]),
        )
    ]


def student_attendance_trend(
    student_profile, from_date=None, to_date=None, term_id=None
) -> dict[str, Any]:
    """
    Per-day present / late / absent counts for one student.

    PH11.10. ``student_attendance_summary`` returns whole-period totals, so it
    cannot plot attendance over time; ``/attendance/summary/`` returns per-section
    counts with no date dimension at all. This aggregates the real
    ``AttendanceRecord`` rows by date.

    Days with no record are absent from ``days`` rather than being emitted with
    zeroes. A school day on which nothing was recorded is a gap in the data, not
    a day the student was absent, and filling it would assert an absence that
    was never recorded.

    Days are ordered ascending by date. When no range is supplied the full record
    history is returned; the caller is responsible for bounding it.
    """
    from apps.attendance.models import AttendanceRecord

    records = AttendanceRecord.objects.filter(
        student=student_profile, **_scope_term(term_id)
    )
    if from_date is not None:
        records = records.filter(date__gte=from_date)
    if to_date is not None:
        records = records.filter(date__lte=to_date)

    buckets: dict[Any, dict[str, int]] = {}
    for record_date, status in records.values_list("date", "status"):
        bucket = buckets.setdefault(
            record_date, {"present": 0, "late": 0, "absent": 0}
        )
        if status in bucket:
            bucket[status] += 1

    days = [
        {
            "date": day.isoformat(),
            "present": counts["present"],
            "late": counts["late"],
            "absent": counts["absent"],
            "total": counts["present"] + counts["late"] + counts["absent"],
        }
        for day, counts in sorted(buckets.items())
    ]

    return {
        "student_id": str(student_profile.id),
        "has_data": bool(days),
        "days": days,
    }


def school_wide_period_trend(
    academic_year_id=None, term_id=None, months=None
) -> dict[str, Any]:
    """
    Per-grading-period averages across every student.

    PH11.10. The school-wide counterpart of ``student_period_trend``, for the
    "school-wide academic performance" visual reports the specification asks for.
    Same treatment of empty periods: reported with ``average: None``, never
    zero-filled.

    Omit ``term_id`` to read every term the school has — Term 1 to Term 3 and
    earlier school years — which is the all-terms trend the panel asked for.
    ``months`` keeps only grading periods that ended inside that window.
    """
    from apps.academics.models import Grade

    filters = {
        "status": "finalized",
        **_scope_term(term_id),
        **_scope_grade_months(months),
    }
    if academic_year_id:
        filters["subject_assignment__academic_year_id"] = academic_year_id

    rows = list(
        Grade.objects.filter(**filters)
        .values(
            "grading_period__id",
            "grading_period__name",
            "grading_period__order",
            "grading_period__end_date",
            "grading_period__academic_term__name",
            "grading_period__academic_term__academic_year",
            "grading_period__academic_year__name",
            "score",
        )
        .order_by("grading_period__end_date", "grading_period__order")
    )

    return {"periods": _period_buckets(rows)}


def school_wide_attendance_trend(
    from_date=None, to_date=None, term_id=None
) -> dict[str, Any]:
    """
    Per-day present / late / absent counts across every student.

    PH11.10. School-wide counterpart of ``student_attendance_trend``. Aggregate
    counts only — no student is identified, which is what NFR-010 requires of an
    administrator-facing view.
    """
    from apps.attendance.models import AttendanceRecord

    records = AttendanceRecord.objects.filter(**_scope_term(term_id))
    if from_date is not None:
        records = records.filter(date__gte=from_date)
    if to_date is not None:
        records = records.filter(date__lte=to_date)

    buckets: dict[Any, dict[str, int]] = {}
    for record_date, status in records.values_list("date", "status"):
        bucket = buckets.setdefault(
            record_date, {"present": 0, "late": 0, "absent": 0}
        )
        if status in bucket:
            bucket[status] += 1

    days = [
        {
            "date": day.isoformat(),
            "present": counts["present"],
            "late": counts["late"],
            "absent": counts["absent"],
            "total": counts["present"] + counts["late"] + counts["absent"],
        }
        for day, counts in sorted(buckets.items())
    ]

    return {"days": days}


def school_wide_attendance_by_term(term_id=None) -> dict[str, Any]:
    """
    Every term with its monthly attendance breakdown.

    The attendance explorer asks two questions at once: which terms have data,
    and how did the selected term move month by month. This service answers
    both from one pass per term. A term with no records is still returned, with
    ``total: 0`` and an empty ``months`` list, so the UI can say "no attendance
    recorded" instead of hiding the term or drawing a zero trend.

    Aggregate counts only; no student is identified.
    """
    from apps.academics.models import AcademicTerm
    from apps.attendance.models import AttendanceRecord

    terms = AcademicTerm.objects.order_by("start_date", "name")
    if term_id is not None:
        terms = terms.filter(pk=term_id)

    result = []
    for term in terms:
        if term.start_date and term.end_date:
            records = AttendanceRecord.objects.filter(
                date__gte=term.start_date, date__lte=term.end_date
            )
        else:
            records = AttendanceRecord.objects.filter(term=term)

        totals = {"present": 0, "late": 0, "absent": 0}
        months: dict[str, dict[str, Any]] = {}
        for record_date, status in records.values_list("date", "status"):
            if status not in totals:
                continue
            totals[status] += 1
            key = record_date.strftime("%Y-%m")
            bucket = months.setdefault(
                key,
                {
                    "month": key,
                    "label": record_date.strftime("%b %Y"),
                    "present": 0,
                    "late": 0,
                    "absent": 0,
                },
            )
            bucket[status] += 1

        total = totals["present"] + totals["late"] + totals["absent"]
        month_rows = []
        for key in sorted(months):
            bucket = months[key]
            month_total = (
                bucket["present"] + bucket["late"] + bucket["absent"]
            )
            month_rows.append(
                {
                    **bucket,
                    "total": month_total,
                    "attendance_rate": (
                        round((bucket["present"] + bucket["late"]) / month_total, 4)
                        if month_total
                        else None
                    ),
                }
            )

        result.append(
            {
                "term_id": str(term.id),
                "term_name": term.name,
                "academic_year": term.academic_year,
                "is_active": term.is_active,
                "start_date": term.start_date.isoformat() if term.start_date else None,
                "end_date": term.end_date.isoformat() if term.end_date else None,
                "present": totals["present"],
                "late": totals["late"],
                "absent": totals["absent"],
                "total": total,
                "attendance_rate": (
                    round((totals["present"] + totals["late"]) / total, 4)
                    if total
                    else None
                ),
                "months": month_rows,
            }
        )

    return {"terms": result}


def _months_between(start_date, end_date):
    """Every calendar month key inside two dates, inclusive."""
    if not start_date or not end_date or start_date > end_date:
        return []
    index = start_date.year * 12 + (start_date.month - 1)
    last = end_date.year * 12 + (end_date.month - 1)
    keys = []
    while index <= last:
        year, month = divmod(index, 12)
        keys.append(f"{year}-{month + 1:02d}")
        index += 1
    return keys


def data_coverage() -> dict[str, Any]:
    """
    Read-only coverage report: what data the trends and reports can read.

    For every academic term it reports finalized grades, attendance rows per
    month, sections with attendance, and section-months with no attendance.
    It also names the latest completed import per dataset. Aggregate counts
    only; no student is identified.
    """
    from apps.academics.models import AcademicTerm, Grade, Section
    from apps.attendance.models import AttendanceRecord
    from apps.data_import.constants import ImportType, JobStatus
    from apps.data_import.models import ImportJob

    terms = []
    for term in AcademicTerm.objects.order_by("start_date", "name"):
        grades = Grade.objects.filter(term=term)
        if term.start_date and term.end_date:
            records = AttendanceRecord.objects.filter(
                date__gte=term.start_date, date__lte=term.end_date
            )
            month_keys = _months_between(term.start_date, term.end_date)
        else:
            records = AttendanceRecord.objects.filter(term=term)
            month_keys = []

        month_counts: dict[str, dict[str, Any]] = {}
        observed: set[tuple[Any, str]] = set()
        section_ids: set[Any] = set()
        for record_date, status, section_id in records.values_list(
            "date", "status", "section_id"
        ):
            if status not in ("present", "late", "absent"):
                continue
            section_ids.add(section_id)
            key = record_date.strftime("%Y-%m")
            bucket = month_counts.setdefault(
                key,
                {
                    "month": key,
                    "label": record_date.strftime("%b %Y"),
                    "count": 0,
                },
            )
            bucket["count"] += 1
            observed.add((section_id, key))

        sections = list(
            Section.objects.filter(academic_year__name=term.academic_year)
            .select_related("grade_level")
            .order_by("grade_level__level_number", "name")
        )
        missing_attendance = []
        if term.start_date and term.end_date:
            for section in sections:
                for key in month_keys:
                    if (section.id, key) not in observed:
                        missing_attendance.append(
                            {
                                "month": key,
                                "section_id": str(section.id),
                                "section_name": section.name,
                                "grade_level": section.grade_level.name,
                            }
                        )

        month_rows = [month_counts[key] for key in sorted(month_counts)]
        term_section_ids = {section.id for section in sections}
        terms.append(
            {
                "term_id": str(term.id),
                "term_name": term.name,
                "academic_year": term.academic_year,
                "is_active": term.is_active,
                "start_date": (
                    term.start_date.isoformat() if term.start_date else None
                ),
                "end_date": term.end_date.isoformat() if term.end_date else None,
                "grade_count": grades.count(),
                "finalized_grade_count": grades.filter(
                    status=Grade.StatusChoices.FINALIZED
                ).count(),
                "attendance_count": records.count(),
                "attendance_months": month_rows,
                "recorded_months": len(month_rows),
                "low_data": len(month_rows) == 1,
                "sections_total": len(sections),
                "sections_with_attendance": len(section_ids & term_section_ids),
                "missing_attendance": missing_attendance,
            }
        )

    latest_imports = []
    for import_type, label in ImportType.CHOICES:
        job = (
            ImportJob.objects.filter(
                import_type=import_type, status=JobStatus.COMPLETED
            )
            .order_by("-completed_at", "-created_at")
            .first()
        )
        latest_imports.append(
            {
                "import_type": import_type,
                "label": label,
                "latest_at": (
                    job.completed_at.isoformat()
                    if job and job.completed_at
                    else None
                ),
                "file_name": job.file.name.rsplit("/", 1)[-1] if job and job.file else None,
            }
        )

    return {"terms": terms, "latest_imports": latest_imports}


def student_attendance_summary(student_profile, term_id=None) -> dict[str, Any]:
    """Attendance summary for a single student."""
    from apps.attendance.models import AttendanceRecord

    records = AttendanceRecord.objects.filter(
        student=student_profile, **_scope_term(term_id)
    )
    total = records.count()
    if total == 0:
        return {"student_id": str(student_profile.id), "has_data": False}

    present = records.filter(status="present").count()
    late = records.filter(status="late").count()
    absent = records.filter(status="absent").count()

    return {
        "student_id": str(student_profile.id),
        "has_data": True,
        "total_days": total,
        "present_days": present,
        "late_days": late,
        "absent_days": absent,
        "attendance_rate": round((present + late) / total, 4),
        "late_rate": round(late / total, 4),
        "absence_rate": round(absent / total, 4),
    }


def section_performance(
    section, academic_year_id=None, term_id=None, months=None
) -> dict[str, Any]:
    """Aggregated performance metrics for a section."""
    from apps.academics.models import Grade

    filters = {
        "subject_assignment__section": section,
        **_scope_term(term_id),
        **_scope_grade_months(months),
    }
    if academic_year_id:
        filters["subject_assignment__academic_year_id"] = academic_year_id

    grades = Grade.objects.filter(**filters, score__isnull=False, status="finalized")

    stats = grades.aggregate(
        avg=Avg("score"),
        count=Count("id"),
    )

    total_students = section.enrollments.filter(
        is_active=True,
        **({"academic_year_id": academic_year_id} if academic_year_id else {}),
    ).count()

    return {
        "section_id": str(section.id),
        "section_name": section.name,
        "grade_level": section.grade_level.name,
        "total_students": total_students,
        # `is not None`: a section averaging exactly 0 has a real average, and
        # truthiness would report it as "no data".
        "grade_average": (
            round(float(stats["avg"]), 2) if stats["avg"] is not None else None
        ),
        "total_grades": stats["count"],
    }


def grade_level_comparison(term_id=None, months=None) -> dict[str, Any]:
    """Compare average performance across grade levels."""
    from apps.academics.models import Grade, GradeLevel

    results = []
    for gl in GradeLevel.objects.all():
        grades = Grade.objects.filter(
            subject_assignment__section__grade_level=gl,
            score__isnull=False,
            status="finalized",
            **_scope_term(term_id),
            **_scope_grade_months(months),
        )
        avg = grades.aggregate(avg=Avg("score"))["avg"]
        results.append({
            "grade_level_id": str(gl.id),
            "grade_level_name": gl.name,
            # `is not None`: a grade level whose finalized grades average 0
            # still has an average. `if avg` reported it as missing.
            "average": round(float(avg), 2) if avg is not None else None,
            "grade_count": grades.count(),
        })
    return {"grade_levels": results}


def subject_trends(academic_year_id=None, term_id=None, months=None) -> dict[str, Any]:
    """Subject performance trends, keyed by grading-period id.

    PH11.10 keyed this by period *name*, which collides as soon as two academic
    years are read: both have a "1st Quarter", and averaging them together was a
    wrong figure. The response now carries the period metadata alongside the
    averages, so an all-terms chart can label "1st Quarter · 2025-2026" and
    "1st Quarter · 2026-2027" as two points.
    """
    from apps.academics.models import Grade

    filters = {
        "score__isnull": False,
        "status": "finalized",
        **_scope_term(term_id),
        **_scope_grade_months(months),
    }
    if academic_year_id:
        filters["subject_assignment__academic_year_id"] = academic_year_id

    rows = list(
        Grade.objects.filter(**filters)
        .values(
            "subject_assignment__subject__code",
            "grading_period__id",
            "grading_period__name",
            "grading_period__order",
            "grading_period__end_date",
            "grading_period__academic_term__name",
            "grading_period__academic_term__academic_year",
            "grading_period__academic_year__name",
            "score",
        )
        .order_by("grading_period__end_date", "grading_period__order")
    )

    periods: dict[str, dict[str, Any]] = {}
    scores: dict[str, dict[str, list[float]]] = {}
    for row in rows:
        period_id = row["grading_period__id"]
        periods.setdefault(
            period_id,
            {
                "period_id": str(period_id),
                "period": row["grading_period__name"],
                "order": row["grading_period__order"],
                "end_date": (
                    row["grading_period__end_date"].isoformat()
                    if row.get("grading_period__end_date")
                    else None
                ),
                "term": row.get("grading_period__academic_term__name"),
                "academic_year": (
                    row.get("grading_period__academic_term__academic_year")
                    or row.get("grading_period__academic_year__name")
                ),
            },
        )
        scores.setdefault(row["subject_assignment__subject__code"], {}).setdefault(
            period_id, []
        ).append(float(row["score"]))

    return {
        "subject_trends": {
            code: {
                str(period_id): round(sum(values) / len(values), 2)
                for period_id, values in by_period.items()
            }
            for code, by_period in scores.items()
        },
        "periods": sorted(
            periods.values(),
            key=lambda entry: (entry["end_date"] or "", entry["order"]),
        ),
    }


def school_wide_aggregates(term_id=None) -> dict[str, Any]:
    """School-wide aggregate metrics (anonymized for admin)."""
    from apps.academics.models import Grade, GradeLevel
    from apps.accounts.models import StudentProfile

    total_students = StudentProfile.objects.filter(
        is_active=True, **_scope_term(term_id)
    ).count()
    avg_grade = Grade.objects.filter(
        score__isnull=False, status="finalized", **_scope_term(term_id)
    ).aggregate(avg=Avg("score"))["avg"]

    return {
        "total_students": total_students,
        # `is not None`, not truthiness: a school whose finalized grades all
        # average 0 has a real 0.00% average, and `if avg_grade` would have
        # reported it as "no data" — the same lie `formatPercent` exists to
        # prevent, committed one layer down where the frontend cannot catch it.
        "overall_grade_average": (
            round(float(avg_grade), 2) if avg_grade is not None else None
        ),
        "grade_levels": GradeLevel.objects.count(),
    }


def risk_distribution(term_id=None) -> dict[str, Any]:
    """Distribution of risk levels across students (from latest RiskScore).

    Also returns two alert aggregates for the admin dashboard: the number of
    unresolved alerts and a 30-day daily trend. Both are counts only, so
    NFR-010's anonymisation rule holds without a display-layer decision.
    """
    from apps.guidance.models import RiskAlert, RiskScore

    # Latest RiskScore per student (only READY status)
    latest_scores = set()
    all_scores = RiskScore.objects.filter(
        computation_status="ready", **_scope_term(term_id)
    )
    distribution = {"low": 0, "moderate": 0, "high": 0, "insufficient_data": 0}

    for score in all_scores:
        student_key = str(score.student_id)
        if student_key in latest_scores:
            continue
        latest_scores.add(student_key)
        if score.risk_level:
            distribution[score.risk_level] = distribution.get(score.risk_level, 0) + 1
        else:
            distribution["insufficient_data"] += 1

    today = timezone.localdate()
    start = today - timedelta(days=29)
    per_day = {
        row["day"]: row["count"]
        for row in (
            RiskAlert.objects.filter(created_at__date__gte=start)
            .annotate(day=TruncDate("created_at"))
            .values("day")
            .annotate(count=Count("id"))
        )
    }
    alert_trend = [
        {
            "date": (start + timedelta(days=offset)).isoformat(),
            "count": per_day.get(start + timedelta(days=offset), 0),
        }
        for offset in range(30)
    ]

    return {
        "distribution": distribution,
        "total_with_scores": len(latest_scores),
        "active_alerts": RiskAlert.objects.exclude(
            status=RiskAlert.Status.RESOLVED
        ).count(),
        "alert_trend": alert_trend,
    }


def low_performance_students(
    threshold=75, limit=20, term_id=None
) -> list[dict[str, Any]]:
    """Students with lowest current-term grade averages."""
    from apps.academics.models import Grade

    # Group grades by student and compute average
    grade_rows = (
        Grade.objects.filter(
            score__isnull=False, status="finalized", **_scope_term(term_id)
        )
        .select_related("student__user")
    )

    student_scores = {}
    for g in grade_rows:
        sid = str(g.student_id)
        student_scores.setdefault(sid, {"name": g.student.user.get_full_name(), "scores": []})
        student_scores[sid]["scores"].append(float(g.score))

    result = []
    for sid, data in student_scores.items():
        if not data["scores"]:
            continue
        avg = sum(data["scores"]) / len(data["scores"])
        if avg < threshold:
            result.append({
                "student_id": sid,
                "student_name": data["name"],
                "average": round(avg, 2),
            })

    result.sort(key=lambda x: x["average"])
    return result[:limit]


# ---------------------------------------------------------------------------
# Forecasting (predictive mode)
# ---------------------------------------------------------------------------
#
# A forecast is a straight-line projection of a monthly series. It is
# deliberately simple and deliberately honest: when the series has fewer than
# three points the endpoint answers "no estimate" instead of projecting from
# noise. The sample dashboard this mirrors says "no estimate yet, as no
# monthly reporting coverage has been confirmed", and that is the same claim.

#: Metrics that can be forecast, with the unit of the returned estimate.
FORECAST_METRICS: dict[str, str] = {
    "grade_average": "percent",
    "attendance_rate": "percent",
    "risk_alerts": "count",
}

#: Forecast horizons in months.
FORECAST_HORIZONS = (1, 3, 6, 12)

#: Minimum number of monthly points before a projection is offered.
MIN_FORECAST_POINTS = 3


def _series_grade_average(term_id=None) -> list[tuple[str, float]]:
    """Mean finalized grade score per month, by the period's end month."""
    from apps.academics.models import Grade

    buckets: dict[str, list[float]] = {}
    for score, end_date in Grade.objects.filter(
        status="finalized", score__isnull=False, **_scope_term(term_id)
    ).values_list("score", "grading_period__end_date"):
        if end_date is None:
            continue
        buckets.setdefault(end_date.strftime("%Y-%m"), []).append(float(score))
    return [
        (month, sum(values) / len(values))
        for month, values in sorted(buckets.items())
    ]


def _series_attendance_rate(term_id=None) -> list[tuple[str, float]]:
    """Attendance rate (present + late) as a percentage, per month."""
    from apps.attendance.models import AttendanceRecord

    buckets: dict[str, dict[str, int]] = {}
    for record_date, status in AttendanceRecord.objects.filter(
        **_scope_term(term_id)
    ).values_list("date", "status"):
        bucket = buckets.setdefault(
            record_date.strftime("%Y-%m"), {"present": 0, "late": 0, "absent": 0}
        )
        if status in bucket:
            bucket[status] += 1

    series: list[tuple[str, float]] = []
    for month, counts in sorted(buckets.items()):
        total = counts["present"] + counts["late"] + counts["absent"]
        if not total:
            continue
        rate = (counts["present"] + counts["late"]) / total * 100
        series.append((month, rate))
    return series


def _series_risk_alerts(term_id=None) -> list[tuple[str, float]]:
    """Number of risk alerts opened per month."""
    from apps.guidance.models import RiskAlert

    buckets: dict[str, int] = {}
    for created_at in RiskAlert.objects.filter(
        **_scope_term(term_id)
    ).values_list("created_at", flat=True):
        month = created_at.strftime("%Y-%m")
        buckets[month] = buckets.get(month, 0) + 1
    return sorted((month, float(count)) for month, count in buckets.items())


_SERIES_BUILDERS = {
    "grade_average": _series_grade_average,
    "attendance_rate": _series_attendance_rate,
    "risk_alerts": _series_risk_alerts,
}


def forecast(metric: str, months: int, term_id=None) -> dict[str, Any]:
    """
    Project `metric` `months` months ahead from its monthly series.

    The projection is a least-squares straight line through the observed
    points. It is a projection, not a prediction: the response names the
    coverage it was drawn from, and a series with fewer than three points
    answers `insufficient_data` with no estimate at all.
    """
    builder = _SERIES_BUILDERS.get(metric)
    if builder is None:
        raise ValueError(f"unknown forecast metric: {metric}")

    series = builder(term_id)
    points = [value for _, value in series]
    coverage = {
        "points": len(points),
        "from": series[0][0] if series else None,
        "to": series[-1][0] if series else None,
    }
    payload = {
        "metric": metric,
        "months": months,
        "unit": FORECAST_METRICS[metric],
        "coverage": coverage,
        "series": [{"month": month, "value": value} for month, value in series],
    }

    if len(points) < MIN_FORECAST_POINTS:
        payload.update(
            {
                "estimate": None,
                "insufficient_data": True,
                "trend": "unknown",
                "reason": (
                    "Not enough months on record to project from. "
                    f"{MIN_FORECAST_POINTS} monthly points are needed."
                ),
            }
        )
        return payload

    count = len(points)
    mean_x = (count - 1) / 2
    mean_y = sum(points) / count
    numerator = sum(
        (index - mean_x) * (value - mean_y) for index, value in enumerate(points)
    )
    denominator = sum((index - mean_x) ** 2 for index in range(count))
    slope = numerator / denominator if denominator else 0.0
    intercept = mean_y - slope * mean_x
    estimate = intercept + slope * (count - 1 + months)

    if metric in ("grade_average", "attendance_rate"):
        estimate = max(0.0, min(100.0, estimate))
    elif metric == "risk_alerts":
        estimate = max(0.0, estimate)

    payload.update(
        {
            "estimate": round(estimate, 2),
            "insufficient_data": False,
            "trend": "up" if slope > 0 else ("down" if slope < 0 else "flat"),
            "reason": None,
        }
    )
    return payload
