"""
Data-import view layer (Phase 8.2 / 8.4).

ImportJobViewSet:
- POST   /api/v1/data-import/jobs/        create; small files finish in the
                                          request, larger ones are queued
- GET    /api/v1/data-import/jobs/        list own jobs
- GET    /api/v1/data-import/jobs/{id}/    retrieve job + per-row records

Only Faculty (grades/attendance) and Admin participate. Creation is
throttled with DataImportRateThrottle and gated by the role-authority
matrix. No raw contents, stack traces, or filesystem paths are exposed.

PH8.4 adds XLSX support: the view detects the actual file type from
content bytes (ZIP magic), not the client-supplied extension alone.
"""

from uuid import UUID

from django.db import transaction
from django.http import HttpResponse
from rest_framework import status, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core.throttling import DataImportRateThrottle, ExportRateThrottle

from .constants import (
    ExportErrorCode,
    ExportFormat,
    ExportType,
    FileType,
    IMPORT_SYNC_ROW_LIMIT,
    ImportErrorCode,
    ImportType,
    JobStatus,
    RecordStatus,
)
from .csv_pipeline import CsvValidationError, validate_raw_csv
from .exports import (
    ExportError,
    assert_within_row_cap,
    build_content_disposition,
    build_export_payload,
    columns_for,
    export_queryset_for,
    rows_for_queryset,
    safe_export_filename,
)
from .models import ImportJob, ImportRecord
from .runner import process_records, reap_stale_jobs, run_in_background
from .serializers import (
    ImportJobCreateSerializer,
    ImportJobSerializer,
    ImportJobStatusSerializer,
)
from .xlsx_pipeline import XlsxValidationError, validate_raw_xlsx

#: Roles allowed to list/retrieve import jobs.
_ALLOWED_ROLES = frozenset(("admin", "faculty"))

#: ZIP magic bytes used for content-based file type detection.
_ZIP_MAGIC = b"PK\x03\x04"

#: Real domain model each export kind operates on (PH10.9 export audit).
#: Exports have no ExportJob model of their own; the audit points at the
#: actual dataset being exported.  No model name is invented.
EXPORT_DOMAIN_MODELS = {
    ExportType.GRADES: "academics.Grade",
    ExportType.ATTENDANCE: "attendance.AttendanceRecord",
    ExportType.STUDENTS: "accounts.StudentProfile",
    ExportType.ADVISORY: "accounts.StudentProfile",
    # FR-032 / TC-GUI-09: the report is an aggregate read of one student, so
    # the audit event targets that student rather than a report model that
    # does not exist.
    ExportType.GUIDANCE_REPORT: "accounts.StudentProfile",
    # TC-ADM-05: the guidance-records export is a table dump of counseling
    # sessions, so the audit event targets the real record model.
    ExportType.GUIDANCE_RECORDS: "guidance.ConsultationRecord",
}


def _detect_file_type(uploaded_file):
    """
    Detect the actual file type from the first bytes of the uploaded file.

    Uses ZIP magic bytes (``PK\\x03\\x04``) to identify XLSX content
    regardless of the client-supplied extension.  Falls back to CSV
    for non-ZIP content.  The file pointer is always reset to the
    beginning before returning.
    """
    uploaded_file.seek(0)
    head = uploaded_file.read(4)
    uploaded_file.seek(0)
    if head == _ZIP_MAGIC:
        return FileType.XLSX
    return FileType.CSV


def _header_names(uploaded_file, file_type):
    """Read the first row of an upload as normalized column names."""
    import csv
    import io

    uploaded_file.seek(0)
    try:
        if file_type == FileType.XLSX:
            from openpyxl import load_workbook

            workbook = load_workbook(
                io.BytesIO(uploaded_file.read()), read_only=True, data_only=True
            )
            try:
                sheet = workbook.active
                row = next(sheet.iter_rows(values_only=True), ())
            finally:
                workbook.close()
            values = list(row)
        else:
            raw = uploaded_file.read()
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("windows-1252", "replace")
            values = next(csv.reader(io.StringIO(text)), [])
    except Exception:
        return []
    finally:
        uploaded_file.seek(0)
    return [
        str(value).strip().lower().replace(" ", "_")
        for value in values
        if value is not None and str(value).strip()
    ]


def _detect_import_type(uploaded_file):
    """
    Pick the import type from the uploaded header row.

    The administrator no longer chooses a type in the UI; the required
    columns are a stable, server-owned contract, so matching them is safer
    than guessing from a filename.  More specific schemas are tested first
    because ``student_id`` alone appears in three of them.
    """
    if uploaded_file is None:
        return None
    file_type = _detect_file_type(uploaded_file)
    headers = set(_header_names(uploaded_file, file_type))
    if not headers:
        return None

    from .importers.base import (
        ATTENDANCE_REQUIRED_COLUMNS,
        GRADE_REQUIRED_COLUMNS,
        GUIDANCE_REQUIRED_COLUMNS,
        STUDENT_REQUIRED_COLUMNS,
    )

    candidates = (
        (ImportType.STUDENTS, STUDENT_REQUIRED_COLUMNS),
        (ImportType.GUIDANCE_RECORDS, GUIDANCE_REQUIRED_COLUMNS),
        (ImportType.ATTENDANCE, ATTENDANCE_REQUIRED_COLUMNS),
        (ImportType.GRADES, GRADE_REQUIRED_COLUMNS),
    )
    for import_type, required in candidates:
        if set(required).issubset(headers):
            return import_type
    return None


class ImportJobViewSet(viewsets.ModelViewSet):
    """Create, list, and retrieve import jobs with per-row results."""

    http_method_names = ["get", "post", "head", "options"]

    def get_serializer_class(self):
        if self.action == "create":
            return ImportJobCreateSerializer
        if self.action == "list":
            return ImportJobStatusSerializer
        return ImportJobSerializer

    def get_throttles(self):
        if self.action == "create":
            return [DataImportRateThrottle()]
        return []

    def get_permissions(self):
        return [IsAuthenticated()]

    def get_queryset(self):
        user = self.request.user
        qs = ImportJob.objects.select_related("uploaded_by").prefetch_related("records")
        if self.action == "retrieve" and user.role == "faculty":
            # Faculty may only retrieve their own jobs.
            return qs.filter(uploaded_by=user)
        if user.role in _ALLOWED_ROLES:
            return qs
        return ImportJob.objects.none()

    def list(self, request, *args, **kwargs):
        if request.user.role not in _ALLOWED_ROLES:
            return Response(
                {"detail": "You do not have permission to view import jobs."},
                status=status.HTTP_403_FORBIDDEN,
            )
        qs = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(qs)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        serializer = self.get_serializer(qs, many=True)
        return Response(serializer.data)

    def retrieve(self, request, *args, **kwargs):
        if request.user.role not in _ALLOWED_ROLES:
            return Response(
                {"detail": "You do not have permission to view import jobs."},
                status=status.HTTP_403_FORBIDDEN,
            )
        job = self.get_object()
        if request.user.role == "faculty" and job.uploaded_by_id != request.user.pk:
            return Response(
                {"detail": "Not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        if job.status in (JobStatus.PENDING, JobStatus.PROCESSING):
            # This endpoint is what the client polls, so it is also where a job
            # that lost its queued work becomes terminal. Without this the
            # client would poll a job no process will ever finish.
            if reap_stale_jobs():
                job.refresh_from_db()
        serializer = self.get_serializer(job)
        return Response(serializer.data)

    def create(self, request, *args, **kwargs):
        data = request.data
        uploaded = request.FILES.get("file")
        # Detect the type from the header row when the caller did not name one.
        # Without a file there is nothing to detect, so fall through and let
        # the serializer report the missing file field (with its details).
        if (
            (not data.get("import_type") or data.get("import_type") == "auto")
            and uploaded is not None
        ):
            detected = _detect_import_type(uploaded)
            if detected is None:
                return Response(
                    {
                        "success": False,
                        "error": {
                            "code": ImportErrorCode.MISSING_REQUIRED_COLUMN,
                            "message": (
                                "Could not tell what this file contains. "
                                "Check that its header row matches one of the "
                                "column guides."
                            ),
                        },
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            data = data.copy()
            data["import_type"] = detected
        serializer = self.get_serializer(data=data, context={"request": request})
        serializer.is_valid(raise_exception=True)

        uploaded_file = serializer.validated_data["file"]
        import_type = serializer.validated_data["import_type"]
        # Optional worksheet selection for XLSX uploads; blank means "not
        # named" rather than a worksheet titled "".
        sheet = serializer.validated_data.get("sheet") or None

        # Optional term selection. No term id means the active term, so the
        # whole import is tagged and never mixes two terms.
        from apps.academics.models import AcademicTerm

        term = AcademicTerm.get_active()
        requested_term_id = serializer.validated_data.get("term_id")
        if requested_term_id:
            term = AcademicTerm.objects.filter(pk=requested_term_id).first()
            if term is None:
                return Response(
                    {"detail": "The selected term does not exist."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Detect actual file type from content bytes, not the extension.
        file_type = _detect_file_type(uploaded_file)

        job = ImportJob.objects.create(
            uploaded_by=request.user,
            file=uploaded_file,
            file_type=file_type,
            import_type=import_type,
            term=term,
            status=JobStatus.PENDING,
        )

        try:
            self._run_job(job, uploaded_file, file_type, sheet=sheet)
        except Exception:
            # Never leak internal state to the client.
            job.status = JobStatus.FAILED
            if not job.error_log:
                job.error_log = [
                    {"code": ImportErrorCode.INTERNAL_PIPELINE_ERROR, "message": "The import could not be processed."}
                ]
            job.save()
            # Re-raise so the framework returns a generic 500 envelope.
            raise

        out = ImportJobSerializer(job, context={"request": request})
        return Response(out.data, status=status.HTTP_201_CREATED)

    def _run_job(self, job, uploaded_file, file_type, sheet=None):
        """Parse a pending job, then finish it here or hand it to a worker."""
        from .csv_pipeline import safe_filename

        filename = safe_filename(getattr(uploaded_file, "name", ""))
        job.status = JobStatus.PROCESSING
        job.save()

        try:
            if file_type == FileType.XLSX:
                # The job already carries the import type, and a workbook may
                # hold more than one dataset (the school's ECR holds the
                # roster, the grades and the remarks).
                result = validate_raw_xlsx(
                    uploaded_file,
                    filename,
                    sheet=sheet,
                    import_type=job.import_type,
                )
            else:
                result = validate_raw_csv(uploaded_file, filename)
        except (CsvValidationError, XlsxValidationError) as exc:
            job.status = JobStatus.FAILED
            job.error_log = [{"code": exc.code, "message": exc.message}]
            job.save()
            return

        rows = result.rows
        if not rows:
            # Valid headers but no data rows: treat as a completed, empty job.
            job.status = JobStatus.COMPLETED
            job.total_rows = 0
            job.processed_rows = 0
            job.error_rows = 0
            job.save()
            return

        # Persist an ImportRecord per parsed row.  Statuses are provisional
        # here; the domain importer classifies each row and may rewrite them.
        records = [
            ImportRecord(
                job=job,
                row_number=index,
                data=row_data,
                status=RecordStatus.ERROR,
                error_message="",
            )
            for index, row_data in enumerate(rows, start=1)
        ]
        with transaction.atomic():
            ImportRecord.objects.bulk_create(records)

        # Re-read persisted records (ordered) so mapped_to_id/mapped_to_model
        # updates are applied to real rows.
        records = list(job.records.order_by("row_number"))

        if len(records) <= IMPORT_SYNC_ROW_LIMIT:
            # Small file: finish inside the request, so the response already
            # carries the outcome.
            process_records(job, records, result.headers)
            return

        # Large file: the request cannot stay open for minutes.  The rows are
        # already persisted, so a worker can finish the job and the client
        # polls GET /data-import/jobs/{id}/ for the outcome.
        job.total_rows = len(records)
        job.status = JobStatus.PROCESSING
        job.save()
        run_in_background(job.pk, result.headers)


# ---------------------------------------------------------------------------
# Import templates (PH11)
# ---------------------------------------------------------------------------
#
# GET /api/v1/data-import/templates/{import_type}/
#
# Returns the column guide for one import type.  The client renders it and
# generates the downloadable CSV header from it, so the file a tester
# downloads carries exactly the header row the importer validates.  A
# template ships headers only: an example row would have to contain an
# invented student_id or score, which would either be written as a record
# that never happened or fail validation and teach the wrong lesson.
#
# Authority mirrors job creation (admin: every type, faculty: the two they
# may upload), so the template never advertises a file the caller cannot
# submit.


class ImportTemplateView(APIView):
    """Column guide for a single import type."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [DataImportRateThrottle]

    def get(self, request, import_type, *args, **kwargs):
        from .importers.base import (
            TEMPLATE_FORBIDDEN_COLUMNS,
            template_columns,
            template_header,
        )

        if import_type not in dict(ImportType.CHOICES):
            return Response(
                {"detail": "This import type is not supported."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if not self._may_use(request.user, import_type):
            return Response(
                {"detail": "You do not have permission to view this template."},
                status=status.HTTP_403_FORBIDDEN,
            )

        return Response(
            {
                "import_type": import_type,
                "label": dict(ImportType.CHOICES)[import_type],
                "columns": template_columns(import_type),
                "header": template_header(import_type),
                "forbidden_columns": list(TEMPLATE_FORBIDDEN_COLUMNS[import_type]),
            }
        )

    @staticmethod
    def _may_use(user, import_type):
        from .constants import ALL_ADMIN_IMPORT_TYPES, ALL_FACULTY_IMPORT_TYPES

        if user.role == "admin":
            return import_type in ALL_ADMIN_IMPORT_TYPES
        if user.role == "faculty":
            return import_type in ALL_FACULTY_IMPORT_TYPES
        return False


# ---------------------------------------------------------------------------
# Controlled exports (Phase 8.8)
# ---------------------------------------------------------------------------
#
# GET /api/v1/data-import/exports/grades/      ?file_format=csv|xlsx
# GET /api/v1/data-import/exports/attendance/  ?file_format=csv|xlsx
# GET /api/v1/data-import/exports/students/    ?file_format=csv|xlsx  [admin]
# GET /api/v1/data-import/exports/guidance-records/   (admin; TC-ADM-05)
#
# Every export additionally accepts ?schema=reimport, which renders the
# re-importable column set that matches the importer schema in
# importers/base.py (TC-ADM-03/04 round-trip).  All exports operate on
# server-authorized querysets built by ``export_queryset_for``.  No
# unrestricted fetching; no generic export-everything endpoint; no arbitrary
# column selection.  Supported formats are CSV and XLSX only.


class ExportViewMixin(APIView):
    """Shared controlled-export response handling."""

    export_type = None

    permission_classes = [IsAuthenticated]
    throttle_classes = [ExportRateThrottle]

    def _param(self, name, default=None):
        return self.request.query_params.get(name, default)

    def _parse_uuid(self, param, value):
        try:
            return UUID(value)
        except (ValueError, AttributeError, TypeError):
            raise ExportError(
                ExportErrorCode.INVALID_FILTER,
                f"Invalid {param.replace('_', ' ')} filter.",
            )

    def _apply_filters(self, qs):
        """
        Narrow the export scope with optional query parameters.

        A filter only narrows the caller's already-authorized queryset, so it
        can never widen access: a faculty member asking for another section
        still gets the intersection of the filter and their own scope.
        """
        self._report_term = None
        self._report_student_id = None

        if self.export_type == ExportType.GRADES:
            filters = (
                ("section", "subject_assignment__section_id"),
                ("subject", "subject_assignment__subject_id"),
                ("grading_period", "grading_period_id"),
            )
            for param, lookup in filters:
                value = self._param(param)
                if not value:
                    continue
                qs = qs.filter(**{lookup: self._parse_uuid(param, value)})

        # Optional student narrowing by the human student number (the roster
        # `student_id`, not the profile UUID). It intersects with the caller's
        # authorized queryset, so it can only narrow, never widen, access.
        student_lookup = {
            ExportType.GRADES: "student__student_id__iexact",
            ExportType.ATTENDANCE: "student__student_id__iexact",
            ExportType.STUDENTS: "student_id__iexact",
            ExportType.ADVISORY: "student_id__iexact",
            ExportType.GUIDANCE_RECORDS: "student__student_id__iexact",
        }
        student_value = (self._param("student_id") or "").strip()
        if student_value:
            lookup = student_lookup.get(self.export_type)
            if lookup is None:
                raise ExportError(
                    ExportErrorCode.INVALID_FILTER,
                    "This export does not support a student filter.",
                )
            qs = qs.filter(**{lookup: student_value})
            self._report_student_id = student_value

        term_value = self._param("term_id")
        if not term_value:
            return qs

        from apps.academics.models import AcademicTerm

        term = AcademicTerm.objects.filter(
            pk=self._parse_uuid("term", term_value)
        ).first()
        if term is None:
            raise ExportError(
                ExportErrorCode.INVALID_FILTER,
                "The selected term does not exist.",
            )

        # Grades carry the term directly. Attendance and counseling records
        # are dated, so they filter by the term's calendar: older attendance
        # rows predate the term column and would otherwise disappear.
        if self.export_type == ExportType.GRADES:
            qs = qs.filter(term=term)
        elif self.export_type in (
            ExportType.ATTENDANCE,
            ExportType.GUIDANCE_RECORDS,
        ):
            date_field = (
                "date" if self.export_type == ExportType.ATTENDANCE else "session_date"
            )
            if term.start_date and term.end_date:
                qs = qs.filter(
                    **{f"{date_field}__range": (term.start_date, term.end_date)}
                )
            else:
                qs = qs.none()
        else:
            # The term does not scope this kind (students, advisory, the
            # one-student guidance report). Refuse rather than silently
            # returning a file the caller believes is term-filtered.
            raise ExportError(
                ExportErrorCode.INVALID_FILTER,
                "This export does not support a term filter.",
            )

        self._report_term = term
        return qs

    def _scope_label(self):
        term = getattr(self, "_report_term", None)
        if term is not None:
            scope = f"{term.name} · {term.academic_year}"
        elif self.export_type in (
            ExportType.GRADES,
            ExportType.ATTENDANCE,
            ExportType.GUIDANCE_RECORDS,
        ):
            scope = "All terms in scope"
        else:
            scope = "All records in scope"

        student = getattr(self, "_report_student_id", None)
        if student:
            scope = f"{scope} · Student {student}"
        return scope

    def get(self, request, *args, **kwargs):
        file_format = (self._param("file_format") or "").lower()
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

        # TC-ADM-03/04: the default file is the human-readable document; the
        # "reimport" schema renders exactly the columns of the matching
        # import template, so the download can be uploaded unchanged.  The
        # client names the default explicitly as "standard", so that value is
        # accepted alongside an absent parameter.
        schema = (self._param("schema") or "").lower()
        if schema not in ("", "standard", "reimport"):
            return Response(
                {
                    "success": False,
                    "error": {
                        "code": ExportErrorCode.UNSUPPORTED_EXPORT_TYPE,
                        "message": "Unsupported schema. Use 'standard' or 'reimport'.",
                    },
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        reimport = schema == "reimport"

        try:
            qs = export_queryset_for(self.export_type, request.user)
        except ExportError as exc:
            return self._export_error(exc)
        except Exception:
            # Never leak internals.
            return self._export_error(
                ExportError(
                    ExportErrorCode.INTERNAL_EXPORT_ERROR,
                    "The export could not be generated.",
                )
            )

        try:
            qs = self._apply_filters(qs)
            # The cap is a guard on the file the caller is about to receive, so
            # it is measured after filtering: a student or term filter can bring
            # an over-cap school-wide scope back inside the limit.
            assert_within_row_cap(qs)
        except ExportError as exc:
            return self._export_error(exc)

        try:
            rows = rows_for_queryset(self.export_type, qs, reimport=reimport)
        except ExportError as exc:
            return self._export_error(exc)
        except Exception:
            # Never leak internals on materialization failure either.
            return self._export_error(
                ExportError(
                    ExportErrorCode.INTERNAL_EXPORT_ERROR,
                    "The export could not be generated.",
                )
            )

        # TC-FAC-19: an authorised-but-empty scope must answer with a message,
        # not with a header-only file. A one-row CSV looks like a successful
        # export until someone opens it and finds no records, and the QA log
        # recorded exactly that as the failure mode.
        if not rows:
            return self._export_error(
                ExportError(
                    ExportErrorCode.EXPORT_EMPTY,
                    "No data is available for this export.",
                )
            )

        try:
            from django.utils import timezone

            from .report_templates import report_context, template_for

            prepared_by = (
                request.user.get_full_name().strip() or request.user.email
            )
            payload = build_export_payload(
                self.export_type,
                rows,
                file_format,
                columns=columns_for(self.export_type, reimport),
                template=template_for(self.export_type, request.user.role),
                context=report_context(
                    role=request.user.role,
                    scope=self._scope_label(),
                    prepared_by=prepared_by,
                    generated_at=timezone.localtime(),
                ),
            )
        except ExportError as exc:
            return self._export_error(exc)
        except Exception:
            return self._export_error(
                ExportError(
                    ExportErrorCode.INTERNAL_EXPORT_ERROR,
                    "The export could not be generated.",
                )
            )

        filename = safe_export_filename(
            self.export_type, file_format, variant="reimport" if reimport else None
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

        # PH10.9: audit exactly ONE EXPORT event only after the export
        # payload was generated successfully.  The event references the
        # REAL domain model of the exported dataset (exports have no job
        # model); the hook is fire-and-forget (PH10.7 principle) so a
        # failed audit write never changes the outcome.
        from apps.audit.import_export_hooks import audit_successful_export

        audit_successful_export(EXPORT_DOMAIN_MODELS[self.export_type])

        return response

    def _export_error(self, exc):
        return Response(
            {
                "success": False,
                "error": {"code": exc.code, "message": exc.message},
            },
            status=self._error_status(exc.code),
        )

    @staticmethod
    def _error_status(code):
        if code in (ExportErrorCode.PERMISSION_DENIED,):
            return status.HTTP_403_FORBIDDEN
        if code == ExportErrorCode.EXPORT_TOO_LARGE:
            return status.HTTP_400_BAD_REQUEST
        if code == ExportErrorCode.INTERNAL_EXPORT_ERROR:
            return status.HTTP_500_INTERNAL_SERVER_ERROR
        return status.HTTP_400_BAD_REQUEST


class GradesExportView(ExportViewMixin):
    """GET /api/v1/data-import/exports/grades/"""

    export_type = ExportType.GRADES


class AttendanceExportView(ExportViewMixin):
    """GET /api/v1/data-import/exports/attendance/"""

    export_type = ExportType.ATTENDANCE


class StudentsExportView(ExportViewMixin):
    """GET /api/v1/data-import/exports/students/ (admin only)"""

    export_type = ExportType.STUDENTS


class AdvisoryExportView(ExportViewMixin):
    """
    GET /api/v1/data-import/exports/advisory/ (faculty only).

    FR-016 / TC-FAC-20: a per-student aggregate of the caller's own advisory
    class — attendance counts and grade average over that class only.
    """

    export_type = ExportType.ADVISORY


class GuidanceRecordsExportView(ExportViewMixin):
    """GET /api/v1/data-import/exports/guidance-records/ (admin only)."""

    export_type = ExportType.GUIDANCE_RECORDS
