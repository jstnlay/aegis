import {
  Bell,
  BookOpen,
  CalendarCheck,
  CalendarDays,
  ClipboardCheck,
  ClipboardList,
  FileText,
  LayoutDashboard,
  Lightbulb,
  MessageSquare,
  Megaphone,
  Settings,
  Shield,
  ShieldAlert,
  Upload,
  UserCog,
  Users,
  type LucideIcon,
} from "lucide-react"

import type { Role } from "@/types/auth"

/**
 * Centralized role-aware navigation model (PH11.5).
 *
 * One source of truth for navigation — consumed by the Sidebar and the
 * header page-title lookup. No role checks are scattered across dozens
 * of components.
 *
 * Backend authorization remains authoritative — this model only controls
 * the frontend user experience.
 *
 * Item status:
 * - "available"  — a real screen/route exists (Dashboard for everyone,
 *                  Academics for faculty/admin as the documented
 *                  first-domain entry point, Attendance for student/faculty,
 *                  and the PH11.8 guidance surface).
 * - "planned"    — intentionally documented placeholder; the route is NOT
 *                  created yet and no fake page exists. Rendered in the
 *                  sidebar as an informative, non-navigable entry.
 *
 * Resolution rules (see getVisibleNavigationForRole):
 * - Available items are shown as links only to roles in `allowedRoles`
 *   (an empty allowedRoles means all roles).
 * - Planned items are shown to the roles whose tree places them — they
 *   preview the roadmap and are never links.
 */

export type NavItemStatus = "available" | "planned"

export interface NavItem {
  /** Route path relative to /app (e.g. "dashboard", "academics"). */
  route: string
  /** Human-readable label. */
  label: string
  /** Lucide icon component. */
  icon: LucideIcon
  /** Roles allowed to reach this item's route. Empty/undefined = all roles. */
  allowedRoles?: readonly Role[]
  /** Whether a real route exists for this item (see NavItemStatus). */
  status: NavItemStatus
}

export interface NavGroup {
  /** Group heading text. */
  heading: string
  /** Navigation items in this group. */
  items: readonly NavItem[]
}

/* ------------------------------------------------------------------ */
/* Items                                                              */
/* ------------------------------------------------------------------ */

const DASHBOARD: NavItem = {
  route: "dashboard",
  label: "Dashboard",
  icon: LayoutDashboard,
  status: "available",
}

const ACADEMICS: NavItem = {
  route: "academics",
  label: "Academics",
  icon: BookOpen,
  // Students get the read-only grade record; faculty get grade encoding.
  // Admin is deliberately absent: `/app/academics` is `RequireRole(["student",
  // "faculty"])`, and admin has `admin/academics` instead, so an admin entry
  // here could only ever bounce off the guard.
  allowedRoles: ["student", "faculty"],
  status: "available",
}

/**
 * Attendance is a real route for students and faculty only (PH11.7).
 * Roles without a verified surface get their own planned item rather than a
 * link that would bounce off `RequireRole`.
 */
const ATTENDANCE: NavItem = {
  route: "attendance",
  label: "Attendance",
  icon: CalendarCheck,
  allowedRoles: ["student", "faculty"],
  status: "available",
}

/**
 * Class schedule (TC-STU-04 / FR-018).
 *
 * The Cycle 1 QA log recorded this as "missing feature: class schedule page is
 * not available in the system navigation". The endpoint was never missing —
 * `ScheduleViewSet` returns a student their own section's timetable — so this
 * is the surface that was. Student only: faculty see the same rows through
 * their own assignments and parent through `parent/academics`, neither of
 * which is this page.
 */
const SCHEDULE: NavItem = {
  route: "schedule",
  label: "Schedule",
  icon: CalendarDays,
  allowedRoles: ["student"],
  status: "available",
}

/**
 * PH11.9 removed the `ATTENDANCE_PLANNED` roadmap item entirely.
 *
 * PH11.7 kept it for parent, admin and guidance. PH11.9 gave parent a real
 * attendance view inside `parent/academics` and admin one at `admin/attendance`,
 * which covers both. Guidance still has no attendance route: it can read every
 * record and the summary through the same endpoints, but no guidance attendance
 * screen was in scope, and a planned entry for a route that does not exist is
 * the same placeholder failure PH11.8 removed for `/app/guidance`. Guidance
 * still reads attendance data on the student profile page, which is a real
 * route.
 */

/* ------------------------------------------------------------------ */
/* PH11.9 admin navigation                                             */
/* ------------------------------------------------------------------ */

/**
 * PH11.9 admin tree.
 *
 * PH11.7 shipped admin a placeholder tree: `users` and `settings` were planned
 * entries pointing at routes that did not exist, and `academics` linked to a
 * page that described implemented functionality as future work. This tree
 * contains only routes that exist, each backed by an endpoint verified during
 * this phase.
 */
const ADMIN_ACADEMIC_STRUCTURE: NavItem = {
  route: "admin/academics",
  label: "Academic Structure",
  icon: BookOpen,
  allowedRoles: ["admin"],
  status: "available",
}

/**
 * The global academic term.
 *
 * Exactly one term is active — the default every dataset and dashboard is
 * scoped to. Grades, attendance, risk, analytics and imports are all tagged
 * with a term, so the filter the five dashboards share is managed here.
 */
const ADMIN_TERMS: NavItem = {
  route: "admin/terms",
  label: "Terms",
  icon: CalendarDays,
  allowedRoles: ["admin"],
  status: "available",
}

/**
 * Closed registration.
 *
 * A school-issued access code is the only self-service way to create an
 * account. Each code carries the role and module the account receives, so an
 * applicant never chooses their own privilege.
 */
const ADMIN_ACCESS_CODES: NavItem = {
  route: "admin/access-codes",
  label: "Access Codes",
  icon: UserCog,
  allowedRoles: ["admin"],
  status: "available",
}

/**
 * Grade oversight and finalization.
 *
 * `GradeViewSet.get_permissions()` grants the `finalize` action to
 * `IsAdminUser`, so this is the one grade write an administrator holds.
 * `encode` and `batch_import` are `IsFacultyUser`, so no score-entry control is
 * offered.
 */
const ADMIN_GRADES: NavItem = {
  route: "admin/grades",
  label: "Grades",
  icon: ClipboardCheck,
  allowedRoles: ["admin"],
  status: "available",
}

/**
 * Attendance oversight.
 *
 * Read-only for admin: `AttendanceRecordViewSet.get_permissions()` gates every
 * write verb on `IsFacultyUser`. The page states this rather than offering a
 * form the backend would reject.
 */
const ADMIN_ATTENDANCE: NavItem = {
  route: "admin/attendance",
  label: "Attendance",
  icon: CalendarCheck,
  allowedRoles: ["admin"],
  status: "available",
}

/** School-wide aggregates. NFR-010 requires these stay anonymised. */
const ADMIN_ANALYTICS: NavItem = {
  route: "admin/analytics",
  label: "Analytics",
  icon: LayoutDashboard,
  allowedRoles: ["admin"],
  status: "available",
}

/**
 * User administration.
 *
 * `UserListView`, `UserDetailView` and `UserCreateView` are the complete user
 * contract: list, retrieve and create. There is no update, deactivate, delete,
 * role-reassignment or password-reset route, and the page says so explicitly.
 */
const ADMIN_USERS: NavItem = {
  route: "admin/users",
  label: "Users",
  icon: Users,
  allowedRoles: ["admin"],
  status: "available",
}

/**
 * FR-034 / TC-ADM-11: the system-wide settings surface.
 *
 * `GET /cms/settings/` is admin-only end to end — other roles get a 403 rather
 * than a filtered list, because the keys themselves describe what the system
 * can be made to do. The rows are seeded by a data migration, so this page
 * always shows what the code reads.
 */
const ADMIN_SETTINGS: NavItem = {
  route: "admin/settings",
  label: "System Settings",
  icon: Settings,
  allowedRoles: ["admin"],
  status: "available",
}

/** Import jobs and the controlled CSV/XLSX exports. */
const ADMIN_DATA: NavItem = {
  route: "admin/data",
  label: "Imports & Exports",
  icon: FileText,
  allowedRoles: ["admin"],
  status: "available",
}

/**
 * School content through the CMS proxy.
 *
 * Read-only: content is authored in Strapi and the AEGIS proxy exposes no write
 * endpoint, so there is no authoring form.
 */
const ADMIN_CMS: NavItem = {
  route: "admin/cms",
  label: "Content",
  icon: FileText,
  allowedRoles: ["admin"],
  status: "available",
}

/**
 * The audit trail.
 *
 * Read-only by design: `AuditLogViewSet` is a `ReadOnlyModelViewSet` whose
 * `http_method_names` maps no write route, which is the correct property for an
 * append-only trail.
 */
const ADMIN_AUDIT: NavItem = {
  route: "admin/audit",
  label: "Audit Logs",
  icon: Shield,
  allowedRoles: ["admin"],
  status: "available",
}

/**
 * PH11.9: the parent's academic record, covering both grades and attendance.
 *
 * `GET /academics/grades/`, `GET /attendance/records/` and
 * `GET /attendance/summary/` are all scoped by the backend to
 * `ParentStudentLink` children, so this page selects among the caller's own
 * children and cannot reach another family's records. This is why parent no
 * longer needs the `ATTENDANCE_PLANNED` placeholder above: a real surface
 * replaced it.
 */
const PARENT_ACADEMICS: NavItem = {
  route: "parent/academics",
  label: "Academic Record",
  icon: BookOpen,
  allowedRoles: ["parent"],
  status: "available",
}

/**
 * PH11.9: the parent's assessment and results view.
 *
 * Read-only. The backend withholds `correct_answer` from any caller who is not
 * the assessment's author, so no answer key reaches this screen.
 */
const PARENT_ASSESSMENTS: NavItem = {
  route: "parent/assessments",
  label: "Assessments",
  icon: ClipboardCheck,
  allowedRoles: ["parent"],
  status: "available",
}

/**
 * PH11.9: the parent's read-only view of Guidance Office records.
 *
 * `ConsultationRecordViewSet` and `RiskAlertViewSet` answer 403 for a parent on
 * every mutating verb and on acknowledge/escalate/resolve, so this is a reading
 * surface and the page renders no mutation control.
 */
const PARENT_SUPPORT: NavItem = {
  route: "parent/support",
  label: "Student Support",
  icon: Shield,
  allowedRoles: ["parent"],
  status: "available",
}

/**
 * Admin assessment roadmap entry.
 *
 * Deliberately *not* the same object as `GUIDANCE_ASSESSMENTS` below. PH11.8
 * shipped `/app/assessments` for guidance, but `RequireRole` keeps that route
 * guidance-only, so admin keeps an honest planned entry rather than a link that
 * would bounce off the guard.
 *
 * Student and faculty no longer share this entry. Student have a real surface
 * at `student/assessments` for taking and reviewing, and faculty at
 * `faculty/assessments` for authoring academic assessments.
 */
const ASSESSMENTS: NavItem = {
  route: "assessments",
  label: "Assessments",
  icon: ClipboardCheck,
  allowedRoles: ["admin"],
  status: "planned",
}

/** Student assessments: take and review results (objective 2.4). */
const STUDENT_ASSESSMENTS: NavItem = {
  route: "student/assessments",
  label: "Assessments",
  icon: ClipboardCheck,
  allowedRoles: ["student"],
  status: "available",
}

/**
 * School announcements for students and parents (objective 2.2.1).
 *
 * `GET /cms/announcements/` is role-filtered server-side by `target_roles`,
 * so the same screen shows each caller only the announcements addressed to
 * their role. Two entries exist because the route prefix is role-specific.
 */
const STUDENT_ANNOUNCEMENTS: NavItem = {
  route: "student/announcements",
  label: "Announcements",
  icon: Megaphone,
  allowedRoles: ["student"],
  status: "available",
}

/**
 * The student's own behavioral notes and class concerns (objective 2.1.3).
 *
 * The endpoint already returned a student only their own rows; the surface was
 * missing, so the checklist item read FAILED. This is the student counterpart
 * of `PARENT_SUPPORT`, read-only for the same reason: the record is written by
 * faculty and read by everyone else.
 */
const STUDENT_SUPPORT: NavItem = {
  route: "student/support",
  label: "Behavioral notes",
  icon: ShieldAlert,
  allowedRoles: ["student"],
  status: "available",
}

const PARENT_ANNOUNCEMENTS: NavItem = {
  route: "parent/announcements",
  label: "Announcements",
  icon: Megaphone,
  allowedRoles: ["parent"],
  status: "available",
}

/** PH11.8: the guidance assessments surface, backed by a real route. */
const GUIDANCE_ASSESSMENTS: NavItem = {
  route: "assessments",
  label: "Assessments",
  icon: ClipboardCheck,
  allowedRoles: ["guidance"],
  status: "available",
}

/**
 * Faculty assessments, academic only.
 *
 * `Assessment.clean()` requires an academic assessment to have
 * `creator_role="faculty"`, and `AssessmentViewSet.get_queryset` returns only
 * the caller's own assessments — so this surface is academic-only by server
 * scope. Wellness and behavioral assessments stay on `GUIDANCE_ASSESSMENTS`.
 *
 * Its own route rather than the shared `assessments` path, which `RequireRole`
 * keeps guidance-only.
 */
const FACULTY_ASSESSMENTS: NavItem = {
  route: "faculty/assessments",
  label: "Assessments",
  icon: ClipboardCheck,
  allowedRoles: ["faculty"],
  status: "available",
}

/**
 * Faculty bulk upload + controlled downloads (Final_Revision objective 1.2.3;
 * TC-FAC-18 / TC-FAC-19).
 *
 * Distinct from the admin "Imports & Exports" entry: that one is admin-only and
 * offers all four import types, while this is scoped to the two faculty may
 * upload (`ALL_FACULTY_IMPORT_TYPES`), lists only the caller's own jobs, and
 * offers only the two export types faculty may reach.
 */
const FACULTY_IMPORT: NavItem = {
  route: "faculty/import",
  label: "Imports & Exports",
  icon: Upload,
  allowedRoles: ["faculty"],
  status: "available",
}

/**
 * Advisory class roster + behavioral notes (TC-FAC-07 / TC-FAC-08).
 *
 * Faculty-only: the roster endpoint and the behavioral-note write endpoint
 * are both scoped to the faculty role server-side, so this entry never
 * appears for any other role.
 */
const FACULTY_ADVISORY: NavItem = {
  route: "faculty/advisory",
  label: "Advisory Class",
  icon: Users,
  allowedRoles: ["faculty"],
  status: "available",
}

/** PH11.8 removed the old `GUIDANCE` nav item entirely.
 *
 * `/app/guidance` is not a page and is deliberately left unregistered, so an
 * entry for it could only ever be a placeholder. The guidance surface is
 * reached through the real per-domain routes below instead.
 */
/**
 * PH11.9 removed the `USERS` and `SETTINGS` planned entries entirely.
 *
 * `users` became the real `admin/users` route (see `ADMIN_USERS`).
 *
 * `settings` is back as the real `admin/settings` route (see `ADMIN_SETTINGS`):
 * FR-034 now has a `SystemSetting` model, an admin-only view, and a caller
 * reading it — the attendance threshold that "will be replaced by SystemSetting
 * lookup (Phase 7)" actually was. `Account Settings` remains, and that is the
 * real self-scoped `GET/PATCH /accounts/me/` surface.
 */

/**
 * Reports surface.
 *
 * The controlled CSV/XLSX export family under `/data-import/exports/` is the
 * report contract: each kind answers within the caller's own scope (faculty
 * see their subjects, students their rows, parents their linked children,
 * admins everything except the faculty-only advisory aggregate). The Reports
 * page compiles those downloads per role — no separate report model exists.
 */
const REPORTS: NavItem = {
  route: "reports",
  label: "Reports",
  icon: FileText,
  allowedRoles: ["faculty", "guidance", "admin", "student", "parent"],
  status: "available",
}

const RISK_ALERTS: NavItem = {
  route: "risk-alerts",
  label: "Risk Alerts",
  icon: Shield,
  allowedRoles: ["guidance"],
  status: "available",
}

const CONSULTATIONS: NavItem = {
  route: "consultations",
  label: "Consultations",
  icon: MessageSquare,
  allowedRoles: ["guidance"],
  status: "available",
}

const INTERVENTION_STRATEGIES: NavItem = {
  route: "intervention-strategies",
  label: "Intervention Strategies",
  icon: Lightbulb,
  allowedRoles: ["guidance"],
  status: "available",
}

const INTERVENTIONS: NavItem = {
  route: "interventions",
  label: "Interventions",
  icon: ClipboardList,
  allowedRoles: ["guidance"],
  status: "available",
}

const STUDENTS: NavItem = {
  route: "students",
  label: "Students",
  icon: Users,
  allowedRoles: ["guidance"],
  status: "available",
}

/**
 * The guidance flag inbox.
 *
 * `GET /chatbot/flags/` returns the full flag — student, message, reply,
 * categories and action history — to guidance and admin, so this is the one
 * surface where a sensitive chatbot conversation can be read.
 */
const GUIDANCE_CHAT_FLAGS: NavItem = {
  route: "guidance/flags",
  label: "Chat Flags",
  icon: ShieldAlert,
  allowedRoles: ["guidance"],
  status: "available",
}

/**
 * The faculty flag feed.
 *
 * `FacultyFlagSerializer` carries only `id`, `severity`, `status` and the
 * three timestamps. A teacher is told that support is in motion for a student
 * in their class and nothing else.
 */
const FACULTY_CHAT_FLAGS: NavItem = {
  route: "faculty/flags",
  label: "Support Flags",
  icon: ShieldAlert,
  allowedRoles: ["faculty"],
  status: "available",
}

/**
 * The administrator's chatbot safety console.
 *
 * Screening counts, the Layer 1 keyword terms, the knowledge corpus the
 * assistant answers from and the acknowledgment timer.
 */
const ADMIN_CHATBOT: NavItem = {
  route: "admin/chatbot",
  label: "Chatbot Safety",
  icon: ShieldAlert,
  allowedRoles: ["admin"],
  status: "available",
}

/**
 * PH11.9 built the settings page for every role.
 *
 * `AccountSettingsPage` reads `GET/PATCH /accounts/me/` (self-scoped),
 * `POST /accounts/password/change/` and `GET/PUT /notifications/preferences/`
 * (`get_or_create(request.user)`). None of those endpoints can address another
 * account, so there is no cross-account surface for a role guard to protect —
 * the scope was the caller's own, which is what "account settings" means.
 *
 * `allowedRoles` is left empty, which this module reads as "every role".
 * PH11.8 kept this guidance-only only because that batch had changed the
 * counselor's sidebar.
 */
const ACCOUNT_SETTINGS: NavItem = {
  route: "account-settings",
  label: "Account Settings",
  icon: UserCog,
  status: "available",
}

/**
 * PH11.9: real route, open to all five roles.
 *
 * `NotificationViewSet.get_queryset()` is
 * `Notification.objects.filter(recipient=request.user)`, so one screen serves
 * every role over its own rows and no role can see another's.
 */
const NOTIFICATIONS: NavItem = {
  route: "notifications",
  label: "Notifications",
  icon: Bell,
  status: "available",
}

/* ------------------------------------------------------------------ */
/* Role-specific navigation trees                                     */
/* ------------------------------------------------------------------ */

const OVERVIEW_GROUP: NavGroup = { heading: "Overview", items: [DASHBOARD] }

/*
 * The `Account` (Account Settings) and `Communication` (Notifications) groups
 * were removed from every sidebar tree.
 *
 * Both surfaces moved into the header in the manual-QA overhaul: the bell owns
 * notifications and the account menu owns account settings. Keeping a second
 * entry for each in the left navigation put the same destination two places
 * apart on every one of the five roles, which is the duplication the reviewer
 * flagged. The routes themselves are unchanged — the bell still opens
 * `/app/notifications` and the account menu still opens `/app/account-settings`
 * — so `ACCOUNT_SETTINGS` and `NOTIFICATIONS` stay declared for the page-title
 * lookup in `getPageTitle`, which reads items rather than trees.
 */

const STUDENT_NAVIGATION: readonly NavGroup[] = [
  OVERVIEW_GROUP,
  {
    heading: "Learning",
    items: [
      ACADEMICS,
      SCHEDULE,
      ATTENDANCE,
      STUDENT_ASSESSMENTS,
      STUDENT_ANNOUNCEMENTS,
      STUDENT_SUPPORT,
      REPORTS,
    ],
  },
]

const PARENT_NAVIGATION: readonly NavGroup[] = [
  OVERVIEW_GROUP,
  {
    heading: "My Child",
    /*
     * PH11.9 replaces this group's placeholders with real routes.
     *
     * `ATTENDANCE_PLANNED` and `ASSESSMENTS` were both planned entries kept
     * honest by having no route: a link would have bounced off `RequireRole`.
     * Both now exist at their own routes with `RequireRole` admitting `parent`,
     * so leaving them planned would tell the reader a feature is unavailable
     * when it is one click away.
     *
     * `REPORTS` is available: the controlled exports answer within a
     * parent's linked-children scope, so the page compiles exactly the
     * downloads the caller is authorized for.
     */
    items: [
      PARENT_ACADEMICS,
      PARENT_ASSESSMENTS,
      PARENT_SUPPORT,
      PARENT_ANNOUNCEMENTS,
      REPORTS,
    ],
  },
]

const FACULTY_NAVIGATION: readonly NavGroup[] = [
  OVERVIEW_GROUP,
  {
    heading: "Teaching",
    items: [
      ACADEMICS,
      ATTENDANCE,
      FACULTY_ADVISORY,
      FACULTY_ASSESSMENTS,
      FACULTY_IMPORT,
      FACULTY_CHAT_FLAGS,
      REPORTS,
    ],
  },
]

const GUIDANCE_NAVIGATION: readonly NavGroup[] = [
  OVERVIEW_GROUP,
  {
    heading: "Student Support",
    items: [
      RISK_ALERTS,
      CONSULTATIONS,
      INTERVENTION_STRATEGIES,
      INTERVENTIONS,
      STUDENTS,
      GUIDANCE_CHAT_FLAGS,
      GUIDANCE_ASSESSMENTS,
      REPORTS,
    ],
  },
]

const ADMIN_NAVIGATION: readonly NavGroup[] = [
  OVERVIEW_GROUP,
  {
    heading: "Administration",
    items: [
      ADMIN_ACADEMIC_STRUCTURE,
      ADMIN_TERMS,
      ADMIN_GRADES,
      ADMIN_ATTENDANCE,
      ADMIN_ANALYTICS,
    ],
  },
  {
    heading: "School Operations",
    items: [
      ADMIN_USERS,
      ADMIN_ACCESS_CODES,
      ADMIN_DATA,
      ADMIN_SETTINGS,
      ADMIN_CMS,
      ADMIN_AUDIT,
      ADMIN_CHATBOT,
      REPORTS,
    ],
  },
]

const ROLE_NAVIGATION: Record<Role, readonly NavGroup[]> = {
  student: STUDENT_NAVIGATION,
  parent: PARENT_NAVIGATION,
  faculty: FACULTY_NAVIGATION,
  guidance: GUIDANCE_NAVIGATION,
  admin: ADMIN_NAVIGATION,
}

/* ------------------------------------------------------------------ */
/* Public API                                                         */
/* ------------------------------------------------------------------ */

/** Whether a role may be linked to an item's route. */
function roleAllowed(item: NavItem, role: Role): boolean {
  return !item.allowedRoles || item.allowedRoles.length === 0
    ? true
    : item.allowedRoles.includes(role)
}

/**
 * Resolves the navigation visible to a role.
 *
 * - Available items become links only for roles in their allowedRoles.
 * - Planned items appear as roadmap entries for roles whose tree places
 *   them. Groups with no visible items are dropped.
 */
export function getVisibleNavigationForRole(role: Role): readonly NavGroup[] {
  return ROLE_NAVIGATION[role]
    .map((group) => ({
      heading: group.heading,
      items: group.items.filter((item) =>
        item.status === "planned" ? true : roleAllowed(item, role)
      ),
    }))
    .filter((group) => group.items.length > 0)
}

/** Returns the flat, resolved navigation items for the given role. */
export function getNavItemsForRole(role: Role): readonly NavItem[] {
  return getVisibleNavigationForRole(role).flatMap((group) => group.items)
}

/** The route for an item ("dashboard" -> "/app/dashboard"). */
export function itemHref(item: NavItem): string {
  return `/app/${item.route}`
}

/** True when a route appears in the given role's resolved navigation. */
export function isRouteVisibleToRole(role: Role, route: string): boolean {
  return getNavItemsForRole(role).some((item) => item.route === route)
}

/**
 * Page title for a pathname within the /app area (used by the header).
 *
 * PH11.9 introduced nested routes (`/app/parent/academics`), so matching on
 * the first path segment alone would title that page "AEGIS". The longest
 * matching route wins, which prefers a nested item over a top-level item that
 * happens to share its prefix.
 */
export function getPageTitle(pathname: string): string {
  const path = pathname.replace(/^\/app\/?/, "").replace(/\/+$/, "")
  const segment = path.split("/")[0] ?? ""

  const allItems: readonly NavItem[] = [
    DASHBOARD,
    ACADEMICS,
    ATTENDANCE,
    SCHEDULE,
    ASSESSMENTS,
    GUIDANCE_ASSESSMENTS,
    FACULTY_ASSESSMENTS,
    STUDENT_ASSESSMENTS,
    STUDENT_SUPPORT,
    FACULTY_IMPORT,
    FACULTY_ADVISORY,
    REPORTS,
    RISK_ALERTS,
    CONSULTATIONS,
    INTERVENTIONS,
    STUDENTS,
    ACCOUNT_SETTINGS,
    NOTIFICATIONS,
    PARENT_ACADEMICS,
    PARENT_ASSESSMENTS,
    PARENT_SUPPORT,
    ADMIN_ACADEMIC_STRUCTURE,
    ADMIN_GRADES,
    ADMIN_ATTENDANCE,
    ADMIN_ANALYTICS,
    ADMIN_USERS,
    ADMIN_DATA,
    ADMIN_CMS,
    ADMIN_AUDIT,
    ADMIN_CHATBOT,
    GUIDANCE_CHAT_FLAGS,
    FACULTY_CHAT_FLAGS,
  ]

  const match = allItems
    .filter((item) => path === item.route || path.startsWith(`${item.route}/`))
    .sort((a, b) => b.route.length - a.route.length)[0]

  if (match) return match.label
  return segment ? "AEGIS" : "Dashboard"
}
