"""
Generate Term 2 and Term 3 grade samples for the client's own sections.

The school's Electronic Class Record workbooks carry Term 1 marks only, so a
Term 2 or Term 3 import of the client classes would have nothing to show: the
term filter on every grades and analytics surface would come up empty for the
one school whose data the demo is about.  This script takes each workbook the
school sent and writes one term's marks into its ``TERM n SUMMARY`` sheets --
one file per client class and term -- so every term is demoable through the
same import path the school will use.

The file is the workbook itself, edited in place:  the roster, the section, the
adviser, the form layout, the formulas, the styling and the drawings are the
school's own bytes, because the sheets are changed in the spreadsheet XML rather
than round-tripped through a library (a library load-and-save drops the cached
formula results the reader depends on and renumbers the images).  Only the score
cells and the teacher's remarks are written.

The marks are drawn, not the school's -- this is a sample -- and the draw is
keyed on the LRN, the term and the learning area, so a re-run reproduces the
files byte for byte.
The term summaries other than the one the file is for are cleared: a Term 2
upload must not re-write the client's real Term 1 grades.

Usage (from the repository root):

    python docs/client-datasets/generate_client_grades.py

Run it only when the school's workbooks or the roster change; the generated
files are committed.
"""

from __future__ import annotations

import random
import re
import sys
import zipfile
from pathlib import Path

import openpyxl
from openpyxl.utils import column_index_from_string, get_column_letter

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]

# The client class table, the roster sizes and the two cell readers live with
# the attendance generator; reuse them rather than keep a second copy of the
# roster in step by hand.
sys.path.insert(0, str(HERE))
from generate_client_attendance import (  # noqa: E402
    CLASSES,
    _lrn,
    _text,
)

#: ``TERM n SUMMARY`` sheet name -> the grading-period number it stands for.
TERM_SHEETS = {
    "TERM 1 SUMMARY": 1,
    "TERM 2 SUMMARY": 2,
    "TERM 3 SUMMARY": 3,
}

#: Learners each class's term summaries list: the male block only, because
#: that is the shape the school's form has (the ``INPUT DATA`` roster carries
#: both blocks, the summaries carry one).  The generated terms inherit it --
#: they fill the rows the form already has rather than restructure the form.
#: ``docs/client-datasets/README.md`` records the same fact about Term 1.
SUMMARY_LEARNER_COUNTS = {7: 21, 8: 17, 9: 5, 10: 10}

#: The terms this script writes.  Term 1 is the school's own set and is left
#: exactly as it arrived.
GENERATED_TERMS = (2, 3)

#: ``AB``-style columns, matching ``deped_forms.SF9_AREA_COLUMNS`` (11-19): the
#: seven single-score learning areas and MAPEH's two sub-scores.
AREA_COLUMNS = "KLMNOPQRS"
FIRST_LEARNER_ROW = 15
NAME_COLUMN = "C"
LRN_COLUMN = "F"

#: ``COMMENT`` sheet: the learner's name, then one column per term.  The
#: header cell that names those columns; the term columns sit beside it.  Its
#: row and its position differ between the school's workbooks (Grade 7/8 put
#: the name in column B with the three terms after it, Grade 9/10 put it in
#: column A), so the layout is located rather than assumed.
COMMENT_SHEET = "COMMENT"
COMMENT_HEADER = "NAME OF STUDENT"

#: The marks drawn for a term: a passing JHS range, so the generated terms do
#: not manufacture an at-risk learner either.
SCORE_MIN = 78
SCORE_MAX = 98

#: One remark per generated term, in the language the school's own Term 1
#: remarks are written in.
TERM_REMARKS = {
    2: (
        "Patuloy na nagpapakita ng pag-unlad sa ikalawang termino. "
        "Panatilihin ang disiplina sa pag-aaral upang mas mapataas pa ang marka."
    ),
    3: (
        "Nakamit ang inaasahang kompetensi sa ikatlong termino. "
        "Ipagpatuloy ang pagsisikap sa susunod na baitang."
    ),
}

OUT_NAME = "grades-ecr-client-grade-{level}-term-{number}.xlsx"


class ClientGradesError(RuntimeError):
    """A template no longer has the shape this script edits."""


# ---------------------------------------------------------------------------
# Reading the template
# ---------------------------------------------------------------------------


def _learner_rows(workbook) -> list[tuple[int, str]]:
    """(worksheet row, LRN) for every learner the summary sheets list."""
    sheet = workbook["TERM 1 SUMMARY"]
    name_column = column_index_from_string(NAME_COLUMN)
    lrn_column = column_index_from_string(LRN_COLUMN)
    rows = []
    for row in range(FIRST_LEARNER_ROW, sheet.max_row + 1):
        if not _text(sheet.cell(row=row, column=name_column).value):
            break
        rows.append((row, _lrn(sheet.cell(row=row, column=lrn_column).value)))
    return rows


def _comment_layout(workbook) -> tuple[str, int, dict[int, str]]:
    """
    ``(name column, first learner row, {term number: column})`` for the sheet.

    The header cell ``NAME OF STUDENT`` and the ``TERM n`` cells beside it are
    what say where the columns are; hardcoding them would write into an empty
    column of the Grade 9 and Grade 10 workbooks, whose remark sheet is laid
    out one column to the left of the Grade 7 and Grade 8 ones.
    """
    sheet = workbook[COMMENT_SHEET]
    for row in range(1, 8):
        headers = {
            _text(sheet.cell(row=row, column=column).value).upper(): column
            for column in range(1, 7)
        }
        if COMMENT_HEADER not in headers:
            continue
        terms = {
            number: get_column_letter(headers[f"TERM {number}"])
            for number in TERM_SHEETS.values()
            if f"TERM {number}" in headers
        }
        if terms:
            return get_column_letter(headers[COMMENT_HEADER]), row + 1, terms
    raise ClientGradesError(
        f"the {COMMENT_SHEET} sheet carries no {COMMENT_HEADER!r} header row"
    )


def _comment_rows(workbook, name_column: str, first_row: int) -> list[int]:
    """The ``COMMENT`` worksheet rows that carry a learner's name."""
    sheet = workbook[COMMENT_SHEET]
    column = column_index_from_string(name_column)
    rows = []
    for row in range(first_row, sheet.max_row + 1):
        if not _text(sheet.cell(row=row, column=column).value):
            break
        rows.append(row)
    return rows


def _sheet_parts(archive: zipfile.ZipFile) -> dict[str, str]:
    """Sheet name -> its part in the archive, from the workbook's own links."""
    workbook = archive.read("xl/workbook.xml").decode("utf-8")
    rels = archive.read("xl/_rels/workbook.xml.rels").decode("utf-8")
    targets = {
        rel_id: target
        for rel_id, target in re.findall(r'Id="([^"]+)"[^>]*Target="([^"]+)"', rels)
    }
    parts = {}
    for tag in re.findall(r"<sheet [^>]*>", workbook):
        name = re.search(r'name="([^"]+)"', tag)
        rel_id = re.search(r'r:id="([^"]+)"', tag)
        if not (name and rel_id):
            continue
        target = targets[rel_id.group(1)]
        parts[name.group(1)] = target if target.startswith("xl/") else f"xl/{target}"
    return parts


# ---------------------------------------------------------------------------
# Editing the spreadsheet XML
# ---------------------------------------------------------------------------


def _set_cell(chunk: str, ref: str, inner: str, string: bool = False) -> str:
    """
    Replace one cell's value in a worksheet XML chunk.

    ``inner`` is ``<v>...</v>``, or an inline string, or empty to clear the
    cell.  Clearing a cell the sheet does not carry is a no-op -- there is no
    value in it.  Writing into a cell the template does not carry is an error:
    this script writes only into cells the school's own form already has.
    """
    pattern = re.compile(r'<c r="%s"([^>]*?)(?:/>|>(.*?)</c>)' % re.escape(ref), re.S)
    match = pattern.search(chunk)
    if match is None:
        if not inner:
            return chunk
        raise ClientGradesError(f"{ref}: the template has no such cell")
    attrs = re.sub(r'\s+t="[^"]*"', "", match.group(1))
    if not inner:
        cell = f'<c r="{ref}"{attrs}/>'
    elif string:
        cell = f'<c r="{ref}"{attrs} t="inlineStr">{inner}</c>'
    else:
        cell = f'<c r="{ref}"{attrs}>{inner}</c>'
    return chunk[: match.start()] + cell + chunk[match.end() :]


def _apply_rows(xml: str, edits: dict[int, dict[str, tuple[str, bool]]]) -> str:
    """Apply ``{row: {cell ref: (inner, is_string)}}`` to a worksheet XML."""
    chunks = []
    for chunk in xml.split("</row>"):
        header = re.search(r'<row r="(\d+)"', chunk)
        if header:
            for ref, (inner, string) in edits.get(int(header.group(1)), {}).items():
                chunk = _set_cell(chunk, ref, inner, string)
        chunks.append(chunk)
    return "</row>".join(chunks)


def _score(lrn: str, term_number: int, column: str) -> int:
    """One learner's mark in one area for one term, drawn reproducibly."""
    rng = random.Random(f"aegis-client-grades::{lrn}::{term_number}::{column}")
    return rng.randint(SCORE_MIN, SCORE_MAX)


def _term_edits(term_number: int, learner_rows) -> dict[int, dict[str, tuple[str, bool]]]:
    """The marks to write into the target term's summary sheet."""
    edits: dict[int, dict[str, tuple[str, bool]]] = {}
    for row, lrn in learner_rows:
        cells = {}
        for column in AREA_COLUMNS:
            cells[f"{column}{row}"] = (
                f"<v>{_score(lrn, term_number, column)}</v>",
                False,
            )
        edits[row] = cells
    return edits


def _clear_edits(learner_rows) -> dict[int, dict[str, tuple[str, bool]]]:
    """Empty every score cell of a term summary that is not the file's term."""
    return {
        row: {f"{column}{row}": ("", False) for column in AREA_COLUMNS}
        for row, _lrn in learner_rows
    }


def _comment_edits(
    term_number: int, comment_rows, term_columns: dict[int, str]
) -> dict[int, dict[str, tuple[str, bool]]]:
    """The term's remark in its own column; the other two columns are cleared."""
    remark = TERM_REMARKS[term_number]
    edits: dict[int, dict[str, tuple[str, bool]]] = {}
    for row in comment_rows:
        cells = {}
        for number, column in term_columns.items():
            if number == term_number:
                cells[f"{column}{row}"] = (f"<is><t>{remark}</t></is>", True)
            else:
                cells[f"{column}{row}"] = ("", False)
        edits[row] = cells
    return edits


def _rewrite(
    source: Path,
    target: Path,
    term_number: int,
    learner_rows,
    comment_rows,
    term_columns: dict[int, str],
) -> None:
    """
    Copy the workbook, replacing only the term summaries and the remarks.

    Every archive entry is copied byte for byte; only the three summary parts
    and the ``COMMENT`` part are edited, so nothing else in the school's file
    moves.
    """
    with zipfile.ZipFile(source) as archive:
        parts = _sheet_parts(archive)
        edits = {
            parts[f"TERM {number} SUMMARY"]: (
                _term_edits(number, learner_rows)
                if number == term_number
                else _clear_edits(learner_rows)
            )
            for number in TERM_SHEETS.values()
        }
        edits[parts[COMMENT_SHEET]] = _comment_edits(
            term_number, comment_rows, term_columns
        )

        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as output:
            for entry in archive.infolist():
                payload = archive.read(entry.filename)
                if entry.filename in edits:
                    payload = _apply_rows(
                        payload.decode("utf-8"), edits[entry.filename]
                    ).encode("utf-8")
                output.writestr(entry, payload)


def main() -> None:
    for level, section, _adviser, workbook_name in CLASSES:
        source = REPO_ROOT / workbook_name
        template = openpyxl.load_workbook(source, data_only=True)
        try:
            learner_rows = _learner_rows(template)
            name_column, comment_first_row, term_columns = _comment_layout(template)
            comment_rows = _comment_rows(template, name_column, comment_first_row)
        finally:
            template.close()

        assert learner_rows, f"{workbook_name}: the summaries list no learner"
        assert all(
            lrn.isdigit() for _row, lrn in learner_rows
        ), f"{workbook_name}: an LRN on the summary is not numeric"
        assert len(learner_rows) == SUMMARY_LEARNER_COUNTS[level], (
            f"{workbook_name}: {len(learner_rows)} learners on the summaries, "
            f"expected {SUMMARY_LEARNER_COUNTS[level]}"
        )

        for number in GENERATED_TERMS:
            target = HERE / OUT_NAME.format(level=level, number=number)
            _rewrite(source, target, number, learner_rows, comment_rows, term_columns)
            print(
                f"{target.name}: {len(learner_rows)} learners x "
                f"{len(AREA_COLUMNS)} areas (Term {number}, {section})"
            )

    print(
        f"terms {GENERATED_TERMS[0]}-{GENERATED_TERMS[-1]}: "
        f"{len(GENERATED_TERMS) * len(CLASSES)} files over "
        f"{sum(SUMMARY_LEARNER_COUNTS.values())} learners"
    )


if __name__ == "__main__":
    main()
