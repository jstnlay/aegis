"""
Quarterly batch risk computation (pilot scoring version ``quarterly_v1``).

For one completed quarter it computes, per active student, the guide's measured
inputs, the rule score and label, and, when an applicable, complete model is
available, the model category and Risk Index. Every result is stored as a
RiskScore; a RiskAlert follows the pilot notification policy (no prior alert,
category change, or a 10-point same-category index move).

    python manage.py run_risk_computation
    python manage.py run_risk_computation --dry-run
    python manage.py run_risk_computation --quarter-id <uuid>

The rule result is available without a model. A missing or unusable tree makes
only the model category and index unavailable; it does not suppress the rule
result.
"""

import logging

from django.core.management.base import BaseCommand

from ai_engine.quarterly_risk import load_model_for_quarter, resolve_quarter
from ai_engine.risk_computation import compute_period_risk

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Run the quarterly pilot risk computation for active students."

    def add_arguments(self, parser):
        parser.add_argument(
            "--academic-year-id",
            type=str,
            default=None,
            help="Restrict to a specific academic year (id).",
        )
        parser.add_argument(
            "--quarter-id",
            type=str,
            default=None,
            help="Grading period UUID to process (defaults to latest completed).",
        )
        parser.add_argument(
            "--quarter",
            type=int,
            default=None,
            help="Quarter order (1-4) to process.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Compute but do not persist or notify.",
        )

    def handle(self, *args, **options):
        from datetime import date

        from apps.academics.models import AcademicYear
        from apps.accounts.models import StudentProfile

        academic_year = None
        if options.get("academic_year_id"):
            academic_year = AcademicYear.objects.get(
                id=options["academic_year_id"]
            )
        else:
            academic_year = (
                AcademicYear.objects.filter(is_current=True)
                .order_by("-start_date")
                .first()
            )

        if academic_year is None:
            self.stderr.write(
                "No current academic year found; cannot compute risk."
            )
            return

        quarter = resolve_quarter(
            academic_year,
            quarter_id=options.get("quarter_id"),
            order=options.get("quarter"),
        )
        if quarter is None:
            self.stderr.write(
                f"No completed quarter found for {academic_year.name}; "
                "cannot compute risk."
            )
            return
        if quarter.end_date > date.today():
            self.stderr.write(
                f"{quarter.name} has not ended yet; the guide processes "
                "completed quarters only."
            )
            return

        if load_model_for_quarter(quarter.order) is None:
            self.stderr.write(
                f"No active model for Q{quarter.order}. The rule score and "
                "label will still be computed; the model category and Risk "
                f"Index stay unavailable. Train one with "
                f"`manage.py train_risk_model --quarter-id {quarter.id}`."
            )

        self.stdout.write(
            f"Computing Q{quarter.order} ({quarter.name}) of "
            f"{academic_year.name} for "
            f"{StudentProfile.objects.filter(is_active=True).count()} student(s)."
        )

        dry_run = options.get("dry_run", False)
        result = compute_period_risk(
            quarter, dispatch_notifications=True, dry_run=dry_run
        )

        if dry_run:
            for row in result["dry_run_rows"]:
                prediction = row["prediction"]
                explanation = prediction.get("explanation") or {}
                rule = explanation.get("rule") or {}
                model_result = explanation.get("model") or {}
                self.stdout.write(
                    f"  (dry-run) {row['name']}: "
                    f"rule={rule.get('label')} S={rule.get('score')} "
                    f"model={model_result.get('category')} "
                    f"index={model_result.get('index')} "
                    f"source={prediction['category_source']}"
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"Done Q{quarter.order}: {result['processed']} processed, "
                f"{result['alerts']} actionable alerts, {result['held']} held "
                "for missing required records."
            )
        )
