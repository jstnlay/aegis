import { fireEvent, render, screen, within } from "@testing-library/react"
import {
  MemoryRouter,
  createMemoryRouter,
  RouterProvider,
} from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { LandingPage } from "./LandingPage"
import { POLICY_ACKNOWLEDGMENT_KEY } from "@/lib/policy-acknowledgment"
import { LEGAL_LAST_UPDATED } from "./LegalPageLayout"

const cms = vi.hoisted(() => ({ announcements: vi.fn(), resources: vi.fn() }))
vi.mock("@/features/cms/public-api", () => ({
  usePublicAnnouncements: cms.announcements,
  usePublicResources: cms.resources,
}))

const empty = () => ({
  data: [],
  isLoading: false,
  isError: false,
  isFetching: false,
  refetch: vi.fn(),
})
const page = () => (
  <MemoryRouter>
    <LandingPage />
  </MemoryRouter>
)

beforeEach(() => {
  localStorage.clear()
  cms.announcements.mockReturnValue(empty())
  cms.resources.mockReturnValue(empty())
})

describe("homepage interactions", () => {
  function renderLandingRoute() {
    const router = createMemoryRouter([
      { path: "/", element: <LandingPage /> },
      { path: "/login", element: <h1>Login destination</h1> },
    ])
    render(<RouterProvider router={router} />)
    return router
  }

  it("navigates to the sign-in interface before any policy popup", async () => {
    const router = renderLandingRoute()
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole("link", { name: "Sign in" }))
    expect(
      await screen.findByRole("heading", { name: "Login destination" })
    ).toBeInTheDocument()
    expect(router.state.location.pathname).toBe("/login")
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
    expect(localStorage.getItem(POLICY_ACKNOWLEDGMENT_KEY)).toBeNull()
  })

  it("opens login directly when the current policies are already acknowledged", async () => {
    localStorage.setItem(POLICY_ACKNOWLEDGMENT_KEY, LEGAL_LAST_UPDATED)
    const router = renderLandingRoute()
    fireEvent.click(screen.getByRole("link", { name: "Sign in" }))
    expect(
      await screen.findByRole("heading", { name: "Login destination" })
    ).toBeInTheDocument()
    expect(router.state.location.pathname).toBe("/login")
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
  })
  it("expands one offer on mobile and shows all descriptions on desktop", () => {
    const originalWidth = window.innerWidth
    Object.defineProperty(window, "innerWidth", {
      configurable: true,
      value: 390,
    })
    const view = render(page())
    try {
      const academics = screen.getByRole("article", { name: "Academics" })
      const attendance = screen.getByRole("article", { name: "Attendance" })
      const academicButton = within(academics).getByRole("button", {
        name: "Academics",
      })
      expect(academicButton).toHaveAttribute("aria-expanded", "false")
      expect(academicButton).toHaveAttribute(
        "aria-controls",
        academics.querySelector("p")!.id
      )
      expect(academics.querySelector("p")).not.toBeVisible()
      academicButton.focus()
      fireEvent.click(academicButton)
      expect(academicButton).toHaveFocus()
      expect(academicButton).toHaveAttribute("aria-expanded", "true")
      expect(academics.querySelector("p")).toBeVisible()

      fireEvent.click(
        within(attendance).getByRole("button", { name: "Attendance" })
      )
      expect(academicButton).toHaveAttribute("aria-expanded", "false")
      expect(academics.querySelector("p")).not.toBeVisible()
      expect(attendance.querySelector("p")).toBeVisible()

      Object.defineProperty(window, "innerWidth", {
        configurable: true,
        value: 1280,
      })
      fireEvent(window, new Event("resize"))
      expect(within(academics).queryByRole("button")).not.toBeInTheDocument()
      expect(academics.querySelector("p")).toBeVisible()
      expect(attendance.querySelector("p")).toBeVisible()

      Object.defineProperty(window, "innerWidth", {
        configurable: true,
        value: 390,
      })
      fireEvent(window, new Event("resize"))
      const attendanceButton = within(attendance).getByRole("button", {
        name: "Attendance",
      })
      expect(attendanceButton).toHaveAttribute("aria-expanded", "true")
      fireEvent.click(attendanceButton)
      expect(attendance.querySelector("p")).not.toBeVisible()
    } finally {
      view.unmount()
      Object.defineProperty(window, "innerWidth", {
        configurable: true,
        value: originalWidth,
      })
    }
  })

  it("offers a retry when the feeds fail, with no announcement card", () => {
    const announcements = {
      ...empty(),
      isError: true,
      error: new Error("private upstream traceback"),
    }
    const resources = {
      ...empty(),
      isError: true,
      error: new Error("private upstream traceback"),
    }
    cms.announcements.mockReturnValue(announcements)
    cms.resources.mockReturnValue(resources)
    render(page())
    const news = within(screen.getByRole("region", { name: "Announcements" }))
    const files = within(screen.getByRole("region", { name: "Resources" }))
    // The feed says it cannot reach the content service instead of reading as
    // "the school published nothing" - which is what the page's own FAQ
    // promises, and what an unreachable CMS used to look like here.
    expect(news.getByRole("alert")).toHaveTextContent(
      "Announcements are temporarily unavailable."
    )
    expect(news.queryByRole("article")).not.toBeInTheDocument()
    expect(news.queryByText(/That's all for now/)).not.toBeInTheDocument()
    fireEvent.click(news.getByRole("button", { name: "Retry" }))
    expect(announcements.refetch).toHaveBeenCalledTimes(1)
    fireEvent.click(files.getByRole("button", { name: "Retry" }))
    expect(resources.refetch).toHaveBeenCalledTimes(1)
    expect(screen.queryByText(/private upstream/)).not.toBeInTheDocument()
  })

  it("shows only the end note when the live feeds are empty", () => {
    render(page())
    const news = within(screen.getByRole("region", { name: "Announcements" }))
    expect(news.queryByRole("article")).not.toBeInTheDocument()
    expect(
      news.getByText(
        "That's all for now. Check back for more school announcements."
      )
    ).toBeInTheDocument()
    expect(
      screen.getByText("No resources have been published yet.")
    ).toBeInTheDocument()
    expect(screen.queryByRole("alert")).not.toBeInTheDocument()
    expect(
      screen.queryByRole("button", { name: "Retry" })
    ).not.toBeInTheDocument()
  })

  it("features the newest announcement once and lists the rest below it", () => {
    cms.announcements.mockReturnValue({
      ...empty(),
      data: [
        {
          document_id: "older",
          title: "Older announcement",
          content: "Older body text.",
          announcement_type: "news",
          published_at: "2026-09-01T00:00:00Z",
        },
        {
          document_id: "newest",
          title: "Newest announcement",
          content: "Newest body text.",
          announcement_type: "event",
          published_at: "2026-11-01T00:00:00Z",
        },
      ],
    })
    render(page())

    const news = within(screen.getByRole("region", { name: "Announcements" }))
    // The newest one is the featured card, and it appears exactly once - the
    // list below must not repeat it.
    expect(
      news.getAllByRole("heading", { name: "Newest announcement" })
    ).toHaveLength(1)
    expect(news.getByText("Newest body text.")).toBeInTheDocument()
    expect(news.getByText("Event")).toBeInTheDocument()

    const list = news.getByRole("list", { name: "Announcements" })
    expect(list).toHaveAttribute("tabindex", "0")
    expect(
      within(list).getByRole("heading", { name: "Older announcement" })
    ).toBeInTheDocument()
    expect(
      within(list).queryByText("Newest announcement")
    ).not.toBeInTheDocument()
  })

  it("labels loading states and prevents duplicate retries while fetching", () => {
    cms.announcements.mockReturnValue({ ...empty(), isLoading: true })
    cms.resources.mockReturnValue({
      ...empty(),
      isError: true,
      isFetching: true,
    })
    render(page())
    expect(
      screen.getByRole("status", { name: "Loading announcements" })
    ).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Retrying…" })).toBeDisabled()
  })

  it("renders the returned announcement and resource without truncating their text", () => {
    cms.announcements.mockReturnValue({
      ...empty(),
      data: [
        {
          document_id: "test-announcement",
          title: "API announcement title",
          content: "Complete announcement text from the API.",
          announcement_type: "academic",
          published_at: "2026-10-01T00:00:00Z",
        },
      ],
    })
    cms.resources.mockReturnValue({
      ...empty(),
      data: [
        {
          document_id: "test-resource",
          title: "API resource title",
          description: "Complete resource description from the API.",
          resource_type: "document",
        },
      ],
    })
    render(page())
    expect(
      screen.getByRole("heading", { name: "API announcement title" })
    ).toBeInTheDocument()
    expect(
      screen.getByText("Complete announcement text from the API.")
    ).toBeInTheDocument()
    expect(
      screen.getByRole("heading", { name: "API resource title" })
    ).toBeInTheDocument()
    expect(
      screen.getByText("Complete resource description from the API.")
    ).toBeInTheDocument()
    // Resources scroll sideways, so the list is a labelled, focusable region:
    // a keyboard user can reach the cards that start off-screen.
    expect(screen.getByRole("list", { name: "Resources" })).toHaveAttribute(
      "tabindex",
      "0"
    )
    expect(screen.queryByRole("alert")).not.toBeInTheDocument()
  })

  it("exposes FAQ expansion state and closes the previous answer", () => {
    render(page())
    const first = screen.getByRole("button", { name: "How do I sign in?" })
    const second = screen.getByRole("button", {
      name: "Where do grades appear?",
    })
    expect(first).toHaveAttribute("aria-expanded", "false")
    first.focus()
    fireEvent.click(first)
    expect(first).toHaveFocus()
    expect(first).toHaveAttribute("aria-expanded", "true")
    expect(
      screen.getByRole("region", { name: "How do I sign in?" })
    ).toBeInTheDocument()
    fireEvent.click(second)
    expect(first).toHaveAttribute("aria-expanded", "false")
    expect(second).toHaveAttribute("aria-expanded", "true")
    fireEvent.click(second)
    expect(second).toHaveAttribute("aria-expanded", "false")
  })

  it("uses the current copyright year and preserves the legal links", () => {
    render(page())
    const footer = within(screen.getByRole("contentinfo"))
    expect(
      footer.getByText(new RegExp(`© ${new Date().getFullYear()} His Care`))
    ).toBeInTheDocument()
    expect(
      footer.getByRole("link", { name: "Privacy Policy" })
    ).toHaveAttribute("href", "/privacy")
  })
})
