# The client's datasets (Electronic Class Record)

The school sends its grades as one Electronic Class Record (ECR) workbook per
class, at the repository root:

| Workbook | Class | Roster | Learners with grades | Grade rows |
| --- | --- | --- | --- | --- |
| `GRADE-7-LATEST-SEPTEMBER-4-2026.xlsx` | Grade 7 - Timothy | 30 | 21 | 166 |
| `GRADE-8-LATEST-SEPTEMBER-4-2026.xlsx` | Grade 8 - Ephesians | 32 | 17 | 128 |
| `GRADE-9-LATEST-SEPTEMBER-4-2026.xlsx` | Grade 9 - Daniel | 17 | 5 | 40 |
| `GRADE-10-LATEST-SEPTEMBER-4-2026.xlsx` | Grade 10 - Daniel | 18 | 10 | 79 |

The September 2026 set holds **97 learners** and **413 grade rows**, all in
Term 1 of SY 2026-2027.

The ECR is the same DepEd form family as the SF9 template in
`docs/test-data/`, with two differences: it has no `FINAL GRADES` sheet, and
it has a `COMMENT` sheet that carries the teacher's remarks for each term.
Those two differences are what the reader keys on, so the QA workbooks in
`docs/test-data/` keep their own rules and their own tests.

## How the workbook is read

| In the workbook | In the app |
| --- | --- |
| LRN (column F of a summary sheet) | `StudentProfile.student_id` |
| Name cell (column C) | the learner's first and last name |
| Grade level + section (from `INPUT DATA`) | `Grade 7 - Timothy` |
| Learning area (row 12) | subject code: `Filipino` → `FIL-7`, `GMRC/VE` → `ESP-7`, `EPP/TLE` → `TLE-7` |
| `TERM n SUMMARY` sheet | grading period `Term n` |
| `MAPEH` sub-scores (`M A`, `P E H`) | one score, the average of the two |
| `COMMENT` sheet | the `remarks` of that term's grade rows |
| `INPUT DATA` roster | one student row per learner |

One workbook holds several datasets, so one upload still reads one of them:
the import type decides which. `students` reads the `INPUT DATA` roster,
`grades` reads the term summaries. `attendance` and `guidance_records` are
refused with a message naming what the workbook does not carry -- a job that
quietly stored nothing would read as a successful import of nothing.

The reader lives in `backend/aegis_backend/apps/data_import/deped_forms.py`;
the tests are `backend/aegis_backend/apps/data_import/tests_client_ecr.py`.

## Loading them

The school needs the classes to exist before the first upload, because a
grade resolves its section and subject assignment against the database. The
deploy's `manage.py migrate` step creates them
(`apps/academics/migrations/0008_seed_client_school.py`): the four sections,
the adviser of each class (the names the workbooks carry), the academic year
with its three grading periods, and one subject assignment per learning area
per section. It is idempotent and writes no learner record. Nothing has to be
run by hand. `0009_link_grading_periods_to_terms` then links each grading
period to its global term (and tags any grade written before that link), which
is the term the header filter and every dashboard read.

On a database that has not run this project's build -- a local one, or the
Supabase instance reached directly -- the same structure comes from the
command that mirrors the migration:

```powershell
cd backend/aegis_backend
python manage.py provision_client_school
```

Then load the workbooks:

```powershell
python manage.py import_client_datasets
```

The roster goes first for every class: a grade resolves its learner through
an active enrollment, and the roster import is what creates one. The command
runs the same parser and the same importers the admin screen runs, so what it
writes is what an upload of the same file writes. Uploading through the
screen works too -- the workbooks are recognised by their sheets, so no
worksheet has to be named; pick the import type (the file carries several
datasets) and, for a later term, set the header term to the file's term.

Re-running is safe: an import updates the record it would otherwise
duplicate.

The imported grades land as `draft`, like every import: finalizing is an
administrator action (`POST /api/v1/academics/grades/{id}/finalize/`), and
the risk engine reads finalized grades only.

A finalized grade is locked against every write path, the importer included.
To correct one, open *Admin -> Grades* and choose **Reopen finalized**: every
finalized grade returns to `draft` (the action is school-wide, because the
first import wrote its rows before the grading periods were linked to terms)
and the corrected file imports over them. Choose **Publish grades** afterwards
to finalize the set again -- unlike the per-row Finalize button, it sends no
grade-posted notification, so a family that must be told still goes through
its own row.

## Signing in as each role

The import creates the learner accounts but discards their generated
passwords, and the adviser accounts get a password only when
`QA_SHARED_PASSWORD` is set. *Admin -> Users -> Add student* cannot fill the
gap: the 97 learner emails already exist, so the create is refused as a
duplicate. The generated addresses (`@students.aegis.local`) also belong to
no mailbox the school owns, so a set-password link sent to one goes nowhere.

Prepare the existing accounts for a test instead:

```powershell
python manage.py provision_client_access
python manage.py provision_client_access --finalize-grades
```

The first form sets a fresh random password on every learner in the four
client sections and on their four advisers, clears the forced
initial-password change, and creates one linked parent login per learner
(`parent.{LRN}@parents.aegis.local`). It writes `client-credentials.csv` in
the current directory -- one row per role, with name, email, password,
section and student ID. The file is gitignored; hand it out and delete it.
Running the command again rotates every password, which makes it the reset
path too. It never prints a password.

`--finalize-grades` publishes the imported Term 1 grades (draft ->
finalized) so the risk and recommendation surfaces read them. It bypasses
the normal admin finalize action and its notifications, so use it on a test
deployment only.

The risk scores themselves are derived data: no import writes them. Publishing
grades -- the bulk **Publish grades** action, the per-row **Finalize** button,
or `--finalize-grades` from the CLI -- recomputes the affected terms, and a
completed attendance import recomputes its term too, because attendance feeds
the absence inputs. The admin risk distribution therefore fills in without a
shell. The manual command stays available for a run outside those events:

```powershell
python manage.py train_risk_model
python manage.py run_risk_computation
```

The first command stores the decision-tree model in the database, so it
survives a redeploy; the second scores every active learner. The manual
command still processes a completed quarter only; the automatic runs may score
a term whose calendar is still open, using the data present so far. Learners
with no finalized grade in the term score `insufficient_data` -- the engine
refuses to invent a risk level.

Every score is filed under the term of the grading period it was computed
from, not the learner's enrollment term, so the header term filter reads the
same term the score belongs to.

What each role can reach with the client data:

| Role | Sign in as | Sees |
| --- | --- | --- |
| Student | `{LRN}@students.aegis.local` | own Term 1 grades, remarks, schedule |
| Parent | `parent.{LRN}@parents.aegis.local` | that learner's grades and remarks |
| Faculty | the four adviser emails in the CSV | their own class roster and grades |
| Admin | existing administrator account | all 97 learners, the import record |
| Guidance | existing counselor account | all learners, case load |

Attendance and Terms 2-3 grades are generated from the client roster and
workbooks -- see "Attendance samples" and "Grade samples" below. Counseling
still comes from the synthetic data the "What the workbooks do not carry" table
lists.

### Showing the app's own email

Every address above is on `aegis.local`, a domain with no mailbox, so a
notification, password reset, invitation or at-risk alert sent to one goes
nowhere. To demonstrate that mail actually arrives -- on the client's *own*
learners, not the QA cohort -- point the prepared accounts at one real inbox
the operator controls:

```powershell
python manage.py provision_client_access --email-base school@gmail.com
```

Each account gets a Gmail plus-address of that base, so the one inbox receives
every role:

| Account | Address |
| --- | --- |
| Student | `school+student-<LRN>@gmail.com` |
| Parent | `school+parent-<LRN>@gmail.com` |
| Adviser | `school+faculty-<grade>-<section>@gmail.com` |

The `student_id` (LRN) the learner is keyed by never changes, so grades,
attendance and risk still resolve to the right learner while redirected. The
originals are saved beside the CSV (`client-credentials.emails.json`) and put
back after the demo:

```powershell
python manage.py provision_client_access --restore-emails
```

Delivery also needs a sender configured on the Render `aegis` service: a
provider key (`BREVO_API_KEY`, the production default) and a verified
`DEFAULT_FROM_EMAIL`. Without one, a send fails fast and is logged. Keep the
backup file until the emails are restored, and do not leave the redirect on a
production cohort.

### Against the deployed DEV/QA service

The credentials from the local run exist only in the local database. The
Render build creates the QA accounts and the synthetic dataset
(`render.yaml`), but it never runs the client import, so the deployed
service has no client learner, no client section and no parent login yet.
A learner email from the local CSV therefore answers "Incorrect email or
password. Check both and try again."

Load the client data into the deployed database once, from this checkout,
by pointing the settings at it. Take the host, database, user and password
from the Render service's `DATABASE_*` variables (the user carries the Supabase
project ref, and the database is `postgres`; the settings default
`DATABASE_NAME=aegis_db` does not exist on Supabase):

```powershell
cd backend/aegis_backend
$env:DATABASE_HOST = "aws-0-ap-southeast-1.pooler.supabase.com"
$env:DATABASE_NAME = "postgres"
$env:DATABASE_USER = "postgres.<project-ref>"
$env:DATABASE_PASSWORD = "<password>"

python manage.py migrate
python manage.py import_client_datasets
python manage.py provision_client_access --finalize-grades --output C:\temp\client-credentials.csv
python manage.py run_risk_computation
```

Environment variables win over `.env`, so the local database is not
touched. Keep the order: the school structure first (the deployed service
already built it, so `migrate` is only a no-op safety net here), the roster
before the grades, credentials and publication last. Do not re-run
`import_client_datasets` after `--finalize-grades`: the importer refuses to
overwrite a finalized grade, so the second import reports those rows as
errors. Reopen the finalized grades on *Admin -> Grades* first if the
corrected file has to replace grades that were already published.

This is a one-time load. The Render build does not import the workbooks on
purpose -- every deploy would hit the finalized-grade lock once the grades
are published.

## Attendance samples

The ECR carries no daily marks, so `docs/client-datasets/` ships a generated
sample: one SF2 file per client class and term, twelve in all.

    attendance-sf2-client-grade-<level>-term-<number>.xlsm

Each file carries one recorded school week for the class's whole roster, keyed
by **LRN** (the same key the ECR import stores as `student_id`), so an upload
lands on the imported learners. The weeks are the ones the QA files use:

| Term | Week (Mon-Fri) |
| --- | --- |
| Term 1 | 2026-09-07 |
| Term 2 | 2026-10-05 |
| Term 3 | 2027-01-04 |

The marks are drawn, not the school's: most learners are present, a few late or
absent. The draw is keyed on the LRN and the term, so a re-run reproduces the
files byte for byte. Regenerate with:

```powershell
python docs/client-datasets/generate_client_attendance.py
```

Upload them on the Import screen (type **Attendance**, the matching term) after
the roster is imported. `apps/data_import/tests_client_ecr.py` imports all
twelve and checks every row stores against the right learner and term.

## Grade samples (Terms 2 and 3)

The ECR carries a summary for each term, but the September 2026 set fills Term 1
only, so a Term 2 or Term 3 upload of the client classes would write nothing.
`docs/client-datasets/` therefore ships a generated sample: two more workbooks
per client class, eight in all.

    grades-ecr-client-grade-<level>-term-<number>.xlsx    (number = 2 or 3)

Each file is the school's own workbook with one term's `TERM n SUMMARY` filled
and the other two cleared, so an upload of it writes that term and only that
term: a Term 2 upload cannot re-write the client's real Term 1 grades. The
roster, the section, the adviser, the form layout, the formulas and the drawings
are the school's own bytes -- the sheets are edited inside the workbook file, so
nothing else in it moves. Only the marks and the teacher's remark are written,
and both are drawn, keyed on the LRN, the term and the learning area, so a
re-run reproduces the files byte for byte. Regenerate with:

```powershell
python docs/client-datasets/generate_client_grades.py
```

Upload them as type **Grades** with the header term set to the file's term,
after the roster is imported. Each file covers the learners the school's own
summaries carry -- its male block, 53 of the 97 -- because that is the shape of
the form the school sent. The other learners import from the same workbook's
`INPUT DATA` sheet as learners with no mark, exactly as in Term 1. The same file
also serves a type **Students** upload, since one workbook carries both
datasets.

`apps/data_import/tests_client_ecr.py` imports both generated terms and checks
every row lands in its own term, with its remark, without touching Term 1.

## What the workbooks do not carry

| Missing | Where the evidence lives instead |
| --- | --- |
| Daily attendance marks | generated from the client roster -- see "Attendance samples" (the client workbooks carry none) |
| Counseling sessions | `docs/test-data/guidance-import.xlsx` |
| Term 2 and Term 3 grades | generated from the client workbooks -- see "Grade samples" (the school's set stops at Term 1) |
| Class timetable | not in the ECR; the schedule list is empty for these learners |
| Learners below the passing mark | the synthetic QA cohort in `seed_qa_dataset` |

`ATTENDANCE RECORD SUMMARY` in the ECR lists the roster and the school days
per month (201 in the September set), not per-learner marks; `COMMENT` holds
the teacher's remarks, not counseling sessions.

## What the September 2026 set says about itself

These are facts about the file, not faults in it:

* **Terms 2 and 3 are empty.** The school year is in progress; the summaries
  carry Term 1 only. The generated samples fill those two terms -- see "Grade
  samples" above.
* **Only the male block reaches the summaries.** The `INPUT DATA` roster
  holds 97 learners; the term summaries carry the 53 who sit in the male
  block. The other 44 import as learners with no grade row.
* **Three learners have gaps.** `Galvez, Runian Russel` has no Filipino and
  no English; `GALONG, FRANCIS UNO E.` has no English; `Buban, Robie D.` has
  no mark at all. A missing mark imports as no row, never as a zero.
* **One name carries a full stop.** The Grade 8 roster reads
  `Garate. Denisse Maxine D.` where the convention is `Surname, Given names`.
  The reader takes the full stop as the separator, so the learner is on the
  roster as `Garate` / `Denisse Maxine D.`; the school may correct the
  spelling in the app.
* **Names are the school's own.** Grades 9 and 10 are written in capitals and
  are kept exactly as written.
* **No mark is below 80.** The September set produces no at-risk learner.

## Related

- `docs/DATA_IMPORT_FLOW.md` -- what happens to an uploaded file.
- `docs/test-data/README.md` -- the QA datasets, and the SF2/SF9 forms.
- `docs/GRADE_COLLECTION_FLOW.md` -- how a grade reaches an adviser.
