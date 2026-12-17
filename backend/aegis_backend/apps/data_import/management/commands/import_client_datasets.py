"""
Load every client dataset through the import pipeline.

The client school's data is four Term 1 Electronic Class Record workbooks at
the repository root plus generated Term 2/3 grade workbooks and one SF2
attendance workbook per class and term under ``docs/client-datasets/``. Each
file goes through the same parser and importers the admin upload screen uses,
so what this command writes is what an upload of the same file writes.

The manifest is ordered roster -> grades -> attendance:

* the roster is uploaded once per class, before any grade or attendance file,
  because those files resolve the learner through an active enrollment;
* the four root workbooks supply Term 1 grades, the eight generated workbooks
  supply Terms 2 and 3;
* the twelve SF2 files supply attendance for Terms 1, 2 and 3.

Every grade and attendance job is tagged with the AcademicTerm its file
belongs to (SY 2026-2027, Term 1/2/3). A re-run skips a grade workbook whose
client grades for that level and term are already finalized: the importer
would refuse every row with FINALIZED_GRADE_LOCKED, and reopening grades is an
explicit administrator action. Attendance backfill then fills every missing
weekday in each dated term so the monthly attendance trend has every month.

Usage:
    python manage.py import_client_datasets
    python manage.py import_client_datasets --email hiscarechristiantanauan1+admin@gmail.com
    python manage.py import_client_datasets --path docs/client-datasets/attendance-sf2-client-grade-7-term-1.xlsm
"""

from dataclasses import dataclass
from pathlib import Path

from django.core.files import File
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import User
from apps.academics.models import AcademicTerm, Grade
from apps.data_import.constants import FileType, ImportType, JobStatus, RecordStatus
from apps.data_import.models import ImportJob, ImportRecord
from apps.data_import.runner import process_records
from apps.data_import.xlsx_pipeline import XlsxValidationError, validate_raw_xlsx

#: The school year the client workbooks and generated samples belong to.
CLIENT_ACADEMIC_YEAR = "2026-2027"

#: The four Term 1 Electronic Class Record workbooks at the repository root.
CLIENT_WORKBOOKS = (
    "GRADE-7-LATEST-SEPTEMBER-4-2026.xlsx",
    "GRADE-8-LATEST-SEPTEMBER-4-2026.xlsx",
    "GRADE-9-LATEST-SEPTEMBER-4-2026.xlsx",
    "GRADE-10-LATEST-SEPTEMBER-4-2026.xlsx",
)

#: Grade levels covered by the client datasets.
CLIENT_LEVELS = (7, 8, 9, 10)

#: The client section each grade level's workbooks write, matching the ECR
#: rosters (``docs/client-datasets/README.md``). Two classes share a grade
#: level, but the school's four classes never do, so a level names one section.
CLIENT_SECTION_BY_LEVEL = {7: "Timothy", 8: "Ephesians", 9: "Daniel", 10: "Daniel"}

#: The generated Term 2/3 samples and SF2 attendance files.
CLIENT_DATASET_DIR = Path("docs") / "client-datasets"
GENERATED_GRADE_FILE = "grades-ecr-client-grade-{level}-term-{number}.xlsx"
ATTENDANCE_FILE = "attendance-sf2-client-grade-{level}-term-{number}.xlsm"
CLIENT_TERM_NUMBERS = (1, 2, 3)
GENERATED_TERM_NUMBERS = (2, 3)

#: The repository root. This module lives at
#: ``backend/aegis_backend/apps/data_import/management/commands/``, so the
#: root is six levels up.
REPO_ROOT = Path(__file__).resolve().parents[6]


@dataclass(frozen=True)
class DatasetFile:
    """One upload in the client-dataset manifest."""

    path: Path
    import_type: str
    label: str
    term_name: str | None = None
    level: int | None = None


def build_manifest(root: Path = REPO_ROOT) -> tuple[DatasetFile, ...]:
    """Every client upload in the order it must run: rosters, grades, attendance."""
    dataset_dir = root / CLIENT_DATASET_DIR
    entries: list[DatasetFile] = []

    for level in CLIENT_LEVELS:
        entries.append(
            DatasetFile(
                path=root / CLIENT_WORKBOOKS[level - CLIENT_LEVELS[0]],
                import_type=ImportType.STUDENTS,
                label="roster",
                level=level,
            )
        )

    for level in CLIENT_LEVELS:
        entries.append(
            DatasetFile(
                path=root / CLIENT_WORKBOOKS[level - CLIENT_LEVELS[0]],
                import_type=ImportType.GRADES,
                label="grades",
                term_name="Term 1",
                level=level,
            )
        )
    for number in GENERATED_TERM_NUMBERS:
        for level in CLIENT_LEVELS:
            entries.append(
                DatasetFile(
                    path=dataset_dir
                    / GENERATED_GRADE_FILE.format(level=level, number=number),
                    import_type=ImportType.GRADES,
                    label="grades",
                    term_name=f"Term {number}",
                    level=level,
                )
            )

    for number in CLIENT_TERM_NUMBERS:
        for level in CLIENT_LEVELS:
            entries.append(
                DatasetFile(
                    path=dataset_dir
                    / ATTENDANCE_FILE.format(level=level, number=number),
                    import_type=ImportType.ATTENDANCE,
                    label="attendance",
                    term_name=f"Term {number}",
                    level=level,
                )
            )

    return tuple(entries)


class Command(BaseCommand):
    help = (
        "Load every client school dataset (Term 1-3 grades and attendance) "
        "through the import pipeline."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--email",
            dest="email",
            help=(
                "The account that owns the import jobs. "
                "Defaults to the first administrator account."
            ),
        )
        parser.add_argument(
            "--path",
            action="append",
            dest="paths",
            help=(
                "Load only manifest file(s) at these paths. Repeatable. "
                "Defaults to all 28 client dataset files."
            ),
        )

    def handle(self, *args, **options):
        uploader = self._resolve_uploader(options.get("email"))
        entries = self._resolve_entries(options.get("paths"))
        terms = self._resolve_terms(entries)
        self._check_files_exist(entries)

        failures = 0
        skipped = 0
        for entry in entries:
            term = terms.get(entry.term_name) if entry.term_name else None
            if entry.import_type == ImportType.GRADES and self._finalized_exists(
                entry, term
            ):
                skipped += 1
                self.stdout.write(
                    f"SKIP {entry.path.name} as {entry.label} "
                    f"({term.name if term else 'no term'}): finalized grades "
                    "already exist for this class and term; reopen grades "
                    "before re-importing."
                )
                continue

            job = self._run_import(uploader, entry, term)
            failed = (
                job.error_rows > 0
                or job.status in (JobStatus.FAILED, JobStatus.PARTIAL)
            )
            status = "OK " if not failed else "ERR"
            term_text = f" {term}" if term else ""
            self.stdout.write(
                f"{status} {entry.path.name} as {entry.label}{term_text}: "
                f"status={job.status} rows={job.total_rows} "
                f"imported={job.processed_rows} errors={job.error_rows}"
            )
            if failed:
                failures += 1
                for record in job.records.filter(status=RecordStatus.ERROR)[:5]:
                    self.stdout.write(
                        f"     row {record.row_number}: {record.error_message}"
                    )

        if not failures:
            call_command("backfill_attendance", stdout=self.stdout)

        self._report_coverage()
        if failures:
            raise CommandError(
                f"{failures} import(s) reported row errors; see the output above."
            )
        if skipped:
            self.stdout.write(
                f"Done with {skipped} grade file(s) skipped because their "
                "grades are finalized."
            )

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------

    def _resolve_uploader(self, email):
        if email:
            user = User.objects.filter(email__iexact=email).first()
            if user is None:
                raise CommandError(f"No user with email {email!r}.")
            return user
        admin = User.objects.filter(role=User.Role.ADMIN).order_by("created_at").first()
        if admin is None:
            raise CommandError(
                "No administrator account exists; the import jobs need an "
                "uploader. Create one and pass it with --email."
            )
        return admin

    def _resolve_entries(self, paths):
        manifest = build_manifest()
        if not paths:
            return manifest

        requested = {Path(path).resolve() for path in paths}
        matched = [
            entry for entry in manifest if entry.path.resolve() in requested
        ]
        unmatched = requested - {entry.path.resolve() for entry in manifest}
        if unmatched:
            raise CommandError(
                "Path(s) are not part of the client dataset manifest: "
                + ", ".join(str(path) for path in sorted(unmatched))
            )
        return tuple(matched)

    def _resolve_terms(self, entries):
        names = {entry.term_name for entry in entries if entry.term_name}
        terms = {
            term.name: term
            for term in AcademicTerm.objects.filter(
                academic_year=CLIENT_ACADEMIC_YEAR, name__in=names
            )
        }
        missing = sorted(names - set(terms))
        if missing:
            raise CommandError(
                f"Missing academic term(s) for {CLIENT_ACADEMIC_YEAR}: "
                + ", ".join(missing)
                + ". Run `python manage.py provision_client_school` first."
            )
        return terms

    def _check_files_exist(self, entries):
        missing = [entry.path for entry in entries if not entry.path.is_file()]
        if missing:
            raise CommandError(
                "Dataset file(s) not found: "
                + ", ".join(str(path) for path in missing)
            )

    def _finalized_exists(self, entry, term):
        if term is None or entry.level is None:
            return False
        # Scope to the client's own section for this level. Matching by grade
        # level alone would treat the QA seed's finalized grades - same levels,
        # same terms, different sections - as the client's, and skip an import
        # that has not happened yet. The deployed database carries both.
        return Grade.objects.filter(
            term=term,
            status=Grade.StatusChoices.FINALIZED,
            subject_assignment__section__name=CLIENT_SECTION_BY_LEVEL[entry.level],
            subject_assignment__section__grade_level__level_number=entry.level,
            subject_assignment__academic_year__name=CLIENT_ACADEMIC_YEAR,
        ).exists()

    # ------------------------------------------------------------------
    # One upload
    # ------------------------------------------------------------------

    def _run_import(self, uploader, entry, term):
        path = entry.path
        import_type = entry.import_type
        with open(path, "rb") as handle:
            job = ImportJob.objects.create(
                uploaded_by=uploader,
                file=File(handle, name=path.name),
                file_type=FileType.XLSX,
                import_type=import_type,
                term=term,
                status=JobStatus.PENDING,
            )

        job.status = JobStatus.PROCESSING
        job.save(update_fields=["status", "updated_at"])

        try:
            with open(path, "rb") as handle:
                result = validate_raw_xlsx(
                    handle,
                    path.name,
                    import_type=import_type,
                )
        except XlsxValidationError as exc:
            job.status = JobStatus.FAILED
            job.error_log = [{"code": exc.code, "message": exc.message}]
            job.save(update_fields=["status", "error_log", "completed_at", "updated_at"])
            self.stderr.write(f"{path.name}: the file was rejected: {exc.message}")
            return job

        with transaction.atomic():
            ImportRecord.objects.bulk_create(
                [
                    ImportRecord(
                        job=job,
                        row_number=index,
                        data=row_data,
                        status=RecordStatus.ERROR,
                        error_message="",
                    )
                    for index, row_data in enumerate(result.rows, start=1)
                ]
            )

        if not result.rows:
            # Valid headers but no data rows: the same completed, empty job
            # the upload screen writes.
            job.status = JobStatus.COMPLETED
            job.total_rows = 0
            job.save(update_fields=["status", "total_rows", "updated_at"])
            return job

        records = list(job.records.order_by("row_number"))
        process_records(job, records, result.headers)
        return job

    # ------------------------------------------------------------------
    # Coverage
    # ------------------------------------------------------------------

    def _report_coverage(self):
        from apps.analytics.services import data_coverage

        coverage = data_coverage()
        for term in coverage["terms"]:
            months = ",".join(
                month["month"] for month in term["attendance_months"]
            )
            self.stdout.write(
                f"COVERAGE {term['term_name']} ({term['academic_year']}): "
                f"grades={term['grade_count']} "
                f"finalized={term['finalized_grade_count']} "
                f"attendance={term['attendance_count']} "
                f"months={months or 'none'} "
                f"sections={term['sections_with_attendance']}/"
                f"{term['sections_total']}"
            )
            if term["recorded_months"] == 1:
                self.stdout.write(
                    "     LOW DATA: only one month is recorded for this term."
                )
            elif term["missing_attendance"]:
                self.stdout.write(
                    "     missing attendance sections: "
                    f"{len(term['missing_attendance'])} term-month section(s)"
                )
