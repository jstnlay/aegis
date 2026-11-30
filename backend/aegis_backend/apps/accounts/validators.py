"""Shared account-field validators (PH12 — TC-FAC-01/02 stranded finding).

A guardian contact is a phone number: the log recorded the system saving
values that carry letters and far more digits than any phone number, so the
format is validated once here in the `accounts` app every writer imports
from (the faculty advisory-profile serializer and the student master-list
importer), not copy-pasted per surface.
"""

import logging
import re
from functools import lru_cache

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

logger = logging.getLogger(__name__)

#: Separators a caller may decorate the digits with (dashes are the PH
#: convention already used by the seed data, e.g. ``0917-555-0100``).
_GUARDIAN_SEPARATORS = re.compile(r"[\s()\-\.]")

#: 7–15 digits covers local (11) and international (a single leading ``+``)
#: numbers per the ITU E.164 envelope the contact is dialed within.
_GUARDIAN_DIGITS_RE = re.compile(r"^\d{7,15}$")


@lru_cache(maxsize=1024)
def _domain_has_mx(domain: str) -> bool:
    """
    Does ``domain`` publish an MX record?

    Cached per process: an activation form re-submitted a few times must not
    become a DNS amplifier. A transient resolver failure is treated as a pass
    (the syntax is still valid); only a definitive NXDOMAIN/no-MX answer
    rejects the address. Set EMAIL_MX_VALIDATION_ENABLED=false to skip the
    lookup entirely on a network that cannot resolve external names.
    """
    if not getattr(settings, "EMAIL_MX_VALIDATION_ENABLED", True):
        return True
    try:
        import dns.resolver
    except ImportError:  # pragma: no cover - dependency is in base.txt
        logger.warning("dnspython is not installed; skipping MX validation")
        return True

    try:
        answers = dns.resolver.resolve(domain, "MX", lifetime=3)
        # A null MX (".") is an explicit refusal to receive mail, so it must
        # not count as a routable domain.
        return any(str(answer.exchange) != "." for answer in answers)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return False
    except Exception as exc:
        logger.warning(
            "MX lookup for %s failed (%s); accepting the address on syntax",
            domain,
            exc.__class__.__name__,
        )
        return True


def validate_email_with_mx(value: str) -> str:
    """
    Validate an address's syntax and that its domain can receive mail.

    Returns the normalised address. Raises Django's ``ValidationError`` so it
    composes with serializer field validators.
    """
    value = (value or "").strip()
    validate_email(value)
    domain = value.rsplit("@", 1)[-1].lower()
    if not _domain_has_mx(domain):
        raise ValidationError(
            "That email domain cannot receive mail. Check the address."
        )
    return value


def validate_guardian_contact(value) -> None:
    """Reject letters and phone-number-implausible digit counts."""
    if value is None:
        return
    text = str(value)
    if not text.strip():
        return
    stripped = _GUARDIAN_SEPARATORS.sub("", text.strip())
    if stripped.startswith("+"):
        stripped = stripped[1:]
    if not _GUARDIAN_DIGITS_RE.match(stripped):
        raise ValidationError(
            "Guardian contact must be a phone number of 7-15 digits "
            "(letters are not accepted).",
            code="invalid_guardian_contact",
        )
