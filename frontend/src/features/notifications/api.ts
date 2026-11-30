import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { apiClient } from "@/lib/api"
import { getNavItemsForRole } from "@/lib/navigation"
import { fetchAllPages } from "@/lib/pagination"
import { liveQueryOptions } from "@/lib/queryClient"
import type { Role } from "@/types/auth"

/**
 * Notifications domain API (PH11.9).
 *
 * Verified against `apps/notifications/`:
 *
 * - Notifications are created by `dispatch_event()`. Recipients can read,
 *   mark read, and delete their own notifications; authoring is unavailable.
 * - `get_queryset()` is `Notification.objects.filter(recipient=request.user)`,
 *   so cross-user leakage is impossible regardless of any id passed. Filters
 *   are `is_read` ("true"/"false") and `notification_type`.
 * - `permission_classes = [IsAuthenticated]` — the endpoint is open to all five
 *   roles, so no role needs its own variant.
 * - `mark_read` and `mark_all_read` return `{success, message}` (plus `count`
 *   for read-all), **not** the serialized notification. Invalidating the list
 *   after either is therefore the only way to see the new `is_read` value.
 * - `NotificationPreferenceView` is a `RetrieveUpdateAPIView` whose `get_object`
 *   does `get_or_create`, so the row always exists on read and the client never
 *   creates one.
 *
 * No realtime push, no email delivery and no per-type preference matrix exist
 * server-side, so none are offered here.
 */

/** `NotificationType` choices — the complete set the API can return. */
export type NotificationType =
  | "GRADE_POSTED"
  | "ATTENDANCE_THRESHOLD"
  | "BEHAVIORAL_WARNING"
  | "BEHAVIORAL_INCIDENT"
  | "ASSESSMENT_DEPLOYED"
  | "ASSESSMENT_COMPLETED"
  | "RISK_ALERT_GENERATED"
  | "INTERVENTION_UPDATE"
  | "ANNOUNCEMENT_PUBLISHED"
  | "CONSULTATION_SCHEDULED"
  | "ADVISER_ASSIGNED"
  | "PARENT_LINKED"
  | "MAINTENANCE_NOTICE"

export const NOTIFICATION_TYPES: readonly NotificationType[] = [
  "GRADE_POSTED",
  "ATTENDANCE_THRESHOLD",
  "BEHAVIORAL_WARNING",
  "BEHAVIORAL_INCIDENT",
  "ASSESSMENT_DEPLOYED",
  "ASSESSMENT_COMPLETED",
  "RISK_ALERT_GENERATED",
  "INTERVENTION_UPDATE",
  "ANNOUNCEMENT_PUBLISHED",
  "CONSULTATION_SCHEDULED",
  "ADVISER_ASSIGNED",
  "PARENT_LINKED",
  "MAINTENANCE_NOTICE",
]

export const NOTIFICATION_TYPE_LABELS: Record<NotificationType, string> = {
  GRADE_POSTED: "Grade posted",
  ATTENDANCE_THRESHOLD: "Attendance threshold exceeded",
  BEHAVIORAL_WARNING: "Behavioral warning",
  BEHAVIORAL_INCIDENT: "Behavioral incident",
  ASSESSMENT_DEPLOYED: "Assessment deployed",
  ASSESSMENT_COMPLETED: "Assessment completed",
  RISK_ALERT_GENERATED: "Risk alert generated",
  INTERVENTION_UPDATE: "Intervention update",
  ANNOUNCEMENT_PUBLISHED: "Announcement published",
  CONSULTATION_SCHEDULED: "Consultation scheduled",
  ADVISER_ASSIGNED: "Adviser assigned",
  PARENT_LINKED: "Parent account linked",
  MAINTENANCE_NOTICE: "Scheduled maintenance",
}

/** `NotificationSerializer` — read-only on every field. */
export interface Notification {
  id: string
  notification_type: NotificationType
  title: string
  message: string
  link: string | null
  is_read: boolean
  read_at: string | null
  sender: string | null
  sender_full_name: string | null
  created_at: string
}

/**
 * Notification *preferences* are deliberately not declared here.
 *
 * `GET/PUT /notifications/preferences/` already has one implementation in
 * `features/settings/api.ts`, consumed by `AccountSettingsPage`. A second copy
 * would be two sources of truth for one endpoint — the bug PH11.7 hit with
 * `averageGrade`. Preferences belong to account settings; this module owns the
 * inbox.
 */

export interface NotificationFilters {
  isRead?: "true" | "false"
  type?: NotificationType
}

/**
 * Routes reachable outside the left navigation.
 *
 * The bell owns notifications and the account menu owns account settings, so
 * neither sits in a role's navigation tree — but a notification may still link
 * to them, and both are open to every authenticated role.
 */
const ALWAYS_OPEN_ROUTES: readonly string[] = [
  "dashboard",
  "notifications",
  "account-settings",
]

/**
 * True when the role can open a route — its navigation tree, or one of the
 * header-owned routes above.
 *
 * Deliberately not `isRouteVisibleToRole`: that helper reports membership in
 * the navigation tree, and the tree also holds `planned` placeholder entries
 * which render as non-navigable. A student has a planned `assessments` entry,
 * so that check would hand a student a link to the guidance-only assessments
 * screen and bounce them off `RequireRole`. A `planned` item is a roadmap note,
 * not a destination.
 */
function roleCanOpenRoute(role: Role, route: string): boolean {
  if (ALWAYS_OPEN_ROUTES.includes(route)) return true
  return getNavItemsForRole(role).some(
    (item) => item.route === route && item.status === "available"
  )
}

/** The `/app/<route>` href for a route the role can open, or `null`. */
function routeForRole(role: Role, route: string): string | null {
  return roleCanOpenRoute(role, route) ? `/app/${route}` : null
}

/**
 * Backend link families, and the screen each role opens them on.
 *
 * A producer addresses a notification by the record it is about — the grade it
 * finalized, the alert it raised, the assessment it deployed — and writes that
 * as an **API path**, not a SPA route (`apps/academics/views.py`,
 * `apps/assessments/utils.py`, `apps/guidance/views.py`, `ai_engine/`). The
 * same path reaches several roles: a posted grade goes to the student and the
 * parents, and the two open it on different screens. The table is
 * `path prefix -> role -> navigation route`; a role that is absent has no
 * screen for that record and is offered no link.
 */
const BACKEND_LINKS: ReadonlyArray<
  readonly [string, Partial<Record<Role, string>>]
> = [
  [
    "/guidance/risk-alerts",
    { guidance: "risk-alerts", parent: "parent/support" },
  ],
  [
    "/guidance/behavioral-notes",
    { guidance: "students", parent: "parent/support" },
  ],
  [
    "/guidance/consultations",
    { guidance: "consultations", parent: "parent/support" },
  ],
  ["/guidance/interventions", { guidance: "interventions" }],
  [
    "/assessments/assessment-results",
    {
      guidance: "assessments",
      faculty: "faculty/assessments",
      student: "student/assessments",
      parent: "parent/assessments",
    },
  ],
  [
    "/assessments",
    {
      guidance: "assessments",
      faculty: "faculty/assessments",
      student: "student/assessments",
      parent: "parent/assessments",
    },
  ],
  [
    "/academics/grades",
    {
      student: "academics",
      faculty: "academics",
      parent: "parent/academics",
      admin: "admin/grades",
    },
  ],
  [
    "/academics/enrollments",
    {
      student: "academics",
      faculty: "academics",
      parent: "parent/academics",
      admin: "admin/academics",
    },
  ],
  ["/academics/sections", { student: "academics", faculty: "academics", admin: "admin/academics" }],
  [
    "/academics",
    {
      student: "academics",
      faculty: "academics",
      parent: "parent/academics",
      admin: "admin/academics",
    },
  ],
  [
    "/attendance",
    {
      student: "attendance",
      faculty: "attendance",
      parent: "parent/academics",
      admin: "admin/attendance",
    },
  ],
  ["/announcements", { student: "student/announcements", parent: "parent/announcements" }],
]

/**
 * The longest navigation route that contains a path already written as a SPA
 * route, so `/app/guidance/flags` resolves and `/app/students/<id>` lands on
 * the student list rather than a 404.
 */
function longestAllowedRoute(role: Role, inner: string): string | null {
  const candidates = [
    ...getNavItemsForRole(role)
      .filter((item) => item.status === "available")
      .map((item) => item.route),
    ...ALWAYS_OPEN_ROUTES,
  ]
  return (
    candidates
      .filter((route) => inner === route || inner.startsWith(`${route}/`))
      .sort((a, b) => b.length - a.length)[0] ?? null
  )
}

/**
 * Maps a notification's `link` onto a frontend route.
 *
 * Two producer styles exist and both resolve:
 *
 * - a **SPA route**, e.g. `/app/guidance/flags` (the chatbot flag notices and
 *   most newer producers write these), validated against the caller's own
 *   navigation;
 * - a **backend API path**, e.g. `/guidance/risk-alerts`,
 *   `/academics/grades/{id}`, `/attendance/summary?student={id}`, mapped
 *   through `BACKEND_LINKS` to the screen that role opens it on.
 *
 * The query string is preserved so a page can act on it. Returns `null` when
 * there is no screen for the record, or the mapped screen is not one the
 * caller's role can open — the notification then renders without a link rather
 * than offering a dead or forbidden one. A parent must not be pointed at the
 * counselor-only risk-alerts screen, but the same alert does have a parent
 * screen, and that is the link they get.
 *
 * `link` is free text on the model, so an absolute or protocol-relative value
 * is refused rather than rendered as an anchor.
 */
export function resolveNotificationHref(
  link: string | null | undefined,
  role: Role
): string | null {
  if (typeof link !== "string") return null

  const trimmed = link.trim()
  if (!trimmed.startsWith("/")) return null
  // "//host" and "/\evil" are protocol-relative / backslash-smuggled forms.
  if (trimmed.startsWith("//") || trimmed.startsWith("/\\")) return null

  const queryIndex = trimmed.indexOf("?")
  const path = (
    queryIndex === -1 ? trimmed : trimmed.slice(0, queryIndex)
  ).replace(/\/+$/, "")
  const search = queryIndex === -1 ? "" : trimmed.slice(queryIndex)

  // A link already written as a frontend route.
  if (path === "/app") return routeForRole(role, "dashboard")
  if (path.startsWith("/app/")) {
    const route = longestAllowedRoute(role, path.slice("/app/".length))
    return route ? `/app/${route}${search}` : null
  }

  // A backend API path from a producer.
  for (const [prefix, routesByRole] of BACKEND_LINKS) {
    if (path !== prefix && !path.startsWith(`${prefix}/`)) continue
    const route = routesByRole[role]
    const href = route ? routeForRole(role, route) : null
    return href ? `${href}${search}` : null
  }

  return null
}

/** Query key factory so list and unread-count reads stay distinct. */
const KEY = "notifications" as const

function buildUrl(filters: NotificationFilters): string {
  const params = new URLSearchParams()
  if (filters.isRead) params.set("is_read", filters.isRead)
  if (filters.type) params.set("notification_type", filters.type)
  const query = params.toString()
  return query ? `/notifications/?${query}` : "/notifications/"
}

/**
 * Every notification list polls while watched: the bell, the inbox and the
 * preview stack all mount this hook. The polling options live in
 * `lib/queryClient.ts` so the interval and visibility rules have one definition.
 */
export function useNotifications(filters: NotificationFilters = {}) {
  const url = buildUrl(filters)
  return useQuery({
    ...liveQueryOptions,
    queryKey: [KEY, "list", filters.isRead ?? null, filters.type ?? null],
    queryFn: async ({ signal }) => {
      const { results } = await fetchAllPages<Notification>(url, { signal })
      return results
    },
  })
}

/** Unread notifications only — the inbox's unread filter. */
export function useUnreadNotifications() {
  return useNotifications({ isRead: "false" })
}

export function useMarkNotificationRead() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      apiClient.post(`/notifications/${id}/read/`).then((r) => r.data),
    // The action returns only `{success, message}`, so the list must be
    // refetched to observe the new `is_read`.
    onSuccess: () => client.invalidateQueries({ queryKey: [KEY] }),
  })
}

export function useMarkAllNotificationsRead() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: () =>
      apiClient.post("/notifications/read-all/").then((r) => r.data),
    onSuccess: () => client.invalidateQueries({ queryKey: [KEY] }),
  })
}

export function useDeleteNotification() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => apiClient.delete(`/notifications/${id}/`),
    onSuccess: () => client.invalidateQueries({ queryKey: [KEY] }),
  })
}

/** Newest first, matching `Notification.Meta.ordering = ["-created_at"]`. */
export function sortNotifications(
  notifications: Notification[]
): Notification[] {
  return [...notifications].sort((a, b) =>
    b.created_at.localeCompare(a.created_at)
  )
}
