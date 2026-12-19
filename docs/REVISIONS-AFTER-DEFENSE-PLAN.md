# Post-defense revisions — implementation plan

**Status:** implemented and verified. Workstreams A–G (report templates, term
filter, attendance explorer, shared target picker, chatbot hidden during
assessments, 6.3.3 performance-aware resources, 6.3.4 intervention strategies)
are built with tests. Release notes: the 6.3.4 strategy steps are the reviewed
table, with two wordings — deterministic, and an optional assistant reword from
a de-identified summary (§12.3); report totals print as a top overview. The
6.3.4 strategy table still needs the Guidance wording review noted in §12.3
before release. "Low data" is handled by imported terms plus the honest UI, not
by a trend claim.

**Source:** `REVISIONS-NATIN-AFTER-DEFENSE.md`

**Date:** 7 December 2026

**Purpose:** turn the panel's post-defense comments into an ordered, testable
implementation plan. The plan covers the formal report templates, the chatbot
gaps under 6.3.3 and 6.3.4, the attendance trend drilldown, the assessment
target picker, the chatbot restriction during assessments, and the "low data"
concern raised by Ma'am Sheila.

---

## 1. Decisions already made

| # | Decision | Reason |
| --- | --- | --- |
| D1 | Reports get a **formal school report template**, not a new report database model. | The existing controlled exports already carry the authorized rows. The missing part is the document shell: letterhead, title, scope, totals, signatures, page numbers. |
| D2 | PDF is the official document. XLSX is the formatted workbook. CSV stays a raw data file. | CSV cannot carry a letterhead, merged title or signatures. Calling a CSV an official report would be misleading. |
| D3 | The PDF writer is extended in place. No WeasyPrint, ReportLab or browser-print dependency is added. | The repository already has a dependency-free PDF writer. A renderer dependency adds deployment risk for a formatting feature. |
| D4 | Attendance becomes a two-level explorer: **all terms at the top, monthly detail inside the selected term**. | This is the panel's request: not three term bars as the whole story, but term selection and a month-by-month trend. |
| D5 | Assessment target selection becomes one shared picker used by guidance and faculty. | Both pages have the same problem. Two copies of filter/sort/select-all logic would drift. |
| D6 | The chatbot is hidden on the student assessment route. A persisted "attempt in progress" lock is a separate decision. | The small change satisfies the visible requirement. A global lock needs draft autosave, or a student loses answers when leaving the page. |
| D7 | The 6.3.3 resource answer uses the existing recommendation engine first, then the CMS keyword lookup. | `ai_engine.recommender` already ranks approved learning items from grades and attendance. The chatbot simply does not call it today. |
| D8 | The 6.3.4 intervention answer is deterministic and counselor-only: the reviewed step table decides *which* steps a student's records justify, and the reply text is never model-written. The steps may optionally be *reworded* by Gemini from a de-identified summary (counts, a risk level and subject names only — no name, student number, note text or date), with `source` labelling which wording was used and the deterministic text as the fallback. | A wrong or invented intervention is a safeguarding problem, so the model is never allowed to choose or add a step. It may only phrase a step the reviewed table already justified, and it receives no identifying record. The existing flag-suggestion path already uses this Gemini-with-fixed-fallback principle; this reuses it. |
| D9 | "Low data" is treated as a data-readiness workstream first, then as a UI honesty rule. | More sample terms must be imported. The UI must also stop implying a trend when only one month exists. |

---

## 2. Requirement map

| Source | Requirement | Plan section | Evidence to show the panel |
| --- | --- | --- | --- |
| Sir Guillo / Ma'am Sheila 1.3 | Reports should have templates | §4 | A PDF grade report with school letterhead, term/scope metadata, table, totals and signature lines |
| Sir Guillo 6.3.3 | Suggest academic resources from imported performance data | §7 | Student asks for a resource; reply names an approved item and why it was chosen from the student's grades/attendance |
| Sir Guillo 6.3.4 | Recommend intervention strategies from behavioral and academic patterns | §8 | Guidance asks for a student; reply cites the pattern (risk level, weak subjects, absences, notes) and proposes strategies |
| Sir Guillo 6.4 | Exportable reports for official documentation | §4 | Term-scoped PDF and XLSX downloads from Reports, with template metadata |
| Ma'am Sheila | Attendance graph must show every term, clickable, then per month | §5 | Term cards at the top; clicking one changes the chart to monthly bars and an attendance-rate line |
| Ma'am Sheila | Low data; need additional data | §3 | Term-by-term import of the shipped client datasets; data coverage visible before reports are generated |
| Ma'am Sheila | Spacing and punctuation notes on the paper document | §10 | Out of scope until the annotated paper copy is supplied |
| Ma'am Abby | Target students must be sortable, select-all, with filters | §6 | Search, section/grade filters, sort, "select all shown", clear all, selected count |
| Ma'am Abby | Chatbot disabled when a teacher deploys an assessment | §9 | Assistant launcher absent on the student assessment route; panel closes on entry |

---

## 3. Workstream A — data readiness (Ma'am Sheila's "low data")

This is the first workstream because every trend and every report is only as
honest as the rows behind it.

### 3.1 What exists

- `docs/client-datasets/` already ships Term 1, Term 2 and Term 3 attendance
  workbooks for Grades 7–10, and Term 2/Term 3 grade workbooks.
- `apps/data_import/management/commands/import_client_datasets.py` now runs a
  28-upload manifest: four rosters, four Term 1 grade workbooks at the
  repository root, eight generated Term 2/3 grade workbooks, and twelve SF2
  attendance files. Rosters load first; every row is tagged with its
  `2026-2027` `AcademicTerm`; a client workbook whose grades are already
  finalized is skipped. After a clean run it calls `backfill_attendance` and
  prints per-term coverage.
- `apps/data_import/tests_term_datasets.py` proves the per-term import pipeline
  works for two sections, but the QA/demo school is not guaranteed to have
  those rows.

### 3.2 Tasks

1. Extend the client-dataset loader to take a manifest of all term files, not
   a hard-coded Term 1 tuple. The manifest should list:
   - Term 1 grades (four root workbooks);
   - Term 1/2/3 attendance (12 SF2 workbooks);
   - Term 2/3 grades (eight ECR workbooks).
2. Run the loader against QA. Record the resulting counts per term and per
   month in the plan's verification table.
3. Add a read-only data-coverage check, either a management command or an
   admin-only endpoint, that answers:
   - grades per term;
   - attendance records per term and per month;
   - sections with no attendance in a month;
   - latest import date per dataset.
4. Show a small coverage strip on the Reports page or admin analytics:
   "Term 1: 12,480 attendance rows · 4 sections · Jun–Sep". If a term has no
   rows, say so before the user downloads an empty-looking report.
5. In the attendance explorer, show an explicit low-data notice when a term has
   fewer than two months of records: "Only one month is recorded for this term.
   Import the remaining months to see a trend."

### 3.3 Acceptance

- QA has grades and attendance for all three terms, all four grade levels.
- The attendance explorer can show at least two month points inside a selected
  term.
- No screen draws a flat line or a zero where the database has no rows.

### 3.4 Status (done)

Workstream A is complete and verified on the deployed QA database
(Supabase, `2026-2027`):

| Term | Grades | Finalized | Attendance | Months |
| --- | --- | --- | --- | --- |
| Term 1 | 1213 | 1213 | 14688 | 2026-06 … 2026-09 |
| Term 2 | 800 | 800 | 13872 | 2026-09 … 2026-12 |
| Term 3 | 648 | 400 | 14076 | 2027-01 … 2027-04 |

The 28-upload loader imported the client rosters, all Term 2/3 grades and all
attendance; Term 1 client grades were already finalized and were skipped.
Trends read every term: attendance covers all 12 recorded months across the
three terms, and the period average spans Term 1 to Term 3. The client Term 2/3
grades remain `draft`; publishing them (`provision_client_access
--finalize-grades`) is left to the operator.

### 3.5 Estimate

2–3 days, mostly import verification and the coverage check. This is not a
prerequisite for writing code, but it is a prerequisite for the demo.

---

## 4. Workstream B — formal report templates (1.3 and 6.4)

### 4.1 Current state

- `frontend/src/features/reports/ReportsPage.tsx` lists CSV/PDF downloads per
  role. CSV is the default. XLSX is supported by the backend but not offered.
- `backend/aegis_backend/apps/data_import/exports.py` renders:
  - CSV: header plus rows;
  - XLSX: header plus rows, frozen header, uniform widths;
  - PDF: landscape A4, header row, one line per record, page numbers. No
    title, letterhead, metadata, totals or signatures.
- Exports are not term-scoped. A grade report downloaded today mixes every
  term the caller can see.
- `frontend/src/lib/export.ts` already supports `csv`, `xlsx` and `pdf`.
- `backend/aegis_backend/apps/guidance/views.py` reuses the same PDF renderer
  for the per-student guidance report, so it inherits the plain-table look.

### 4.2 Template shape

Use the supplied sample at the repository root as the layout reference: title,
metadata, table, total, footer. Replace the expense fields with school fields.

```
[School seal]  HIS CARE CHRISTIAN INSTITUTE
               of Santa Maria, Sto. Tomas Batangas Inc.

               FORMAL GRADE REPORT
Term 1 · SY 2026–2027 · Grade 7 – Timothy
Prepared by: [name, role]          Generated: 07 Dec 2026

┌────────────┬──────────────┬─────────┬────────┬───────┐
│ Student ID │ Student      │ Subject │ Period │ Score │
├────────────┼──────────────┼─────────┼────────┼───────┤
│ ...        │ ...          │ ...     │ ...    │ ...   │
└────────────┴──────────────┴─────────┴────────┴───────┘
Summary: 166 records · Average 84.32%

Prepared by: __________________   Reviewed by: __________________
Date: ________________________    Page 1 of 3
```

### 4.3 Backend design

Add `backend/aegis_backend/apps/data_import/report_templates.py`:

- a frozen `ReportTemplate` definition with:
  - `key`, `title`, `subtitle`;
  - `export_type`;
  - `allowed_roles`;
  - `orientation`;
  - `column_weights` (so names are not truncated to equal widths);
  - `summary_builder` (record count, grade average, attendance counts/rate,
    active roster count, advisory totals);
  - `signature_labels` (for example `Prepared by`, `Reviewed by`);
- a registry keyed by `(export_type, role)`, with a safe default;
- role-specific titles: `My Grade Report` for a student, `Child Grade Report`
  for a parent, `Advisory Class Summary` for faculty, `School-Wide Grade
  Report` for admin.

Extend `exports.py`:

- `build_export_payload(..., template=None, context=None)`;
- `render_pdf(..., template=None, context=None)`:
  - school letterhead from settings (add `AEGIS_SCHOOL_NAME`,
    `AEGIS_SCHOOL_CAMPUS_LINE`, optional address);
  - report title and scope metadata;
  - table header repeated on every page;
  - weighted column widths and text wrapping/truncation;
  - summary/totals block;
  - signature block on the final page only;
  - footer with page number and generation timestamp;
- `render_xlsx(..., template=None, context=None)`:
  - merged title row, metadata rows, styled header, autofilter, frozen header,
    sensible column widths, summary row;
- CSV remains the raw, re-importable data file. Do not add a fake letterhead to
  CSV.

Add term filtering in `apps/data_import/views.py`:

- accept `term_id` as a UUID;
- apply it to grades (`term_id`), attendance (`term_id`), students
  (`term_id`), and guidance records (`session_date` between the term's start
  and end);
- apply it to the advisory aggregate so the class summary is term-scoped;
- reject an invalid UUID with the existing `INVALID_FILTER` error;
- a filter only narrows the already-authorized queryset.

Add report context to `guidance/views.py`:

- pass the student's name, student number, term, prepared-by and generated-on
  values to `build_export_payload` so the per-student guidance report gets the
  same formal shell.

### 4.4 Frontend design

Update `ReportsPage.tsx`:

- default format becomes PDF;
- add XLSX to the format choices;
- add a term selector, defaulting to the global `useTermFilter()` term, with an
  "All terms" option for administrative data pulls;
- group the list into:
  - **Official reports** (PDF, formatted XLSX);
  - **Data exports** (CSV, raw);
- each card shows the template name and scope: "Formal school report · Term 1";
- add the admin `guidance_records` report to the admin list (the backend already
  authorizes it);
- keep the existing empty-scope error surface: no header-only downloads.

Update `lib/export.ts` only if the term parameter needs typing. The existing
`downloadExport(kind, format, schema, filters)` already accepts filters.

### 4.5 Acceptance

- A PDF grade report has the school name, report title, term/scope, table
  header, totals and signature lines.
- The same report is term-scoped; switching the term changes the rows and the
  metadata.
- XLSX opens with a titled, styled sheet, not a bare header row.
- CSV still round-trips through the importer.
- An empty term answers 400 `EXPORT_EMPTY`, not an empty file.
- The guidance report PDF uses the same shell.

### 4.6 Tests

- `apps/data_import/tests_exports.py`:
  - template metadata appears in the PDF bytes for each export kind;
  - term filter narrows the rows and cannot widen another role's scope;
  - invalid term UUID returns `INVALID_FILTER`;
  - empty term returns `EXPORT_EMPTY`;
  - CSV remains header-only data (no title rows);
  - XLSX has a title row and a header row.
- `apps/guidance/tests.py`:
  - guidance report PDF carries the student name and the template title.
- Frontend:
  - `ReportsPage` test for format default, term selector, XLSX option, and
    official/data grouping.

### 4.7 Estimate

4–6 days including the PDF layout work and tests.

---

## 5. Workstream C — attendance term/month explorer (Ma'am Sheila)

### 5.1 Current state

`frontend/src/components/charts/TrendCharts.tsx` draws
`AttendanceTrendChart` as a daily stacked bar chart. The data comes from
`GET /api/v1/analytics/attendance-trend/`, which returns one row per recorded
day. The chart is already pinned to the global term filter, so it is not a
three-term chart today. What it lacks is the requested shape: term selection
and a monthly trend inside the selected term.

`AdminAnalyticsPage.tsx` uses that chart in the descriptive tab.

### 5.2 Backend design

Add a service in `apps/analytics/services.py`:

```
school_wide_attendance_by_term(term_id=None) -> {
  "terms": [
    {
      "term_id": "...",
      "term_name": "Term 1",
      "academic_year": "2026-2027",
      "start_date": "2026-06-08",
      "end_date": "2026-09-15",
      "present": 1234,
      "late": 56,
      "absent": 78,
      "total": 1368,
      "attendance_rate": 0.943,
      "months": [
        {"month": "2026-06", "label": "Jun 2026",
         "present": 400, "late": 20, "absent": 30, "total": 450,
         "attendance_rate": 0.933}
      ]
    }
  ]
}
```

Rules:

- aggregate counts only; no student is identified;
- include every academic term, not just the selected one;
- months are ordered by calendar date;
- months with no records are represented as gaps, not zero bars;
- if a term has no attendance, return it with `total: 0` and an empty `months`
  list so the UI can say "No attendance recorded";
- keep the existing daily endpoint unchanged for compatibility.

Add `SchoolWideAttendanceByTermView` (admin only) at
`GET /api/v1/analytics/attendance-by-term/` and register it in
`apps/analytics/urls.py`. Optional `term_id` narrows the response for callers
that only need one term.

### 5.3 Frontend design

Add `frontend/src/components/charts/AttendanceTrendExplorer.tsx`:

- top row: one button per term, ordered by `start_date`;
  - label: term name, academic year;
  - secondary line: attendance rate and record count;
  - `aria-pressed` or a tablist pattern;
  - disabled/empty styling for a term with no records;
  - default selection: the active term, or the latest term with records;
- detail below:
  - monthly stacked bars for present / late / absent;
  - a line for attendance rate on a right-hand 0–100% axis;
  - x-axis labels are month names, not ISO dates;
  - tooltip: month, present, late, absent, rate;
  - if fewer than two months have records, show the low-data note instead of
    implying a trend;
- add `useSchoolWideAttendanceByTerm()` in `features/admin/api.ts`;
- replace `AttendanceTrendChart` on `AdminAnalyticsPage.tsx` with the explorer;
- keep the old `AttendanceTrendChart` only if another screen still uses it;
  otherwise remove it and its tests rather than leaving dead code.

### 5.4 Acceptance

- The panel can click any term and see that term's monthly data.
- The top level is not three fixed bars. It is every term the school has.
- A term with one month says so; it does not draw a fake trend.
- The chart is readable at the existing card width and has a text alternative
  that names the term and the monthly values.

### 5.5 Tests

- Backend:
  - per-term grouping returns the right counts and rates;
  - months are ordered;
  - a term with no records is returned, not omitted;
  - no student identifier appears in the payload;
  - admin-only permission;
  - optional `term_id` narrows, and an invalid UUID is rejected.
- Frontend:
  - clicking a term changes the detail data;
  - the default term is the active/latest one;
  - low-data notice appears with one month;
  - empty term shows an empty state, not zero bars.

### 5.6 Estimate

2–3 days.

---

## 6. Workstream D — assessment target picker (Ma'am Abby)

### 6.1 Current state

- Guidance (`features/guidance/AssessmentsPage.tsx`) has a search box and a
  checkbox list, but no select-all, no sort, and no filters beyond search.
- Faculty (`features/faculty/FacultyAssessmentsPage.tsx`) renders every target
  student as a toggle button. There is no search, sort or select-all at all.
- Guidance's `GuidanceStudent` row does not carry section or grade level, so a
  section filter cannot be built from the current directory payload.
- Faculty's `FacultyTargetStudent` already carries `sectionName`; the
  enrollment serializer also returns `grade_level_name`.

### 6.2 Design

Create one shared
`frontend/src/components/assessments/StudentTargetPicker.tsx`:

Props:

```
items: Array<{
  id: string
  name: string
  code?: string | null
  section?: string | null
  gradeLevel?: string | null
  riskLevel?: "high" | "moderate" | "low" | null
}>
selectedIds: string[]
onChange: (ids: string[]) => void
```

Controls:

- search by name, student number/code, section;
- filter by section;
- filter by grade level;
- guidance only: filter by risk level;
- sort by name A–Z / Z–A, student number, section, risk level;
- "Select all shown" checkbox with indeterminate state;
- "Clear all";
- selected count and removable chips;
- scrollable checkbox list, not a wall of buttons.

Important: "Select all" selects the **currently filtered** rows, not every
student in the school. The label must say "Select all N shown" so a counselor
cannot accidentally target the whole school.

### 6.3 Backend/support changes

- Extend `apps/guidance/student_directory.py` rows with `section` and
  `grade_level` from the student's active enrollment. Update
  `GuidanceStudent` in `frontend/src/features/guidance/api.ts`.
- Extend `FacultyTargetStudent` with `gradeLevel` from the enrollment row
  (`grade_level_name`) and populate it in `useFacultyTargetStudents()`.
- No new target endpoint is needed. The existing authorized rosters are enough.

### 6.4 Page changes

- Guidance `NewAssessmentDialog`: replace the current search/list block with
  the shared picker. Keep the selected chips and the count.
- Faculty `NewAssessmentDialog`: replace the toggle-button row with the shared
  picker. This also gives faculty search for the first time.
- Keep the existing dialog layout and validation. Do not change the
  assessment-create payload; it still sends `target_students: string[]`.

### 6.5 Acceptance

- A teacher can search, filter by section/grade, sort, and select all shown.
- A counselor can do the same, plus filter by risk level.
- The selected count updates correctly.
- "Clear all" empties the selection.
- Selecting all shown, then changing the filter, does not silently select rows
  that were hidden.
- Keyboard and screen-reader labels work for the select-all and checkboxes.

### 6.6 Tests

- `StudentTargetPicker.test.tsx`:
  - search;
  - section/grade/risk filters;
  - each sort order;
  - select all shown with a filter active;
  - clear all;
  - indeterminate checkbox state.
- Guidance and faculty page tests:
  - the dialog renders the picker;
  - the create payload carries the chosen IDs.

### 6.7 Estimate

2–3 days.

---

## 7. Workstream E — chatbot hidden during assessments (Ma'am Abby)

### 7.1 Current state

`AppShell.tsx` mounts the chatbot launcher for every role except parent, on
every route. The student assessment page is `/app/student/assessments`; an
assessment opens inline in local React state.

### 7.2 Recommended change

Hide the launcher and close the panel on the student assessment route:

- in `AppShell.tsx`, compute
  `isAssessmentRoute = /^\/app\/student\/assessments(?:\/|$)/.test(location.pathname)`;
- render the assistant block only when `user?.role !== "parent" && !isAssessmentRoute`;
- the existing route-change effect already closes the panel on navigation;
- add a short in-page notice on `StudentAssessmentsPage`: "The AEGIS assistant
  is unavailable while you are taking an assessment."

Do not use `display: none` or `visibility: hidden`; remove the launcher from
the DOM so it is not reachable by keyboard or screen reader.

### 7.3 Leaving the dashboard (deferred)

Decided (§12.1): route hide only. No global attempt lock in this round.

Hiding on the route means a student can navigate to another page and use the
assistant while an assessment is still unfinished. If the panel later wants the
assistant hidden **anywhere** while an attempt is open, the app needs:

- a persisted "assessment attempt in progress" flag (session storage or
  server-side attempt row);
- draft-answer persistence so leaving the page does not destroy answers;
- a global hide in `AppShell` while that flag is set;
- a clear "submit" or "abandon" path to clear the flag.

That is a separate 2–3 day change. It should not be bundled into the route
hide without a decision.

### 7.4 Acceptance

- The assistant launcher is absent on `/app/student/assessments`.
- It is present on the student dashboard and other student routes.
- Navigating from the assessment page to another page closes the panel (already
  true) and restores the launcher.
- The page states why the assistant is unavailable.

### 7.5 Tests

- `AppShell.test.tsx`: launcher absent on the assessment route; present on the
  dashboard.
- `StudentAssessmentsPage` test: the notice is visible.

### 7.6 Estimate

0.5 day for the route hide. Add 2–3 days if the global attempt lock is chosen.

---

## 8. Workstream F — chatbot 6.3.3, resources from performance data

### 8.1 Current state

- `apps/chatbot/service.py::get_learning_resources` filters approved, active
  `cms.LearningItem` rows by subject or by words in the question.
- It does not read the student's grades or attendance.
- `ai_engine.recommender.recommend()` and
  `apps/recommendations/views.py` already rank approved learning items from
  the student's features (CF first, content-based fallback) and attach a
  reason.
- The chatbot never calls that recommendation path.

### 8.2 Design

Extract the recommendation read logic from
`apps/recommendations/views.py` into a small
`apps/recommendations/service.py`:

```
student_recommendations(student) -> {
  method: "cf" | "content_based",
  recommendations: [...],
  needs: [...]
}
```

The view becomes a thin authorization wrapper; the chatbot calls the service
after its own authorization check.

In `apps/chatbot/service.py`:

- add `get_performance_learning_resources(student, subject=None, limit=5)`;
- call `student_recommendations(student)`;
- if `subject` is named, keep only items whose subject matches;
- if the recommendation list is empty, fall back to the existing
  `get_learning_resources` subject/query path;
- return rows with `title`, `subject`, `item_type`, `reason`, `method` and
  `learning_item_id`;
- keep the existing function for the fallback and for non-student callers.

In `handle_message`, for `ASK_LEARNING_RESOURCE`:

- student: try the performance-aware helper first;
- if it returns rows, put them in `data["resources"]` and in the reply text;
- if not, use the existing keyword lookup;
- if both are empty, keep the honest "no approved resource" reply.

Reply shape:

```
Because your Math average is below the passing mark, these approved
resources fit: [title] ([subject]) — [reason]. Your teacher may have
more in class.
```

Do not invent a reason. If the reason is deterministic, say it plainly; if
Gemini wrote the reason, the existing `reason_source` field says so.

### 8.3 Frontend

- Extend `LearningResource` in `features/chatbot/api.ts` with `subject`,
  `reason`, `method` and `learning_item_id`.
- In `ChatbotPanel.tsx`, render the subject and reason under each title.
- No new screen; this is the existing resource list with one more line.

### 8.4 Acceptance

- A student with imported grades/attendance gets a recommendation whose reason
  names the actual academic need.
- A student with no data falls back to the approved CMS lookup and does not
  receive an invented recommendation.
- Only approved, active items appear.
- A student cannot get another student's recommendations.
- The reply and the structured payload agree.

### 8.5 Tests

- `apps/chatbot/tests.py`:
  - performance-aware path used when features exist;
  - fallback path used when no recommendations;
  - no approved items means no invented item;
  - student scope only.
- `apps/recommendations/tests.py`: the extracted service still passes the
  existing authorization and eligibility tests.
- `ChatbotPanel.test.tsx`: reason and subject render.

### 8.6 Estimate

2 days, including the small extraction refactor.

---

## 9. Workstream G — chatbot 6.3.4, intervention strategies

### 9.1 Current state

- `apps/chatbot/insights.py::intervention_suggestions(flag)` returns strategies
  for one risk flag. It is called by the flag action endpoint, not by the chat.
- Guidance can ask who is at risk, class performance and consultation counts.
- There is no chat intent, no student-name resolution and no pattern summary
  that combines risk, behavior, grades and attendance.

### 9.2 Design

Add `ChatIntent.ASK_INTERVENTION_STRATEGY` in `taxonomy.py`, guidance-only in
`ALLOWED_INTENTS_BY_ROLE`.

Add patterns in `policies.py`, checked before generic recommendation/guidance
patterns:

- "intervention", "intervention strategy", "what should I do for";
- "behavioral and academic", "pattern", "at risk";
- Taglish: "ano ang gagawin ko", "paano matulungan".

Classification must not turn a student's "what should I do about my grade"
into a counselor-only intent; the role gate returns the standard refusal for
non-guidance callers.

Add `apps/chatbot/interventions.py` (new module, deterministic):

```
student_intervention_plan(student, term=None) -> {
  "student": {"name": ..., "student_id": ...},
  "patterns": [
    {"kind": "risk", "detail": "high alert, 4 days open"},
    {"kind": "academic", "detail": "Math 68, Science 71"},
    {"kind": "attendance", "detail": "12 absences, 4 late"},
    {"kind": "behavior", "detail": "2 warnings, 1 incident"}
  ],
  "strategies": [
    {"title": "...", "reason": "...", "source": "deterministic"}
  ]
}
```

Rules:

- guidance only;
- read the current term's `RiskAlert`, `Grade`, `AttendanceRecord`,
  `BehavioralNote` and active `Intervention` rows;
- use `ai_engine.config.PASSING_GRADE` and `WEAK_SUBJECT_THRESHOLD`;
- fixed strategy table, reviewed by Guidance. Suggested categories:
  - high risk + attendance: same-week check-in, family contact, attendance
    monitoring;
  - weak subjects: subject teacher referral, tutoring, study-skills plan;
  - behavioral pattern: classroom check-in/check-out, behavior contract,
    counselor follow-up;
  - existing active intervention: review the current plan before adding a new
    one;
- every strategy carries the pattern that triggered it. No pattern, no
  strategy;
- never diagnose, never write to the database;
- the step set is fixed. Two wordings may be produced: the deterministic reason
  filled from the recorded values, and an optional assistant reword built from
  the de-identified summary `_gemini_evidence` (counts, risk level and subject
  names only). The model may reword a step, never add one, and never receives a
  name, student number, note text or date. `source` reports which wording was
  used: `"gemini"` or `"deterministic"`;
- if the student has no open risk and no weak pattern, say so and do not
  manufacture a plan.

Student resolution:

- accept an exact student number first;
- then a unique name match within the guidance directory;
- an ambiguous name asks for the student number;
- a student outside the guidance scope is treated as not found, not leaked.

If no student is named:

- return up to three students with the highest need and one strategy each, or
- ask which student the counselor means.

Pick one behavior in implementation. The recommended version is the ranked
list plus a prompt: it demonstrates the feature immediately and still lets the
counselor ask for a specific student.

### 9.3 Reply and frontend

Reply text:

```
For Juan Dela Cruz, the patterns are: a high risk alert open 4 days,
Math 68 and Science 71, and 12 absences this term. Consider:
1. Same-week check-in and family contact — because the risk alert and
   absences are both high.
2. Subject-teacher referral for Math and Science — because both are below
   the passing mark.
3. Review the existing active intervention before adding another plan.
```

Add `intervention_recommendations` to `ChatPayload` and render it in
`ChatbotPanel.tsx` as a short list. Keep the reply readable without the
structured card.

Add a guidance starter prompt: "Recommend an intervention for a student".

The same wording is available on Guidance > Intervention Strategies for one
student at a time: each card carries a "Draft wording with AI" action that calls
`POST /guidance/intervention-strategies/{student}/draft/` and swaps in the
assistant's reasons, labelled with `source`. It is a per-click request, not a
per-row one, so opening the list never costs a model call; the list itself stays
on the deterministic wording. "Use reviewed wording" restores it.

### 9.4 Acceptance

- Guidance can ask for a student by name or number and get strategies tied to
  real patterns.
- A student, parent, faculty or admin asking the same thing gets the standard
  role refusal.
- A student with no data gets an honest "not enough recorded patterns" reply.
- Nothing is written; the counselor still creates the intervention through the
  normal page.
- No student name, student number, note text or date is sent to Gemini for this
  intent. A reworded step receives only the counts, the risk level and the
  subject names, and the reply text is never model-written.

### 9.5 Tests

- intent classification, including Taglish;
- guidance allowed, other roles refused;
- exact student number and unique name;
- ambiguous name asks for a number;
- pattern extraction for risk, grades, attendance and behavior;
- no-pattern case returns no strategies;
- no writes occur;
- privacy test: Gemini payload is empty/not called for this intent.

### 9.6 Estimate

3–4 days, including the strategy table review.

---

## 10. Implementation order

| Phase | Work | Depends on | Estimate |
| --- | --- | --- | --- |
| 0 | Import all term datasets on QA (decisions in §12 resolved) | — | 1–2 days |
| 1 | Report template registry, PDF/XLSX shell, term filter, Reports page | Phase 0 data | 4–6 days |
| 2 | Attendance term/month explorer and endpoint | Phase 0 data | 2–3 days |
| 3 | Shared target picker for guidance and faculty | — | 2–3 days |
| 4 | Hide chatbot on the student assessment route | — | 0.5 day |
| 5 | 6.3.3 performance-aware learning resources | — | 2 days |
| 6 | 6.3.4 intervention strategy intent | Strategy table review | 3–4 days |
| 7 | Regression, manual QA, documentation, demo script | All | 2 days |

Total: roughly 16–22 working days for one developer, excluding the optional
global assessment lock.

Suggested demo order:

1. Reports: switch term, download the formal PDF, show the letterhead and
   signature block.
2. Analytics: click Term 1, then Term 2, show the monthly trend.
3. Assessments: open a new assessment, filter to a section, select all shown.
4. Student assessment: show the assistant launcher is gone.
5. Chatbot: student asks for a resource and gets a reason tied to grades.
6. Chatbot: guidance asks for an intervention and gets strategies tied to
   patterns.

---

## 11. Verification commands

Backend:

```
python scripts/run_tests.py
```

or the focused modules:

```
python manage.py test apps.data_import.tests_exports
python manage.py test apps.analytics.tests
python manage.py test apps.guidance.tests
python manage.py test apps.chatbot.tests apps.chatbot.tests_accuracy
python manage.py test apps.assessments.tests
```

Frontend:

```
npm test
npm run typecheck
npm run lint
```

Manual checks:

- PDF opens in a browser and a PDF reader; page numbers and signatures are on
  the right pages.
- XLSX opens in Excel/LibreOffice with title, header and frozen row.
- CSV re-imports without edits.
- Attendance explorer works with one month, two months and no months.
- Target picker works with 1 student and with the full roster.
- Chatbot launcher is absent on the assessment route and present elsewhere.

---

## 12. Open decisions

### 12.1 Assessment leaving behavior — DECIDED

Hide the assistant on `/app/student/assessments` only. If a student leaves
mid-answer, the current local answers are lost and the assistant is available on
the next page. This matches today's answer behavior; no draft persistence is
added.

If the panel later wants the assistant hidden anywhere while an attempt is
open, the scope grows to persisted draft answers plus a global attempt lock.
That is a separate 2–3 day change, out of scope now.

### 12.2 Report template confirmation — DECIDED

The root `expense-report-template.pdf` is the layout reference, structure only:
letterhead, title, metadata, table, totals, signature lines, page numbers. Its
expense fields are replaced with school fields.

Official DepEd SF2/SF9 pixel-perfect forms remain a different template family
and are out of scope (§13).

### 12.3 Strategy table wording

The 6.3.4 strategy table must be reviewed by Guidance before it ships. The plan
uses categories, not final sentences. A counselor-approved table is the
safeguard that keeps the assistant from inventing clinical advice.

Two wordings exist for the same reviewed steps (see D8 and §9.2):

- **Deterministic** — each step's reason is filled in from the student's own
  recorded values. This is the authority and the fallback, and it is what the
  Guidance > Intervention Strategies list always renders.
- **Assistant reword** — an optional wording, requested per student from the
  chat or the "Draft wording with AI" button on that list. The payload is built
  only by `interventions._gemini_evidence`: pattern kinds, a risk level, subject
  names and counts. No name, student number, note text or date leaves the
  server. The model may reword a step's reason, never choose or add a step, and
  the response carries `source: "gemini"` when its wording was used. When the
  assistant is unavailable or fails, the deterministic wording is returned and
  `source` is `"deterministic"`.

Because the reworded path sends child-performance counts even without a name,
the school should confirm that this de-identified summary is acceptable for
this intent; if the posture must be "nothing leaves the server", turn the
assistant wording off (the deterministic path is complete on its own).

---

## 13. Non-goals

- Reproducing every DepEd form pixel-for-pixel. The plan delivers formal school
  reports, not a new forms engine.
- Editing report templates from the admin UI. Templates are code, reviewed and
  versioned with the app.
- Sending identifying student records to an LLM. The 6.3.4 assistant wording
  sends a de-identified summary only (counts, risk level, subject names); a
  name, student number, note text or date never leaves the server.
- Persisting chatbot transcripts. The current transcript is discarded on close.
- Fixing the paper document's spacing and punctuation. That needs the annotated
  paper copy and is a separate content task.
- Building a full assessment anti-cheat system. The route hide is a UI control,
  not a locked browser.

---

## 14. Risks

| Risk | Impact | Mitigation |
| --- | --- | --- |
| Low data remains after import | The monthly trend still looks flat | Phase 0 coverage check; low-data notice in the chart |
| Custom PDF writer becomes hard to lay out | Report work overruns | Keep the shell simple: letterhead, table, overview, signatures. No pixel-perfect forms. |
| Term filter changes export counts | A user thinks rows disappeared | Show the selected term in the file metadata and on the Reports card |
| Select-all targets too many students | A teacher assigns an assessment school-wide by mistake | Select only filtered rows; label the count; provide clear all |
| Chatbot intervention advice is wrong | Safeguarding risk | Fixed step table, reason per strategy, no diagnosis, no writes, guidance-only. The assistant may reword a step but never choose or add one, from a de-identified summary only |
| Student leaves assessment and uses the chatbot elsewhere | The anti-cheat intent is only partly met | Accepted scope: route hide only (§12.1); global lock deferred |
| Guidance student directory lacks section data | Section filter cannot ship | Add section/grade to the server directory first |
| The sample is not the school's official layout | Rework | Confirmed structure-only (§12.2); DepEd pixel-perfect forms stay out of scope |
