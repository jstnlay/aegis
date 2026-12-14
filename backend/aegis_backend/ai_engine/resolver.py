"""
AEGIS AI Engine — Recommendation Resolver.

PH9 D22: Decision Tree identifies risk class, risk score, academic need,
subject/topic weakness. A separate Recommendation Resolver maps needs
to LearningItems.

The Decision Tree must NOT directly output resource IDs or arbitrary
resource text. The resolver produces recommendation candidates.

PH9 D23: Recommendation pipeline:
  candidate generation → hard filtering → relevance ranking →
  diversity filtering → final recommendations
"""

from __future__ import annotations

from typing import Any

from ai_engine.config import WEAK_SUBJECT_THRESHOLD


def extract_academic_needs(
    feature_dict: dict[str, Any],
    prediction: dict[str, Any],
) -> list[dict[str, Any]]:
    """
    Extract academic needs from features + prediction.

    The Decision Tree does NOT directly output resource IDs. It provides
    the risk class, score, and student-specific factors. The resolver
    interprets those into academic needs.

    Returns list of need dicts:
      {need_type, subject_id, topic, reason}
    """
    needs = []

    weak_threshold = WEAK_SUBJECT_THRESHOLD

    # Basic need extraction from features:
    current_avg = feature_dict.get("current_term_grade_average")
    if current_avg is not None and current_avg < weak_threshold:
        needs.append({
            "need_type": "overall_academic_support",
            "subject_id": None,
            "topic": None,
            "reason": f"Term average {current_avg:.1f} below target",
        })

    weak_count = feature_dict.get("weak_subject_count", 0)
    if weak_count > 0:
        needs.append({
            "need_type": "weak_subject_support",
            "subject_id": None,
            "topic": None,
            "reason": f"{weak_count} subject(s) below weak-subject threshold",
        })

    # Subject-level needs from the latest completed grading period. This is
    # what makes a recommendation reflect imported marks: "Mathematics 62"
    # resolves to Mathematics resources, not an arbitrary approved item.
    for subject in feature_dict.get("subject_grades") or []:
        if not isinstance(subject, dict):
            continue
        score = subject.get("score")
        if score is None or score >= weak_threshold:
            continue
        name = subject.get("subject_name") or subject.get("subject_code")
        needs.append({
            "need_type": "subject_performance",
            "subject_id": subject.get("subject_id"),
            "subject_name": name,
            "topic": subject.get("topic"),
            # How far below target, as a fraction of the threshold. The
            # weakest subject must outrank a subject that only just missed it.
            "severity": round(
                (weak_threshold - score) / weak_threshold, 4
            ),
            "reason": f"{name or 'Subject'} average {score:.1f} below target",
        })

    trend = feature_dict.get("grade_trend")
    if trend is not None and trend < -5:
        needs.append({
            "need_type": "declining_trend",
            "subject_id": None,
            "topic": None,
            "reason": f"Grade trend declining by {abs(trend):.1f} points",
        })

    # Subject-specific needs from the DT explanation/decision path
    explanation = prediction.get("explanation", {})
    contributing = explanation.get("contributing_factors", [])
    for factor in contributing:
        if factor.get("feature") == "current_term_grade_average":
            if factor.get("value", 100) < weak_threshold:
                needs.append({
                    "need_type": "subject_performance",
                    "subject_id": None,
                    "topic": None,
                    "reason": "Low subject performance identified",
                })

    if not needs:
        needs.append({
            "need_type": "study_support",
            "subject_id": None,
            "topic": None,
            "reason": "General study support",
        })

    # Deduplicate
    seen = set()
    deduped = []
    for need in needs:
        key = (need["need_type"], need.get("subject_id"), need.get("topic"))
        if key not in seen:
            seen.add(key)
            deduped.append(need)
    return deduped


def resolve_recommendations(
    student_profile,
    feature_dict: dict[str, Any],
    prediction: dict[str, Any],
    *,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """
    Resolve academic needs to recommendation candidates.

    Implements PH9 D23 pipeline:
      candidate generation → hard filtering → relevance ranking →
      diversity filtering → final recommendations

    Returns list of recommendation dicts.
    """
    from apps.cms.models import LearningItem

    # Extract grade_level_id from student profile or feature dict
    if hasattr(student_profile, "grade_level_id"):
        grade_level_id = student_profile.grade_level_id
    else:
        grade_level_id = feature_dict.get("grade_level_id")

    # 1. Extract academic needs from DT output (not DT directly → resource IDs)
    needs = extract_academic_needs(feature_dict, prediction)

    # 2. Candidate generation: all eligible learning items
    eligible_items = LearningItem.objects.filter(
        lifecycle_status="approved",
        is_active=True,
    ).select_related("subject")

    # 3. Hard filtering: match subject + grade level
    hard_filtered = _hard_filter(eligible_items, grade_level_id)

    # 4. Content-based relevance ranking (academic relevance first)
    ranked = _rank_by_relevance(hard_filtered, needs)

    # When a subject-level need exists and at least one item targets it, show
    # only targeting items. Otherwise a weak-in-Mathematics student would still
    # receive English and Science resources after the Mathematics ones.
    has_targeted_need = any(
        need.get("subject_id") or need.get("topic") or need.get("tags")
        for need in needs
    )
    targeted = [row for row in ranked if row[2]]
    if has_targeted_need and targeted:
        ranked = targeted

    # 5. Diversity filtering
    diverse = _diversity_filter(ranked, needs, limit)

    return diverse


def _hard_filter(queryset, grade_level_id):
    """
    Hard constraints: approved, active, correct subject, relevant
    topic/skill. Only APPROVED + ACTIVE have been filtered already at
    the queryset level; here we apply subject/grade relevance.
    """
    # Grade level relevance
    if grade_level_id:
        queryset = queryset.filter(
            grade_level_id=grade_level_id
        )

    items = list(queryset)
    return items


def _rank_by_relevance(items, needs):
    """
    Academic relevance takes precedence over generic similarity.

    Score items by match to identified academic needs:
      - item.subject matches a need's weak subject (highest)
      - item.topic matches a need's topic
      - item.tags match a need's tags

    Returns ``(item, score, targeted)``. ``targeted`` is true when the item
    matched a specific subject/topic/tag need, not merely the generic
    "any academic item" signal.
    """
    scored = []
    for item in items:
        generic_score = 0.0
        targeted_score = 0.0
        item_subject_id = str(item.subject_id) if item.subject_id else None

        for need in needs:
            need_type = need.get("need_type")
            # Overall academic support need → any academic item matches
            if need_type in (
                "overall_academic_support",
                "weak_subject_support",
                "declining_trend",
            ):
                generic_score += 1.0

            # Subject-specific matching. Compare string ids: `item.subject_id`
            # is a UUID while the feature snapshot carries strings.
            need_subject_id = need.get("subject_id")
            if need_subject_id and item_subject_id == str(need_subject_id):
                targeted_score += 4.0 + float(need.get("severity") or 0.0)

            # Topic/skill tag match
            if need.get("topic") and item.topic == need["topic"]:
                targeted_score += 2.0

            # Tags match
            need_tags = need.get("tags", [])
            item_tags = item.tags or []
            overlap = set(need_tags) & set(item_tags)
            if overlap:
                targeted_score += 1.5 * len(overlap)

        scored.append((item, generic_score + targeted_score, targeted_score > 0))

    # Sort by relevance score descending; the item title is a stable tie-break
    # so two reads of the same records cannot reorder the list.
    scored.sort(key=lambda row: (-row[1], row[0].title))
    return scored


def _diversity_filter(ranked, needs, limit):
    """
    Diversity: avoid recommending many items of the same type/subject.
    """
    pair_seen = set()
    subject_counts = {}
    results = []

    for item, score, _targeted in ranked:
        if len(results) >= limit:
            break

        subject_id = str(item.subject_id) if item.subject_id else None
        # At most one item of each type per subject, and two per subject.
        pair = (item.item_type, subject_id)
        if pair in pair_seen:
            continue
        if subject_id and subject_counts.get(subject_id, 0) >= 2:
            continue

        pair_seen.add(pair)
        if subject_id:
            subject_counts[subject_id] = subject_counts.get(subject_id, 0) + 1

        results.append({
            "learning_item_id": str(item.id),
            "title": item.title,
            "description": item.description,
            "item_type": item.item_type,
            "subject_id": subject_id,
            "subject": item.subject.name if item.subject_id else None,
            "topic": item.topic,
            "relevance_score": round(score, 2),
            "reason": _reason_for_item(item, needs),
            "method": "content_based",
        })

    return results


def _reason_for_item(item, needs):
    """The need that actually matched this item, in words a student can use."""
    item_subject_id = str(item.subject_id) if item.subject_id else None
    for need in needs:
        if need.get("subject_id") and str(need["subject_id"]) == item_subject_id:
            return need.get("reason") or "Matched to your grades and attendance"
    for need in needs:
        if need.get("topic") and item.topic == need["topic"]:
            return need.get("reason") or "Matched to your grades and attendance"
    return needs[0].get("reason") if needs else "Matched to your grades and attendance"
