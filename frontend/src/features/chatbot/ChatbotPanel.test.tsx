import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { apiClient } from "@/lib/api"
import { ChatbotPanel } from "./ChatbotPanel"

vi.mock("@/features/auth/AuthContext", () => ({
  useAuth: () => ({ user: { first_name: "Ana", role: "student" } }),
}))
vi.mock("@/lib/api", () => ({
  apiClient: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
}))

const NOTICE = {
  version: "2026-01",
  text: "Your messages are stored and screened.",
  accepted: true,
  accepted_at: null,
}

const THREAD = {
  id: "t1",
  title: "Math help",
  created_at: "2026-11-01T09:00:00Z",
  updated_at: "2026-11-02T09:00:00Z",
  message_count: 1,
}

const THREAD_DETAIL = {
  ...THREAD,
  messages: [
    {
      id: "m1",
      thread_id: "t1",
      message: "What is my grade in Math?",
      reply: "You have 91.50%.",
      intent: "ask_grade",
      urgency: "normal",
      severity: "none",
      sensitive: false,
      manual_review: false,
      created_at: "2026-11-01T09:00:00Z",
    },
  ],
}

function renderPanel(onClose = vi.fn()) {
  return render(
    <QueryClientProvider
      client={
        new QueryClient({
          defaultOptions: {
            queries: { retry: false },
            mutations: { retry: false },
          },
        })
      }
    >
      <ChatbotPanel open onClose={onClose} />
    </QueryClientProvider>
  )
}

/**
 * Route GETs by URL. The notice and thread list load together on open, so a
 * single queue of resolved values would answer them in an unpredictable order.
 */
function mockGet(routes: Record<string, unknown> = {}) {
  vi.mocked(apiClient.get).mockImplementation(async (url: string) => {
    if (url in routes) return { data: routes[url] }
    if (url === "/chatbot/notice/") return { data: NOTICE }
    if (url === "/chatbot/threads/") return { data: { results: [] } }
    throw new Error(`unexpected GET ${url}`)
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(apiClient.delete).mockResolvedValue({ data: {} })
  mockGet()
})

describe("ChatbotPanel", () => {
  it("sends a starter question and renders the returned record", async () => {
    vi.mocked(apiClient.post).mockResolvedValue({
      data: {
        reply: "Here is your grade summary.",
        intent: "ask_grade",
        urgency: "normal",
        data: { grade_summary: { average: 91.5, subject_count: 8 } },
      },
    })
    renderPanel()
    fireEvent.click(
      screen.getByRole("button", { name: "What is my grade in Math?" })
    )
    await waitFor(() =>
      expect(apiClient.post).toHaveBeenCalledWith("/chatbot/message/", {
        message: "What is my grade in Math?",
      })
    )
    expect(
      await screen.findByText("Here is your grade summary.")
    ).toBeInTheDocument()
    expect(screen.getByText(/91.50%/)).toBeInTheDocument()
  })

  it("groups resources by subject, links resources, and opens details", async () => {
    vi.mocked(apiClient.post).mockResolvedValue({
      data: {
        reply:
          "These approved resources fit what your records show:\n• Mathematics: Fractions review module — Term average 60.0 below target",
        intent: "ask_learning_resource",
        urgency: "normal",
        data: {
          resources: [
            {
              learning_item_id: "li-1",
              title: "Fractions review module",
              description: "Practice fractions with guided examples.",
              item_type: "learning_resource",
              subject: "Mathematics",
              topic: "Fractions",
              url: "https://example.test/fractions",
              reason: "Term average 60.0 below target",
              reason_source: "deterministic",
              method: "content_based",
            },
            {
              learning_item_id: "li-2",
              title: "Lab safety video",
              description: "Watch the lab safety walkthrough before class.",
              item_type: "learning_resource",
              subject: "Science",
              reason: "Science average 72.0 below target",
            },
          ],
        },
      },
    })
    renderPanel()
    fireEvent.click(
      screen.getByRole("button", { name: "What is my grade in Math?" })
    )

    expect(
      await screen.findByText("Fractions review module")
    ).toBeInTheDocument()
    expect(
      screen.getByRole("heading", { name: "Mathematics" })
    ).toBeInTheDocument()
    expect(screen.getByRole("heading", { name: "Science" })).toBeInTheDocument()
    expect(
      screen.getByText("Term average 60.0 below target")
    ).toBeInTheDocument()

    const resourceLink = screen.getByRole("link", {
      name: /Fractions review module/,
    })
    expect(resourceLink).toHaveAttribute(
      "href",
      "https://example.test/fractions"
    )
    expect(resourceLink).toHaveAttribute("target", "_blank")
    expect(resourceLink).toHaveAttribute("rel", "noopener noreferrer")
    expect(
      screen.queryByRole("link", { name: /Lab safety video/ })
    ).toBeNull()

    const detailsButton = screen.getByRole("button", {
      name: "Details for Fractions review module",
    })
    expect(detailsButton).toHaveAttribute("aria-expanded", "false")
    fireEvent.click(detailsButton)
    expect(detailsButton).toHaveAttribute("aria-expanded", "true")
    expect(
      screen.getByText("Practice fractions with guided examples.")
    ).toBeInTheDocument()
    expect(screen.getByText("Fractions")).toBeInTheDocument()
  })

  it("renders the intervention plan with the pattern each step answers", async () => {
    vi.mocked(apiClient.post).mockResolvedValue({
      data: {
        reply:
          "For Ana, the patterns are: high alert open 2 day(s). Consider:\n1. Check in.",
        intent: "ask_intervention_strategy",
        urgency: "normal",
        data: {
          intervention_recommendations: {
            student: { id: "sp-1", name: "Ana Reyes", student_id: "S001" },
            term: "First Term",
            goal:
              "Support the student to address the high risk alert; improve attendance.",
            patterns: [{ kind: "risk", detail: "high alert open 2 day(s)" }],
            strategies: [
              {
                title: "Same-week check-in and family contact",
                reason: "an open risk alert",
                source: "deterministic",
                order: 1,
                owner: "Guidance counselor",
                timeframe: "Within 7 days",
              },
            ],
          },
        },
      },
    })
    renderPanel()
    fireEvent.click(
      screen.getByRole("button", { name: "What is my grade in Math?" })
    )

    expect(
      await screen.findByText("Intervention plan for Ana Reyes")
    ).toBeInTheDocument()
    expect(
      screen.getByText(/address the high risk alert; improve attendance/)
    ).toBeInTheDocument()
    expect(
      screen.getAllByText(/high alert open 2 day\(s\)/).length
    ).toBeGreaterThan(0)
    expect(
      screen.getByText("Same-week check-in and family contact")
    ).toBeInTheDocument()
    expect(screen.getByText(/an open risk alert/)).toBeInTheDocument()
    expect(
      screen.getByText("Guidance counselor · Within 7 days")
    ).toBeInTheDocument()
    expect(
      screen.getByRole("link", {
        name: /Same-week check-in and family contact/,
      })
    ).toHaveAttribute("href", "/app/interventions?student=sp-1")
    expect(
      screen.getByRole("link", { name: "View student profile" })
    ).toHaveAttribute("href", "/app/students/sp-1")
    expect(
      screen.getByRole("link", { name: "Open intervention plan" })
    ).toHaveAttribute("href", "/app/interventions?student=sp-1")
  })

  it("shows the attendance counts the server actually sends", async () => {
    // The summary field names are specific: the chatbot sends `_days`, and
    // reading `_count` here rendered three dashes for a real answer.
    vi.mocked(apiClient.post).mockResolvedValue({
      data: {
        reply: "You have attended 18 of 20 recorded days.",
        intent: "ask_attendance",
        urgency: "normal",
        data: {
          attendance_summary: {
            present_days: 16,
            late_days: 2,
            absent_days: 2,
          },
        },
      },
    })
    renderPanel()
    fireEvent.click(
      screen.getByRole("button", { name: "What is my grade in Math?" })
    )
    expect(
      await screen.findByText(/Present: 16 · Late: 2 · Absent: 2/)
    ).toBeInTheDocument()
  })

  it("shows which school document grounded the answer", async () => {
    // The reply text names the source; this block is the link that lets the
    // student read the document themselves.
    vi.mocked(apiClient.post).mockResolvedValue({
      data: {
        reply: "From the handbook: a white polo is required.",
        intent: "unknown",
        urgency: "normal",
        data: {
          knowledge: [
            {
              chunk_id: "c1",
              title: "Student Handbook",
              source_label: "Student Handbook 2026, p. 12",
              source_url: "https://example.test/handbook",
            },
          ],
        },
      },
    })
    renderPanel()
    fireEvent.click(
      screen.getByRole("button", { name: "What is my grade in Math?" })
    )
    expect(await screen.findByText("Answered from:")).toBeInTheDocument()
    expect(
      screen.getByRole("link", { name: "Student Handbook 2026, p. 12" })
    ).toHaveAttribute("href", "https://example.test/handbook")
  })

  it("keeps Shift+Enter for new lines and sends with Enter", async () => {
    vi.mocked(apiClient.post).mockResolvedValue({
      data: { reply: "Hello Ana!", data: {} },
    })
    renderPanel()
    const input = screen.getByRole("textbox", { name: "Message" })
    expect(input).toHaveFocus()
    fireEvent.change(input, { target: { value: "Hello" } })
    fireEvent.keyDown(input, { key: "Enter", shiftKey: true })
    expect(apiClient.post).not.toHaveBeenCalled()
    fireEvent.keyDown(input, { key: "Enter" })
    expect(await screen.findByText("Hello Ana!")).toBeInTheDocument()
  })

  it("expands /grades into the record question", async () => {
    vi.mocked(apiClient.post).mockResolvedValue({
      data: { reply: "You have 91.50%.", data: {} },
    })
    renderPanel()
    const input = screen.getByRole("textbox", { name: "Message" })
    fireEvent.change(input, { target: { value: "/grades Math" } })
    fireEvent.keyDown(input, { key: "Enter" })

    await waitFor(() =>
      expect(apiClient.post).toHaveBeenCalledWith("/chatbot/message/", {
        message: "What is my grade in Math?",
      })
    )
    expect(
      await screen.findByText("What is my grade in Math?")
    ).toBeInTheDocument()
  })

  it("answers an unknown command locally without sending it", async () => {
    renderPanel()
    const input = screen.getByRole("textbox", { name: "Message" })
    fireEvent.change(input, { target: { value: "/nope" } })
    fireEvent.keyDown(input, { key: "Enter" })

    expect(await screen.findByText(/Unknown command/)).toBeInTheDocument()
    expect(apiClient.post).not.toHaveBeenCalled()
  })

  it("offers commands when the draft starts with a slash", async () => {
    vi.mocked(apiClient.post).mockResolvedValue({
      data: { reply: "You have 91.50%.", data: {} },
    })
    renderPanel()
    const input = screen.getByRole("textbox", { name: "Message" })
    fireEvent.change(input, { target: { value: "/" } })

    const menu = await screen.findByRole("group", { name: "Chat commands" })
    fireEvent.click(within(menu).getByRole("button", { name: /grades/ }))
    expect(input).toHaveValue("/grades ")

    fireEvent.change(input, { target: { value: "/grades Math" } })
    fireEvent.keyDown(input, { key: "Enter" })
    await waitFor(() =>
      expect(apiClient.post).toHaveBeenCalledWith("/chatbot/message/", {
        message: "What is my grade in Math?",
      })
    )
    expect(screen.queryByRole("group", { name: "Chat commands" })).toBeNull()
  })

  it("starts on a new chat instead of reopening the newest one", async () => {
    mockGet({
      "/chatbot/threads/": { results: [THREAD] },
      "/chatbot/threads/t1/": THREAD_DETAIL,
    })
    renderPanel()

    expect(await screen.findByText(/Hi, Ana!/)).toBeInTheDocument()
    expect(apiClient.get).not.toHaveBeenCalledWith("/chatbot/threads/t1/")
  })

  it("names the assistant Aegi", () => {
    renderPanel()
    expect(screen.getByRole("heading", { name: "Aegi" })).toBeInTheDocument()
    expect(screen.getByText(/Your AEGIS school assistant/)).toBeInTheDocument()
  })

  it("lists saved chats and opens one", async () => {
    mockGet({
      "/chatbot/threads/": {
        results: [{ ...THREAD, id: "t2", title: "Science help" }, THREAD],
      },
      "/chatbot/threads/t1/": THREAD_DETAIL,
    })
    renderPanel()

    fireEvent.click(screen.getByRole("button", { name: "Chat history" }))
    expect(await screen.findByText("Math help")).toBeInTheDocument()

    fireEvent.click(screen.getByText("Math help"))
    await waitFor(() =>
      expect(apiClient.get).toHaveBeenCalledWith("/chatbot/threads/t1/")
    )
    // The saved user turn repeats the starter-prompt text, so wait for the
    // reply, which exists only in the transcript.
    expect(await screen.findByText("You have 91.50%.")).toBeInTheDocument()
    expect(screen.getByText("What is my grade in Math?")).toBeInTheDocument()
  })

  it("asks before deleting a chat and says the safety record stays", async () => {
    mockGet({
      "/chatbot/threads/": { results: [THREAD] },
      "/chatbot/threads/t1/": THREAD_DETAIL,
    })
    renderPanel()

    fireEvent.click(screen.getByRole("button", { name: "Chat history" }))
    fireEvent.click(
      await screen.findByRole("button", { name: "Delete chat: Math help" })
    )
    expect(
      within(screen.getByRole("group", { name: "Delete Math help" })).getByText(
        /stays with Guidance/
      )
    ).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Delete" }))
    await waitFor(() =>
      expect(apiClient.delete).toHaveBeenCalledWith("/chatbot/threads/t1/")
    )
  })

  it("deletes all saved chats after a second confirmation", async () => {
    mockGet({
      "/chatbot/threads/": { results: [THREAD] },
      "/chatbot/threads/t1/": THREAD_DETAIL,
    })
    renderPanel()

    fireEvent.click(screen.getByRole("button", { name: "Chat history" }))
    fireEvent.click(
      await screen.findByRole("button", { name: "Delete all chats" })
    )
    fireEvent.click(screen.getByRole("button", { name: "Delete all" }))
    await waitFor(() =>
      expect(apiClient.delete).toHaveBeenCalledWith("/chatbot/history/")
    )
  })

  it("states that chats are saved and closes with Escape", () => {
    const onClose = vi.fn()
    renderPanel(onClose)
    expect(screen.getByText(/Chats are saved in History/)).toBeInTheDocument()
    fireEvent.keyDown(screen.getByRole("textbox", { name: "Message" }), {
      key: "Escape",
    })
    expect(onClose).toHaveBeenCalledOnce()
  })
})
