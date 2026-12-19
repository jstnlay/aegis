"""
The recommendation read path, shared by the HTTP view and the chatbot.

`ai_engine.recommender` computes the ranking; this module supplies the
database reads it needs and attaches a reason. It performs no authorization:
a caller must already have decided that `student` may be read.
"""

from __future__ import annotations

from typing import Any


def student_recommendations(student) -> dict[str, Any]:
    """
    Ranked learning items for one student.

    Returns ``{method, recommendations, needs}``. Only approved, active items
    are candidates. The student's grades and attendance drive the
    content-based fallback; their interaction history drives CF first.
    """
    from apps.cms.models import LearningItem, StudentInteraction
    from apps.cms.resource_links import learning_item_url
    from ai_engine.recommender import explain_recommendations, recommend
    from ai_engine.resolver import extract_academic_needs

    # Every interaction in the school, not just this student's. CF computes
    # item-item similarity across the whole cohort; scoping the matrix to one
    # student would make every similarity zero by construction.
    interactions = list(
        StudentInteraction.objects.select_related("learning_item")
    )
    own_interactions = [
        interaction
        for interaction in interactions
        if str(interaction.student_id) == str(student.id)
    ]

    # Only APPROVED + ACTIVE items are recommendable. `LearningItem
    # .is_recommendation_eligible` is that rule; it is applied here rather
    # than inside the recommender because the recommender is also used by
    # offline benchmark code that supplies its own item list.
    learning_items = [
        item
        for item in LearningItem.objects.select_related("subject", "grade_level")
        if item.is_recommendation_eligible
    ]

    features, prediction = _student_signals(student)

    result = recommend(
        student,
        interactions,
        learning_items,
        feature_dict=features,
        prediction=prediction,
    )

    # Gemini writes the reason for each item when it is available; the
    # deterministic reason stays in place when it is not.
    try:
        needs = extract_academic_needs(features, prediction)
    except Exception:
        needs = []
    result["recommendations"] = explain_recommendations(
        result["recommendations"], method=result["method"], needs=needs
    )

    # Every row must be openable, not only readable: attach the same safe
    # http(s)-or-DepEd-search link the chatbot uses. The item objects are
    # already in memory, so this costs no extra query.
    items_by_id = {str(item.id): item for item in learning_items}
    for row in result["recommendations"]:
        item = items_by_id.get(str(row.get("learning_item_id")))
        row["url"] = learning_item_url(item) if item is not None else ""

    result["needs"] = needs

    # The UI needs a durable saved marker, not only the POST acknowledgement.
    # These come from the same cohort read, so no extra query is made.
    result["saved_item_ids"] = sorted(
        {
            str(interaction.learning_item_id)
            for interaction in own_interactions
            if interaction.interaction_type == "saved"
        }
    )
    result["viewed_item_ids"] = sorted(
        {
            str(interaction.learning_item_id)
            for interaction in own_interactions
            if interaction.interaction_type == "viewed"
        }
    )
    return result


def _student_signals(student):
    """
    Feature dict + prediction for the content-based path.

    Returns `(features, prediction)`. The prediction is empty when the risk
    engine has not run, because a fabricated risk level would let
    `extract_academic_needs` invent a need. `resolve_recommendations` reads
    needs from the feature dict regardless, so content-based still works off
    real grades and attendance alone.
    """
    from apps.academics.models import AcademicYear, GradingPeriod
    from ai_engine.feature_engine import compute_student_features

    year = (
        AcademicYear.objects.filter(is_current=True)
        .order_by("-start_date")
        .first()
    )
    if year is None:
        return {}, {}

    from datetime import date

    completed = list(
        GradingPeriod.objects.filter(
            academic_year=year, end_date__lte=date.today()
        ).order_by("order")
    )

    features = compute_student_features(student, completed, year)

    # The latest stored RiskScore for this student, if the engine has run.
    # A read-only lookup: nothing here triggers a computation.
    from apps.guidance.models import RiskScore

    latest = (
        RiskScore.objects.filter(student=student).order_by("-computed_at").first()
    )
    if latest is None:
        return features, {}

    return features, {
        "risk_level": latest.risk_level,
        "risk_score": latest.risk_score,
        "explanation": latest.explanation or {},
    }
