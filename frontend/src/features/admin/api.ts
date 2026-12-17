/**
 * Admin domain API (PH11.9).
 *
 * Every endpoint and field below is copied from the backend, not inferred.
 * Each section records the permission class, the query scope and the response
 * shape as verified against the source, because three of them are subtly
 * different from each other.
 *
 * ---------------------------------------------------------------------------
 * §1 Administrator authority is role-based, not is_staff-based
 * ---------------------------------------------------------------------------
 * `UserListView`, `UserDetailView` and `UserCreateView` gate on
 * `core.permissions.IsAdminUser`, which tests `role == "admin"` (NFR-011). They
 * previously used DRF's stock `IsAdminUser`, which tests `is_staff` — and
 * `provision_qa_accounts` creates every QA account through `create_user`, which
 * leaves `is_staff=False`. So the QA administrator held `role="admin"` and was
 * still refused with HTTP 403 on the endpoints it administers. Fixed in PH11.9;
 * `is_staff` remains meaningful only for the Django admin site.
 *
 * ---------------------------------------------------------------------------
 * §2 Users: list, retrieve, create, and a narrow admin update
 * ---------------------------------------------------------------------------
 * `GET /accounts/users/`, `GET /accounts/users/{id}/` and
 * `POST /accounts/users/create/` are the read/create surface.
 *
 * PH11 added `PATCH /accounts/users/{id}/` (TC-ADM-10, FR-036). It is
 * deliberately narrow: `AdminUserUpdateSerializer` declares exactly `role` and
 * `is_active`, so profile fields posted to it are ignored rather than applied.
 * Only `get`/`patch` are routed — `http_method_names` blocks `put`, which would
 * otherwise reach the read-oriented `UserSerializer`. The server refuses a
 * change to your own account, and every accepted change is written to the audit
 * log with a `role`/`is_active` diff.
 *
 * There is still **no** delete or password-reset route anywhere in the project,
 * and `UserSerializer` keeps `email`, `role` and `is_active` read-only for every
 * *read* response (SEC-001). Self-service (`/accounts/me/`) is unaffected: it
 * never gained a writable `role`, because SEC-001 governs self-service, not the
 * administrator surface.
 *
 * ---------------------------------------------------------------------------
 * §3 Attendance is read-only for admin
 * ---------------------------------------------------------------------------
 * `AttendanceRecordViewSet.get_permissions()` gates create/update/partial_update
 * and destroy on `IsFacultyUser`. An administrator holds `role="admin"`, not
 * `faculty`, so every write returns 403. The admin attendance screen is
 * therefore an oversight view and says so; no write hook is defined here.
 * `GradeViewSet` is different: its `finalize` action *is* `IsAdminUser`, so an
 * admin can finalize a submitted grade.
 *
 * ---------------------------------------------------------------------------
 * §4 NFR-010: admin analytics stay aggregated
 * ---------------------------------------------------------------------------
 * NFR-010 requires administrators to view student data in aggregated or
 * anonymised form unless explicit consent is given. The endpoints used here
 * honour that: `school-wide` returns three scalars, `risk-distribution` returns
 * four counts, `grade-levels/comparison` returns one average per grade level.
 * None returns a student identifier.
 *
 * `/analytics/low-performance/` is the one exception in the existing API: it
 * returns `student_id` and `student_name`. That is a pre-existing endpoint and
 * the existing Admin dashboard already consumes it, so it is neither extended
 * nor removed here — but **no new admin screen is built on it**, and the
 * analytics page does not call it. Building a student-level table on top of it
 * is exactly what NFR-010 rules out; see docs/PH11.9_NOTE.md.
 *
 * ---------------------------------------------------------------------------
 * §5 Data import/export
 * ---------------------------------------------------------------------------
 * `ImportJobViewSet` allows only admin and faculty (`_ALLOWED_ROLES`), and
 * `http_method_names` restricts it to get/post/head/options, so there is no
 * delete or retry route. Jobs run **synchronously**: `create` calls
 * `_run_job` inline, so a job reaches a terminal state within the request. The
 * statuses below are the real `JobStatus` choices, including `partial`.
 *
 * Exports are GET endpoints returning a file, not a job list: grades and
 * attendance for staff, students and guidance-records admin-only. Each
 * requires `?file_format=csv|xlsx` and rejects anything else with a 400;
 * `?schema=reimport` swaps the header row for the round-trip columns that
 * match the import template (TC-ADM-03/04/05).
 *
 * ---------------------------------------------------------------------------
 * §6 Audit log is read-only
 * ---------------------------------------------------------------------------
 * `AuditLogViewSet` is a `ReadOnlyModelViewSet` with
 * `http_method_names = ["get", "head", "options"]`, so no write route is mapped.
 * Its filters are bounded and explicit: `action`, `model_name`, `user`,
 * `object_id`, `search` (model_name/object_repr only), `start_time`, `end_time`.
 * There is no `search` over `changes`.
 *
 * ---------------------------------------------------------------------------
 * §7 CMS is a read-through proxy, with no authoring surface
 * ---------------------------------------------------------------------------
 * Content lives in Strapi. `CmsAnnouncementList`, `CmsResourceList` and their
 * detail routes are `ListAPIView`/`RetrieveAPIView` — read-only. The only
 * write path is `StrapiAnnouncementWebhookView`, which is `AllowAny` because
 * Strapi authenticates it separately, and it is not a CMS authoring API. So the
 * admin content screen is a browse-and-inspect view; no create/update form is
 * built, because the backend would reject it.
 *
 * The proxy returns 502 when Strapi is unreachable (service not deployed
 * or not responding), which is a distinct state from "no content" and is
 * rendered as such.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { useCallback } from "react"

import { apiClient } from "@/lib/api"
import { filenameFromDisposition } from "@/lib/export"
import { IMPORT_JOB_POLL_INTERVAL_MS, isImportJobLive } from "@/lib/importJobs"
import { fetchAllPages } from "@/lib/pagination"
import { useTermFilter } from "@/features/terms/TermFilter"

/* ========================================================================== */
/* §1/§2 Users                                                                */
/* ========================================================================== */

export interface AdminUser {
  id: string
  email: string
  username: string
  first_name: string
  last_name: string
  role: UserRole
  phone_number: string | null
  address: string | null
  is_active: boolean
  created_at: string
  updated_at: string
}

export type UserRole = "student" | "parent" | "faculty" | "guidance" | "admin"

export const USER_ROLE_LABELS: Record<UserRole, string> = {
  student: "Student",
  parent: "Parent",
  faculty: "Faculty",
  guidance: "Guidance Counselor",
  admin: "Administrator",
}

export const USER_ROLES: readonly UserRole[] = [
  "student",
  "parent",
  "faculty",
  "guidance",
  "admin",
]

export interface CreateUserPayload {
  email: string
  username: string
  first_name: string
  last_name: string
  role: UserRole
  /** Faculty and guidance only. Required for those roles. */
  employee_id?: string
  /** Faculty only. */
  department?: string
  /** Guidance only. */
  specialization?: string
  /** Guidance only. */
  license_number?: string
  /** Administrator only. Defaults to "admin" server-side. */
  admin_level?: "superadmin" | "admin"
  /**
   * Optional. Without one, the account is created with a one-time
   * set-password link that is emailed to the person, so no administrator
   * chooses a colleague's password.
   */
  password?: string
}

/**
 * Every user account.
 *
 * `GET /accounts/users/`. Administrator-only by role. The paginated envelope
 * applies, so `fetchAllPages` is correct here.
 */
export function useAdminUsers() {
  return useQuery<AdminUser[], Error>({
    queryKey: ["admin", "users"],
    queryFn: async () => {
      const { results } = await fetchAllPages<AdminUser>("/accounts/users/")
      return results
    },
  })
}

/** One user account. `GET /accounts/users/{id}/`. */
export function useAdminUser(userId: string | null) {
  return useQuery<AdminUser, Error>({
    queryKey: ["admin", "user", userId],
    enabled: Boolean(userId),
    queryFn: async () => {
      const { data } = await apiClient.get<AdminUser>(
        `/accounts/users/${userId ?? ""}/`
      )
      return data
    },
  })
}

/**
 * Create a user account. `POST /accounts/users/create/`.
 *
 * Note `UserCreateSerializer` does not mark `role` read-only the way
 * `UserSerializer` does, so a role *can* be chosen at creation. The two routes
 * are deliberately different: creation is where the account's shape is
 * decided, `PATCH /accounts/users/{id}/` is where it is revised later.
 */
export function useCreateUser() {
  const queryClient = useQueryClient()
  return useMutation<AdminUser, Error, CreateUserPayload>({
    mutationFn: async (payload) => {
      const { data } = await apiClient.post<AdminUser>(
        "/accounts/users/create/",
        payload
      )
      return data
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin", "users"] })
    },
  })
}

/** The only two fields an administrator may revise on someone else's account. */
export type UpdateUserPayload = Partial<Pick<AdminUser, "role" | "is_active">>

/**
 * Change an account's role or active state. `PATCH /accounts/users/{id}/`.
 *
 * PH11 (TC-ADM-10, FR-036): this is the update route that did not exist when
 * the Cycle-2 log was filed — the page footer could only say role management
 * "requires access to the Django admin site".
 *
 * Only `role` and `is_active` are sent; the server's `AdminUserUpdateSerializer`
 * declares nothing else, so profile fields posted here are ignored rather than
 * applied. Two outcomes worth surfacing come back as errors: an administrator
 * cannot change their own role or deactivate their own account (self-lockout
 * has no self-service recovery), and any role or active-state change is written
 * to the audit log with the acting administrator and a `role`/`is_active` diff.
 */
export function useUpdateUser() {
  const queryClient = useQueryClient()
  return useMutation<
    AdminUser,
    Error,
    { userId: string; patch: UpdateUserPayload }
  >({
    mutationFn: async ({ userId, patch }) => {
      const { data } = await apiClient.patch<AdminUser>(
        `/accounts/users/${userId}/`,
        patch
      )
      return data
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin", "users"] })
    },
  })
}

/**
 * Remove an account: `DELETE /accounts/users/{id}/`.
 *
 * The server refuses the acting administrator's own row, and refuses any
 * account still referenced by academic history (409, answered with a message
 * pointing at deactivation). Those come back as normalized errors for the
 * caller to show; a 204 resolves without a body.
 */
export function useDeleteUser() {
  const queryClient = useQueryClient()
  return useMutation<void, Error, string>({
    mutationFn: async (userId) => {
      await apiClient.delete(`/accounts/users/${userId}/`)
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin", "users"] })
    },
  })
}

/* ========================================================================== */
/* Academic structure — IsAdminOrReadOnly, admin has full CRUD                 */
/* ========================================================================== */

/**
 * One row of the administrator faculty roster.
 *
 * `GET /accounts/faculty-profiles/` is administrator-only and exposes the
 * profile id (the value `SubjectAssignment.faculty` and `Section.adviser` both
 * take), the display name and the employee id. No contact details.
 */
export interface FacultyProfileSummary {
  id: string
  name: string
  employee_id: string
}

/** The faculty roster, for the subject-assignment and section pickers. */
export function useFacultyProfiles() {
  return useQuery<FacultyProfileSummary[], Error>({
    queryKey: ["admin", "faculty-profiles"],
    queryFn: async () => {
      const { results } = await fetchAllPages<FacultyProfileSummary>(
        "/accounts/faculty-profiles/"
      )
      return results
    },
  })
}

export interface AcademicYear {
  id: string
  name: string
  start_date: string
  end_date: string
  is_current: boolean
  created_at: string
  updated_at: string
}

export interface GradeLevel {
  id: string
  name: string
  level_number: number
}

export interface GradingPeriod {
  id: string
  academic_year: string
  academic_year_name: string
  name: string
  order: number
  start_date: string
  end_date: string
}

export interface Section {
  id: string
  name: string
  grade_level: string
  grade_level_name: string
  academic_year: string
  adviser: string | null
  adviser_name: string | null
}

export interface Subject {
  id: string
  name: string
  code: string
  grade_level: string
  grade_level_name: string
}

export interface SubjectAssignment {
  id: string
  subject: string
  subject_name: string
  subject_code: string
  faculty: string
  faculty_name: string
  section: string
  section_name: string
  academic_year: string
  academic_year_name: string
}

export interface Enrollment {
  id: string
  student: string
  student_name: string
  student_id: string
  section: string
  section_name: string
  academic_year: string
  academic_year_name: string
  date_enrolled: string
  is_active: boolean
}

/**
 * A paginated academic-structure list, plus its create/update/delete hooks.
 *
 * Every one of these viewsets uses `IsAdminOrReadOnly`, so admin has full CRUD
 * and every other authenticated role has read-only. That makes the write hooks
 * real for an administrator, unlike attendance (§3).
 */
function useAdminResource<T>({
  resource,
  queryKey,
}: {
  resource: string
  queryKey: readonly string[]
}) {
  const queryClient = useQueryClient()

  const list = useQuery<T[], Error>({
    queryKey,
    queryFn: async () => {
      const { results } = await fetchAllPages<T>(`/academics/${resource}/`)
      return results
    },
  })

  const invalidate = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey })
  }, [queryClient, queryKey])

  const create = useMutation<T, Error, Partial<T>>({
    mutationFn: async (payload) => {
      const { data } = await apiClient.post<T>(
        `/academics/${resource}/`,
        payload
      )
      return data
    },
    onSuccess: invalidate,
  })

  const update = useMutation<T, Error, { id: string; payload: Partial<T> }>({
    mutationFn: async ({ id, payload }) => {
      const { data } = await apiClient.patch<T>(
        `/academics/${resource}/${id}/`,
        payload
      )
      return data
    },
    onSuccess: invalidate,
  })

  const remove = useMutation<void, Error, string>({
    mutationFn: async (id) => {
      await apiClient.delete(`/academics/${resource}/${id}/`)
    },
    onSuccess: invalidate,
  })

  return { list, create, update, remove }
}

export function useAcademicYears() {
  return useAdminResource<AcademicYear>({
    resource: "academic-years",
    queryKey: ["admin", "academic-years"],
  })
}

export function useGradeLevels() {
  return useAdminResource<GradeLevel>({
    resource: "grade-levels",
    queryKey: ["admin", "grade-levels"],
  })
}

export function useGradingPeriods() {
  return useAdminResource<GradingPeriod>({
    resource: "grading-periods",
    queryKey: ["admin", "grading-periods"],
  })
}

export function useSections() {
  return useAdminResource<Section>({
    resource: "sections",
    queryKey: ["admin", "sections"],
  })
}

export function useSubjects() {
  return useAdminResource<Subject>({
    resource: "subjects",
    queryKey: ["admin", "subjects"],
  })
}

export function useSubjectAssignments() {
  return useAdminResource<SubjectAssignment>({
    resource: "subject-assignments",
    queryKey: ["admin", "subject-assignments"],
  })
}

export function useEnrollments() {
  return useAdminResource<Enrollment>({
    resource: "enrollments",
    queryKey: ["admin", "enrollments"],
  })
}

/* ========================================================================== */
/* Grades — admin oversight plus the finalize action                          */
/* ========================================================================== */

export interface AdminGrade {
  id: string
  student: string
  student_name: string
  student_id: string
  subject_assignment: string
  subject_name: string
  subject_code: string
  section_name: string
  grading_period: string
  grading_period_name: string | null
  /** DRF DecimalField: a JSON string unless COERCE_DECIMAL_TO_STRING is off. */
  score: string | number | null
  letter_grade: string | null
  remarks: string | null
  encoded_by: string | null
  encoded_by_name: string | null
  status: "draft" | "submitted" | "finalized"
}

export const GRADE_STATUS_LABELS: Record<AdminGrade["status"], string> = {
  draft: "Draft",
  submitted: "Submitted",
  finalized: "Finalized",
}

/**
 * Every grade. `GET /academics/grades/`.
 *
 * `GradeViewSet.get_queryset()` returns the full table for `admin`. This is
 * oversight over grade records the backend already exposes to admin, not a new
 * student-level analytics surface — see the NFR-010 note at the top of this
 * module.
 */
export function useAdminGrades() {
  return useQuery<AdminGrade[], Error>({
    queryKey: ["admin", "grades"],
    queryFn: async () => {
      const { results } = await fetchAllPages<AdminGrade>("/academics/grades/")
      return results
    },
  })
}

/**
 * Finalize a submitted grade. `POST /academics/grades/{id}/finalize/`.
 *
 * `IsAdminUser` on the `finalize` action specifically — this is the one grade
 * write an administrator actually has. The action rejects a grade that is not
 * `submitted` with a 400, and the successful path sends the GRADE_POSTED
 * notification to the student and their linked parents.
 */
export function useFinalizeGrade() {
  const queryClient = useQueryClient()
  return useMutation<AdminGrade, Error, string>({
    mutationFn: async (gradeId) => {
      const { data } = await apiClient.post<AdminGrade>(
        `/academics/grades/${gradeId}/finalize/`
      )
      return data
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin", "grades"] })
    },
  })
}

/**
 * Reopen finalized grades. `POST /academics/grades/reopen/`.
 *
 * The inverse of `finalize`. A finalized grade is locked against every write
 * path, the grade importer included, so a correction has to reopen it first.
 * It is school-wide on purpose: the client's first import wrote its rows
 * before the grading periods were linked to their terms, so a term-scoped
 * reopen matched none of the grades that were actually finalized.
 */
export function useReopenGrades() {
  const queryClient = useQueryClient()
  return useMutation<{ reopened: number }, Error, void>({
    mutationFn: async () => {
      const { data } = await apiClient.post<{ reopened: number }>(
        "/academics/grades/reopen/"
      )
      return data
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin", "grades"] })
    },
  })
}

/**
 * Finalize every draft or submitted grade. `POST /academics/grades/publish/`.
 *
 * The bulk half of `finalize`. It changes the status only; the single-row
 * action is the one that dispatches GRADE_POSTED, so a family that must be
 * told about a grade still goes through that row.
 */
export function usePublishGrades() {
  const queryClient = useQueryClient()
  return useMutation<{ published: number }, Error, void>({
    mutationFn: async () => {
      const { data } = await apiClient.post<{ published: number }>(
        "/academics/grades/publish/"
      )
      return data
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin", "grades"] })
    },
  })
}

/* ========================================================================== */
/* §3 Attendance — read-only oversight for admin                              */
/* ========================================================================== */

export interface AdminAttendanceRecord {
  id: string
  student: string
  student_name: string
  student_id_code: string
  section: string
  section_name: string
  date: string
  status: "present" | "late" | "absent"
  recorded_by: string
  recorded_by_name: string
  created_at: string
  updated_at: string
}

/**
 * Attendance oversight. `GET /attendance/records/`.
 *
 * Read-only by design — see §3. There is deliberately no create/update/delete
 * hook in this module, because the backend would answer 403 for an admin.
 */
export function useAdminAttendanceRecords(filters?: {
  section?: string
  dateFrom?: string
  dateTo?: string
  status?: string
}) {
  return useQuery<AdminAttendanceRecord[], Error>({
    queryKey: [
      "admin",
      "attendance",
      filters?.section ?? "",
      filters?.dateFrom ?? "",
      filters?.dateTo ?? "",
      filters?.status ?? "",
    ],
    queryFn: async () => {
      const params = new URLSearchParams()
      if (filters?.section) params.set("section", filters.section)
      if (filters?.dateFrom) params.set("date_from", filters.dateFrom)
      if (filters?.dateTo) params.set("date_to", filters.dateTo)
      if (filters?.status) params.set("status", filters.status)
      const qs = params.toString()
      const { results } = await fetchAllPages<AdminAttendanceRecord>(
        `/attendance/records/${qs ? `?${qs}` : ""}`
      )
      return results
    },
  })
}

export interface AttendanceSummaryRow {
  student: string
  student_name: string
  student_id_code: string
  section_name: string
  present_count: number
  late_count: number
  absent_count: number
  total_records: number
}

/**
 * Per-student attendance counts. `GET /attendance/summary/?section=`.
 *
 * A **bare array**, not the paginated envelope. `summary` is a view-level
 * action wired at `/attendance/summary/`, so `section` is a query parameter.
 */
export function useAdminAttendanceSummary(sectionId?: string | null) {
  return useQuery<AttendanceSummaryRow[], Error>({
    queryKey: ["admin", "attendance-summary", sectionId ?? ""],
    queryFn: async () => {
      const { data } = await apiClient.get<AttendanceSummaryRow[]>(
        `/attendance/summary/${sectionId ? `?section=${sectionId}` : ""}`
      )
      return data
    },
  })
}

/* ========================================================================== */
/* §4 Analytics — aggregated only                                             */
/* ========================================================================== */

export interface SchoolWideMetrics {
  total_students: number
  overall_grade_average: number | null
  grade_levels: number
}

export interface RiskDistribution {
  low: number
  moderate: number
  high: number
  insufficient_data: number
}

/** One day in the admin dashboard's 30-day alert trend. */
export interface AlertTrendPoint {
  date: string
  count: number
}

export interface RiskDistributionSummary {
  distribution: RiskDistribution
  total_with_scores: number
  active_alerts: number
  alert_trend: AlertTrendPoint[]
}

export interface GradeLevelComparison {
  grade_level_id: string
  grade_level_name: string
  average: number | null
  grade_count: number
}

export interface SectionPerformance {
  section_id: string
  section_name: string
  grade_level: string
  total_students: number
  grade_average: number | null
  total_grades: number
}

/** `{status, data}` envelope. `GET /analytics/school-wide/`. */
export function useSchoolWideMetrics() {
  const { termId } = useTermFilter()
  return useQuery<SchoolWideMetrics, Error>({
    queryKey: ["analytics", "school-wide", termId ?? ""],
    queryFn: async () => {
      const { data } = await apiClient.get<{
        status: string
        data: SchoolWideMetrics
      }>(termQuery("/analytics/school-wide/", termId))
      return data.data
    },
  })
}

/**
 * `{status, data: {distribution, total_with_scores}}`.
 * `GET /analytics/risk-distribution/`.
 *
 * `RiskScore` has no API surface, so this reports zero unless the risk engine
 * has been run out of band. The screen renders that honestly rather than
 * implying a modelled risk picture that does not exist.
 */
export function useRiskDistribution() {
  const { termId } = useTermFilter()
  return useQuery<RiskDistributionSummary, Error>({
    queryKey: ["analytics", "risk-distribution", termId ?? ""],
    queryFn: async () => {
      const { data } = await apiClient.get<{
        status: string
        data: RiskDistributionSummary
      }>(termQuery("/analytics/risk-distribution/", termId))
      return data.data
    },
  })
}

/**
 * One average per grade level. `GET /analytics/grade-levels/comparison/`.
 *
 * `{status, data: {grade_levels: [...]}}` — note the data object wraps the
 * array, unlike `school-wide` whose data *is* the object.
 */
export function useGradeLevelComparison(months?: number | null) {
  /*
   * Deliberately not scoped to the header's term. The analytics page compares
   * grade levels across every term, and omitting `term_id` is what makes the
   * server read Term 1 to Term 3 instead of only the active term.
   */
  return useQuery<GradeLevelComparison[], Error>({
    queryKey: ["analytics", "grade-level-comparison", months ?? "all"],
    queryFn: async () => {
      const { data } = await apiClient.get<{
        status: string
        data: { grade_levels: GradeLevelComparison[] }
      }>(analyticsQuery("/analytics/grade-levels/comparison/", null, months))
      return data.data.grade_levels
    },
  })
}

/* ========================================================================== */
/* 9b PH11.10 trends — real per-period and per-day series                       */
/* ========================================================================== */

/**
 * A grading period's identity, term and year, for ordering a trend axis.
 *
 * Keyed by id rather than name: two school years both have a "1st Quarter", and
 * the name alone cannot tell them apart.
 */
export interface GradingPeriodTrendRef {
  period_id: string
  period: string
  order: number
  end_date?: string | null
  term?: string | null
  academic_year?: string | null
}

/**
 * One grading period's average for one student.
 *
 * `GET /analytics/students/{id}/academic-trend/` is what the existing metrics
 * endpoint cannot provide: `latest_period_average` there is the *overall*
 * average restated, not a per-period figure, so it cannot form a series.
 *
 * `average` is `number | null`. Null means the period has recorded grades but no
 * score on any of them, which is a gap in the record rather than a zero.
 */
export interface AcademicTrendPeriod extends GradingPeriodTrendRef {
  average: number | null
  grade_count: number
}

export interface AcademicTrend {
  student_id: string
  has_data: boolean
  periods: AcademicTrendPeriod[]
}

/** Per-day attendance counts for one student, ascending by date. */
export interface AttendanceTrendDay {
  date: string
  present: number
  late: number
  absent: number
  total: number
}

export interface AttendanceTrend {
  student_id?: string
  has_data?: boolean
  days: AttendanceTrendDay[]
}

/**
 * The first day of the calendar month `months` back, matching the server's
 * `months_ago` window. The attendance endpoint takes a date range rather than
 * a month count, so the cutoff is sent as `date_from`.
 */
function monthsAgoDate(months: number): string {
  const now = new Date()
  const index = now.getFullYear() * 12 + now.getMonth() - months
  const year = Math.floor(index / 12)
  const month = (index % 12) + 1
  return `${year}-${String(month).padStart(2, "0")}-01`
}

/**
 * One student's per-period averages across every term. Staff, the student,
 * their linked parent, or an authorised counselor.
 *
 * `months` keeps only grading periods that ended inside the window. The term
 * filter is deliberately omitted so the chart spans Term 1 to Term 3, matching
 * the school-wide trend charts.
 */
export function useStudentAcademicTrend(
  studentId: string | null,
  months?: number | null
) {
  return useQuery<AcademicTrend, Error>({
    queryKey: [
      "analytics",
      "student-academic-trend",
      studentId,
      months ?? "all",
    ],
    enabled: Boolean(studentId),
    queryFn: async () => {
      const { data } = await apiClient.get<{
        status: string
        data: AcademicTrend
      }>(
        analyticsQuery(
          `/analytics/students/${studentId ?? ""}/academic-trend/`,
          null,
          months
        )
      )
      return data.data
    },
  })
}

/**
 * One student's per-day attendance across every term.
 *
 * `months` becomes an inclusive `date_from` bound, which is the date-range form
 * this endpoint already supports. The term filter is omitted so the chart spans
 * Term 1 to Term 3.
 */
export function useStudentAttendanceTrend(
  studentId: string | null,
  months?: number | null
) {
  return useQuery<AttendanceTrend, Error>({
    queryKey: [
      "analytics",
      "student-attendance-trend",
      studentId,
      months ?? "all",
    ],
    enabled: Boolean(studentId),
    queryFn: async () => {
      const params = new URLSearchParams()
      if (months) params.set("date_from", monthsAgoDate(months))
      const query = params.toString()
      const { data } = await apiClient.get<{
        status: string
        data: AttendanceTrend
      }>(
        `/analytics/students/${studentId ?? ""}/attendance-trend/${
          query ? `?${query}` : ""
        }`
      )
      return data.data
    },
  })
}

/**
 * Per-period averages across the school. Staff or administrator.
 *
 * Reads every term on purpose: a 6/12/24-month trend has to span Term 1 to Term 3
 * and earlier school years. The month window is the only narrowing the reader
 * asks for here.
 */
export function useSchoolWideAcademicTrend(
  academicYearId?: string | null,
  months?: number | null
) {
  return useQuery<{ periods: AcademicTrendPeriod[] }, Error>({
    queryKey: [
      "analytics",
      "school-wide-academic-trend",
      academicYearId ?? "",
      months ?? "all",
    ],
    queryFn: async () => {
      const params = new URLSearchParams()
      if (academicYearId) params.set("academic_year", academicYearId)
      if (months) params.set("months", String(months))
      const query = params.toString()
      const { data } = await apiClient.get<{
        status: string
        data: { periods: AcademicTrendPeriod[] }
      }>(`/analytics/academic-trend/${query ? `?${query}` : ""}`)
      return data.data
    },
  })
}

/** One month inside a term's attendance breakdown. */
export interface AttendanceTermMonth {
  month: string
  label: string
  present: number
  late: number
  absent: number
  total: number
  attendance_rate: number | null
}

/** One term with its monthly attendance breakdown. Administrator only. */
export interface AttendanceTermSummary {
  term_id: string
  term_name: string
  academic_year: string
  is_active: boolean
  start_date: string | null
  end_date: string | null
  present: number
  late: number
  absent: number
  total: number
  attendance_rate: number | null
  months: AttendanceTermMonth[]
}

export interface AttendanceByTerm {
  terms: AttendanceTermSummary[]
}

/**
 * Every term with its monthly attendance detail.
 *
 * Unlike the per-day endpoint this is not pinned to the global term filter:
 * the explorer is the term picker, so it needs every term before the reader
 * chooses one.
 */
export function useSchoolWideAttendanceByTerm() {
  return useQuery<AttendanceByTerm, Error>({
    queryKey: ["analytics", "school-wide-attendance-by-term"],
    queryFn: async () => {
      const { data } = await apiClient.get<{
        status: string
        data: AttendanceByTerm
      }>("/analytics/attendance-by-term/")
      return data.data
    },
  })
}

/**
 * A projection of a monthly series. `GET /analytics/forecast/`.
 *
 * The predictive mode of the analytics dashboard. `estimate` is `null` and
 * `insufficient_data` is true when the series has too little monthly
 * coverage — the screen says "no estimate yet" rather than drawing a line
 * from noise.
 */
export interface ForecastResult {
  metric: ForecastMetric
  months: number
  unit: "percent" | "count"
  estimate: number | null
  insufficient_data: boolean
  trend: "up" | "down" | "flat" | "unknown"
  reason: string | null
  coverage: {
    points: number
    from: string | null
    to: string | null
  }
  series: { month: string; value: number }[]
}

export type ForecastMetric = "grade_average" | "attendance_rate" | "risk_alerts"

export function useForecast(metric: ForecastMetric, months: number) {
  return useQuery<ForecastResult, Error>({
    queryKey: ["analytics", "forecast", metric, months],
    queryFn: async () => {
      const { data } = await apiClient.get<{
        status: string
        data: ForecastResult
      }>(
        `/analytics/forecast/?metric=${metric}&months=${months}`
      )
      return data.data
    },
  })
}

/** One term-month's attendance count in the coverage report. */
export interface AttendanceCoverageMonth {
  month: string
  label: string
  count: number
}

export interface MissingAttendance {
  month: string
  section_id: string
  section_name: string
  grade_level: string
}

export interface TermCoverage {
  term_id: string
  term_name: string
  academic_year: string
  is_active: boolean
  start_date: string | null
  end_date: string | null
  grade_count: number
  finalized_grade_count: number
  attendance_count: number
  attendance_months: AttendanceCoverageMonth[]
  recorded_months: number
  low_data: boolean
  sections_total: number
  sections_with_attendance: number
  missing_attendance: MissingAttendance[]
}

export interface LatestImport {
  import_type: string
  label: string
  latest_at: string | null
  file_name: string | null
}

export interface DataCoverage {
  terms: TermCoverage[]
  latest_imports: LatestImport[]
}

/**
 * Read-only coverage report: grades and attendance per term/month, missing
 * section-months, and the latest completed import per dataset.
 */
export function useDataCoverage() {
  return useQuery<DataCoverage, Error>({
    queryKey: ["analytics", "data-coverage"],
    queryFn: async () => {
      const { data } = await apiClient.get<{
        status: string
        data: DataCoverage
      }>("/analytics/data-coverage/")
      return data.data
    },
  })
}

/**
 * Subject averages per grading period.
 * `GET /analytics/subjects/trends/`.
 *
 * `subject_trends` is keyed by grading-period id, and `periods` carries the
 * academic order plus term/year labels. Ids matter: two school years both have
 * a "1st Quarter", and keying by name merged them into one wrong average.
 */
export interface SubjectTrendData {
  trends: Record<string, Record<string, number>>
  periods: GradingPeriodTrendRef[]
}

export function useSubjectTrends(months?: number | null) {
  return useQuery<SubjectTrendData, Error>({
    queryKey: ["analytics", "subject-trends", months ?? "all"],
    queryFn: async () => {
      const { data } = await apiClient.get<{
        status: string
        data: {
          subject_trends: Record<string, Record<string, number>>
          periods: GradingPeriodTrendRef[]
        }
      }>(analyticsQuery("/analytics/subjects/trends/", null, months))
      return {
        trends: data.data.subject_trends,
        periods: data.data.periods ?? [],
      }
    },
  })
}

/** `{status, data}` for one section. `GET /analytics/sections/{id}/performance/`. */
export function useSectionPerformance(
  sectionId: string | null,
  months?: number | null
) {
  return useQuery<SectionPerformance, Error>({
    queryKey: [
      "analytics",
      "section-performance",
      sectionId,
      months ?? "all",
    ],
    enabled: Boolean(sectionId),
    queryFn: async () => {
      const { data } = await apiClient.get<{
        status: string
        data: SectionPerformance
      }>(
        analyticsQuery(
          `/analytics/sections/${sectionId ?? ""}/performance/`,
          null,
          months
        )
      )
      return data.data
    },
  })
}

/**
 * Add the selected term to a request path.
 *
 * Every aggregate below is scoped to one term; without this the dashboard
 * would silently mix two terms' numbers. A blank term means "whatever the
 * server considers current", which is the active term.
 */
function termQuery(path: string, termId: string | null): string {
  return termId ? `${path}?term_id=${termId}` : path
}

/**
 * Add the term scope and optional month window to an analytics request.
 *
 * A missing term means every term: the server then reports Term 1 to Term 3
 * and earlier school years instead of only the active one. A missing month
 * window means all recorded periods.
 */
function analyticsQuery(
  path: string,
  termId: string | null,
  months?: number | null
): string {
  const params = new URLSearchParams()
  if (termId) params.set("term_id", termId)
  if (months) params.set("months", String(months))
  const query = params.toString()
  return query ? `${path}?${query}` : path
}

/* ========================================================================== */
/* §5 Imports and exports                                                     */
/* ========================================================================== */

export type ImportJobStatus =
  "pending" | "processing" | "completed" | "failed" | "partial"

export const IMPORT_JOB_STATUS_LABELS: Record<ImportJobStatus, string> = {
  pending: "Pending",
  processing: "Processing",
  completed: "Completed",
  failed: "Failed",
  partial: "Partially completed",
}

export type ImportType =
  "grades" | "attendance" | "students" | "guidance_records"

export const IMPORT_TYPE_LABELS: Record<ImportType, string> = {
  grades: "Grades",
  attendance: "Attendance",
  students: "Students",
  guidance_records: "Guidance Records",
}

/**
 * Column guide for one import type. `GET /data-import/templates/{type}/`.
 *
 * The server owns the schema, so the header row the tester downloads is
 * built from the very list the importer validates — there is no second copy
 * of it in the client to drift. The response carries headers only: an
 * example row would have to contain an invented `student_id` or `score`,
 * which would either be written as a record that never happened or fail
 * validation and teach the wrong lesson.
 */
export interface ImportTemplate {
  import_type: ImportType
  label: string
  columns: Array<{ name: string; required: boolean; hint: string }>
  header: string[]
  /** Server-controlled columns the importer refuses to accept. */
  forbidden_columns: string[]
}

/** `GET /data-import/templates/{type}/`. Admin: every type. Faculty: the two they may upload. */
export function useImportTemplate(importType: ImportType | null) {
  return useQuery<ImportTemplate, Error>({
    queryKey: ["admin", "import-template", importType],
    enabled: Boolean(importType),
    staleTime: Infinity, // the schema changes only with a deploy
    queryFn: async () => {
      const { data } = await apiClient.get<ImportTemplate>(
        `/data-import/templates/${importType ?? ""}/`
      )
      return data
    },
  })
}

export interface ImportJobSummary {
  id: string
  uploaded_by: { id: string; name: string }
  file_name: string
  import_type: ImportType
  status: ImportJobStatus
  total_rows: number
  processed_rows: number
  error_rows: number
  /** The job-level reason. Row-level messages live in `records`. */
  error_log: Array<{ code: string; message: string }>
  created_at: string
  completed_at: string | null
  record_summary: { success: number; error: number; skipped: number }
}

export interface ImportJobDetail extends ImportJobSummary {
  file_type: string
  records: Array<{
    id: string
    row_number: number
    data: Record<string, unknown>
    status: "success" | "error" | "skipped"
    error_message: string
    mapped_to_model: string | null
    mapped_to_id: string | null
  }>
}

/** Import jobs. `GET /data-import/jobs/` (admin sees every job). */
export function useImportJobs() {
  return useQuery<ImportJobSummary[], Error>({
    queryKey: ["admin", "import-jobs"],
    queryFn: async () => {
      const { results } =
        await fetchAllPages<ImportJobSummary>("/data-import/jobs/")
      return results
    },
    // A file too large for the request finishes in a worker, so the list
    // refreshes itself while any job is still running.
    refetchInterval: (query) =>
      (query.state.data ?? []).some((job) => isImportJobLive(job.status))
        ? IMPORT_JOB_POLL_INTERVAL_MS
        : false,
  })
}

/** One job with its per-row results. `GET /data-import/jobs/{id}/`. */
export function useImportJob(jobId: string | null) {
  return useQuery<ImportJobDetail, Error>({
    queryKey: ["admin", "import-job", jobId],
    enabled: Boolean(jobId),
    queryFn: async () => {
      const { data } = await apiClient.get<ImportJobDetail>(
        `/data-import/jobs/${jobId ?? ""}/`
      )
      return data
    },
    refetchInterval: (query) =>
      query.state.data && isImportJobLive(query.state.data.status)
        ? IMPORT_JOB_POLL_INTERVAL_MS
        : false,
  })
}

/**
 * Upload a CSV or XLSX to import.
 *
 * The server detects the real type from the file's magic bytes, not the
 * extension. A file small enough to finish inside the request resolves with a
 * terminal job; a larger one resolves with `pending`/`processing` and is
 * finished by a worker afterwards, which is why the job queries poll. There is
 * no separate "run" call either way.
 *
 * `sheet` optionally names the XLSX worksheet to import (its title, or its
 * 1-based position among the visible sheets). Without it a workbook must hold
 * exactly one visible worksheet.
 */
export function useCreateImportJob() {
  const queryClient = useQueryClient()
  const { termId } = useTermFilter()
  return useMutation<
    ImportJobDetail,
    Error,
    { file: File; importType?: ImportType; sheet?: string }
  >({
    mutationFn: async ({ file, importType, sheet }) => {
      const body = new FormData()
      body.append("file", file)
      if (importType) body.append("import_type", importType)
      if (sheet?.trim()) body.append("sheet", sheet.trim())
      // The import is tagged with the selected term, so the rows land in the
      // term the administrator is looking at rather than the active one.
      if (termId) body.append("term_id", termId)
      const { data } = await apiClient.post<ImportJobDetail>(
        "/data-import/jobs/",
        body,
        { headers: { "Content-Type": "multipart/form-data" } }
      )
      return data
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin", "import-jobs"] })
    },
  })
}

/* Controlled export downloads live in `@/lib/export` — the same endpoint is
 * driven by the admin data page and the faculty import page. Re-exported
 * here so existing admin imports keep working. */
export {
  downloadExport,
  filenameFromDisposition,
  type ExportKind,
  type ExportSchema,
} from "@/lib/export"

/* ========================================================================== */
/* §6 Audit log — read-only                                                   */
/* ========================================================================== */

export interface AuditLogEntry {
  id: string
  timestamp: string
  /** Minimal actor identity, or null for a system event. */
  user: { id: string; name: string } | null
  action: string
  model_name: string
  object_id: string | null
  object_repr: string
  /** The PH10.2/PH10.3-safe diff, returned exactly as stored. */
  changes: Record<string, unknown> | null
  ip_address: string | null
  user_agent: string | null
}

export interface AuditLogFilters {
  action?: string
  modelName?: string
  user?: string
  objectId?: string
  search?: string
  startTime?: string
  endTime?: string
}

export const AUDIT_ACTIONS: readonly string[] = [
  "create",
  "update",
  "delete",
  "login",
  "logout",
  "import",
  "export",
  "access",
]

/**
 * The audit trail. `GET /audit/logs/` — administrator-only, read-only.
 *
 * All filters map to the bounded query parameters the viewset implements.
 * `search` covers `model_name` and `object_repr` only; the view deliberately
 * does not search inside `changes`.
 */
export function useAuditLogs(filters: AuditLogFilters = {}) {
  return useQuery<AuditLogEntry[], Error>({
    queryKey: [
      "admin",
      "audit-logs",
      filters.action ?? "",
      filters.modelName ?? "",
      filters.user ?? "",
      filters.objectId ?? "",
      filters.search ?? "",
      filters.startTime ?? "",
      filters.endTime ?? "",
    ],
    queryFn: async () => {
      const params = new URLSearchParams()
      if (filters.action) params.set("action", filters.action)
      if (filters.modelName) params.set("model_name", filters.modelName)
      if (filters.user) params.set("user", filters.user)
      if (filters.objectId) params.set("object_id", filters.objectId)
      if (filters.search) params.set("search", filters.search)
      if (filters.startTime) params.set("start_time", filters.startTime)
      if (filters.endTime) params.set("end_time", filters.endTime)
      const qs = params.toString()
      const { results } = await fetchAllPages<AuditLogEntry>(
        `/audit/logs/${qs ? `?${qs}` : ""}`
      )
      return results
    },
  })
}

/* ========================================================================== */
/* §7 CMS — read-through proxy, no authoring                                  */
/* ========================================================================== */

export interface CmsAnnouncement {
  document_id: string
  title: string
  content: string
  announcement_type: "news" | "event" | "alert" | "academic"
  priority: "normal" | "high" | "urgent"
  target_roles: string[]
  target_sections: string[]
  published_at: string
  expires_at: string | null
  cover_image: string | null
}

export interface CmsResource {
  document_id: string
  title: string
  description?: string | null
  resource_type: "document" | "link" | "video" | "other"
  file_or_url?: string | null
  target_audience: string[]
  is_active: boolean
}

export const ANNOUNCEMENT_TYPE_LABELS: Record<
  CmsAnnouncement["announcement_type"],
  string
> = {
  news: "News",
  event: "Event",
  alert: "Alert",
  academic: "Academic",
}

export const ANNOUNCEMENT_PRIORITY_LABELS: Record<
  CmsAnnouncement["priority"],
  string
> = {
  normal: "Normal",
  high: "High priority",
  urgent: "Urgent",
}

export const RESOURCE_TYPE_LABELS: Record<
  CmsResource["resource_type"],
  string
> = {
  document: "Document",
  link: "Link",
  video: "Video",
  other: "Other",
}

/**
 * Announcements visible to this caller. `GET /cms/announcements/`.
 *
 * `retry: false` overrides the client default of one retry. Each attempt is
 * a round trip to Strapi, and a dead content service refuses the connection
 * slowly (seconds), so the default doubles the wait before the reader is
 * told the content service is unavailable. Refetching is the honest retry
 * here: the page offers the failure, and a second click is a deliberate
 * retry rather than an automatic silent one.
 */
/** Announcements visible to this caller. `GET /cms/announcements/`. */
export function useCmsAnnouncements() {
  return useQuery<CmsAnnouncement[], Error>({
    queryKey: ["admin", "cms-announcements"],
    queryFn: async ({ signal }) => {
      const { results } = await fetchAllPages<CmsAnnouncement>(
        "/cms/announcements/",
        { signal }
      )
      return results
    },
    retry: false,
  })
}

export function useCmsResources() {
  return useQuery<CmsResource[], Error>({
    queryKey: ["admin", "cms-resources"],
    queryFn: async ({ signal }) => {
      const { results } = await fetchAllPages<CmsResource>("/cms/resources/", {
        signal,
      })
      return results
    },
    retry: false,
  })
}

/** Admin write payload for an announcement (Django validates before Strapi). */
export interface CmsAnnouncementInput {
  title: string
  content: string
  announcement_type: CmsAnnouncement["announcement_type"]
  priority: CmsAnnouncement["priority"]
  target_roles: string[]
  expires_at?: string | null
}

export interface CmsResourceInput {
  title: string
  description?: string | null
  resource_type: CmsResource["resource_type"]
  url?: string | null
  target_audience: string[]
  is_active: boolean
}

function invalidateCmsQueries(queryClient: ReturnType<typeof useQueryClient>) {
  void queryClient.invalidateQueries({
    queryKey: ["admin", "cms-announcements"],
  })
  void queryClient.invalidateQueries({ queryKey: ["admin", "cms-resources"] })
  void queryClient.invalidateQueries({ queryKey: ["cms"] })
}

/**
 * A CMS write may wait out a cold start: the content service sleeps when the
 * deployment is quiet, and the server holds the request until Strapi has
 * woken rather than failing the save (backend `STRAPI_WRITE_TIMEOUT_SECONDS`).
 * The default 30s client budget would cut that wait short.
 */
const CMS_WRITE_TIMEOUT_MS = 75_000

/**
 * Create (`POST .../manage/`) or update (`PATCH .../manage/{id}/`) an
 * announcement. Admin-only on the server; the proxy publishes the entry.
 */
export function useSaveCmsAnnouncement() {
  const queryClient = useQueryClient()
  return useMutation<
    CmsAnnouncement,
    Error,
    { documentId?: string; payload: CmsAnnouncementInput }
  >({
    mutationFn: async ({ documentId, payload }) => {
      const path = documentId
        ? `/cms/announcements/manage/${encodeURIComponent(documentId)}/`
        : "/cms/announcements/manage/"
      const config = { timeout: CMS_WRITE_TIMEOUT_MS }
      const { data } = documentId
        ? await apiClient.patch<CmsAnnouncement>(path, payload, config)
        : await apiClient.post<CmsAnnouncement>(path, payload, config)
      return data
    },
    onSuccess: () => invalidateCmsQueries(queryClient),
  })
}

export function useDeleteCmsAnnouncement() {
  const queryClient = useQueryClient()
  return useMutation<void, Error, string>({
    mutationFn: async (documentId) => {
      await apiClient.delete(
        `/cms/announcements/manage/${encodeURIComponent(documentId)}/`,
        { timeout: CMS_WRITE_TIMEOUT_MS }
      )
    },
    onSuccess: () => invalidateCmsQueries(queryClient),
  })
}

export function useSaveCmsResource() {
  const queryClient = useQueryClient()
  return useMutation<
    CmsResource,
    Error,
    { documentId?: string; payload: CmsResourceInput }
  >({
    mutationFn: async ({ documentId, payload }) => {
      const path = documentId
        ? `/cms/resources/manage/${encodeURIComponent(documentId)}/`
        : "/cms/resources/manage/"
      const config = { timeout: CMS_WRITE_TIMEOUT_MS }
      const { data } = documentId
        ? await apiClient.patch<CmsResource>(path, payload, config)
        : await apiClient.post<CmsResource>(path, payload, config)
      return data
    },
    onSuccess: () => invalidateCmsQueries(queryClient),
  })
}

export function useDeleteCmsResource() {
  const queryClient = useQueryClient()
  return useMutation<void, Error, string>({
    mutationFn: async (documentId) => {
      await apiClient.delete(
        `/cms/resources/manage/${encodeURIComponent(documentId)}/`,
        { timeout: CMS_WRITE_TIMEOUT_MS }
      )
    },
    onSuccess: () => invalidateCmsQueries(queryClient),
  })
}

/**
 * The CMS proxy route for a Strapi-hosted resource file.
 *
 * `GET /cms/resources/{document_id}/file/` is SEC-007: it proxies the file
 * through AEGIS with the caller's own access rules rather than exposing the
 * Strapi URL. It is *not* browsable as a link target — see
 * `downloadCmsResource`.
 */
export function cmsResourceFilePath(documentId: string): string {
  return `/cms/resources/${encodeURIComponent(documentId)}/file/`
}

/**
 * Download a CMS resource file with the caller's credentials.
 *
 * PH11.10. This was previously a plain `<a href>` pointing at the proxy, which
 * returned 401: authentication in this app is a bearer token injected by the
 * axios request interceptor, and a native anchor sends no such header. The
 * correct pattern already existed for exports (`downloadExport`), so this
 * mirrors it — request through `apiClient` so the token and the 401 refresh
 * path apply, then hand the bytes to the browser as an object URL.
 *
 * Rejects with the normalized API error so the caller can show it; a failed
 * download never becomes a silent success.
 */
export async function downloadCmsResource(documentId: string): Promise<void> {
  const response = await apiClient.get(cmsResourceFilePath(documentId), {
    responseType: "blob",
  })

  const filename =
    filenameFromDisposition(response.headers["content-disposition"]) ??
    "aegis-resource"
  const blobUrl = URL.createObjectURL(response.data as Blob)
  try {
    const anchor = document.createElement("a")
    anchor.href = blobUrl
    anchor.download = filename
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
  } finally {
    URL.revokeObjectURL(blobUrl)
  }
}

/* -------------------------------------------------------------------------- */
/* FR-034 / TC-ADM-11: system-wide settings                                    */
/* -------------------------------------------------------------------------- */

/**
 * One system setting as `GET /cms/settings/` returns it.
 *
 * `value_type`, `default` and `description` are the registry's, not the admin's
 * - they exist so the page can say what a control does and what it will fall
 * back to, without a second request or model code.
 */
export interface SystemSetting {
  key: string
  value: string
  description: string | null
  value_type: "int" | "text"
  default: number | string | null
  updated_at: string
  updated_by_email: string | null
}

/** `GET /cms/settings/`. Admin only; other roles get a 403, not a filtered list. */
export function useSystemSettings() {
  return useQuery<SystemSetting[], Error>({
    queryKey: ["admin", "system-settings"],
    queryFn: async ({ signal }) => {
      const { results } = await fetchAllPages<SystemSetting>("/cms/settings/", {
        signal,
      })
      return results
    },
    retry: false,
  })
}

/**
 * `PATCH /cms/settings/<key>/` — updates the setting's `value`.
 *
 * The backend accepts only `value`; sending anything else is not an error, it
 * is silently ignored. A rejected value surfaces as a validation error naming
 * the field, which is the whole reason the type is in the payload: the page
 * can say "must be an integer" before the administrator submits, and the
 * server says it again if they somehow submit anyway.
 */
export function useUpdateSystemSetting() {
  const queryClient = useQueryClient()
  return useMutation<unknown, Error, { key: string; value: string }>({
    mutationFn: async ({ key, value }) => {
      const { data } = await apiClient.patch(
        `/cms/settings/${encodeURIComponent(key)}/`,
        { value }
      )
      return data
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["admin", "system-settings"],
      })
    },
  })
}

/** A parent invitation, as the administrator sees it. */
export interface AdminParentInvitation {
  id: string
  full_name: string
  email: string
  relationship: string
  status:
    "pending" | "approved" | "accepted" | "rejected" | "expired" | "revoked"
  student_name: string | null
  student_code: string | null
  nominated_by_name: string | null
  created_at: string
  reviewed_at: string | null
  review_note: string
}

/** The parent-nomination queue. Administrator-only. */
export function useAdminParentInvitations(
  status: "pending" | "all" = "pending"
) {
  return useQuery<AdminParentInvitation[], Error>({
    queryKey: ["admin", "parent-invitations", status],
    queryFn: async () => {
      const { results } = await fetchAllPages<AdminParentInvitation>(
        `/accounts/admin/parent-invitations/?status=${status}`
      )
      return results
    },
  })
}

/** Approve a nomination: the school issues the invitation link. */
export function useApproveParentInvitation() {
  const queryClient = useQueryClient()
  return useMutation<void, Error, { id: string }>({
    mutationFn: async ({ id }) => {
      await apiClient.post(
        `/accounts/admin/parent-invitations/${id}/approve/`,
        {}
      )
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["admin", "parent-invitations"],
      })
    },
  })
}

/** Close a nomination without issuing anything. */
export function useRejectParentInvitation() {
  const queryClient = useQueryClient()
  return useMutation<void, Error, { id: string; note?: string }>({
    mutationFn: async ({ id, note }) => {
      await apiClient.post(`/accounts/admin/parent-invitations/${id}/reject/`, {
        note: note ?? "",
      })
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["admin", "parent-invitations"],
      })
    },
  })
}

/* ========================================================================== */
/* §8 Closed registration: role access codes and bulk onboarding              */
/* ========================================================================== */

/**
 * A school-issued activation code.
 *
 * AEGIS has no public registration. This code is the only self-service way to
 * create an account, and it carries the role, the module and the school's own
 * number for the person (the student's LRN, or an employee ID): the applicant
 * cannot choose any of them. `GET/POST /admin/role-access-codes/`,
 * administrator-only.
 */
export interface RoleAccessCode {
  id: string
  code: string
  assigned_role: UserRole
  assigned_module: string
  /** The student's LRN, or the employee ID. Empty for parent/admin codes. */
  member_number: string
  max_uses: number
  used_count: number
  expires_at: string | null
  is_active: boolean
  /** Server-computed: active, unexpired and not used up. */
  is_usable: boolean
  uses_left: number
  created_at: string
}

export function useRoleAccessCodes() {
  return useQuery<RoleAccessCode[], Error>({
    queryKey: ["admin", "role-access-codes"],
    queryFn: async () => {
      const { results } = await fetchAllPages<RoleAccessCode>(
        "/admin/role-access-codes/"
      )
      return results
    },
  })
}

/** Issue a code. Leave `code` blank and the server generates one. */
export function useCreateRoleAccessCode() {
  const queryClient = useQueryClient()
  return useMutation<
    RoleAccessCode,
    Error,
    {
      code?: string
      assigned_role: UserRole
      assigned_module?: string
      member_number?: string
      max_uses: number
      expires_at?: string | null
    }
  >({
    mutationFn: async (payload) => {
      const { data } = await apiClient.post<RoleAccessCode>(
        "/admin/role-access-codes/",
        payload
      )
      return data
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["admin", "role-access-codes"],
      })
    },
  })
}

/** Revoke a code. Usage history survives; the code simply stops working. */
export function useRevokeRoleAccessCode() {
  const queryClient = useQueryClient()
  return useMutation<void, Error, { id: string }>({
    mutationFn: async ({ id }) => {
      await apiClient.post(`/admin/role-access-codes/${id}/revoke/`, {})
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["admin", "role-access-codes"],
      })
    },
  })
}

/**
 * Bulk onboarding for a term's imported students.
 *
 * A student import creates an account per row with a password nobody knows, so
 * an imported student cannot sign in until they set their own. Sending the
 * set-password link one student at a time does not scale to a class, so these
 * two calls act on the whole cohort of not-yet-onboarded students:
 *
 * - mail every one of them the one-time set-password link, or
 * - mint one activation code per student, carrying their LRN, to hand out.
 *
 * `POST /admin/student-invites/email/` and `POST /admin/student-invites/codes/`,
 * administrator-only.
 */
export interface BulkInviteSummary {
  detail: string
  sent: number
  failed: number
  /** Students still waiting for a later batch (the server mails 50 at a time). */
  remaining: number
}

export function useBulkEmailSetPasswordLinks() {
  return useMutation<BulkInviteSummary, Error, { term_id?: string }>({
    mutationFn: async (payload) => {
      const { data } = await apiClient.post<BulkInviteSummary>(
        "/admin/student-invites/email/",
        payload
      )
      return data
    },
  })
}

/**
 * Download one activation code per not-yet-onboarded student, as a file.
 *
 * The codes are minted (or reused) server-side and returned as the download,
 * so this is a POST whose response is a file rather than a resource. An empty
 * cohort answers 400 with a message, which the shared blob-error hydration
 * turns back into a readable detail.
 */
export async function downloadBulkStudentCodes(
  format: "csv" | "xlsx" | "pdf",
  termId?: string
): Promise<void> {
  const response = await apiClient.post(
    "/admin/student-invites/codes/",
    termId ? { term_id: termId } : {},
    { params: { file_format: format }, responseType: "blob" }
  )

  const filename =
    filenameFromDisposition(response.headers["content-disposition"]) ??
    `aegis-student-codes.${format}`
  const blobUrl = URL.createObjectURL(response.data as Blob)
  try {
    const anchor = document.createElement("a")
    anchor.href = blobUrl
    anchor.download = filename
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
  } finally {
    URL.revokeObjectURL(blobUrl)
  }
}
