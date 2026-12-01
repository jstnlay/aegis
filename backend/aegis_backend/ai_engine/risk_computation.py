"""
Risk scores computed on demand, not only from a shell.

``RiskScore`` is derived data: analytics reads it, no import writes it. The
management command was the only writer, so a deployment without a shell showed
an empty risk distribution however much grade and attendance data it held.

This module is the one implementation the command and the automatic triggers
share. It runs for a named grading period, so a term that is still open can be
scored from the data present so far: inputs that are not there yet become an
``insufficient_data`` row instead of a guess. That is a deliberate departure
from the guide's "completed quarters only" for the demo instance, where Term 2
and Term 3 have to be visible while their calendars are still open.

Automatic runs never dispatch notifications: a bulk import would otherwise
email guidance, advisers and parents once per recommended alert. The command
keeps notifications on, because a human asked for that run.
"""

import logging
from concurrent.futures import ThreadPoolExecutor

from apps.accounts.models import StudentProfile

from .quarterly_risk import (
    build_prediction,
    compute_quarter_inputs,
    held_result,
    load_model_for_quarter,
    model_version_for_quarter,
    predict,
    score_rule,
)
from .risk_service import integrate_risk_result

logger = logging.getLogger(__name__)

#: One recompute at a time, off the request thread. Publishing a whole school
#: means hundreds of per-learner queries, which is longer than the request
#: budget allows; the scores land a few seconds later and the page is refreshed
#: by the reader.
#:
# shortcut: a process restart drops a running recompute (the publish itself is
# already committed). Publishing again, or the command, recomputes it.
_risk_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aegis-risk")


def compute_period_risk(
    period,
    *,
    students=None,
    dispatch_notifications: bool = False,
    dry_run: bool = False,
) -> dict:
    """
    Score every active student for one grading period.

    ``students`` narrows the batch (a single finalized grade only changes that
    learner's inputs). The result is a dict of counts plus, for a dry run, one
    row per learner.
    """
    if period is None:
        raise ValueError("A grading period is required.")

    if students is None:
        students = StudentProfile.objects.filter(is_active=True).select_related(
            "user", "section"
        )
    students = list(students)

    stored = load_model_for_quarter(period.order)
    model, metadata = stored if stored is not None else (None, {})
    term = _term_for_period(period)

    processed = alerts = held = 0
    dry_run_rows = []

    for student in students:
        inputs = compute_quarter_inputs(student, period)

        if inputs.get("computation_status") != "ready":
            held += 1
            processed += 1
            prediction = held_result(
                inputs,
                "missing required record(s): "
                + ", ".join(inputs.get("missing") or []),
            )
            if dry_run:
                dry_run_rows.append(
                    {
                        "name": student.user.get_full_name(),
                        "prediction": prediction,
                        "inputs": inputs,
                    }
                )
                continue
            integrate_risk_result(
                student,
                prediction,
                model_version=prediction["model_version"],
                feature_snapshot=inputs,
                dispatch_notifications=False,
                term=term,
            )
            continue

        rule = score_rule(inputs)
        if model is None:
            model_result = {
                "model_status": "unavailable",
                "reason": "no_model_for_quarter",
                "model_version": model_version_for_quarter(period.order),
            }
        else:
            model_result = predict(model, metadata, inputs)

        prediction = build_prediction(inputs, rule, model_result)
        processed += 1

        if dry_run:
            dry_run_rows.append(
                {"name": student.user.get_full_name(), "prediction": prediction}
            )
            continue

        result = integrate_risk_result(
            student,
            prediction,
            model_version=prediction["model_version"],
            feature_snapshot=inputs,
            dispatch_notifications=dispatch_notifications,
            term=term,
        )
        if result.state_changed:
            alerts += 1

    return {
        "period": period,
        "processed": processed,
        "alerts": alerts,
        "held": held,
        "dry_run_rows": dry_run_rows,
    }


def recompute_for_terms(term_ids) -> list[dict]:
    """
    Recompute every period of the affected academic year(s) that has published
    grades, in order.

    A later term's inputs include the previous term's average, so publishing
    Term 1 changes what Term 2 scores should say. Walking the whole year in
    order keeps a stale earlier row from surviving a later publish.
    """
    from apps.academics.models import Grade, GradingPeriod

    term_ids = [term_id for term_id in term_ids if term_id]
    if not term_ids:
        return []

    year_ids = set(
        GradingPeriod.objects.filter(academic_term_id__in=term_ids).values_list(
            "academic_year_id", flat=True
        )
    )
    if not year_ids:
        return []

    periods = GradingPeriod.objects.filter(academic_year_id__in=year_ids).order_by(
        "order", "start_date"
    )
    results = []
    for period in periods:
        has_grades = Grade.objects.filter(
            grading_period=period, status="finalized", score__isnull=False
        ).exists()
        if not has_grades:
            continue
        results.append(compute_period_risk(period))
    return results


def recompute_for_grade(grade) -> dict | None:
    """Recompute one learner after a single grade was finalized."""
    if grade.grading_period_id is None:
        return None
    return compute_period_risk(grade.grading_period, students=[grade.student])


def recompute_after_import(job) -> list[dict]:
    """
    Attendance changes the absences and required-days inputs, so it triggers a
    recompute for the job's term. Grades do not: an import lands as draft, and
    a draft grade is not read by the risk engine.

    Only the job's own term is recomputed. Attendance does not feed a later
    term's inputs, so there is no cascade to walk the way publishing has one.
    """
    from apps.academics.models import Grade, GradingPeriod
    from apps.data_import.constants import ImportType

    if job.import_type != ImportType.ATTENDANCE or not job.term_id:
        return []

    periods = GradingPeriod.objects.filter(academic_term_id=job.term_id).order_by(
        "order", "start_date"
    )
    results = []
    for period in periods:
        has_grades = Grade.objects.filter(
            grading_period=period, status="finalized", score__isnull=False
        ).exists()
        if has_grades:
            results.append(compute_period_risk(period))
    return results


def safe_recompute_for_terms(term_ids):
    """Never let a risk failure fail the write that triggered it."""
    try:
        return recompute_for_terms(term_ids)
    except Exception:
        logger.exception("Risk recomputation failed for terms %s", term_ids)
        return []


def schedule_recompute_for_terms(term_ids):
    """
    Recompute on a worker thread and return before the request does.

    A bulk publish can touch three terms and every learner, which is longer
    than a request may stay open. The rows are already committed when this is
    called, so a dropped run only leaves the scores stale until the next
    publish or the command.
    """
    term_ids = [term_id for term_id in term_ids if term_id]
    if not term_ids:
        return
    _risk_executor.submit(_run_scheduled_recompute, term_ids)


def _run_scheduled_recompute(term_ids):
    from django.db import close_old_connections

    # A worker thread gets its own connection; closing stale state first is
    # what the import worker does for the same reason.
    close_old_connections()
    try:
        safe_recompute_for_terms(term_ids)
    finally:
        close_old_connections()


def safe_recompute_for_grade(grade):
    try:
        return recompute_for_grade(grade)
    except Exception:
        logger.exception("Risk recomputation failed for grade %s", grade.pk)
        return None


def safe_recompute_after_import(job):
    try:
        return recompute_after_import(job)
    except Exception:
        logger.exception("Risk recomputation failed for import job %s", job.pk)
        return []


def _term_for_period(period):
    """
    The global term a period rolls up to.

    ``GradingPeriod.academic_term`` is the link ``0009`` backfills and
    ``provision_client_school`` now creates; the name fallback covers a period
    created by hand without it.
    """
    if period.academic_term_id is not None:
        return period.academic_term

    from apps.academics.models import AcademicTerm

    return AcademicTerm.objects.filter(
        name=period.name, academic_year=period.academic_year.name
    ).first()
