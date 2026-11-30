"""
Generate SF2 attendance samples for the client's own roster.

The school's Electronic Class Record workbooks carry grades but no daily
attendance, so the client learners have none of their own and the attendance
surfaces fall back to the QA cohort -- whose sections the client does not have.
This script fills the DepEd SF2 template once per client section and term with
the roster the ECR workbooks carry, so an imported client class has attendance
that belongs to it.

The roster, not the marks, is the data: each learner's school LRN (the key the
ECR import stores as ``student_id``) goes in the SF2 name cell, exactly where
the SF2 reader expects the school's learner key.  The marks are drawn, not the
school's -- this is a sample -- and the draw is keyed on the LRN and the term,
so a re-run reproduces the files byte for byte.

Usage (from the repository root):

    python docs/client-datasets/generate_client_attendance.py

Run it only when the roster or the SF2 template changes; the generated files
are committed.
"""

from __future__ import annotations

import random
import sys
from datetime import date
from pathlib import Path

import openpyxl

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]

# The SF2 filler and the template live with the QA datasets; reuse the form
# writing rather than copy it.
sys.path.insert(0, str(HERE.parent / "test-data"))
from generate_datasets import (  # noqa: E402
    ATTENDANCE_WEEKDAYS,
    fill_sf2,
    sf2_cover,
)

#: The client school, as its Electronic Class Record writes it.
SCHOOL_NAME = "His Care Christian Institute of Santa Maria, Sto. Tomas, Batangas, Inc."
SCHOOL_ID = "423566"
SCHOOL_YEAR = "2026-2027"

#: One ECR workbook per class, at the repository root.
#: (level, section, adviser, workbook) -- the adviser names are the ones the
#: workbook's ATTENDANCE RECORD SUMMARY carries.
CLASSES = (
    (7, "Timothy", "Gerald K. Gutierrez", "GRADE-7-LATEST-SEPTEMBER-4-2026.xlsx"),
    (8, "Ephesians", "Cirila B. Cuevas", "GRADE-8-LATEST-SEPTEMBER-4-2026.xlsx"),
    (9, "Daniel", "Brian Jasper P. Garcia", "GRADE-9-LATEST-SEPTEMBER-4-2026.xlsx"),
    (10, "Daniel", "Gihan Myles T. Gupong", "GRADE-10-LATEST-SEPTEMBER-4-2026.xlsx"),
)

#: Learners each INPUT DATA roster lists.  A changed roster fails here instead
#: of quietly writing an attendance file for a class the school no longer has.
ROSTER_SIZES = {7: 30, 8: 32, 9: 17, 10: 18}

#: One recorded school week per term, a Monday inside that term's seeded range
#: (``seed_qa_dataset.GRADING_PERIODS``), the same weeks the QA attendance
#: files use:
#:
#:     Term 1  2026-06-08 .. 2026-09-15
#:     Term 2  2026-09-16 .. 2026-12-18
#:     Term 3  2027-01-04 .. 2027-04-08
TERM_WEEKS = (
    ("Term 1", 1, date(2026, 9, 7)),
    ("Term 2", 2, date(2026, 10, 5)),
    ("Term 3", 3, date(2027, 1, 4)),
)

OUT_NAME = "attendance-sf2-client-grade-{level}-term-{number}.xlsm"

#: INPUT DATA roster blocks for the male and female block: (name column, LRN
#: column).  The layout ``deped_forms`` reads (``ECR_ROSTER_COLUMNS``).
ROSTER_COLUMNS = ((12, 13), (17, 18))
ROSTER_FIRST_ROW = 11
INPUT_DATA_SHEET = "INPUT DATA"

#: Attendance mix drawn for the sample: most learners present, a few late or
#: absent, so the attendance summary has something to show.
PRESENT_PROBABILITY = 0.90
LATE_PROBABILITY = 0.06


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _lrn(value) -> str:
    """The LRN cell as the ECR reader reads it: a whole number keeps its digits."""
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    return _text(value)


def _roster(workbook) -> list[str]:
    """Every LRN on the workbook's INPUT DATA roster, male block then female."""
    sheet = workbook[INPUT_DATA_SHEET]
    lrns = []
    for row in range(ROSTER_FIRST_ROW, sheet.max_row + 1):
        for name_column, lrn_column in ROSTER_COLUMNS:
            if not _text(sheet.cell(row=row, column=name_column).value):
                continue
            lrns.append(_lrn(sheet.cell(row=row, column=lrn_column).value))
    return lrns


def _marks(lrn: str, term_number: int) -> list[str]:
    """One learner's status for each school day of a term's recorded week."""
    rng = random.Random(f"aegis-client-attendance::{lrn}::{term_number}")
    statuses = []
    for _ in range(ATTENDANCE_WEEKDAYS):
        draw = rng.random()
        if draw < PRESENT_PROBABILITY:
            statuses.append("present")
        elif draw < PRESENT_PROBABILITY + LATE_PROBABILITY:
            statuses.append("late")
        else:
            statuses.append("absent")
    return statuses


def main() -> None:
    for level, section, adviser, workbook_name in CLASSES:
        workbook = openpyxl.load_workbook(REPO_ROOT / workbook_name, data_only=True)
        try:
            roster = _roster(workbook)
        finally:
            workbook.close()

        assert roster, f"{workbook_name}: no learners on the INPUT DATA roster"
        assert all(
            lrn.isdigit() for lrn in roster
        ), f"{workbook_name}: an LRN on the roster is not numeric"
        assert len(roster) == ROSTER_SIZES[level], (
            f"{workbook_name}: {len(roster)} learners on the roster, "
            f"expected {ROSTER_SIZES[level]}"
        )

        for term_name, number, monday in TERM_WEEKS:
            cover = sf2_cover(
                monday,
                school_name=SCHOOL_NAME,
                school_id=SCHOOL_ID,
                school_year=SCHOOL_YEAR,
                section=section,
                grade_level=level,
                adviser=adviser,
            )
            learner_marks = [(lrn, _marks(lrn, number)) for lrn in roster]
            path = HERE / OUT_NAME.format(level=level, number=number)
            written = fill_sf2(path, cover, monday, learner_marks)
            print(f"{path.name}: {written} marks ({term_name}, {section})")

    print(f"learners: {sum(ROSTER_SIZES.values())} across {len(CLASSES)} sections")


if __name__ == "__main__":
    main()
