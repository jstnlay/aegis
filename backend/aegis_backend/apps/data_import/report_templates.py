"""
Formal report templates for the controlled exports.

The exporters already carry the authorized rows; this module supplies the
document shell around them: school letterhead, title, scope, column widths,
summary and signature labels. Templates are code, reviewed with the app, not
editable data.

The print layout follows the school's supplied sample (letterhead, title,
metadata, overview, table, signatures) with school fields. It is deliberately
not a pixel-perfect DepEd SF2/SF9 form.

Titles are role-aware because the same rows read differently to each caller:
an administrator downloads the school-wide report, a student downloads their
own. A missing role-specific title falls back to the kind's neutral title.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.utils import timezone

from .constants import ExportType

DEFAULT_SCHOOL_NAME = "His Care Christian Institute"
DEFAULT_CAMPUS_LINE = "of Santa Maria, Sto. Tomas Batangas Inc."

#: Human labels for the export columns. CSV keeps the raw, re-importable keys;
#: the PDF and XLSX are documents a person reads, so they use these instead of
#: `student_id` / `grade_level`. An unlisted column falls back to a title-cased
#: key, so a new export still renders without touching this table.
COLUMN_LABELS: dict[str, str] = {
    "student_id": "Student ID",
    "student_name": "Student Name",
    "student_number": "Student No.",
    "grade_level": "Grade Level",
    "section": "Section",
    "subject_assignment": "Subject Assignment ID",
    "subject_code": "Subject Code",
    "subject_name": "Subject",
    "grading_period": "Grading Period",
    "score": "Score",
    "letter_grade": "Letter Grade",
    "remarks": "Remarks",
    "status": "Status",
    "encoded_by": "Encoded By",
    "date": "Date",
    "recorded_by": "Recorded By",
    "enrollment_date": "Enrollment Date",
    "is_active": "Active",
    "attendance_present": "Present",
    "attendance_late": "Late",
    "attendance_absent": "Absent",
    "attendance_total": "Attendance Total",
    "grades_recorded": "Grades Recorded",
    "grade_average": "Grade Average",
    "item": "Item",
    "detail": "Detail",
    "first_name": "First Name",
    "last_name": "Last Name",
    "email": "Email",
    "guardian_contact": "Guardian Contact",
    "date_of_birth": "Date of Birth",
    "session_date": "Session Date",
    "session_time": "Session Time",
    "session_type": "Session Type",
    "concern_categories": "Concern Categories",
    "session_notes": "Session Notes",
    "priority_level": "Priority Level",
    "recommendations": "Recommendations",
    "next_session_date": "Next Session Date",
    "access_code": "Access Code",
    "expires_at": "Expires At",
}


def column_label(column: str) -> str:
    """The display label for an export column, never the raw database key."""
    return COLUMN_LABELS.get(column) or column.replace("_", " ").title()


@dataclass(frozen=True)
class ReportTemplate:
    """The formal shell for one export kind."""

    key: str
    title: str
    column_weights: tuple[int, ...]
    signature_labels: tuple[str, str]


# Neutral titles used when no role-specific title applies (the guidance report
# is already one student's document, the counseling list is administrative).
_TITLES: dict[tuple[str, str | None], str] = {
    (ExportType.GRADES, "admin"): "School-Wide Grade Report",
    (ExportType.GRADES, "faculty"): "Subject Performance Report",
    (ExportType.GRADES, "guidance"): "Guidance Grade Report",
    (ExportType.GRADES, "student"): "My Grade Report",
    (ExportType.GRADES, "parent"): "Child Grade Report",
    (ExportType.ATTENDANCE, "admin"): "School-Wide Attendance Report",
    (ExportType.ATTENDANCE, "faculty"): "Attendance Report",
    (ExportType.ATTENDANCE, "guidance"): "Guidance Attendance Report",
    (ExportType.ATTENDANCE, "student"): "My Attendance Report",
    (ExportType.ATTENDANCE, "parent"): "Child Attendance Report",
    (ExportType.STUDENTS, "admin"): "Student Masterlist",
    (ExportType.ADVISORY, "faculty"): "Advisory Class Summary",
    (ExportType.GUIDANCE_REPORT, None): "Student Guidance Report",
    (ExportType.GUIDANCE_RECORDS, "admin"): "Counseling Records Report",
}

#: Titles for export kinds that are not a controlled `ExportType`, keyed by the
#: raw kind string the caller passes. The bulk-onboarding handout is the only
#: one: it renders through this same shell with its own columns and rows.
_TYPE_TITLES = {"student_codes": "Student Activation Codes"}

_FALLBACK_TITLES = {
    ExportType.GRADES: "Grade Report",
    ExportType.ATTENDANCE: "Attendance Report",
    ExportType.STUDENTS: "Student Report",
    ExportType.ADVISORY: "Advisory Class Summary",
    ExportType.GUIDANCE_REPORT: "Student Guidance Report",
    ExportType.GUIDANCE_RECORDS: "Counseling Records Report",
}

# Relative widths, in the same order as the export's column map. A missing or
# short tuple falls back to equal widths, so a new export kind still renders.
_COLUMN_WEIGHTS: dict[str, tuple[int, ...]] = {
    ExportType.GRADES: (12, 18, 10, 12, 9, 16, 11, 7, 8, 18, 8, 14),
    ExportType.ATTENDANCE: (12, 18, 14, 10, 8, 14),
    ExportType.STUDENTS: (12, 20, 10, 14, 12, 8),
    ExportType.ADVISORY: (10, 18, 10, 12, 8, 8, 8, 8, 8, 8),
    ExportType.GUIDANCE_REPORT: (14, 22, 44, 12),
    ExportType.GUIDANCE_RECORDS: (12, 12, 8, 12, 18, 22, 9, 16, 11, 8),
}

_SIGNATURES = {
    ExportType.GRADES: ("Prepared by", "Reviewed by"),
    ExportType.ATTENDANCE: ("Prepared by", "Reviewed by"),
    ExportType.STUDENTS: ("Prepared by", "Reviewed by"),
    ExportType.ADVISORY: ("Class Adviser", "Reviewed by"),
    ExportType.GUIDANCE_REPORT: ("Prepared by", "Guidance Counselor"),
    ExportType.GUIDANCE_RECORDS: ("Prepared by", "Reviewed by"),
}


def template_for(export_type: str, role: str | None = None) -> ReportTemplate:
    """Return the formal template for one export kind and caller role."""
    title = (
        _TITLES.get((export_type, role))
        or _TITLES.get((export_type, None))
        or _TYPE_TITLES.get(export_type)
        # A kind with no registered title still renders with a readable one
        # rather than raising: a missing title is a cosmetic gap, not a 500.
        or _FALLBACK_TITLES.get(export_type)
        or str(export_type).replace("_", " ").title()
    )
    weights = _COLUMN_WEIGHTS.get(export_type, ())
    return ReportTemplate(
        key=str(export_type),
        title=title,
        column_weights=weights,
        signature_labels=_SIGNATURES.get(
            export_type, ("Prepared by", "Reviewed by")
        ),
    )


def school_name() -> str:
    return str(getattr(settings, "AEGIS_SCHOOL_NAME", DEFAULT_SCHOOL_NAME))


def campus_line() -> str:
    return str(getattr(settings, "AEGIS_SCHOOL_CAMPUS_LINE", DEFAULT_CAMPUS_LINE))


def generated_at_text(value: datetime | None = None) -> str:
    moment = value or timezone.localtime()
    return moment.strftime("%d %b %Y %H:%M")


def _numeric(value) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _count_label(count: int, singular: str) -> str:
    """`1 RECORD` / `2 RECORDS`: a value and its label, read as one metric."""
    return f"{count} {singular}" if count == 1 else f"{count} {singular}S"


def summary_lines(export_type: str, rows: list[dict]) -> list[str]:
    """
    Build the overview line printed at the TOP of the XLSX/PDF report.

    Uppercase and value-first ("238 STUDENTS") so the figure reads as a label
    before the eye reaches the table. Every figure comes from the same rows as
    the table, so it can never describe a different query. A missing value
    stays missing: a blank grade average is "NO SCORED GRADES", never 0.00.
    CSV keeps the raw rows and carries no summary at all.
    """
    count = len(rows)
    if export_type == ExportType.GRADES:
        scores = [n for n in (_numeric(r.get("score")) for r in rows) if n is not None]
        if scores:
            average = sum(scores) / len(scores)
            return [
                f"{_count_label(count, 'RECORD')} · AVERAGE SCORE {average:.2f}"
            ]
        return [f"{_count_label(count, 'RECORD')} · NO SCORED GRADES"]

    if export_type == ExportType.ATTENDANCE:
        present = sum(1 for r in rows if r.get("status") == "present")
        late = sum(1 for r in rows if r.get("status") == "late")
        absent = sum(1 for r in rows if r.get("status") == "absent")
        total = present + late + absent
        if not total:
            return [_count_label(count, "RECORD")]
        rate = (present + late) / total * 100
        return [
            f"{_count_label(count, 'RECORD')} · PRESENT {present} · LATE {late} "
            f"· ABSENT {absent} · RATE {rate:.1f}%"
        ]

    if export_type == ExportType.ADVISORY:
        averages = [
            n
            for n in (_numeric(r.get("grade_average")) for r in rows)
            if n is not None
        ]
        if averages:
            average = sum(averages) / len(averages)
            return [
                f"{_count_label(count, 'STUDENT')} · CLASS GRADE AVERAGE "
                f"{average:.2f}"
            ]
        return [f"{_count_label(count, 'STUDENT')} · NO SCORED GRADES"]

    if export_type == ExportType.STUDENTS:
        return [_count_label(count, "STUDENT")]

    return [_count_label(count, "ENTRY")]


def report_context(
    *,
    role: str | None = None,
    scope: str = "",
    prepared_by: str = "",
    generated_at: datetime | date | None = None,
) -> dict:
    """Normalize the caller-supplied metadata the renderers print."""
    moment = generated_at if isinstance(generated_at, datetime) else None
    return {
        "role": role,
        "scope": scope,
        "prepared_by": prepared_by,
        "generated_at": generated_at_text(moment),
        "school_name": school_name(),
        "campus_line": campus_line(),
    }
