# Import test files (manual QA)

Files for the import cases that Cycle 2 could not run: TC-ADM-03 (grades),
TC-ADM-04 (attendance), TC-ADM-05 (guidance records), TC-ADM-18 (malformed
file). Faculty uploads, TC-FAC-13 to TC-FAC-16, use the same two attendance
files and the same grades file through the faculty page.

## DepEd SF2 / SF9 datasets

Two DepEd forms in this folder are the source. Each dataset is shipped twice:
as the **filled form** a person uploads, and as the **flat CSV** the automated
tests read.

| Template | Form | Filled workbooks (upload these) | Flat CSV |
| --- | --- | --- | --- |
| `SF2 JUNIOR HS.xlsm` | School Form 2 — daily attendance | `attendance-sf2-<section>.xlsm` (Term 1), `attendance-sf2-term-2-<section>.xlsm`, `attendance-sf2-term-3-<section>.xlsm` | `attendance-sf2.csv`, `attendance-sf2-term-2.csv`, `attendance-sf2-term-3.csv` |
| `G4-10  School Form 9 (SY 26-27).xlsx` | School Form 9 — Learner's Progress Report Card (formerly Form 138) | `grades-sf9-<section>.xlsx` (Term 3), `grades-sf9-terms-1-2-<section>.xlsx`, `grades-sf9-term-2-<section>.xlsx`, `grades-sf9-term-3-<section>.xlsx` | `grades-sf9.csv`, `grades-sf9-terms-1-2.csv`, `grades-sf9-term-2.csv`, `grades-sf9-term-3.csv` |

`<section>` is `bonifacio` or `mabini`. Together they cover **two whole sections
— 50 learners**: Grade 8 Bonifacio, `AEGIS-QA-S0026` to `S0050`, and Grade 9
Mabini, `S0051` to `S0075`. They are shaped so the pipeline has something to
find:

- **grades-sf9-\<section\>.xlsx** — Term 3, 200 rows per section (25 learners ×
  SF9's 8 learning areas). Each roster is split into three bands round-robin, so
  about 16 learners across both sections sit below the passing mark. Term 3 is
  the open term, so re-uploading updates in place instead of hitting the
  finalized-grade lock.
- **grades-sf9-terms-1-2-\<section\>.xlsx** — Term 1 and Term 2, 400 rows per
  section. Uploaded *after* the Term 3 files as a second batch, it is what gives
  the historical trend more than one point to plot.
- **grades-sf9-term-2-\<section\>.xlsx** / **grades-sf9-term-3-\<section\>.xlsx**
  — one term each, 200 rows per section. The same scores as the combined and
  legacy files for that term (same seed), just scoped to a single grading
  period so a tester can import one term at a time. Term 2 and Term 3 are both
  open, so the importer updates the seeded rows in place; the finalized Term 1
  is the one it refuses to touch.
- **attendance-sf2-\<section\>.xlsm** — 125 rows per section (25 learners × 5
  school days in the week of 2026-09-07, inside Term 1). The weak band carries
  more absences and tardies.
- **attendance-sf2-term-2-\<section\>.xlsm** / **attendance-sf2-term-3-\<section\>.xlsm**
  — 125 rows per section, one school week inside Term 2 (week of 2026-10-05)
  and Term 3 (week of 2027-01-04).

Each per-term dataset sits inside its own term's seeded date range
(`seed_qa_dataset.GRADING_PERIODS`):

| File | Term | Recorded week / grading period |
| --- | --- | --- |
| `attendance-sf2-<section>.xlsm` | Term 1 (2026-06-08 … 2026-09-15) | week of 2026-09-07 |
| `attendance-sf2-term-2-<section>.xlsm` | Term 2 (2026-09-16 … 2026-12-18) | week of 2026-10-05 |
| `attendance-sf2-term-3-<section>.xlsm` | Term 3 (2027-01-04 … 2027-04-08) | week of 2027-01-04 |
| `grades-sf9-<section>.xlsx` | Term 3 | Term 3 grades |
| `grades-sf9-terms-1-2-<section>.xlsx` | Term 1 + Term 2 | both grading periods |
| `grades-sf9-term-2-<section>.xlsx` | Term 2 | Term 2 grades |
| `grades-sf9-term-3-<section>.xlsx` | Term 3 | Term 3 grades |

Upload a per-term file with that term selected on the import form, so its rows
are tagged with the term rather than the active one. Term 1 is **finalized** in
the seeded school, so the importer locks a Term 1 grades re-upload
(`FINALIZED_GRADE_LOCKED`); attendance has no such lock. The Term 3 attendance
week is dated ahead of today on purpose: a date does not gate a term, so the
file imports now, and the seed grades Term 3 too rather than leaving the next
term empty until it opens.

### Upload the workbook, not the CSV

A filled workbook is multi-sheet and its learner rows do not start at row 1, so
the generic "header in row 1" importer cannot read it. The backend recognises a
DepEd form by its sheet names (`apps/data_import/deped_forms.py`) and translates
it into the same flat rows a CSV produces, so both go through one validation
path. One workbook is one section — SF9's summary band and SF2's month grid each
hold a single class — so import both sections' files to reach 50 learners.

### Faculty uploads are scoped row by row

A faculty upload is checked against the caller, not the file. A grade row is
stored only for a subject assignment whose teacher is the caller, and an
attendance row only for a section the caller advises or teaches
(`apps/data_import/importers/grades.py`, `attendance.py`). This is FR-012/FR-013
inside the authorization boundary: a teacher must not be able to write a
colleague's grades or another section's attendance, however valid the numbers
are. The term is the one the header term selector shows, exactly as on the admin
page, so a Term 2 file is imported into Term 2 rather than the active term.

The consequence for **TC-FAC-13** and **TC-FAC-15** is that the whole-school
files do not fully store for a faculty account:

- `faculty.qa` teaches Filipino, English and Edukasyon sa Pagpapakatao in Grade
  8 Bonifacio and advises that section, so `grades-sf9-bonifacio.xlsx` stores
  its 75 rows of 200 (3 learning areas of 8) and
  `attendance-sf2-bonifacio.xlsm` stores all 125. Grade 9 Mabini is outside
  that account's scope, so both of its files are refused wholesale.
- Importing the same two sections as admin stores every row, which is why the
  expected column of those cases reads "all rows": the file is valid, the
  *uploader* decides how much of it is theirs.

A refused row is not a silent drop. Each row keeps its own reason ("You are not
authorized to import grades for this subject assignment." / "…record attendance
for this section."), one click away in the job detail, and the job history shows
the reason most of the failed rows share. To store a whole file in one upload,
use an account whose scope covers it.

**Grades workbook.** Each `TERM n SUMMARY` sheet carries one numbered row per
learner (from row 15) and the learning-area band on row 12 from column K:

```
Filipino  English  Mathematics  Science  AP  GMRC/VE  EPP/TLE  MAPEH
```

Those are mapped to the subject codes the seeded school uses (`FIL`, `ENG`,
`MATH`, `SCI`, `AP`, `ESP`, `TLE`, `MAPEH` — `GMRC/VE` is the current name for
what the seed calls Edukasyon sa Pagpapakatao; `EPP/TLE` is TLE), each suffixed
with the grade level (`FIL-8`, `FIL-9`) so both sections resolve to real
subjects. MAPEH is the one area the form splits (`M A` | `P E H`); the reader
averages the filled sub-columns. The sheet's own GRADE LEVEL and SECTION cells
are formulas that point at the form's `INPUT DATA` sheet, so the reader takes
them from the summary sheet and ignores a summary whose level is not a grade
4-10 (the unfilled template caches a `0` there).

**The form's own `Final Grade` is not the app's average.** Each `TERM n SUMMARY`
sheet computes its `Final Grade` column with
`ROUND((K+L+M+N+O+S)/6,0)`: that averages only Filipino, English, Mathematics,
Science, AP and MAPEH's `P E H` column, and leaves out GMRC/VE, EPP/TLE and
MAPEH's `M A`. The shipped template's `FINAL GRADES` sheet is also wrong — its
`THIRD TERM` column looks up `TERM 2 SUMMARY`. The importer reads the
learning-area grades and never that column, and the app averages all eight areas,
which is DepEd's rule (a quarter grade is the average of the learner's learning
areas, and MAPEH is the average of its components). The number the app reports
for a student therefore will **not** equal the `Final Grade` this template
prints, and that is intended — the formula is the template's, not the app's.

**Attendance workbook.** The school header lives on the `COVER` sheet
(`B2` section, `B4` school year, `B5` grade level, `B6` month); the month grid is
on `SF2-JHS`. The form marks the exceptions only — `X` absent, `L` or `T`
tardy, blank present — and the reader turns each learner-day cell into one
attendance row. Fill the `COVER` sheet first: without a section, grade level and
month the form is rejected rather than imported against a guessed section.

**Learner identity.** Neither form has a column for the app's student code. The
reader takes the **name cell** (SF9 column C, SF2 column B) as `student_id` and
resolves it the way a CSV row is resolved, so a filled form must carry the
school code the Students export shows (`AEGIS-QA-S0026` …). A real school writes
the learner's name there; for QA the code is written there so it resolves.

The workbooks and the CSVs are generated by one script:

```powershell
python docs/test-data/generate_datasets.py
```

Run that only when a template changes; the committed files are what the suite
reads. `apps/data_import/tests_datasets_pipeline.py` imports the **workbooks**
through the real API and proves the five capabilities (ingestion, at-risk run,
read-back, recommendations, batch history, the two-batch academic trend, and a
per-student risk series over time). `apps/data_import/tests_deped_forms.py`
covers form recognition, malformed-form rejection and `.xlsm` acceptance;
`apps/data_import/tests_term_datasets.py` imports a per-term attendance file and
a per-term grades file and checks the rows land in the right term;
`apps/data_import/tests_shipped_files.py` covers the smaller manual-QA files
below.

## No setup needed

The files name records the way a school does: `section` is
`Grade 8 - Bonifacio`, `subject_code` is `ENG-8`, `grading_period` is
`Term 3`. No UUID has to be copied from anywhere. Upload each file as it
ships.

The seeded school also carries the three global terms (**Term 1**, **Term 2**,
**Term 3**) the header **term selector** lists, so nothing has to be created
before an upload. The selector opens on the current term; set it to the term a
file belongs to (for the Term 3 files, **Term 3**) before uploading, so the rows
are tagged with that term rather than the active one.

A bare section name (`Bonifacio`) works too. If a name matches more than one
section, the row is rejected and the message asks for the full form or the
UUID; the importer never guesses.

## Files

| File | Steps | Expected result |
| --- | --- | --- |
| `attendance-import.xlsx` | Import type **Attendance**, sheet `Valid Attendance` (5 rows) | Job completed, 5 of 5 rows stored, 0 failed |
| `attendance-import.xlsx` | Same file, **no sheet named** | Job failed with `MULTIPLE_WORKSHEETS`, listing all three sheets |
| `attendance-import.xlsx` | Sheet `Malformed Attendance` (5 rows) | 0 stored, 5 failed, each row with its own reason |
| `attendance-import.xlsx` | Import `Valid Attendance` twice | Second run: 5 rows stored again, each updating the existing record in place |
| `attendance-valid.csv` | Import type **Attendance** | 5 of 5 stored, 0 failed (same data through the CSV pipeline) |
| `attendance-malformed.csv` | Import type **Attendance** | 0 stored, 5 failed |
| `grades-import.xlsx` | Import type **Grades** | 2 of 2 stored (students `AEGIS-QA-S0026`, `AEGIS-QA-S0027`) |
| `grades-import.xlsx` | Import it a second time, after changing both scores | 2 of 2 stored; the two grades are updated, not duplicated |
| `guidance-import.xlsx` | Import type **Guidance records** | 3 of 3 stored |
| `guidance-import.xlsx` | Import it a second time, after editing a note | 3 of 3 stored; the sessions are updated in place |

The workbook carries three sheets on purpose. It is the shape a school export
really arrives in (data, a second dataset, a README), and it is what the
`Sheet` field on the import form exists for. Leave the field blank to see the
old rejection.

## Re-uploading corrects a record

A second upload of the same record updates it instead of failing:

- attendance is keyed by student and date; the new status replaces the old.
- grades are keyed by student, subject assignment and grading period; the new
  score replaces the old one and the grade returns to `draft` for re-review.
  A **finalized** grade is locked and rejected, because it is a signed record:
  reopen it in the app before importing a change.
- guidance sessions are keyed by student, date and time; the new content
  replaces the old and the original counselor is kept.

The students import follows the same rule for the enrolled profile, but never
touches account identity: a roster file cannot change an account's email,
role or password.

## Large files

A file with more than 200 rows is not finished while the upload page waits.
The upload returns immediately and the job keeps running on the server; the
job list on the page refreshes itself until the status is completed, failed or
partial. The manual-QA files below are all small and finish before the
response, but the SF2/SF9 datasets above do not: a section's grades workbook is
200 rows (400 for the earlier-terms file) and its attendance workbook 125, so
the grade files are finished by the worker pool. If a job ever stays
"processing" after a redeploy or a restart, just upload the same file again:
re-uploading is safe, and it corrects the same records.

## What each malformed row proves

| Row | Value | Expected message |
| --- | --- | --- |
| 1 | `AEGIS-QA-S9999` | No student found with that student_id |
| 2 | `status` = `maybe` | status must be one of: absent, late, present |
| 3 | `section` = `Grade 12 - Nowhere` | No section matches … for the current academic year |
| 4 | `date` = `06/15/2026` | date format rejected (needs `YYYY-MM-DD`) |
| 5 | `section` blank | section is required |

## Why these dates and this grading period

- Attendance dates sit in June 2026, well outside the three seeded school
  weeks, so a valid import cannot collide with seeded records. If the app
  shows a different status afterwards, that student and date was already on
  record and the upload updated it.
- Grades use **Term 3**, which starts 2027-01-04. Every term already holds a
  grade for every student and subject, so a Term 3 file updates the seeded rows
  in place, and a second run proves the update path again.
- Guidance sessions use students `AEGIS-QA-S0026`, `S0027` and `S0003`, all of
  whom carry a seeded risk alert. The importer attributes the session to the
  student's assigned counselor and rejects the row when no counselor is on
  record, which is why the other 97 students are not used. A re-upload keeps
  the counselor already on the record, so it needs no alert.

## Exports (TC-FAC-18 to TC-FAC-20)

Nothing to prepare. Downloads are built server-side from the caller's own
queryset, so the check is that the file matches the rows on screen (grades,
attendance, advisory class summary) and that an empty scope answers with a
message instead of an empty file.

Export columns are not import columns: an attendance export carries the
section *name*, a student name and other report columns, so an exported file
is a report rather than a round-trip file (the extra columns are rejected as
unknown).

## Related

The school's own workbooks are a different dataset with a different reader:
`docs/client-datasets/README.md` covers the Electronic Class Record files
(the roster, the grades and the teacher's remarks) and what they do not
carry.
