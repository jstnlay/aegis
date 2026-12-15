"""Student-facing links for learning resources."""

from urllib.parse import urlencode

DEPED_LRMDS_SEARCH_URL = "https://lrmds.deped.gov.ph/search"


def safe_http_url(value) -> str:
    """Keep only http(s) links so a stored value cannot become script href."""
    url = str(value or "").strip()
    if url.lower().startswith(("http://", "https://")):
        return url
    return ""


def deped_resource_search_url(query) -> str:
    """Search the DepEd Learning Resource Portal for an item's own words."""
    text = " ".join(str(query or "").split())
    if not text:
        return ""
    return (
        f"{DEPED_LRMDS_SEARCH_URL}?"
        f"{urlencode({'search_param': 'all', 'query': text})}"
    )


def learning_item_url(item) -> str:
    """Use the authored URL, or fall back to a DepEd LR Portal search."""
    explicit = safe_http_url(getattr(item, "url", ""))
    if explicit:
        return explicit
    subject = str(
        getattr(getattr(item, "subject", None), "name", "") or ""
    ).strip()
    grade_level = str(
        getattr(getattr(item, "grade_level", None), "name", "") or ""
    ).strip()
    title = str(getattr(item, "title", "") or "").strip()
    parts = [part for part in (title,) if part]
    if subject and subject.lower() not in title.lower():
        parts.append(subject)
    if grade_level:
        parts.append(grade_level)
    return deped_resource_search_url(" ".join(parts))
