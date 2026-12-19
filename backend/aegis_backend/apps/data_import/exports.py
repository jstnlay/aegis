"""
Controlled export service (Phase 8.8; FR-016 advisory kind added with
TC-FAC-20).

Builds server-authorized, role-scoped querysets for the authorized export
kinds (grades / attendance / students, plus the faculty-only advisory class
summary) and renders them to CSV, XLSX or PDF.  Exports always operate on
server-authorized querysets — never fetch unrestricted rows and filter
afterward.

Design lock-ins:
- Students export is admin-only and anonymized by default (no email, DOB,
  guardian contact, password, hash, or temporary credentials).
- CSV stays a raw, re-importable data file.  XLSX and PDF carry the formal
  report shell (letterhead, title, scope, totals, signatures).
- Fixed column maps.  No arbitrary column selection, no generic
  export-everything endpoint.
- Deterministic ordering so identical DB state yields identical output.
- CSV injection neutralization on leading ``=`` ``+`` ``-`` ``@``.
- Safe, sanitized filenames; no CRLF/header injection.
"""

import csv
import io
import re
import textwrap
from decimal import Decimal
from urllib.parse import quote

from apps.academics.models import Grade
from apps.attendance.models import AttendanceRecord

from .constants import ExportErrorCode, ExportFormat, ExportType, MAX_EXPORT_ROWS

# ---------------------------------------------------------------------------
# CSV injection / filename sanitization
# ---------------------------------------------------------------------------

_CSV_FORMULA_RE = re.compile(r"^[=+\-@\t\r]")

#: Characters never allowed in a generated export filename.
_UNSAFE_FILENAME_RE = re.compile(r"[^\w.\-]")

#: Centralized export column maps, in stable order.
GRADE_EXPORT_COLUMNS = [
    "student_id",
    "student_name",
    "grade_level",
    "section",
    "subject_code",
    "subject_name",
    "grading_period",
    "score",
    "letter_grade",
    "remarks",
    "status",
    "encoded_by",
]

ATTENDANCE_EXPORT_COLUMNS = [
    "student_id",
    "student_name",
    "section",
    "date",
    "status",
    "recorded_by",
]

# Admin-only, anonymized-by-default column set.
STUDENT_EXPORT_COLUMNS = [
    "student_id",
    "student_name",
    "grade_level",
    "section",
    "enrollment_date",
    "is_active",
]

# Faculty-only advisory class summary (FR-016 / TC-FAC-20). One row per
# student in the caller's own class, with that student's attendance counts
# and grade aggregate over the same scope.
ADVISORY_EXPORT_COLUMNS = [
    "student_id",
    "student_name",
    "grade_level",
    "section",
    "attendance_present",
    "attendance_late",
    "attendance_absent",
    "attendance_total",
    "grades_recorded",
    "grade_average",
]

# FR-032 / TC-GUI-09: the guidance report file. One row per reported fact,
# grouped by section, so the export reads as the same document the JSON
# endpoint describes rather than as a table dump of one model.
GUIDANCE_REPORT_COLUMNS = ["section", "item", "detail", "date"]

_COLUMN_MAP = {
    ExportType.GRADES: GRADE_EXPORT_COLUMNS,
    ExportType.ATTENDANCE: ATTENDANCE_EXPORT_COLUMNS,
    ExportType.STUDENTS: STUDENT_EXPORT_COLUMNS,
    ExportType.ADVISORY: ADVISORY_EXPORT_COLUMNS,
    ExportType.GUIDANCE_REPORT: GUIDANCE_REPORT_COLUMNS,
}

# ---------------------------------------------------------------------------
# Round-trip (re-importable) exports (PH12 — TC-ADM-03/04/05, FR-037).
#
# The QA cycle-3 log failed each "import an exported file" row because the
# exporter's human-readable columns are not the importer's schema (e.g. the
# attendance export carries ``recorded_by``/``student_name`` while
# ATTENDANCE_ALLOWED_COLUMNS is the four required columns only).  A round-trip
# export emits exactly the columns the matching importer accepts
# (``importers/base.py``), so the exported file re-imports without edits.
# Server-controlled columns (``recorded_by``, ``counselor``) stay out by the
# same anti-forgery rule the importer enforces.
# ---------------------------------------------------------------------------

#: Grades importer schema: required + optional (see GRADE_ALLOWED_COLUMNS).
GRADE_ROUNDTRIP_COLUMNS = [
    "student_id",
    "grading_period",
    "score",
    "subject_assignment",
    "section",
    "subject_code",
    "letter_grade",
    "remarks",
]

#: Attendance importer schema (see ATTENDANCE_ALLOWED_COLUMNS).
ATTENDANCE_ROUNDTRIP_COLUMNS = ["student_id", "section", "date", "status"]

# Admin round-trip student file: the official student list the importer
# requires, so identity columns (email, first_name, last_name) are present
# here.  This is the "more than anonymized" variant of the design lock-in
# above: it stays admin-only and arrives only through the opt-in
# ``?schema=reimport`` request on the admin-only students export.
# shortcut: no consent gate on identity columns; upgrade when the TC-ADM-17
# explicit-consent decision lands (see constants.py PH8.8 consent note).
STUDENT_ROUNDTRIP_COLUMNS = [
    "student_id",
    "first_name",
    "last_name",
    "email",
    "grade_level",
    "section",
    "enrollment_date",
    "guardian_contact",
    "date_of_birth",
]

#: Guidance-records importer schema (see GUIDANCE_ALLOWED_COLUMNS).
GUIDANCE_ROUNDTRIP_COLUMNS = [
    "student_id",
    "session_date",
    "session_time",
    "session_type",
    "concern_categories",
    "session_notes",
    "priority_level",
    "recommendations",
    "next_session_date",
    "status",
]

_ROUNDTRIP_COLUMN_MAP = {
    ExportType.GRADES: GRADE_ROUNDTRIP_COLUMNS,
    ExportType.ATTENDANCE: ATTENDANCE_ROUNDTRIP_COLUMNS,
    ExportType.STUDENTS: STUDENT_ROUNDTRIP_COLUMNS,
    ExportType.GUIDANCE_RECORDS: GUIDANCE_ROUNDTRIP_COLUMNS,
}

# The counseling-record export has a single (re-importable) column set, so its
# standard schema uses the same columns as the round-trip schema.
_COLUMN_MAP[ExportType.GUIDANCE_RECORDS] = GUIDANCE_ROUNDTRIP_COLUMNS


def columns_for(export_type, reimport=False):
    """Look up the render columns for a kind and (optional) round-trip schema."""
    if reimport:
        return _ROUNDTRIP_COLUMN_MAP[export_type]
    return _COLUMN_MAP[export_type]


class ExportError(Exception):
    """Raised when an export cannot be produced (maps to a 4xx/5xx response)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def sanitize_export_cell(value):
    """
    Neutralize leading CSV-injection characters in a single cell.

    Returns the value unchanged unless it begins with ``=`` ``+`` ``-``
    ``@`` tab or CR, in which case a single leading quote is prepended.
    """
    if not value:
        return value
    if _CSV_FORMULA_RE.match(value):
        return "'" + value
    return value


def _format(value):
    """Normalize a raw DB value to a display string (or None)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def safe_export_filename(export_type, file_format, variant=None):
    """
    Build a sanitized, static export filename for the given kind/format.

    ``variant`` (e.g. ``"reimport"``) disambiguates the round-trip schema from
    the default file, so a tester never uploads the wrong-flavor export.
    Filenames are fully server-controlled (no client input), so header/CRLF
    injection is impossible by construction; the sanitizer guards the
    generated name against any stray control characters regardless.
    """
    slug = str(export_type).lower()
    ext = str(file_format).lower()
    base = f"aegis_{slug}_export"
    if variant:
        base = f"{base}_{variant}"
    cleaned = _UNSAFE_FILENAME_RE.sub("_", base).strip("._")
    return f"{cleaned}.{ext}"


def build_content_disposition(filename):
    """
    Build a Content-Disposition header value for a download.

    Uses RFC 5987 ``filename*=`` for safe Unicode transmission and a plain
    ``filename=`` fallback.  A CRLF-free, fully controlled filename makes
    header injection impossible.
    """
    filename = filename.replace('"', "_").replace("\r", "").replace("\n", "")
    encoded = quote(filename)
    return f"attachment; filename=\"{filename}\"; filename*=UTF-8''{encoded}"


def _profile(user):
    """Return the role-specific profile object for a user, or None."""
    try:
        if user.role == "faculty":
            return user.faculty_profile
        if user.role == "student":
            return user.student_profile
        if user.role == "parent":
            return user.parent_profile
        if user.role == "guidance":
            return user.guidance_profile
    except Exception:
        return None
    return None


def _linked_student_ids(user):
    """Return the set of StudentProfile IDs linked to a parent user."""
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


def _faculty_section_ids(faculty_profile):
    """Return section IDs a faculty may access (adviser or assigned subject)."""
    from apps.academics.models import Section

    advised = Section.objects.filter(adviser=faculty_profile).values_list("id", flat=True)
    assigned = faculty_profile.subject_assignments.values_list("section_id", flat=True)
    return set(advised) | set(assigned)


def _ordered_grades(qs):
    return qs.order_by(
        "student__user__last_name",
        "student__user__first_name",
        "grading_period__order",
        "subject_assignment__subject__code",
    )


def _ordered_attendance(qs):
    return qs.order_by(
        "student__user__last_name",
        "student__user__first_name",
        "date",
    )


def _ordered_students(qs):
    return qs.order_by(
        "user__last_name",
        "user__first_name",
        "student_id",
    )


def _ordered_guidance_records(qs):
    """Alphabetize counseling rows by student name, then their session time.

    The old order was date-first, so one student's rows appeared in several
    places through the file. The report reader looks up a student by name, so
    the name is the primary key; the date and time are the tie-breakers, which
    keeps identical DB state producing identical output.
    """
    return qs.order_by(
        "student__user__last_name",
        "student__user__first_name",
        "student__student_id",
        "session_date",
        "session_time",
    )


def _grades_queryset_for(user):
    """Build a server-authorized Grade queryset for the given user."""
    qs = Grade.objects.select_related(
        "student__user",
        "student__grade_level",
        "subject_assignment__subject",
        "subject_assignment__section",
        "grading_period",
        "encoded_by__user",
    )
    if user.role == "admin":
        return _ordered_grades(qs)
    if user.role == "guidance":
        # Matches the existing full-read guidance behavior.
        return _ordered_grades(qs)
    if user.role == "faculty":
        from django.db.models import Q

        fp = _profile(user)
        if fp is None:
            return Grade.objects.none()
        # Adviser reads every subject grade of advisees, not only their own.
        return _ordered_grades(
            qs.filter(
                Q(subject_assignment__faculty=fp)
                | Q(student__section__adviser=fp)
            ).distinct()
        )
    if user.role == "student":
        sp = _profile(user)
        if sp is None:
            return Grade.objects.none()
        return _ordered_grades(qs.filter(student=sp))
    if user.role == "parent":
        ids = _linked_student_ids(user)
        if not ids:
            return Grade.objects.none()
        return _ordered_grades(qs.filter(student_id__in=ids))
    return Grade.objects.none()


def _attendance_queryset_for(user):
    """Build a server-authorized AttendanceRecord queryset for the given user."""
    qs = AttendanceRecord.objects.select_related(
        "student__user",
        "student__grade_level",
        "section",
        "recorded_by__user",
    )
    if user.role == "admin":
        return _ordered_attendance(qs)
    if user.role == "guidance":
        # Matches the existing full-read guidance behavior.
        return _ordered_attendance(qs)
    if user.role == "faculty":
        fp = _profile(user)
        if fp is None:
            return AttendanceRecord.objects.none()
        section_ids = _faculty_section_ids(fp)
        if not section_ids:
            return AttendanceRecord.objects.none()
        return _ordered_attendance(qs.filter(section_id__in=section_ids))
    if user.role == "student":
        sp = _profile(user)
        if sp is None:
            return AttendanceRecord.objects.none()
        return _ordered_attendance(qs.filter(student=sp))
    if user.role == "parent":
        ids = _linked_student_ids(user)
        if not ids:
            return AttendanceRecord.objects.none()
        return _ordered_attendance(qs.filter(student_id__in=ids))
    return AttendanceRecord.objects.none()


def _student_queryset():
    """Build the admin-only anonymized student export queryset."""
    from apps.accounts.models import StudentProfile

    return _ordered_students(
        StudentProfile.objects.select_related("user", "grade_level", "section")
    )


def _guidance_record_queryset():
    """
    Build the admin-only ConsultationRecord export queryset.

    The guidance-records import (`ImportJobViewSet` limits that import to
    admins, `ADMIN_ONLY_IMPORT_TYPES`) carries counseling sessions, so its
    export is admin-scoped on the same term: a counselor's own sessions stay
    reachable through the guidance report export instead.
    """
    from apps.guidance.models import ConsultationRecord

    return _ordered_guidance_records(
        ConsultationRecord.objects.all().select_related("student__user")
    )


def _advisory_queryset_for(user):
    """
    Build the faculty-only advisory class summary queryset.

    One annotated row per student in the sections the caller advises or
    teaches — the same scope the faculty roster uses. Every aggregate is
    restricted to that class, so a student who also appears in another
    faculty's section does not contribute their rows here.

    A student with no attendance rows gets real zero counts (the class has
    recorded none); a student with no scored grades gets a blank average,
    never `0.00`, because "no grades recorded" and "an average of zero" are
    different facts.
    """
    from django.db.models import Avg, Count, Q

    from apps.accounts.models import StudentProfile
    from apps.attendance.models import AttendanceRecord

    fp = _profile(user)
    if fp is None:
        return StudentProfile.objects.none()

    section_ids = _faculty_section_ids(fp)
    if not section_ids:
        return StudentProfile.objects.none()

    attendance_scope = Q(attendance_records__section_id__in=section_ids)
    grade_scope = Q(grades__subject_assignment__faculty=fp)

    return (
        StudentProfile.objects.filter(
            enrollments__section_id__in=section_ids,
            enrollments__is_active=True,
        )
        .distinct()
        .select_related("user", "grade_level", "section")
        .annotate(
            attendance_present=Count(
                "attendance_records",
                filter=attendance_scope
                & Q(attendance_records__status=AttendanceRecord.Status.PRESENT),
                distinct=True,
            ),
            attendance_late=Count(
                "attendance_records",
                filter=attendance_scope
                & Q(attendance_records__status=AttendanceRecord.Status.LATE),
                distinct=True,
            ),
            attendance_absent=Count(
                "attendance_records",
                filter=attendance_scope
                & Q(attendance_records__status=AttendanceRecord.Status.ABSENT),
                distinct=True,
            ),
            attendance_total=Count(
                "attendance_records", filter=attendance_scope, distinct=True
            ),
            grades_recorded=Count(
                "grades", filter=grade_scope, distinct=True
            ),
            grade_average=Avg("grades__score", filter=grade_scope, distinct=True),
        )
        .order_by("user__last_name", "user__first_name", "student_id")
    )


def _student_full_name(sp):
    return sp.user.get_full_name().strip() or sp.student_id


def grade_rows(queryset):
    """Yield ordered, sanitized row dicts for a Grade queryset."""
    for g in queryset:
        yield {
            "student_id": g.student.student_id,
            "student_name": _student_full_name(g.student),
            "grade_level": g.student.grade_level.name if g.student.grade_level else "",
            "subject_assignment": g.subject_assignment_id,
            "section": g.subject_assignment.section.name,
            "subject_code": g.subject_assignment.subject.code,
            "subject_name": g.subject_assignment.subject.name,
            "grading_period": g.grading_period.name,
            "score": g.score,
            "letter_grade": _format(g.letter_grade),
            "remarks": g.remarks,
            "status": g.status,
            "encoded_by": g.encoded_by.user.get_full_name().strip()
            if g.encoded_by and g.encoded_by.user
            else "",
        }


def attendance_rows(queryset):
    """Yield ordered, sanitized row dicts for an AttendanceRecord queryset."""
    for a in queryset:
        yield {
            "student_id": a.student.student_id,
            "student_name": _student_full_name(a.student),
            "section": a.section.name,
            "date": a.date.isoformat(),
            "status": a.status,
            "recorded_by": a.recorded_by.user.get_full_name().strip()
            if a.recorded_by and a.recorded_by.user
            else "",
        }


def student_rows(queryset):
    """Yield ordered, sanitized, anonymized row dicts for a StudentProfile queryset."""
    for sp in queryset:
        yield {
            "student_id": sp.student_id,
            "student_name": _student_full_name(sp),
            "grade_level": sp.grade_level.name if sp.grade_level else "",
            "section": sp.section.name if sp.section else "",
            "enrollment_date": sp.enrollment_date.isoformat() if sp.enrollment_date else "",
            "is_active": sp.is_active,
        }


def advisory_rows(queryset):
    """Yield per-student advisory class summary rows (FR-016 / TC-FAC-20)."""
    for sp in queryset:
        average = sp.grade_average
        yield {
            "student_id": sp.student_id,
            "student_name": _student_full_name(sp),
            "grade_level": sp.grade_level.name if sp.grade_level else "",
            "section": sp.section.name if sp.section else "",
            "attendance_present": sp.attendance_present,
            "attendance_late": sp.attendance_late,
            "attendance_absent": sp.attendance_absent,
            "attendance_total": sp.attendance_total,
            "grades_recorded": sp.grades_recorded,
            # Blank rather than 0.00 when nothing is scored yet.
            "grade_average": "" if average is None else f"{average:.2f}",
        }


def student_roundtrip_rows(queryset):
    """Admin round-trip student rows carrying the importer's identity columns."""
    for sp in queryset:
        yield {
            "student_id": sp.student_id,
            "first_name": sp.user.first_name,
            "last_name": sp.user.last_name,
            "email": sp.user.email,
            "grade_level": sp.grade_level.name if sp.grade_level else "",
            "section": sp.section.name if sp.section else "",
            "enrollment_date": sp.enrollment_date,
            "guardian_contact": sp.guardian_contact or "",
            "date_of_birth": sp.date_of_birth if sp.date_of_birth else "",
        }


def guidance_rows(queryset):
    """Consultation-record rows matching the guidance-records import schema."""
    for cr in queryset:
        yield {
            "student_id": cr.student.student_id,
            "session_date": cr.session_date,
            "session_time": cr.session_time if cr.session_time else "",
            "session_type": cr.session_type,
            "concern_categories": "|".join(
                str(c) for c in (cr.concern_categories or [])
            ),
            "session_notes": cr.session_notes,
            "priority_level": cr.priority_level,
            "recommendations": cr.recommendations or "",
            "next_session_date": cr.next_session_date if cr.next_session_date else "",
            "status": cr.status,
        }


_ROW_BUILDERS = {
    ExportType.GRADES: grade_rows,
    ExportType.ATTENDANCE: attendance_rows,
    ExportType.STUDENTS: student_rows,
    ExportType.ADVISORY: advisory_rows,
    # The counseling-record export has a single (re-importable) shape, so its
    # standard schema resolves to the same builder. Without this key the
    # default `schema` raised KeyError and surfaced as a 500.
    ExportType.GUIDANCE_RECORDS: guidance_rows,
}

_ROUNDTRIP_ROW_BUILDERS = {
    ExportType.GRADES: grade_rows,
    ExportType.ATTENDANCE: attendance_rows,
    ExportType.STUDENTS: student_roundtrip_rows,
    ExportType.GUIDANCE_RECORDS: guidance_rows,
    # ADVISORY is an aggregate, not a re-importable table, and it has no
    # importer.  It maps to itself so a request that leaves `schema` unset
    # still resolves when it reaches this builder set (see `_rows_for`).
    ExportType.ADVISORY: advisory_rows,
}


def _rows_for(export_type, queryset, reimport=False):
    """
    Pick the row builder for a kind.

    The two maps differ only where a kind has both a readable and a
    re-importable shape; every other kind resolves to the same builder, so a
    missing key here would be a programming error, not a user error.
    """
    builders = _ROUNDTRIP_ROW_BUILDERS if reimport else _ROW_BUILDERS
    return builders[export_type](queryset)


def rows_for_queryset(export_type, queryset, reimport=False):
    """Return the full list of ordered row dictionaries for a queryset."""
    return list(_rows_for(export_type, queryset, reimport))


def render_csv(export_type, rows, columns=None):
    """
    Render an ordered, sanitized CSV payload (UTF-8 + BOM) with a stable
    header row.
    """
    columns = columns if columns is not None else _COLUMN_MAP[export_type]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([sanitize_export_cell(_format(row.get(col, ""))) for col in columns])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def render_xlsx(export_type, rows, columns=None, template=None, context=None):
    """
    Render an ordered XLSX payload as a formatted school report.

    The sheet carries the letterhead, title, scope and prepared/generated
    metadata above a top overview line ("238 STUDENTS") and a human-labelled,
    banded table, with signature lines below it. The header stays frozen and
    filterable, the print setup is landscape fit-to-width with repeating
    titles, and gridlines are hidden so the page reads as a document rather
    than a raw worksheet.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    from .report_templates import column_label, summary_lines, template_for

    columns = columns if columns is not None else _COLUMN_MAP[export_type]
    template = template or template_for(export_type)
    context = context or {}
    labels = [column_label(column) for column in columns]
    width = max(1, len(columns))

    accent = "9B1313"
    ink = "1F2937"
    muted = "6B7280"
    rule = "D8DCE2"
    zebra = "FBF7F7"
    summary_bg = "F7F1F1"
    white = "FFFFFF"
    thin = Side(style="thin", color=rule)

    wb = Workbook()
    ws = wb.active
    ws.title = "Report"
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.tabColor = accent

    def merged(
        row_number,
        value,
        *,
        bold=False,
        size=11,
        color=ink,
        fill=None,
        height=None,
    ):
        ws.merge_cells(
            start_row=row_number,
            start_column=1,
            end_row=row_number,
            end_column=width,
        )
        cell = ws.cell(row=row_number, column=1, value=value)
        cell.font = Font(bold=bold, size=size, color=color)
        cell.alignment = Alignment(
            horizontal="center", vertical="center", wrap_text=True
        )
        if fill:
            cell.fill = PatternFill("solid", fgColor=fill)
        if height:
            ws.row_dimensions[row_number].height = height

    merged(
        1,
        context.get("school_name", ""),
        bold=True,
        size=16,
        color=accent,
        height=26,
    )
    merged(2, context.get("campus_line", ""), size=9, color=muted, height=15)
    merged(3, template.title, bold=True, size=12, height=21)
    merged(4, context.get("scope") or "All records in scope", size=9, color=muted)
    merged(
        5,
        f"Prepared by: {context.get('prepared_by') or '-'}    "
        f"Generated: {context.get('generated_at') or ''}",
        size=9,
        color=muted,
    )

    # The overview sits directly above the table, under the metadata block:
    # the reader sees the figures ("238 STUDENTS") before any row, and the
    # header/freeze rows below it are unchanged.
    overview = " · ".join(summary_lines(export_type, rows))
    merged(6, overview, bold=True, size=9.5, color=ink, fill=summary_bg, height=17)
    ws.cell(row=6, column=1).border = Border(
        left=Side(style="thick", color=accent), top=thin, bottom=thin
    )
    ws.cell(row=6, column=1).alignment = Alignment(
        horizontal="left", vertical="center"
    )

    header_row = 7
    ws.row_dimensions[header_row].height = 28
    for index, label in enumerate(labels, start=1):
        cell = ws.cell(row=header_row, column=index, value=label)
        cell.font = Font(bold=True, size=9.5, color=white)
        cell.fill = PatternFill("solid", fgColor=accent)
        cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
        cell.alignment = Alignment(
            horizontal="center", vertical="center", wrap_text=True
        )

    data_start = header_row + 1
    data_fill = PatternFill("solid", fgColor=zebra)
    for row_index, row in enumerate(rows, start=data_start):
        ws.row_dimensions[row_index].height = 15
        for column_index, column in enumerate(columns, start=1):
            # A cell beginning with a formula character is neutralized the same
            # way the CSV renderer does it: a spreadsheet must not execute
            # imported free text.
            raw = row.get(column, "")
            numeric = isinstance(raw, (int, float, Decimal)) and not isinstance(
                raw, bool
            )
            value = raw if numeric else sanitize_export_cell(_format(raw))
            cell = ws.cell(row=row_index, column=column_index, value=value)
            cell.font = Font(size=9, color=ink)
            cell.border = Border(top=thin, bottom=thin, left=thin, right=thin)
            if row_index % 2 == 0:
                cell.fill = data_fill
            cell.alignment = Alignment(
                vertical="center",
                horizontal="right" if column in _RIGHT_ALIGNED_COLUMNS else "left",
            )

    last_data_row = data_start + len(rows) - 1
    if rows:
        ws.auto_filter.ref = (
            f"A{header_row}:{get_column_letter(width)}{last_data_row}"
        )
    ws.freeze_panes = f"A{data_start}"

    weights = template.column_weights
    if len(weights) != len(columns) or not any(weights):
        weights = (1,) * len(columns)
    total_weight = sum(weights) or 1
    for index, weight in enumerate(weights, start=1):
        # Scale the relative weight onto a readable character width.
        ws.column_dimensions[get_column_letter(index)].width = max(
            8, min(44, round(weight / total_weight * 190))
        )

    signature_row = last_data_row + 2
    left_label, right_label = template.signature_labels
    # Two non-overlapping halves. A narrow sheet (four columns) splits 2/2, a
    # wide one splits down the middle; openpyxl refuses to write over a merged
    # cell, so the left block must never reach into the right block.
    left_end = max(1, width // 2)
    spans = [(left_label, 1, left_end)]
    if left_end < width:
        spans.append((right_label, left_end + 1, width))
    for label, start_column, end_column in spans:
        ws.merge_cells(
            start_row=signature_row,
            start_column=start_column,
            end_row=signature_row,
            end_column=end_column,
        )
        cell = ws.cell(row=signature_row, column=start_column, value=label)
        cell.font = Font(bold=True, size=8.5, color=ink)
        ws.merge_cells(
            start_row=signature_row + 1,
            start_column=start_column,
            end_row=signature_row + 1,
            end_column=end_column,
        )
        line_cell = ws.cell(row=signature_row + 1, column=start_column)
        line_cell.border = Border(bottom=Side(style="thin", color=muted))
    ws.cell(row=signature_row + 2, column=1, value="Date: ____________________").font = Font(
        size=8.5, color=muted
    )

    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = f"1:{header_row}"
    ws.print_options.horizontalCentered = True
    ws.oddFooter.left.text = context.get("school_name", "")
    ws.oddFooter.right.text = "Page &P of &N"

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _pdf_text(value):
    """A PDF literal-string body in WinAnsi, safe for the content stream."""
    text = (
        _format(value)
        .replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("\t", " ")
    )
    return text.encode("latin-1", "replace").decode("latin-1")


def _pdf_rgb(hex_color):
    """A PDF ``r g b`` colour operator value from a ``#RRGGBB`` string."""
    clean = hex_color.lstrip("#")
    return " ".join(f"{int(clean[index:index + 2], 16) / 255:.3f}" for index in (0, 2, 4))


def _pdf_rect(x, y, width, height, fill=None, stroke=None, line_width=0.5):
    commands = []
    if fill:
        commands.append(f"{fill} rg")
    if stroke:
        commands.append(f"{stroke} RG {line_width} w")
    commands.append(f"{x:.2f} {y:.2f} {width:.2f} {height:.2f} re")
    commands.append("B" if fill and stroke else "f" if fill else "S")
    return " ".join(commands)


def _pdf_rule(x1, y1, x2, y2, color, width=0.5):
    return f"{color} RG {width} w {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S"


def _pdf_string(text, x, y, size, *, font="F1", color="0 0 0", align="left", width=0):
    """One text run. Alignment needs the cell width, in points."""
    body = _pdf_text(text)
    if align == "right":
        x = x + width - len(body) * size * 0.5
    elif align == "center":
        x = x + (width - len(body) * size * 0.5) / 2
    return (
        f"BT /{font} {size:.2f} Tf {color} rg "
        f"1 0 0 1 {x:.2f} {y:.2f} Tm ({body}) Tj ET"
    )


def _pdf_wrap(value, width, size, max_lines=2):
    """Wrap one cell into at most ``max_lines`` lines, ellipsizing the last."""
    text = _format(value).strip()
    if not text:
        return [""]
    # Helvetica's average glyph is about half the point size.
    limit = max(3, int(width / (size * 0.5)))
    lines = textwrap.wrap(
        text, width=limit, break_long_words=True, break_on_hyphens=False
    ) or [""]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: max(1, limit - 3)].rstrip() + "..."
    return lines


#: Numeric columns. The PDF and XLSX right-align these and left-align the rest.
_RIGHT_ALIGNED_COLUMNS = {
    "score",
    "attendance_present",
    "attendance_late",
    "attendance_absent",
    "attendance_total",
    "grades_recorded",
    "grade_average",
}

_PDF_ACCENT = _pdf_rgb("#9B1313")
_PDF_INK = _pdf_rgb("#1F2937")
_PDF_MUTED = _pdf_rgb("#6B7280")
_PDF_RULE = _pdf_rgb("#D8DCE2")
_PDF_ZEBRA = _pdf_rgb("#FBF7F7")
_PDF_SUMMARY_BG = _pdf_rgb("#F7F1F1")
_PDF_WHITE = "1 1 1"


def render_pdf(export_type, rows, columns=None, template=None, context=None):
    """
    Render a landscape A4 report PDF with no third-party dependency.

    The shell is a designed document, not a data dump: a maroon rule and
    letterhead, a titled metadata block, a shaded table header with human
    labels, zebra rows, a totals strip, signature lines and a page footer. The
    **CSV** stays the raw re-importable file; only the human-facing formats
    translate column keys.

    Long cells wrap to two lines before they ellipsize, so a subject name is
    readable rather than clipped to its first few characters. Nothing is ever
    dropped silently: the shortened form ends in an explicit "...".
    """
    from .report_templates import column_label, summary_lines, template_for

    columns = columns if columns is not None else _COLUMN_MAP[export_type]
    template = template or template_for(export_type)
    context = context or {}
    labels = [column_label(column) for column in columns]

    page_width, page_height = 842, 595
    margin = 34
    content_width = page_width - 2 * margin
    body_size = 7.2
    header_size = 7.2
    line_height = 8.6

    weights = template.column_weights
    if len(weights) != len(columns) or not any(weights):
        weights = (1,) * len(columns)
    total_weight = sum(weights) or 1
    col_widths = [content_width * weight / total_weight for weight in weights]

    # Prepare every row once: wrapped lines and the resulting row height. Rows
    # are paginated by measured height, not by a fixed count, so a two-line
    # subject name cannot push the last row through the footer.
    body = []
    for row in rows:
        cells = [
            _pdf_wrap(row.get(column, ""), width - 8, body_size, max_lines=2)
            for column, width in zip(columns, col_widths)
        ]
        line_count = max(len(cell) for cell in cells)
        body.append((cells, 8 + line_count * line_height))

    summary = summary_lines(export_type, rows)

    # The last page must leave room for the totals strip and signatures; the
    # earlier pages may use the space down to the footer.
    table_top = 462
    table_header_height = 24
    body_top = table_top - table_header_height
    full_page_bottom = 54
    last_page_bottom = 162

    def take_rows(candidates, bottom):
        available = body_top - bottom
        used = 0
        count = 0
        for _, height in candidates:
            if used + height > available:
                break
            used += height
            count += 1
        return max(1, count)

    pages = []
    index = 0
    last_capacity = body_top - last_page_bottom
    while True:
        remaining = body[index:]
        if not remaining:
            if not pages:
                pages.append([])
            break
        if sum(height for _, height in remaining) <= last_capacity:
            pages.append(remaining)
            break
        count = take_rows(remaining, full_page_bottom)
        # When the rows fill the page exactly there is no tail, so the totals
        # strip would be drawn over them. Push the last row to the next page:
        # the tail then fits the reserved band and the figures land below it.
        if count == len(remaining) and count > 1:
            count -= 1
        pages.append(remaining[:count])
        index += count

    objects = []

    def add(obj):
        objects.append(obj)
        return len(objects)

    catalog = add("<< /Type /Catalog /Pages 2 0 R >>")
    pages_obj = add("")  # filled after page ids are known
    font = add(
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        "/Encoding /WinAnsiEncoding >>"
    )
    bold = add(
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
        "/Encoding /WinAnsiEncoding >>"
    )
    page_ids = []
    generated = context.get("generated_at") or ""
    scope = context.get("scope") or "All records in scope"
    prepared = f"Prepared by: {context.get('prepared_by') or '-'}"

    for page_number, page_rows in enumerate(pages, start=1):
        last_page = page_number == len(pages)
        commands = []

        # Top accent bar and letterhead. Repeating it on every page keeps a
        # printed and stapled report identifiable when pages are separated.
        commands.append(
            _pdf_rect(0, page_height - 7, page_width, 7, fill=_PDF_ACCENT)
        )
        commands.append(
            _pdf_string(
                context.get("school_name", ""),
                margin,
                page_height - 40,
                16.5,
                font="F2",
                color=_PDF_INK,
                align="center",
                width=content_width,
            )
        )
        commands.append(
            _pdf_string(
                context.get("campus_line", ""),
                margin,
                page_height - 53,
                8.5,
                color=_PDF_MUTED,
                align="center",
                width=content_width,
            )
        )
        commands.append(
            _pdf_rule(margin, page_height - 62, page_width - margin, page_height - 62, _PDF_RULE, 0.8)
        )

        commands.append(
            _pdf_string(
                template.title,
                margin,
                page_height - 84,
                13,
                font="F2",
                color=_PDF_INK,
            )
        )
        commands.append(
            _pdf_string(
                scope,
                margin + content_width * 0.52,
                page_height - 83,
                8.2,
                color=_PDF_MUTED,
                align="right",
                width=content_width * 0.48,
            )
        )
        commands.append(
            _pdf_string(
                prepared,
                margin,
                page_height - 99,
                8.2,
                color=_PDF_MUTED,
            )
        )
        commands.append(
            _pdf_string(
                f"Generated: {generated}",
                margin + content_width * 0.52,
                page_height - 99,
                8.2,
                color=_PDF_MUTED,
                align="right",
                width=content_width * 0.48,
            )
        )

        # Overview strip: the figures ("238 STUDENTS") print above the table on
        # every page, so a reader sees the totals before the first row instead
        # of after the last.
        overview = " · ".join(summary)
        if overview:
            overview_bottom = table_top + 4
            overview_height = 18
            commands.append(
                _pdf_rect(
                    margin,
                    overview_bottom,
                    content_width,
                    overview_height,
                    fill=_PDF_SUMMARY_BG,
                )
            )
            commands.append(
                _pdf_rect(
                    margin,
                    overview_bottom,
                    3,
                    overview_height,
                    fill=_PDF_ACCENT,
                )
            )
            commands.append(
                _pdf_string(
                    overview,
                    margin + 11,
                    overview_bottom + 5.5,
                    9.5,
                    font="F2",
                    color=_PDF_INK,
                )
            )

        # Table header band.
        header_y = table_top - table_header_height
        commands.append(
            _pdf_rect(
                margin,
                header_y,
                content_width,
                table_header_height,
                fill=_PDF_ACCENT,
            )
        )
        x = margin
        for label, width, column in zip(labels, col_widths, columns):
            cell_lines = _pdf_wrap(label, width - 8, header_size, max_lines=2)
            block_height = len(cell_lines) * (header_size + 1)
            first_baseline = (
                header_y
                + (table_header_height - block_height) / 2
                + block_height
                - header_size
            )
            for line_index, line in enumerate(cell_lines):
                commands.append(
                    _pdf_string(
                        line,
                        x + 4,
                        first_baseline - line_index * (header_size + 1),
                        header_size,
                        font="F2",
                        color=_PDF_WHITE,
                        align="right" if column in _RIGHT_ALIGNED_COLUMNS else "left",
                        width=width - 8,
                    )
                )
            x += width

        # Body rows.
        row_top = body_top
        for row_index, (cells, row_height) in enumerate(page_rows):
            if row_index % 2 == 1:
                commands.append(
                    _pdf_rect(
                        margin,
                        row_top - row_height,
                        content_width,
                        row_height,
                        fill=_PDF_ZEBRA,
                    )
                )
            commands.append(
                _pdf_rule(
                    margin,
                    row_top - row_height,
                    page_width - margin,
                    row_top - row_height,
                    _PDF_RULE,
                    0.4,
                )
            )

            x = margin
            for lines, width, column in zip(cells, col_widths, columns):
                block_height = len(lines) * line_height
                first_baseline = (
                    row_top
                    - (row_height - block_height) / 2
                    - line_height
                    + 2.2
                )
                for line_index, line in enumerate(lines):
                    commands.append(
                        _pdf_string(
                            line,
                            x + 4,
                            first_baseline - line_index * line_height,
                            body_size,
                            color=_PDF_INK,
                            align=(
                                "right"
                                if column in _RIGHT_ALIGNED_COLUMNS
                                else "left"
                            ),
                            width=width - 8,
                        )
                    )
                x += width
            row_top -= row_height

        if last_page:
            # Signatures only: the overview strip prints above the table on
            # every page, so the last page no longer repeats the figures.
            left_label, right_label = template.signature_labels
            signature_y = 96
            column_width = content_width / 2 - 14
            for label, column_x in (
                (left_label, margin),
                (right_label, margin + content_width / 2 + 14),
            ):
                commands.append(
                    _pdf_string(
                        f"{label}:",
                        column_x,
                        signature_y + 12,
                        8.2,
                        font="F2",
                        color=_PDF_INK,
                    )
                )
                commands.append(
                    _pdf_rule(
                        column_x,
                        signature_y,
                        column_x + column_width,
                        signature_y,
                        _PDF_MUTED,
                        0.6,
                    )
                )
            commands.append(
                _pdf_string(
                    "Date: ____________________",
                    margin,
                    56,
                    7.8,
                    color=_PDF_MUTED,
                )
            )

        # Footer.
        commands.append(
            _pdf_rule(margin, 40, page_width - margin, 40, _PDF_RULE, 0.6)
        )
        commands.append(
            _pdf_string(
                f"{context.get('school_name', '')} · {template.title}",
                margin,
                27,
                7.4,
                color=_PDF_MUTED,
            )
        )
        commands.append(
            _pdf_string(
                f"Page {page_number} of {len(pages)}",
                margin,
                27,
                7.4,
                color=_PDF_MUTED,
                align="right",
                width=content_width,
            )
        )

        stream = "\n".join(commands).encode("latin-1", "replace")
        content_id = add(
            f"<< /Length {len(stream)} >>\nstream\n{stream.decode('latin-1')}\nendstream"
        )
        page_id = add(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_width} {page_height}] "
            f"/Resources << /Font << /F1 {font} 0 R /F2 {bold} 0 R >> >> "
            f"/Contents {content_id} 0 R >>"
        )
        page_ids.append(page_id)

    objects[pages_obj - 1] = (
        f"<< /Type /Pages /Kids [{' '.join(f'{pid} 0 R' for pid in page_ids)}] "
        f"/Count {len(page_ids)} >>"
    )
    info_id = add(
        f"<< /Title ({_pdf_text(template.title)}) "
        f"/Author ({_pdf_text(context.get('school_name', ''))}) "
        f"/Producer (AEGIS) >>"
    )

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{index} 0 obj\n{obj}\nendobj\n".encode("latin-1", "replace"))
    xref_at = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n".encode("latin-1"))
    out.write(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.write(f"{offset:010d} 00000 n \n".encode("latin-1"))
    out.write(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R "
            f"/Info {info_id} 0 R >>\n"
            f"startxref\n{xref_at}\n%%EOF\n"
        ).encode("latin-1")
    )
    return out.getvalue()


def build_export_payload(
    export_type, rows, file_format, columns=None, template=None, context=None
):
    """Return the raw file bytes for the given format."""
    if file_format == ExportFormat.CSV:
        return render_csv(export_type, rows, columns)
    if file_format == ExportFormat.PDF:
        return render_pdf(export_type, rows, columns, template, context)
    return render_xlsx(export_type, rows, columns, template, context)


def assert_within_row_cap(qs):
    """
    Raise EXPORT_TOO_LARGE when a queryset exceeds the row cap.

    Called on the *filtered* queryset, not the whole authorized scope: a
    caller who narrowed to one student or one term is entitled to the file even
    when the school-wide scope is over the cap.
    """
    if qs.count() > MAX_EXPORT_ROWS:
        raise ExportError(
            ExportErrorCode.EXPORT_TOO_LARGE,
            f"The export exceeds the maximum of {MAX_EXPORT_ROWS} rows.",
        )


def export_queryset_for(export_type, user):
    """
    Return the server-authorized, ordered queryset for an export kind+user.

    Raises ExportError with PERMISSION_DENIED when the role is not authorized
    for the kind. The row cap is checked by the caller, after any filter, with
    ``assert_within_row_cap``.
    """
    if export_type == ExportType.GRADES:
        qs = _grades_queryset_for(user)
    elif export_type == ExportType.ATTENDANCE:
        qs = _attendance_queryset_for(user)
    elif export_type == ExportType.STUDENTS:
        if user.role != "admin":
            raise ExportError(
                ExportErrorCode.PERMISSION_DENIED,
                "Student export is available to administrators only.",
            )
        qs = _student_queryset()
    elif export_type == ExportType.GUIDANCE_RECORDS:
        if user.role != "admin":
            raise ExportError(
                ExportErrorCode.PERMISSION_DENIED,
                "The guidance-records export is available to administrators only.",
            )
        qs = _guidance_record_queryset()
    elif export_type == ExportType.ADVISORY:
        # Faculty-only: an advisory class summary is an aggregate of exactly
        # one faculty member's own class, so there is nothing for another
        # role (including admin) to read.
        if user.role != "faculty":
            raise ExportError(
                ExportErrorCode.PERMISSION_DENIED,
                "The advisory class summary is available to faculty only.",
            )
        qs = _advisory_queryset_for(user)
    else:
        raise ExportError(
            ExportErrorCode.UNSUPPORTED_EXPORT_TYPE,
            "Unsupported export kind.",
        )

    return qs
