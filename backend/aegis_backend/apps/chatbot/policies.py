"""
Phase 9 chatbot — deterministic intent/rule layer.

Local-first, least-privilege, role-aware. This is the deterministic
intent classifier used when the LLM is unavailable or for low-confidence
queries. It uses lightweight keyword/pattern matching + simple entity
extraction — no external dependencies.

INTENT and URGENCY are separate (D25).
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from apps.chatbot.taxonomy import (
    ChatEntity,
    ChatIntent,
    UrgencyLevel,
)

# ---------------------------------------------------------------------------
# Keyword rules (deterministic matching)
# ---------------------------------------------------------------------------

# Greeting patterns
GREETING_PATTERNS = [
    r"\b(hi|hello|hey|good\s*(morning|afternoon|evening)|kumusta|kamusta)\b",
    r"^hi\b",
]

# Help patterns
HELP_PATTERNS = [
    r"\bhelp\b",
    r"\btulong\b",
    r"\bwhat can you do\b",
    r"\bano kaya mo\b",
]

# Navigation patterns.
#
# Requires a UI noun, not just "find". "How do I find my grades?" is genuinely
# ambiguous — the user may want the grade — and it resolves to ask_grade, which
# is the more useful reading. Only an explicit page/menu/section reference counts
# as navigation, so this never steals a content question that happens to start
# with "how do I find".
NAVIGATION_PATTERNS = [
    r"\b(where|how)\s*(do|can|to)\s*(i|we)\s*(find|see|view|access|go to)\s+(the\s+)?(page|menu|screen|section|tab|button)\b",
    r"\b(how|paano)\s+.*\b(navigate|navigation)\b",
    r"\b(where)\s+(do|can)\s+(i|we)\s+go\b",
    r"\b(nasa|saan)\s+ako\s+(ma)?\s*(kita|nakita|makita)\b",
]

# Grade patterns. `point|points` is included because "how many points did I get"
# is the most natural way a student asks about a score; without it the message
# fell through to subject-help on the subject name alone.
GRADE_PATTERNS = [
    r"\b(grade|grades|mark|marks|score|scores|point|points)\b",
    r"\bano\s+.*\b(grade)\b",
    r"\b(grade ko|my grade|anong grade)\b",
    r"\bhow many\s+(points|marks)\b",
]

# Academic performance
PERFORMANCE_PATTERNS = [
    r"\b(performance|academic|academically)\b",
    r"\b(gawa|ginagawa)\s*(ko|sa)\b",
    r"\b(how|am)\s*(am|i)\s*(doing|performing)\b",
    r"\b(am i)\s+(doing well|improving|getting better)\b",
    r"\b(overall)\s+(performance|academic)\b",
]

# Subject help
SUBJECT_HELP_PATTERNS = [
    r"\b(subject|math|english|science|filipino|mapeh|tle|araling)\b",
    r"\btulong\s*(sa|ko)\b",
]

# Learning resource. The trigger is the document, not the activity: a bare
# "study" or "learn" is how a general question is phrased ("what is the meaning
# of study?"), and matching it returned a list of modules instead of an answer.
RESOURCE_PATTERNS = [
    r"\b(resources?|materials?|modules?|lessons?|reviewers?|handouts?)\b",
]

# A definition question is general knowledge, not a record lookup. Without
# this, "what is the meaning of attendance" returned the student's own
# attendance count, because the domain word matched before anything considered
# what was being asked. A possessive ("my", "ko") is left to the record
# intents: "what does my grade mean" is about their grade.
DEFINITION_PATTERNS = [
    r"\b(meaning|definition)\s+of\b",
    r"\bdefine\b",
    r"\bwhat\s+does\s+.+\s+mean\b",
    r"\bano\s+ang\s+ibig\s+sabihin\b",
]

# Study strategy. `how do i study` is matched before the bare `study` token in
# RESOURCE_PATTERNS because both fire on it, and "how do I study better" is a
# method question, not a request for a document.
STRATEGY_PATTERNS = [
    r"\b(strategy|technique|tips|study plan|how to study|how should i study)\b",
    r"\b(paano mag-aral|paano mag aral|pano mag-aaral)\b",
    r"\b(how)\s+(do|can|should)\s+(i|we)\s+(study|review|prepare)\b",
]

# Recommendation
RECOMMENDATION_PATTERNS = [
    r"\b(recommend|suggest|suggestion)\w*",
    r"\bwhat should (i|we) (study|review|do)\b",
    r"\b(what|ano)\s+(should|can)\s+(i|we)\s+(review|study|do)\b",
    r"\b(recommendation)\b",
    r"\b(any)\s+(suggestion|recommendation|advice|tip)\b",
    r"\b(need)\s+(suggestion|recommendation|advice)\b",
]

# Attendance
#
# `absen` covers the Filipino stem used bare ("ilang absen ko"), which the
# English-only `absent\w*` never matched, so the message fell through to
# UNKNOWN and the bot answered "I didn't fully understand". `pasok`/`late`/
# `tardiness` are how it is actually asked in Taglish.
ATTENDANCE_PATTERNS = [
    r"\b(attendance|absent|absences|absence|absent\w*|present|late|tardiness|tardy)\b",
    r"\b(absen|pasok|late|oras)\b",
    r"\b(pasok)\b",
    r"\b(ilan|how many)\s+(ang\s+)?(absen|missed)\w*",
    r"\b(how many|ilan)\s+(times|days)\s+(did|ng)\s+(i|ko)\s+(miss|absent|skip)",
]

# Attendance *status* — "how am I doing on attendance", as opposed to the raw
# count. Separated from ASK_ATTENDANCE because a student asking whether they are
# in trouble is asking a different question from one asking for a number, and
# they get different answers. Without this branch the intent was declared in
# `taxonomy.ChatIntent` and gated per role, but no code path could ever return it.
ATTENDANCE_STATUS_PATTERNS = [
    r"\b(am i|how am i|are i)\s+(doing|ok|fine)\b.*\b(attend\w*)\b",
    r"\b(attend\w*)\s+(record|status|rate)\b",
    r"\b(ok|okay|fine|good)\s+ba\s+(ang\s+)?(attend\w*|pasok)\b",
    r"\b(attend\w*)\s+ko\b",
]

# Assessment
ASSESSMENT_PATTERNS = [
    r"\b(assessment|exam|test|quiz|final)\b",
    r"\b(periodical|quarterly|long test)\b",
]

# Assessment schedule
SCHEDULE_PATTERNS = [
    r"\b(schedule|when|date|anong araw)\b",
    r"\b(kailan|ano ang araw)\b",
    r"\b(when is|what time is)\b",
]

# Assessment *instructions* — how an assessment is administered, as opposed to
# when it happens (`assessment_schedule`) or what it covers (`ask_assessment`).
# Declared in `taxonomy.ChatIntent` and gated per role from PH9, but with no
# branch able to return it until now.
INSTRUCTIONS_PATTERNS = [
    r"\b(how|instruction\w*|direction\w*|guideline\w*|rule\w*)\b.*\b(assess|quiz|exam|test)\w*",
    r"\b(assess|quiz|exam|test)\w*\b.*\b(instruction|how many question|how long|how many minutes|pass|open book)\b",
    r"\b(paano)\s+(mag\s*submit|magkwento|sumagot|mag-answer)",
    r"\b(ano ang)\s+(instruction\w*|pano)\b",
]

# Guidance help
GUIDANCE_HELP_PATTERNS = [
    r"\b(guidance|counseling|counselor)\b",
]

# ---------------------------------------------------------------------------
# Role-scoped domain summaries (PH11 Cycle 4)
#
# These are checked before the guidance block: "counseling session summary"
# contains "counseling", and the summary reading is the one the counselor
# meant. Each intent is then gated by role in `service.ALLOWED_INTENTS_BY_ROLE`,
# so the pattern being broad does not widen who may ask.
# ---------------------------------------------------------------------------

AT_RISK_PATTERNS = [
    r"\b(at[-\s]?risk)\b.*\b(student|students|learner|learners|pupil|pupils|list)\b",
    r"\b(who|which|how many|ilan)\b.*\b(at[-\s]?risk)\b",
    r"\brisk\s+(alert|alerts)\b",
]

CLASS_PERFORMANCE_PATTERNS = [
    r"\b(class|advisory)\b.*\b(performance|average|averages|doing|performing)\b",
    r"\b(performance|average)\b.*\b(of|in)\s+(my|the)\s+(class|advisory)\b",
    r"\bhow\s+(is|are)\s+(my|the)\s+(class|advisory|students)\b",
]

CONSULTATION_SUMMARY_PATTERNS = [
    r"\b(consultation|consultations|counseling\s+session|counseling\s+sessions)\b.*\b(summary|count|total|how many|this (week|month)|today)\b",
    r"\b(summary|count|total|how many)\b.*\b(consultation|consultations)\b",
]

SCHOOL_SUMMARY_PATTERNS = [
    r"\b(school|system)\b.*\b(summary|overview|statistics|stats|totals)\b",
    r"\b(how many)\b.*\b(students|teachers|faculty|sections)\b.*\b(school|system)\b",
    r"\b(school)\b.*\b(how many)\b",
]

# Intervention strategy (6.3.4). Checked before the generic recommendation and
# guidance patterns, but deliberately narrow: a bare "what should I do for" is
# not enough, because "what should I do for my grade" is a student's own
# question, not a counselor's case. It must name a person to act on. The role
# gate in `service.ALLOWED_INTENTS_BY_ROLE` is the second line of defence.
INTERVENTION_PATTERNS = [
    r"\bintervention\w*\b",
    r"\bwhat should i do for\b.*\b(student|learner|pupil|child|case)\b",
    r"\bbehavio\w*\s+and\s+academic\b",
    r"\bano\s+ang\s+gagawin\s+ko\b",
    r"\bpaano\s+matulungan\b",
]

# Express concern
CONCERN_PATTERNS = [
    r"\b(concern|worr(y|ied)|nervous|anxious|stressed|stress)\b",
    r"\b(alanganin|nag-aalala|problema)\b",
]

# Request counselor
#
# `makipag-usap` / `makipagkilala` are how "I want to talk to someone" is
# actually written in Taglish. Without them, "gusto ko makipag-usap sa
# counselor" fell through to GUIDANCE_HELP (a bare `counselor` match) and
# answered "Guidance is available to support you" — which is not what was asked.
# The explicit talk-to-someone phrasing is what distinguishes the two intents.
COUNSELOR_PATTERNS = [
    r"\b(counselor|guidance)\s*(appointment|meet|schedule)\b",
    r"\b(meet|talk|speak)\s*(with|to)?\s*(a|counselor|someone|guidance)\b",
    r"\b(makipag-usap|makipag-usap|makipagkilala|kausap)\b",
    r"\b(gusto| gusto)\s*ko\s+(makipag|makipag-?usap)\w*",
]

# Urgent concern patterns (FR-031 escalation)
#
# Precision matters more than recall here, and not for a subtle reason: a match
# here dispatches a real BEHAVIORAL_WARNING notification to a guidance counselor
# (service.create_escalation). A broad bare `\bhurt\b` or `\bkill\b` escalated
# "I hurt my ankle playing basketball" and "I'm killing it in math" — a
# counselor paged about a sprained ankle, which trains staff to ignore the
# channel and makes a real crisis notice less likely to be read.
#
# So self-harm wording is matched as a phrase with the first-person subject
# attached, not as a bare verb:
#   hurt      -> "hurt myself", "hurting myself", "I want to hurt ..."
#   kill      -> "kill myself", "killing myself", "want to kill ..."
# A bare "hurt"/"kill" is deliberately NOT a trigger. Recessive phrasing that
# names no actor ("want to disappear", "don't want to be here") is covered by
# the self-harm phrase patterns below.
URGENT_PATTERNS = [
    # Explicit, unambiguous escalation requests.
    r"\b(urgent|emergency|crisis)\b",
    r"\b(help me now|i need help now|need help immediately)\b",
    # Named crisis services / self-harm methods.
    r"\b(suicide|suicidal|self.harm|self-harm)\b",
    # First-person self-harm. The subject must be attached so "I hurt my ankle"
    # does not match.
    r"\b(hurt|harm|harming|hurts)\s+(my|my\s*own)self\b",
    r"\b(hurt|harm|harming|hurts)\s+myself\b",
    r"\b(been|always|constantly|keep|keeps|keeping)\s+(hurting|harming|hurt|harm)\s+myself\b",
    r"\b(kill|killing|kills)\s+(my|my\s*own)self\b",
    r"\b(kill|killing)\s+myself\b",
    r"\b(want|wants|wanted|wish|wishes)\s+to\s+(kill|hurt|harm)\b",
    r"\b(going|gonna|plan|planning|planning)\s+to\s+(kill|hurt|harm)\b",
    # Recessive phrasing with no actor named.
    r"\b(don'?t|do not)\s+want\s+to\s+(live|be here|exist)\b",
    r"\bwant\s+to\s+disappear\b",
]

# Subject names for entity extraction
SUBJECT_KEYWORDS = {
    "math": "Mathematics",
    "mathematics": "Mathematics",
    "english": "English",
    "science": "Science",
    "filipino": "Filipino",
    "mapeh": "MAPEH",
    "tle": "TLE",
    "araling panlipunan": "Araling Panlipunan",
    "ap": "Araling Panlipunan",
    "esp": "Edukasyon sa Pagpapakatao",
}

# Topic keywords (lightweight)
TOPIC_KEYWORDS = {
    "algebra": "Algebra",
    "geometry": "Geometry",
    "trigonometry": "Trigonometry",
    "fractions": "Fractions",
    "grammar": "Grammar",
    "vocabulary": "Vocabulary",
    "reading": "Reading",
    "biology": "Biology",
    "chemistry": "Chemistry",
    "physics": "Physics",
}


# Time references. The assistant answers a record question about the day,
# month or quarter the student named instead of an all-time average: "was I
# absent on November 1?" must not be answered with the term total.
MONTH_NUMBERS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}
_MONTH_ALTERNATION = "|".join(MONTH_NUMBERS)
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DAY_MONTH = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH_ALTERNATION})\b"
    r"(?:\s*,?\s*(\d{4}))?"
)
_MONTH_DAY = re.compile(
    rf"\b({_MONTH_ALTERNATION})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b"
    r"(?:\s*,?\s*(\d{4}))?"
)
_MONTH_YEAR = re.compile(rf"\b({_MONTH_ALTERNATION})\s*,?\s*(\d{{4}})\b")
_MONTH_ONLY = re.compile(
    rf"\b(?:in|during|for|of|last|this|since|about)\s+({_MONTH_ALTERNATION})\b"
)
_RELATIVE_DAY = re.compile(r"\b(today|yesterday)\b")
_QUARTER = re.compile(
    r"\b(first|second|third|fourth|1st|2nd|3rd|4th)\s+(?:quarter|grading)\b"
    r"|\bq([1-4])\b"
)
_QUARTER_NUMBERS = {
    "first": 1,
    "1st": 1,
    "second": 2,
    "2nd": 2,
    "third": 3,
    "3rd": 3,
    "fourth": 4,
    "4th": 4,
}


def _month_name(number: int) -> str:
    """Locale-independent month name, so the reply does not depend on LANG."""
    for name, value in MONTH_NUMBERS.items():
        if value == number:
            return name.capitalize()
    return f"month {number}"


def _safe_date(year: int, month: int, day: int):
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _extract_time_entities(text: str) -> list[ChatEntity]:
    """
    Extract the date, month or quarter the question names.

    A day without a year is emitted as `MM-DD`, so the lookup can match the
    student's record in whatever year it was recorded instead of guessing the
    year from today's date.
    """
    lower = text.lower()
    entities: list[ChatEntity] = []
    claimed: list[tuple[int, int]] = []

    def free(span: tuple[int, int]) -> bool:
        return not any(start < span[1] and span[0] < end for start, end in claimed)

    for match in _ISO_DATE.finditer(lower):
        parsed = _safe_date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if parsed and free(match.span()):
            entities.append(ChatEntity("date", parsed.isoformat()))
            claimed.append(match.span())

    for match in _DAY_MONTH.finditer(lower):
        if not free(match.span()):
            continue
        day = int(match.group(1))
        month = MONTH_NUMBERS[match.group(2)]
        year = int(match.group(3)) if match.group(3) else None
        value = (
            _safe_date(year, month, day).isoformat()
            if year and _safe_date(year, month, day)
            else f"{month:02d}-{day:02d}"
        )
        entities.append(ChatEntity("date", value))
        claimed.append(match.span())

    for match in _MONTH_DAY.finditer(lower):
        if not free(match.span()):
            continue
        month = MONTH_NUMBERS[match.group(1)]
        day = int(match.group(2))
        year = int(match.group(3)) if match.group(3) else None
        value = (
            _safe_date(year, month, day).isoformat()
            if year and _safe_date(year, month, day)
            else f"{month:02d}-{day:02d}"
        )
        entities.append(ChatEntity("date", value))
        claimed.append(match.span())

    for match in _RELATIVE_DAY.finditer(lower):
        if not free(match.span()):
            continue
        offset = 1 if match.group(1) == "yesterday" else 0
        entities.append(
            ChatEntity("date", (date.today() - timedelta(days=offset)).isoformat())
        )
        claimed.append(match.span())

    for match in _MONTH_YEAR.finditer(lower):
        if not free(match.span()):
            continue
        month = MONTH_NUMBERS[match.group(1)]
        entities.append(ChatEntity("month", f"{month}:{match.group(2)}"))
        claimed.append(match.span())

    for match in _MONTH_ONLY.finditer(lower):
        if not free(match.span()):
            continue
        entities.append(ChatEntity("month", str(MONTH_NUMBERS[match.group(1)])))
        claimed.append(match.span())

    for match in _QUARTER.finditer(lower):
        if not free(match.span()):
            continue
        word = match.group(1) or f"q{match.group(2)}"
        order = _QUARTER_NUMBERS.get(word) or int(word[1:])
        entities.append(ChatEntity("period", str(order)))
        claimed.append(match.span())

    return entities


def _extract_subject_entities(text: str) -> list[ChatEntity]:
    """Extract subject entities from message text."""
    entities = []
    lower = text.lower()
    for keyword, name in SUBJECT_KEYWORDS.items():
        if re.search(rf"\b{re.escape(keyword)}\b", lower):
            entities.append(ChatEntity("subject", name))
    return entities


def _extract_topic_entities(text: str) -> list[ChatEntity]:
    """Extract topic entities from message text."""
    entities = []
    lower = text.lower()
    for keyword, name in TOPIC_KEYWORDS.items():
        if re.search(rf"\b{re.escape(keyword)}\b", lower):
            entities.append(ChatEntity("topic", name))
    return entities


def _extract_entities(text: str) -> list[ChatEntity]:
    """Combine entity extraction from all entity types."""
    entities = []
    entities.extend(_extract_subject_entities(text))
    entities.extend(_extract_topic_entities(text))
    entities.extend(_extract_time_entities(text))
    return entities


def detect_urgent(text: str) -> bool:
    """Detect urgent concern signals (D26)."""
    lower = text.lower()
    return any(re.search(pat, lower) for pat in URGENT_PATTERNS)


def detect_elevated(text: str) -> bool:
    """Detect elevated concern (supportive response needed)."""
    lower = text.lower()
    return any(re.search(pat, lower) for pat in CONCERN_PATTERNS)


def classify_urgency(text: str) -> UrgencyLevel:
    """
    Classify urgency level for a message.

    - URGENT if urgent concern patterns match (FR-031 escalation)
    - ELEVATED if concern is expressed
    - NORMAL otherwise

    IMPORTANT: Not keyword-only simplistic emergency logic; this provides
    the deterministic baseline. The application controls escalation.
    """
    lower = text.lower()
    if detect_urgent(lower):
        return UrgencyLevel.URGENT
    if detect_elevated(lower):
        if re.search(r"\b(counselor|guidance)\b", lower):
            return UrgencyLevel.ELEVATED
        return UrgencyLevel.ELEVATED
    return UrgencyLevel.NORMAL


def classify_intent(text: str) -> ChatIntent:
    """
    Deterministic intent classification using pattern matching.

    Priority order: urgent → guidance → attendance → assessment →
    academic → general.

    This is the fallback when the LLM is unavailable, or the
    low-confidence path. It does NOT use the LLM.
    """
    lower = text.lower().strip()

    # Urgent concern has highest priority
    if detect_urgent(lower):
        return ChatIntent.URGENT_CONCERN

    # Role-scoped domain summaries. Before the guidance block because a
    # "counseling session summary" is a summary question, not a help request.
    if any(re.search(p, lower) for p in AT_RISK_PATTERNS):
        return ChatIntent.ASK_AT_RISK_STUDENTS
    if any(re.search(p, lower) for p in CLASS_PERFORMANCE_PATTERNS):
        return ChatIntent.ASK_CLASS_PERFORMANCE
    if any(re.search(p, lower) for p in CONSULTATION_SUMMARY_PATTERNS):
        return ChatIntent.ASK_CONSULTATION_SUMMARY
    if any(re.search(p, lower) for p in SCHOOL_SUMMARY_PATTERNS):
        return ChatIntent.ASK_SCHOOL_SUMMARY
    if any(re.search(p, lower) for p in INTERVENTION_PATTERNS):
        return ChatIntent.ASK_INTERVENTION_STRATEGY

    # Guidance / concern intents (COUNSELOR before GUIDANCE_HELP
    # because "counselor" also matches the guidance-help pattern)
    if re.search(r"\bbullying|harass\w*\b", lower):
        return ChatIntent.URGENT_CONCERN
    if any(re.search(p, lower) for p in COUNSELOR_PATTERNS):
        return ChatIntent.REQUEST_COUNSELOR
    if any(re.search(p, lower) for p in CONCERN_PATTERNS):
        return ChatIntent.EXPRESS_CONCERN
    if any(re.search(p, lower) for p in GUIDANCE_HELP_PATTERNS):
        return ChatIntent.GUIDANCE_HELP

    # A definition is general knowledge. Checked before the academic intents
    # so a domain word in the question ("study", "attendance") cannot turn it
    # into a record lookup.
    if any(re.search(p, lower) for p in DEFINITION_PATTERNS) and not re.search(
        r"\b(my|ko|akin|mine)\b", lower
    ):
        return ChatIntent.UNKNOWN

    # Assessment. Instructions are checked before schedule because
    # "How many questions is the quiz?" contains "how", which SCHEDULE treats as
    # a when-question; a duration/rule question is not a scheduling question.
    if any(re.search(p, lower) for p in ASSESSMENT_PATTERNS):
        if any(re.search(p, lower) for p in INSTRUCTIONS_PATTERNS):
            return ChatIntent.ASSESSMENT_INSTRUCTIONS
        if any(re.search(p, lower) for p in SCHEDULE_PATTERNS):
            return ChatIntent.ASSESSMENT_SCHEDULE
        return ChatIntent.ASK_ASSESSMENT

    # Attendance. Status is checked before the raw count because
    # "Am I doing okay with my attendance?" matches both, and the status
    # reading is the one the student meant.
    if any(re.search(p, lower) for p in ATTENDANCE_STATUS_PATTERNS):
        return ChatIntent.ASK_ATTENDANCE_STATUS
    if any(re.search(p, lower) for p in ATTENDANCE_PATTERNS):
        return ChatIntent.ASK_ATTENDANCE

    # Academic (grade/perf checked before subject-help so an explicit
    # grade query with a subject name is still classified as grade)
    if any(re.search(p, lower) for p in RECOMMENDATION_PATTERNS):
        return ChatIntent.ASK_RECOMMENDATION
    if any(re.search(p, lower) for p in STRATEGY_PATTERNS):
        return ChatIntent.ASK_STUDY_STRATEGY
    if any(re.search(p, lower) for p in RESOURCE_PATTERNS):
        return ChatIntent.ASK_LEARNING_RESOURCE
    if any(re.search(p, lower) for p in GRADE_PATTERNS):
        return ChatIntent.ASK_GRADE
    if any(re.search(p, lower) for p in PERFORMANCE_PATTERNS):
        return ChatIntent.ASK_ACADEMIC_PERFORMANCE
    if any(re.search(p, lower) for p in SUBJECT_HELP_PATTERNS):
        return ChatIntent.ASK_SUBJECT_HELP

    # General
    if any(re.search(p, lower) for p in GREETING_PATTERNS):
        return ChatIntent.GREETING
    if any(re.search(p, lower) for p in HELP_PATTERNS):
        return ChatIntent.HELP
    if any(re.search(p, lower) for p in NAVIGATION_PATTERNS):
        return ChatIntent.SYSTEM_NAVIGATION

    return ChatIntent.UNKNOWN


class ChatParseResult:
    """Result of deterministic parsing."""

    def __init__(
        self,
        intent: ChatIntent,
        urgency: UrgencyLevel,
        entities: list[ChatEntity],
        confidence: float = 1.0,
    ):
        self.intent = intent
        self.urgency = urgency
        self.entities = entities
        self.confidence = confidence

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent.value,
            "urgency": self.urgency.value,
            "entities": [e.to_dict() for e in self.entities],
            "confidence": self.confidence,
        }


def parse_message(text: str) -> ChatParseResult:
    """
    Deterministic parse of a chat message.

    Returns intent + urgency + entities with confidence.
    """
    intent = classify_intent(text)
    urgency = classify_urgency(text)
    entities = _extract_entities(text)

    # Confidence estimation (simple heuristic)
    confidence = 1.0
    if intent == ChatIntent.UNKNOWN:
        confidence = 0.1
    elif intent in (
        ChatIntent.ASK_SUBJECT_HELP,
        ChatIntent.ASK_ACADEMIC_PERFORMANCE,
    ) and not entities:
        confidence = 0.5

    return ChatParseResult(
        intent=intent,
        urgency=urgency,
        entities=entities,
        confidence=confidence,
    )
