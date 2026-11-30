"""
Test settings for AEGIS Backend.

Uses SQLite so the test suite runs without requiring a live PostgreSQL
connection.  The normal development database (PostgreSQL) is unchanged;
this file is invoked explicitly via:
    python manage.py test --settings=config.settings.test
"""

from .base import *  # noqa: F401, F403

import os

from django.contrib.auth.hashers import PBKDF2PasswordHasher

# ---------------------------------------------------------------------------
# Override database for testing
# ---------------------------------------------------------------------------
#
# In-memory by default: the suite is fast and needs no service. Tests that run
# the code under test in a subprocess cannot use it, because a subprocess gets
# its own empty memory database with no schema. Those tests set
# DJANGO_TEST_DATABASE_NAME to a file path, migrate it once, and pass the same
# path to the subprocess.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.environ.get("DJANGO_TEST_DATABASE_NAME") or ":memory:",
    }
}

# ---------------------------------------------------------------------------
# The test suite never calls Gemini.
#
# `base.py` reads `GEMINI_API_KEY` and `GEMINI_API_KEYS` from `backend/.env`,
# and that file is read for the test settings too. Without these lines the
# suite would make real API calls: slow, flaky, dependent on the school's
# quota, and — worse — it would spend it. A test that depends on a third
# party's availability is not a test.
#
# With the keys blank, `gemini_client.configured()` is False, Layer 2 does
# not run, and every assertion is about the deterministic layer and the mocked
# model paths. The tests that need a model patch it.
# ---------------------------------------------------------------------------
GEMINI_API_KEY = ""
GEMINI_API_KEYS = ""
GEMINI_MODEL = "gemini-test-model"

#: No test may depend on live DNS. The address syntax is still validated; the
#: MX lookup is exercised in its own unit test with a mocked resolver.
EMAIL_MX_VALIDATION_ENABLED = False

#: Mail is captured in memory, never sent. A test that asserts on an email
#: reads ``django.core.mail.outbox``.
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"


# ---------------------------------------------------------------------------
# Speed up password hashing in tests
# ---------------------------------------------------------------------------
#
# Test-only: see ``TestPBKDF2PasswordHasher`` below for why this cannot be the
# stock hasher.  This list is referenced ONLY by this module; base.py,
# development.py and production.py are untouched and keep Django's default
# PBKDF2PasswordHasher at its full 1,500,000 iterations.
PASSWORD_HASHERS = [
    "config.settings.test.TestPBKDF2PasswordHasher",
]

# ---------------------------------------------------------------------------
# Throttling during tests
#
# Throttle classes remain enabled so every request still exercises the real
# throttling code path, but the configured rates are effectively unreachable.
# This keeps the 347+-test suite deterministic: DRF's LocalMemCache throttle
# history persists across tests within a process, and realistic production
# rates (e.g. login 15/min per IP) would trip as tests accumulate anonymous
# requests from the shared test client IP. SEC-002 regression tests install
# tight rates via override_settings() and clear the cache to verify actual
# 429 behavior end-to-end. Production/development rates are unaffected.
# ---------------------------------------------------------------------------

REST_FRAMEWORK = {
    **REST_FRAMEWORK,  # noqa: F405
    "DEFAULT_THROTTLE_RATES": {
        "anon": "1000000/min",
        "user": "1000000/min",
        "login": "1000000/min",
        "token_refresh": "1000000/min",
        "webhook": "1000000/min",
        "data_import": "1000000/min",
        "data_export": "1000000/min",
        "password_change": "1000000/min",
        "password_forgot": "1000000/min",
        "password_reset": "1000000/min",
        "parent_invitation": "1000000/min",
        "activation": "1000000/min",
        "activation_verify": "1000000/min",
        "bulk_onboarding": "1000000/min",
        "health": "1000000/min",
    },
}

DEBUG = False


# ---------------------------------------------------------------------------
# The import queue is a deployment feature
# ---------------------------------------------------------------------------
#
# The suite exercises the queue path with explicit patches and override_settings
# so that no test depends on a Redis being up, and so that a developer whose
# .env points REDIS_URL at a real instance never pushes a job into it while
# running the suite.
# ---------------------------------------------------------------------------
IMPORT_QUEUE_ENABLED = False
RQ_QUEUES = {}


# ---------------------------------------------------------------------------
# No client school in the test database
# ---------------------------------------------------------------------------
#
# The deployed build seeds the client school's sections and advisers from
# ``academics/0008_seed_client_school`` (see ``SEED_CLIENT_SCHOOL`` in
# base.py).  The suite turns it off: its fixtures count over an empty academic
# database, and those counts are about the code under test, not about the
# client.  ``apps/academics/tests_client_school.py`` calls the migration's
# seeding function directly, so the seeding logic is still covered.
SEED_CLIENT_SCHOOL = False


# ---------------------------------------------------------------------------
# Test-only password hasher
# ---------------------------------------------------------------------------
#
# Why this exists
# ---------------
# The suite creates its fixture users inside ``setUp()``, so Django rebuilds
# them for every individual test method rather than once per class. Nearly
# every app test file does this (for example ``GuidanceTestBase.setUp``
# creates eight users and 21 of 22 classes in apps/guidance/tests.py inherit
# it). Each ``create_user(password=...)`` is one PBKDF2-SHA256 hash at
# Django's default 1,500,000 iterations, measured at roughly 1.76 s per hash
# on the development machine. Across ~1,400 tests that fixture construction,
# not the test logic and not SQLite, dominated the wall clock and pushed a
# full run past two hours.
#
# Why it is a subclass rather than MD5PasswordHasher
# -------------------------------------------------
# ``PBKDF2PasswordHasher`` takes its iteration count as a constructor
# argument, and Django settings may only reference a hasher by dotted path, so
# the cost cannot be lowered from settings alone. Subclassing is the
# documented way to do it. Substituting ``MD5PasswordHasher`` would be faster
# still but would change the stored prefix to ``md5$``, breaking the existing
# regression test in apps/accounts/tests.py that asserts a stored password
# begins with ``pbkdf2_sha256$``. Keeping the algorithm and lowering only the
# iteration count preserves that expectation, so no test has to be weakened.
#
# Why 10,000
# ----------
# Measured on the development machine:
#     1,500,000 iterations -> ~1.76 s per hash (Django's production default)
#        360,000 iterations -> ~0.40 s per hash
#         10,000 iterations -> ~0.010 s per hash
# 10,000 removes ~99.4% of the hashing cost while leaving PBKDF2-SHA256 - the
# same KDF family, salt handling and algorithm identifier as production - so
# every test still exercises real hash/verify/upgrade code paths.
#
# Scope
# -----
# Tests never assert an iteration count, and no security behaviour depends on
# KDF strength: SEC-002 covers login/token throttling, SEC-008 covers result
# immutability, and the password tests cover verification, hashing, the
# ``must_change_password`` onboarding flag and the validators. None of them
# becomes vacuous at a lower cost. The reduced cost never reaches production.
class TestPBKDF2PasswordHasher(PBKDF2PasswordHasher):
    """PBKDF2-SHA256 with a reduced iteration count. Tests only."""

    iterations = 10_000
