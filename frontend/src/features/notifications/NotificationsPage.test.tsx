import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { MemoryRouter } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { NotificationsPage } from "@/features/notifications/NotificationsPage"
import {
  resolveNotificationHref,
  sortNotifications,
  type Notification,
} from "@/features/notifications/api"
import { apiClient } from "@/lib/api"
import { fetchAllPages } from "@/lib/pagination"
import type { Role, User } from "@/types/auth"

vi.mock("@/features/auth/AuthContext", () => ({
  useAuth: () => ({ status: "authenticated", user: currentUser }),
}))

vi.mock("@/lib/api", () => ({
  apiClient: { post: vi.fn(), get: vi.fn(), put: vi.fn(), delete: vi.fn() },
}))

vi.mock("@/lib/pagination", () => ({
  fetchAllPages: vi.fn(async () => ({ count: 0, results: [] })),
}))

const mockedFetchAllPages = vi.mocked(fetchAllPages)
const mockedPost = vi.mocked(apiClient.post)

let currentUser: User

function makeUser(role: Role): User {
  return {
    id: `u-${role}`,
    email: `${role}@school.edu`,
    username: role,
    first_name: "Ana",
    last_name: "Cruz",
    role,
    profile_photo: null,
    phone_number: null,
    address: null,
    language_preference: null,
    is_active: true,
    created_at: "2025-01-01T00:00:00Z",
    updated_at: "2025-01-01T00:00:00Z",
  }
}

function makeNotification(overrides: Partial<Notification> = {}): Notification {
  return {
    id: "n-1",
    notification_type: "GRADE_POSTED",
    title: "Grade posted",
    message: "Your Mathematics grade has been posted.",
    link: null,
    is_read: false,
    read_at: null,
    sender: null,
    sender_full_name: null,
    created_at: "2025-02-01T00:00:00Z",
    ...overrides,
  }
}

function renderPage(role: Role = "student") {
  currentUser = makeUser(role)
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <NotificationsPage />
      </QueryClientProvider>
    </MemoryRouter>
  )
}

/* -------------------------------------------------------------------------- */
/* resolveNotificationHref                                                     */
/* -------------------------------------------------------------------------- */

/**
 * `Notification.link` is filled by its producer with a **backend API path**,
 * not a SPA route — e.g. `/guidance/risk-alerts`, `/academics/grades/{id}`,
 * `/attendance/summary?student={id}`. These cases pin the mapping onto screens
 * that exist, and the refusal to link a screen the caller's role cannot open.
 */
describe("resolveNotificationHref", () => {
  it("maps the real backend link paths onto frontend routes", () => {
    expect(resolveNotificationHref("/guidance/risk-alerts", "guidance")).toBe(
      "/app/risk-alerts"
    )
    expect(
      resolveNotificationHref("/guidance/consultations/c-1", "guidance")
    ).toBe("/app/consultations")
    expect(
      resolveNotificationHref("/guidance/interventions/i-1", "guidance")
    ).toBe("/app/interventions")
    expect(resolveNotificationHref("/academics/grades/g-1", "faculty")).toBe(
      "/app/academics"
    )
    expect(resolveNotificationHref("/attendance", "student")).toBe(
      "/app/attendance"
    )
  })

  it("keeps the query string so the target page can act on it", () => {
    // `apps/attendance/views.py` produces this exact shape.
    expect(
      resolveNotificationHref("/attendance/summary?student=sp-1", "student")
    ).toBe("/app/attendance?student=sp-1")
  })

  it("resolves a link already written as a frontend route", () => {
    // The chatbot flag notices write `/app/...` directly.
    expect(
      resolveNotificationHref("/app/guidance/flags?flag=f-1", "guidance")
    ).toBe("/app/guidance/flags?flag=f-1")
    expect(resolveNotificationHref("/app/faculty/flags", "faculty")).toBe(
      "/app/faculty/flags"
    )
    expect(resolveNotificationHref("/app/admin/chatbot", "admin")).toBe(
      "/app/admin/chatbot"
    )
    // The counselor-only inbox is not offered to a role that cannot open it.
    expect(resolveNotificationHref("/app/guidance/flags", "faculty")).toBeNull()
  })

  it("maps the same link to the screen each role opens it on", () => {
    // A posted grade reaches the student, the parents and the faculty.
    expect(resolveNotificationHref("/academics/grades/g-1", "student")).toBe(
      "/app/academics"
    )
    expect(resolveNotificationHref("/academics/grades/g-1", "parent")).toBe(
      "/app/parent/academics"
    )
    expect(resolveNotificationHref("/academics/grades/g-1", "admin")).toBe(
      "/app/admin/grades"
    )
    // An attendance alert reaches the parents, who read attendance on their
    // own academic record.
    expect(
      resolveNotificationHref("/attendance/summary?student=sp-1", "parent")
    ).toBe("/app/parent/academics?student=sp-1")
    // A deployed assessment reaches the student and their parents.
    expect(resolveNotificationHref("/assessments/a-1", "student")).toBe(
      "/app/student/assessments"
    )
    expect(resolveNotificationHref("/assessments/a-1", "parent")).toBe(
      "/app/parent/assessments"
    )
    // A risk alert reaches guidance and the linked parents.
    expect(resolveNotificationHref("/guidance/risk-alerts", "parent")).toBe(
      "/app/parent/support"
    )
  })

  it("returns null when the caller's role has no screen for the record", () => {
    // The counselor-only risk-alerts and intervention screens are not offered
    // to a parent, and a student has no consultation or intervention surface.
    expect(
      resolveNotificationHref("/guidance/interventions/i-1", "parent")
    ).toBeNull()
    expect(
      resolveNotificationHref("/guidance/interventions/i-1", "student")
    ).toBeNull()
    expect(
      resolveNotificationHref("/guidance/consultations/c-1", "student")
    ).toBeNull()
    // Guidance has no grade screen.
    expect(resolveNotificationHref("/academics/grades", "guidance")).toBeNull()
  })

  it("returns null for a null, empty or unmapped link", () => {
    expect(resolveNotificationHref(null, "student")).toBeNull()
    expect(resolveNotificationHref(undefined, "student")).toBeNull()
    expect(resolveNotificationHref("", "student")).toBeNull()
    expect(resolveNotificationHref("/something/unknown", "student")).toBeNull()
  })

  it("refuses an absolute or protocol-relative link", () => {
    // `link` is free text on the model, so an off-site value must never be
    // rendered as an anchor.
    expect(
      resolveNotificationHref("https://evil.example/x", "student")
    ).toBeNull()
    expect(resolveNotificationHref("//evil.example/x", "student")).toBeNull()
    expect(resolveNotificationHref("/\\evil.example", "student")).toBeNull()
    expect(resolveNotificationHref("javascript:alert(1)", "student")).toBeNull()
  })

  it("does not match a longer unrelated path that merely starts similarly", () => {
    expect(resolveNotificationHref("/academicsx/grades", "faculty")).toBeNull()
  })
})

/* -------------------------------------------------------------------------- */
/* sortNotifications                                                          */
/* -------------------------------------------------------------------------- */

describe("sortNotifications", () => {
  it("orders newest first without mutating the input", () => {
    const input = [
      makeNotification({ id: "old", created_at: "2025-01-01T00:00:00Z" }),
      makeNotification({ id: "new", created_at: "2025-03-01T00:00:00Z" }),
    ]

    const sorted = sortNotifications(input)

    expect(sorted.map((n) => n.id)).toEqual(["new", "old"])
    expect(input.map((n) => n.id)).toEqual(["old", "new"])
  })
})

/* -------------------------------------------------------------------------- */
/* NotificationsPage                                                          */
/* -------------------------------------------------------------------------- */

beforeEach(() => {
  vi.clearAllMocks()
  currentUser = makeUser("student")
  mockedPost.mockResolvedValue({ data: { success: true } } as never)
})

describe("NotificationsPage", () => {
  it("loads the adviser's full note for guidance and links to that student", async () => {
    mockedFetchAllPages.mockResolvedValue({
      count: 1,
      results: [
        makeNotification({
          notification_type: "BEHAVIORAL_WARNING",
          link: "/guidance/behavioral-notes/note-1",
          message: "A behavioral warning was recorded.",
        }),
      ],
    })
    vi.mocked(apiClient.get).mockResolvedValue({
      data: {
        id: "note-1",
        student: "student-1",
        student_name: "Ana Cruz",
        student_id_code: "STU-001",
        recorded_by_name: "Adviser Reyes",
        note_type: "warning",
        date_recorded: "2026-11-10",
        note_text:
          "Repeated interruptions during class.\nDiscussed respectful participation with the student.",
      },
    })
    renderPage("guidance")
    expect(apiClient.get).not.toHaveBeenCalled()
    fireEvent.click(await screen.findByRole("button", { name: "View" }))
    const dialog = await screen.findByRole("dialog")
    expect(
      await within(dialog).findByText(/Repeated interruptions during class/)
    ).toBeInTheDocument()
    expect(within(dialog).getByText("Adviser Reyes")).toBeInTheDocument()
    expect(within(dialog).getByText("Ana Cruz — STU-001")).toBeInTheDocument()
    expect(
      within(dialog).getByRole("link", { name: "Open related page" })
    ).toHaveAttribute("href", "/app/students/student-1")
    expect(apiClient.get).toHaveBeenCalledWith(
      "/guidance/behavioral-notes/note-1/",
      expect.objectContaining({ signal: expect.any(AbortSignal) })
    )
  })

  it("views details, retains a read notification, and deletes only after confirmation", async () => {
    let items = [makeNotification()]
    mockedFetchAllPages.mockImplementation(async (url) => ({
      count: items.length,
      results: String(url).includes("is_read=false")
        ? items.filter((item) => !item.is_read)
        : items,
    }))
    mockedPost.mockImplementation(async () => {
      items = items.map((item) => ({ ...item, is_read: true }))
      return { data: { success: true } }
    })
    vi.mocked(apiClient.delete).mockImplementation(async () => {
      items = []
      return { data: undefined }
    })
    renderPage()
    fireEvent.click(await screen.findByRole("button", { name: "View" }))
    const dialog = await screen.findByRole("dialog")
    expect(
      within(dialog).getByText("Your Mathematics grade has been posted.")
    ).toBeInTheDocument()
    await waitFor(() =>
      expect(
        within(dialog).getByText("Read", { exact: true })
      ).toBeInTheDocument()
    )
    fireEvent.click(
      within(dialog).getAllByRole("button", { name: "Close" })[0]!
    )
    expect(
      await screen.findByRole("button", { name: "View" })
    ).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "View" }))
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", {
        name: "Delete",
      })
    )
    expect(apiClient.delete).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete" }))
    await waitFor(() =>
      expect(apiClient.delete).toHaveBeenCalledWith("/notifications/n-1/")
    )
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
    expect(
      await screen.findByText("No notifications match the current filters.")
    ).toBeInTheDocument()
  })
  it("lists notifications newest first with their type and sender", async () => {
    mockedFetchAllPages.mockImplementation(async (url: string) => {
      if (url.includes("is_read=false")) {
        return { count: 0, results: [] }
      }
      return {
        count: 2,
        results: [
          makeNotification({
            id: "n-old",
            title: "Older",
            created_at: "2025-01-01T00:00:00Z",
          }),
          makeNotification({
            id: "n-new",
            title: "Newer",
            notification_type: "RISK_ALERT_GENERATED",
            sender_full_name: "Robin Vega",
            created_at: "2025-03-01T00:00:00Z",
          }),
        ],
      }
    })

    const { container } = renderPage()

    await screen.findByText("Newer")
    const rows = within(container).getAllByRole("row")
    // Header row first, then newest-first data rows.
    expect(
      within(rows[1] as HTMLElement).getByText("Newer")
    ).toBeInTheDocument()
    expect(
      within(rows[2] as HTMLElement).getByText("Older")
    ).toBeInTheDocument()
    expect(container.textContent).toContain("Risk alert generated")
    expect(container.textContent).toContain("from Robin Vega")
  })

  it("shows a parent the child's notification with the full message body", async () => {
    // TC-PAR-06: the log asked for parents to "view the notification in full
    // message". The row is addressed to the parent and is rendered whole.
    const fullMessage =
      "Your child's grade for Math 7 has been finalized with a score of 88.50. Open the grade to see the breakdown, the remarks entered by the teacher, and the grading period it belongs to."
    mockedFetchAllPages.mockImplementation(async (url: string) =>
      url.includes("is_read=false")
        ? { count: 1, results: [makeNotification({ id: "p-1" })] }
        : {
            count: 1,
            results: [
              makeNotification({
                id: "p-1",
                title: "Grade Posted",
                message: fullMessage,
              }),
            ],
          }
    )

    const { container } = renderPage("parent")

    await screen.findByText("Grade Posted")
    // The whole body, not a truncated summary.
    expect(container.textContent).toContain(fullMessage)
    expect(screen.getByText(/1 unread notification/i)).toBeInTheDocument()
  })

  it("shows an unread count and a Mark all read control", async () => {
    mockedFetchAllPages.mockImplementation(async (url: string) =>
      url.includes("is_read=false")
        ? {
            count: 2,
            results: [
              makeNotification({ id: "a" }),
              makeNotification({ id: "b" }),
            ],
          }
        : { count: 0, results: [] }
    )

    renderPage()

    expect(
      await screen.findByText(/2 unread notifications/i)
    ).toBeInTheDocument()
    expect(
      screen.getByRole("button", { name: /mark all read/i })
    ).toBeInTheDocument()
  })

  it("disables Mark all read when there is nothing unread", async () => {
    mockedFetchAllPages.mockResolvedValue({ count: 0, results: [] })

    renderPage()

    await screen.findByText(/You have no unread notifications/i)
    expect(
      screen.getByRole("button", { name: /mark all read/i })
    ).toBeDisabled()
  })

  it("marks one notification read and refetches", async () => {
    mockedFetchAllPages.mockImplementation(async (url: string) =>
      url.includes("is_read=false")
        ? { count: 1, results: [makeNotification({ id: "n-1" })] }
        : { count: 1, results: [makeNotification({ id: "n-1" })] }
    )

    renderPage()

    const button = await screen.findByRole("button", { name: /mark read/i })
    button.click()

    await waitFor(() => {
      expect(mockedPost).toHaveBeenCalledWith("/notifications/n-1/read/")
    })
    // The action returns only {success, message}, so the list must refetch.
    expect(mockedFetchAllPages.mock.calls.length).toBeGreaterThan(1)
  })

  it("marks every notification read", async () => {
    mockedFetchAllPages.mockImplementation(async (url: string) =>
      url.includes("is_read=false")
        ? { count: 1, results: [makeNotification({ id: "n-1" })] }
        : { count: 0, results: [] }
    )

    renderPage()

    const button = await screen.findByRole("button", { name: /mark all read/i })
    // The control is disabled while the unread count is still unknown (0), so
    // clicking it as soon as it appears is a no-op. Wait for it to be enabled.
    await waitFor(() => expect(button).toBeEnabled())
    button.click()

    await waitFor(() => {
      expect(mockedPost).toHaveBeenCalledWith("/notifications/read-all/")
    })
  })

  it("offers an Open link only for a link the role can reach", async () => {
    mockedFetchAllPages.mockImplementation(async (url: string) => {
      if (url.includes("is_read=false")) return { count: 0, results: [] }
      return {
        count: 2,
        results: [
          makeNotification({
            id: "n-ok",
            title: "Grade posted",
            link: "/academics/grades/g-1",
          }),
          makeNotification({
            id: "n-blocked",
            title: "Intervention update",
            notification_type: "INTERVENTION_UPDATE",
            link: "/guidance/interventions/i-1",
          }),
        ],
      }
    })

    renderPage("student")

    await screen.findAllByText("Grade posted")
    const links = screen.getAllByRole("link", { name: /open/i })
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAttribute("href", "/app/academics")
  })

  it("shows a loading state before the list resolves", async () => {
    type PageResult = { results: Notification[]; count: number }
    let resolve: (value: PageResult) => void = () => {}
    mockedFetchAllPages.mockImplementation(
      () =>
        new Promise<PageResult>((r) => {
          resolve = r
        })
    )

    renderPage()

    expect(
      await screen.findByTestId("notifications-loading")
    ).toBeInTheDocument()
    resolve({ count: 0, results: [] })
  })

  it("surfaces a fetch failure instead of an empty list", async () => {
    mockedFetchAllPages.mockRejectedValue(new Error("boom"))

    renderPage()

    const alert = await screen.findByRole("alert")
    expect(alert).toHaveTextContent("boom")
  })

  it("shows an empty state when there are no notifications", async () => {
    mockedFetchAllPages.mockResolvedValue({ count: 0, results: [] })

    renderPage()

    expect(
      await screen.findByText(/No notifications match the current filters/i)
    ).toBeInTheDocument()
  })

  it("requests the unread endpoint separately from the list", async () => {
    mockedFetchAllPages.mockResolvedValue({ count: 0, results: [] })

    renderPage()

    await screen.findByText(/You have no unread notifications/i)

    const urls = mockedFetchAllPages.mock.calls.map(([url]) => url)
    expect(urls).toContain("/notifications/?is_read=false")
    expect(urls).toContain("/notifications/")
  })

  it("marks a read notification as read in the status column", async () => {
    mockedFetchAllPages.mockImplementation(async (url: string) => {
      if (url.includes("is_read=false")) return { count: 0, results: [] }
      return {
        count: 1,
        results: [makeNotification({ id: "n-1", is_read: true })],
      }
    })

    renderPage()

    expect(await screen.findByText("Read")).toBeInTheDocument()
    // A read notification offers no "Mark read" action.
    expect(screen.queryByRole("button", { name: /mark read/i })).toBeNull()
  })
})
