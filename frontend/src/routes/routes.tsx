import { lazy, Suspense, type ComponentType, type ReactElement } from "react"
import { Navigate, type RouteObject } from "react-router-dom"

import { AppShell } from "@/components/layout/AppShell"
import { TermFilterProvider } from "@/features/terms/TermFilter"
import { LoadingScreen } from "@/components/layout/LoadingScreen"
import { ProtectedRoute } from "@/features/auth/ProtectedRoute"
import { RequireRole } from "@/features/auth/RequireRole"
import { NotFoundPage } from "@/routes/pages/NotFoundPage"
import {
  RoleDashboardRedirect,
  RoleLandingPage,
} from "@/routes/pages/RoleLandingPage"

/**
 * Lazily load a named page export.
 *
 * The public pages are split too, into their own chunks. Their stylesheets are
 * a third of the entry CSS, and a signed-in user who follows a bookmarked
 * `/app/...` URL never renders them — the stylesheet now arrives with the page
 * that needs it. The first paint of `/` fetches its chunk instead of having
 * every byte in the entry file.
 *
 * Everything behind `/app` is split per route, because the five role
 * surfaces and their chart libraries were a single 1.5 MB entry chunk that a
 * parent on a phone downloaded in full before seeing their own dashboard.
 * `Suspense` in `AppShell` shows the content skeleton while a chunk arrives.
 *
 * The second type parameter makes the export name compiler-checked: passing a
 * name the module does not export is a type error, not a blank route.
 */
function lazyPage<T extends Record<string, ComponentType>, K extends keyof T>(
  loader: () => Promise<T>,
  name: K
) {
  return lazy(async () => ({ default: (await loader())[name] }))
}

/**
 * Public page element with its own boundary.
 *
 * The fallback is the full-screen skeleton rather than the shell's content
 * skeleton: no shell is mounted on a public route, so a content-area skeleton
 * would float over an empty page.
 */
function publicRoute(Page: ComponentType): ReactElement {
  return (
    <Suspense fallback={<LoadingScreen />}>
      <Page />
    </Suspense>
  )
}

const LandingPage = lazyPage(
  () => import("@/routes/pages/LandingPage"),
  "LandingPage"
)
const LoginPage = lazyPage(
  () => import("@/routes/pages/LoginPage"),
  "LoginPage"
)
const SchoolPage = lazyPage(
  () => import("@/routes/pages/SchoolPage"),
  "SchoolPage"
)
const PrivacyPolicyPage = lazyPage(
  () => import("@/routes/pages/PrivacyPolicyPage"),
  "PrivacyPolicyPage"
)
const TermsOfUsePage = lazyPage(
  () => import("@/routes/pages/TermsOfUsePage"),
  "TermsOfUsePage"
)
const CookiePolicyPage = lazyPage(
  () => import("@/routes/pages/CookiePolicyPage"),
  "CookiePolicyPage"
)
const ChangePasswordPage = lazyPage(
  () => import("@/routes/pages/ChangePasswordPage"),
  "ChangePasswordPage"
)
const ForgotPasswordPage = lazyPage(
  () => import("@/routes/pages/ForgotPasswordPage"),
  "ForgotPasswordPage"
)
const ResetPasswordPage = lazyPage(
  () => import("@/routes/pages/ResetPasswordPage"),
  "ResetPasswordPage"
)
const SetPasswordPage = lazyPage(
  () => import("@/routes/pages/ResetPasswordPage"),
  "SetPasswordPage"
)
const AcceptInvitationPage = lazyPage(
  () => import("@/routes/pages/AcceptInvitationPage"),
  "AcceptInvitationPage"
)
const ActivateAccountPage = lazyPage(
  () => import("@/routes/pages/ActivateAccountPage"),
  "ActivateAccountPage"
)

const AcademicsPage = lazyPage(
  () => import("@/features/academics/AcademicsPage"),
  "AcademicsPage"
)
const AttendancePage = lazyPage(
  () => import("@/features/attendance/AttendancePage"),
  "AttendancePage"
)
const AssessmentsPage = lazyPage(
  () => import("@/features/guidance/AssessmentsPage"),
  "AssessmentsPage"
)
const ConsultationsPage = lazyPage(
  () => import("@/features/guidance/ConsultationsPage"),
  "ConsultationsPage"
)
const InterventionStrategiesPage = lazyPage(
  () => import("@/features/guidance/InterventionStrategiesPage"),
  "InterventionStrategiesPage"
)
const InterventionsPage = lazyPage(
  () => import("@/features/guidance/InterventionsPage"),
  "InterventionsPage"
)
const RiskAlertsPage = lazyPage(
  () => import("@/features/guidance/RiskAlertsPage"),
  "RiskAlertsPage"
)
const StudentProfilePage = lazyPage(
  () => import("@/features/guidance/StudentProfilePage"),
  "StudentProfilePage"
)
const StudentsPage = lazyPage(
  () => import("@/features/guidance/StudentsPage"),
  "StudentsPage"
)
const NotificationsPage = lazyPage(
  () => import("@/features/notifications/NotificationsPage"),
  "NotificationsPage"
)
const ReportsPage = lazyPage(
  () => import("@/features/reports/ReportsPage"),
  "ReportsPage"
)
const AccountSettingsPage = lazyPage(
  () => import("@/features/settings/AccountSettingsPage"),
  "AccountSettingsPage"
)
const StudentAssessmentsPage = lazyPage(
  () => import("@/features/student/StudentAssessmentsPage"),
  "StudentAssessmentsPage"
)
const StudentDashboard = lazyPage(
  () => import("@/features/student/StudentDashboard"),
  "StudentDashboard"
)
const StudentSchedulePage = lazyPage(
  () => import("@/features/student/StudentSchedulePage"),
  "StudentSchedulePage"
)
const StudentSupportPage = lazyPage(
  () => import("@/features/student/StudentSupportPage"),
  "StudentSupportPage"
)
const AnnouncementsPage = lazyPage(
  () => import("@/features/cms/AnnouncementsPage"),
  "AnnouncementsPage"
)
const ParentDashboard = lazyPage(
  () => import("@/features/parent/ParentDashboard"),
  "ParentDashboard"
)
const ParentAcademicsPage = lazyPage(
  () => import("@/features/parent/ParentAcademicsPage"),
  "ParentAcademicsPage"
)
const ParentAssessmentsPage = lazyPage(
  () => import("@/features/parent/ParentAssessmentsPage"),
  "ParentAssessmentsPage"
)
const ParentSupportRoute = lazyPage(
  () => import("@/features/parent/ParentSupportRoute"),
  "ParentSupportRoute"
)
const FacultyAdvisoryPage = lazyPage(
  () => import("@/features/faculty/FacultyAdvisoryPage"),
  "FacultyAdvisoryPage"
)
const FacultyAssessmentsPage = lazyPage(
  () => import("@/features/faculty/FacultyAssessmentsPage"),
  "FacultyAssessmentsPage"
)
const FacultyDashboard = lazyPage(
  () => import("@/features/faculty/FacultyDashboard"),
  "FacultyDashboard"
)
const FacultyImportPage = lazyPage(
  () => import("@/features/faculty/FacultyImportPage"),
  "FacultyImportPage"
)
const GuidanceDashboard = lazyPage(
  () => import("@/features/guidance/GuidanceDashboard"),
  "GuidanceDashboard"
)
const AdminDashboard = lazyPage(
  () => import("@/features/admin/AdminDashboard"),
  "AdminDashboard"
)
const AdminAcademicsPage = lazyPage(
  () => import("@/features/admin/AdminAcademicsPage"),
  "AdminAcademicsPage"
)
const AdminAnalyticsPage = lazyPage(
  () => import("@/features/admin/AdminAnalyticsPage"),
  "AdminAnalyticsPage"
)
const AdminAttendancePage = lazyPage(
  () => import("@/features/admin/AdminAttendancePage"),
  "AdminAttendancePage"
)
const AdminAuditPage = lazyPage(
  () => import("@/features/admin/AdminAuditPage"),
  "AdminAuditPage"
)
const AdminCmsPage = lazyPage(
  () => import("@/features/admin/AdminCmsPage"),
  "AdminCmsPage"
)
const AdminDataPage = lazyPage(
  () => import("@/features/admin/AdminDataPage"),
  "AdminDataPage"
)
const AdminGradesPage = lazyPage(
  () => import("@/features/admin/AdminGradesPage"),
  "AdminGradesPage"
)
const AdminUsersPage = lazyPage(
  () => import("@/features/admin/AdminUsersPage"),
  "AdminUsersPage"
)
const AdminTermsPage = lazyPage(
  () => import("@/features/admin/AdminTermsPage"),
  "AdminTermsPage"
)
const AdminAccessCodesPage = lazyPage(
  () => import("@/features/admin/AdminAccessCodesPage"),
  "AdminAccessCodesPage"
)
const AdminSettingsPage = lazyPage(
  () => import("@/features/admin/AdminSettingsPage"),
  "AdminSettingsPage"
)
const AdminChatbotPage = lazyPage(
  () => import("@/features/admin/AdminChatbotPage"),
  "AdminChatbotPage"
)
const ChatFlagsPage = lazyPage(
  () => import("@/features/guidance/ChatFlagsPage"),
  "ChatFlagsPage"
)
const FacultyChatFlagsPage = lazyPage(
  () => import("@/features/faculty/FacultyChatFlagsPage"),
  "FacultyChatFlagsPage"
)

export const appRoutes: RouteObject[] = [
  { path: "/", element: publicRoute(LandingPage) },
  { path: "/login", element: publicRoute(LoginPage) },
  // Public "Read more" destination from the landing page (school background).
  { path: "/school", element: publicRoute(SchoolPage) },
  /*
   * Public legal pages. Reachable signed out, and linked from the public footer
   * and from the sign-in card. None of them reads an API, so none can fail and
   * none needs an error state.
   */
  { path: "/privacy", element: publicRoute(PrivacyPolicyPage) },
  { path: "/terms", element: publicRoute(TermsOfUsePage) },
  { path: "/cookies", element: publicRoute(CookiePolicyPage) },
  { path: "/change-password", element: publicRoute(ChangePasswordPage) },
  // Password recovery. Both are public: the reset link in the email is the
  // credential, so neither needs a session.
  { path: "/forgot-password", element: publicRoute(ForgotPasswordPage) },
  { path: "/reset-password", element: publicRoute(ResetPasswordPage) },
  // The link a newly provisioned account follows. Same redemption, different
  // wording: no administrator chooses a colleague's password.
  { path: "/set-password", element: publicRoute(SetPasswordPage) },
  // Parent invitation. The school issued the link, so the account and the
  // child it opens are both decided by the invitation.
  { path: "/accept-invitation", element: publicRoute(AcceptInvitationPage) },
  // The path the invitation email names. Same page as the legacy alias above.
  { path: "/parent/accept-invite", element: publicRoute(AcceptInvitationPage) },
  // Closed registration: a school-issued access code is the only self-service
  // way in. There is no public "sign up" form anywhere in the app.
  { path: "/activate", element: publicRoute(ActivateAccountPage) },
  {
    // Pathless auth boundary: matches only through its children (`/app…`),
    // so `/` renders the public landing page and never bounces to /login.
    element: <ProtectedRoute />,
    children: [
      {
        path: "app",
        element: (
          <TermFilterProvider>
            <AppShell />
          </TermFilterProvider>
        ),
        children: [
          { index: true, element: <Navigate to="dashboard" replace /> },
          {
            path: "dashboard",
            element: <RoleLandingPage />,
            children: [
              {
                path: "student",
                element: (
                  <RequireRole allowedRoles={["student"]}>
                    <StudentDashboard />
                  </RequireRole>
                ),
              },
              {
                path: "parent",
                element: (
                  <RequireRole allowedRoles={["parent"]}>
                    <ParentDashboard />
                  </RequireRole>
                ),
              },
              {
                path: "faculty",
                element: (
                  <RequireRole allowedRoles={["faculty"]}>
                    <FacultyDashboard />
                  </RequireRole>
                ),
              },
              {
                path: "guidance",
                element: (
                  <RequireRole allowedRoles={["guidance"]}>
                    <GuidanceDashboard />
                  </RequireRole>
                ),
              },
              {
                path: "admin",
                element: (
                  <RequireRole allowedRoles={["admin"]}>
                    <AdminDashboard />
                  </RequireRole>
                ),
              },
              { index: true, element: <RoleDashboardRedirect /> },
            ],
          },
          {
            // PH11.7: one route, role-appropriate content. The backend scopes
            // every grade/attendance queryset to the caller, so the page never
            // filters by identity itself.
            //
            // PH11.9 removed `admin` from this route. It served
            // `AcademicsLandingPage`, a placeholder that pointed admin at "the
            // Administration section of this workspace" — a section that had no
            // routes at all. Admin now has real pages under /app/admin/*, so
            // RequireRole sends it to its own surfaces instead.
            path: "academics",
            element: (
              <RequireRole allowedRoles={["student", "faculty"]}>
                <AcademicsPage />
              </RequireRole>
            ),
          },
          {
            path: "attendance",
            element: (
              <RequireRole allowedRoles={["student", "faculty"]}>
                <AttendancePage />
              </RequireRole>
            ),
          },
          {
            /*
             * Class schedule (TC-STU-04 / FR-018).
             *
             * `ScheduleViewSet` returns, for a student, only the schedules of
             * their own section and is read-only for every non-admin role, so
             * the page renders the rows the server chose and filters nothing.
             */
            path: "schedule",
            element: (
              <RequireRole allowedRoles={["student"]}>
                <StudentSchedulePage />
              </RequireRole>
            ),
          },
          {
            /*
             * Student assessments (objective 2.4).
             *
             * `AssessmentViewSet.get_queryset` returns, for a student, only
             * published assessments targeting them or their section, and
             * `AssessmentResultViewSet.get_queryset` returns only their own
             * submissions. The page therefore filters by nothing itself.
             */
            path: "student/assessments",
            element: (
              <RequireRole allowedRoles={["student"]}>
                <StudentAssessmentsPage />
              </RequireRole>
            ),
          },
          {
            path: "student/announcements",
            element: (
              <RequireRole allowedRoles={["student"]}>
                <AnnouncementsPage />
              </RequireRole>
            ),
          },
          {
            /*
             * Behavioral notes for the student's own record (objective 2.1.3).
             *
             * `BehavioralNoteViewSet.get_queryset` returns a student only their
             * own rows and accepts GET/POST only (POST is faculty-only), so this
             * is a read-only surface and the page renders no mutation control.
             */
            path: "student/support",
            element: (
              <RequireRole allowedRoles={["student"]}>
                <StudentSupportPage />
              </RequireRole>
            ),
          },
          {
            /*
             * Faculty assessments, academic only.
             *
             * Its own route rather than the shared `assessments` path, which
             * `RequireRole` keeps guidance-only for their wellness/behavioral
             * assessments. The split mirrors `Assessment.clean()`: academic
             * requires `creator_role="faculty"`, wellness and behavioral require
             * `creator_role="guidance"`, so the two surfaces cannot overlap.
             */
            path: "faculty/assessments",
            element: (
              <RequireRole allowedRoles={["faculty"]}>
                <FacultyAssessmentsPage />
              </RequireRole>
            ),
          },
          {
            /*
             * Faculty bulk upload. Its own route because `/app/assessments`
             * belongs to guidance and the import surface must not collide with
             * it. The backend scopes the listing to the caller's own jobs and
             * accepts only grades/attendance from faculty.
             */
            path: "faculty/import",
            element: (
              <RequireRole allowedRoles={["faculty"]}>
                <FacultyImportPage />
              </RequireRole>
            ),
          },
          {
            /*
             * Advisory class roster + behavioral notes (TC-FAC-07 / 08).
             * Faculty-only: the roster comes from the role-scoped enrollment
             * queryset and `BehavioralNoteViewSet` accepts writes from
             * `IsFacultyUser` alone, so no other role may land here.
             */
            path: "faculty/advisory",
            element: (
              <RequireRole allowedRoles={["faculty"]}>
                <FacultyAdvisoryPage />
              </RequireRole>
            ),
          },
          /* PH11.9: the parent surface. Every route here is parent-only, and
             each page selects a child client-side from the linked set that
             `EnrollmentViewSet` returns — that queryset is already scoped to
             `ParentStudentLink` children, so no child UUID from another family
             can appear in the picker or be requested by these pages.

             None of these routes is shared with another role. A student reads
             their own records with no selector, and a counselor reads
             school-wide data under the guidance routes below. */
          {
            path: "parent/academics",
            element: (
              <RequireRole allowedRoles={["parent"]}>
                <ParentAcademicsPage />
              </RequireRole>
            ),
          },
          {
            path: "parent/assessments",
            element: (
              <RequireRole allowedRoles={["parent"]}>
                <ParentAssessmentsPage />
              </RequireRole>
            ),
          },
          {
            path: "parent/support",
            element: (
              <RequireRole allowedRoles={["parent"]}>
                <ParentSupportRoute />
              </RequireRole>
            ),
          },
          {
            path: "parent/announcements",
            element: (
              <RequireRole allowedRoles={["parent"]}>
                <AnnouncementsPage />
              </RequireRole>
            ),
          },
          /* PH11.8: the guidance surface. Every route below is guidance-only
             because the backend either scopes it to the counselor
             (consultations, interventions) or is guidance-specific
             (risk alerts, wellness/behavioral assessments). Risk alerts,
             grades, attendance and behavioral notes are school-wide to
             guidance, but no other role has a verified surface for them yet,
             so they are not opened up here. */
          {
            path: "risk-alerts",
            element: (
              <RequireRole allowedRoles={["guidance"]}>
                <RiskAlertsPage />
              </RequireRole>
            ),
          },
          {
            path: "consultations",
            element: (
              <RequireRole allowedRoles={["guidance"]}>
                <ConsultationsPage />
              </RequireRole>
            ),
          },
          {
            path: "intervention-strategies",
            element: (
              <RequireRole allowedRoles={["guidance"]}>
                <InterventionStrategiesPage />
              </RequireRole>
            ),
          },
          {
            path: "interventions",
            element: (
              <RequireRole allowedRoles={["guidance"]}>
                <InterventionsPage />
              </RequireRole>
            ),
          },
          {
            path: "students",
            element: (
              <RequireRole allowedRoles={["guidance"]}>
                <StudentsPage />
              </RequireRole>
            ),
          },
          {
            path: "students/:studentId",
            element: (
              <RequireRole allowedRoles={["guidance"]}>
                <StudentProfilePage />
              </RequireRole>
            ),
          },
          {
            // PH11.8: this is the *guidance* assessments surface — only the
            // wellness/behavioral assessments the counselor created. It is a
            // distinct route from the faculty/admin assessment work, which
            // `RequireRole` keeps restricted to its own roles.
            path: "assessments",
            element: (
              <RequireRole allowedRoles={["guidance"]}>
                <AssessmentsPage />
              </RequireRole>
            ),
          },
          {
            // PH11.9: opened to all five roles. `/notifications/` is scoped to
            // `recipient=request.user` server-side, so the same screen serves
            // every role over their own rows.
            path: "notifications",
            element: <NotificationsPage />,
          },
          {
            // Reports compiles the controlled exports each role is
            // authorized for — no separate report model exists.
            path: "reports",
            element: <ReportsPage />,
          },
          /* PH11.9: the admin surface. Each route is admin-only and each is
             built from an endpoint verified during this phase. Where the backend
             does not support an operation - an attendance write, a user update,
             a system setting - the page says so rather than offering a control
             that could only fail. See docs/PH11.9_NOTE.md for the
             endpoint-by-endpoint map and the operations deliberately left out. */
          {
            path: "admin/academics",
            element: (
              <RequireRole allowedRoles={["admin"]}>
                <AdminAcademicsPage />
              </RequireRole>
            ),
          },
          {
            path: "admin/grades",
            element: (
              <RequireRole allowedRoles={["admin"]}>
                <AdminGradesPage />
              </RequireRole>
            ),
          },
          {
            path: "admin/attendance",
            element: (
              <RequireRole allowedRoles={["admin"]}>
                <AdminAttendancePage />
              </RequireRole>
            ),
          },
          {
            path: "admin/analytics",
            element: (
              <RequireRole allowedRoles={["admin"]}>
                <AdminAnalyticsPage />
              </RequireRole>
            ),
          },
          {
            path: "admin/users",
            element: (
              <RequireRole allowedRoles={["admin"]}>
                <AdminUsersPage />
              </RequireRole>
            ),
          },
          {
            path: "admin/terms",
            element: (
              <RequireRole allowedRoles={["admin"]}>
                <AdminTermsPage />
              </RequireRole>
            ),
          },
          {
            path: "admin/access-codes",
            element: (
              <RequireRole allowedRoles={["admin"]}>
                <AdminAccessCodesPage />
              </RequireRole>
            ),
          },
          {
            path: "admin/data",
            element: (
              <RequireRole allowedRoles={["admin"]}>
                <AdminDataPage />
              </RequireRole>
            ),
          },
          {
            path: "admin/cms",
            element: (
              <RequireRole allowedRoles={["admin"]}>
                <AdminCmsPage />
              </RequireRole>
            ),
          },
          {
            path: "admin/settings",
            element: (
              <RequireRole allowedRoles={["admin"]}>
                <AdminSettingsPage />
              </RequireRole>
            ),
          },
          {
            path: "admin/audit",
            element: (
              <RequireRole allowedRoles={["admin"]}>
                <AdminAuditPage />
              </RequireRole>
            ),
          },
          {
            /*
             * The guidance flag inbox. Guidance is the only role that sees the
             * message text behind a flag, so the route is guidance-only.
             */
            path: "guidance/flags",
            element: (
              <RequireRole allowedRoles={["guidance"]}>
                <ChatFlagsPage />
              </RequireRole>
            ),
          },
          {
            /*
             * The faculty flag feed. `FacultyFlagSerializer` carries severity
             * and status and nothing else — no student, no message, no
             * categories — so the page has no content to leak.
             */
            path: "faculty/flags",
            element: (
              <RequireRole allowedRoles={["faculty"]}>
                <FacultyChatFlagsPage />
              </RequireRole>
            ),
          },
          {
            /*
             * The administrator's chatbot safety console: screening counts,
             * the Layer 1 terms, the knowledge corpus and the acknowledgment
             * timer.
             */
            path: "admin/chatbot",
            element: (
              <RequireRole allowedRoles={["admin"]}>
                <AdminChatbotPage />
              </RequireRole>
            ),
          },
          {
            // PH11.9: opened to all five roles. `/accounts/me/` is
            // self-scoped and `/notifications/preferences/` is
            // `get_or_create(request.user)`, so there is no cross-account
            // surface here to guard. PH11.8 kept this guidance-only because
            // only the counselor's sidebar had been changed at the time.
            path: "account-settings",
            element: <AccountSettingsPage />,
          },
        ],
      },
    ],
  },
  { path: "*", element: <NotFoundPage /> },
]
