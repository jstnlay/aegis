import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { beforeEach, describe, expect, it, vi } from "vitest"

vi.mock("@/lib/api", () => ({
  API_BASE_URL: "http://localhost:8000/api/v1",
  onSessionExpired: vi.fn(() => () => {}),
  apiClient: {
    get: vi.fn(async () => ({ data: {} })),
    post: vi.fn(async () => ({ data: {} })),
  },
}))

import { RecommendationsCard } from "@/features/student/RecommendationsCard"
import { apiClient } from "@/lib/api"

const mockedGet = vi.mocked(apiClient.get)
const mockedPost = vi.mocked(apiClient.post)

function recommendationPayload() {
  return {
    data: {
      data: {
        student_id: "sp-1",
        method: "content_based",
        fallback_used: false,
        recommendations: [
          {
            learning_item_id: "li-1",
            title: "Guided study activity",
            description: "Practice the topics you missed this quarter.",
            item_type: "study_activity",
            subject_id: "sub-1",
            subject: "Mathematics",
            topic: "Algebra",
            relevance_score: 4,
            reason: "Mathematics average 62.0 below target",
            url: "https://example.test/guided-study",
          },
        ],
        saved_item_ids: [] as string[],
        viewed_item_ids: [] as string[],
      },
    },
  }
}

function renderCard() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <RecommendationsCard studentId="sp-1" />
    </QueryClientProvider>
  )
}

beforeEach(() => {
  mockedGet.mockReset()
  mockedPost.mockReset()
  mockedGet.mockResolvedValue(recommendationPayload() as never)
  mockedPost.mockResolvedValue({ data: {} } as never)
})

describe("RecommendationsCard interaction buttons", () => {
  it("opens the resource and records a viewed interaction", async () => {
    renderCard()

    fireEvent.click(await screen.findByRole("button", { name: /^view$/i }))

    const dialog = await screen.findByRole("dialog")
    expect(
      within(dialog).getByText("Guided study activity")
    ).toBeInTheDocument()
    expect(
      within(dialog).getByText("Practice the topics you missed this quarter.")
    ).toBeInTheDocument()
    expect(
      within(dialog).getByText("Mathematics average 62.0 below target")
    ).toBeInTheDocument()

    await waitFor(() =>
      expect(mockedPost).toHaveBeenCalledWith(
        "/recommendations/interactions/",
        { learning_item: "li-1", interaction_type: "viewed" }
      )
    )
  })

  it("marks the resource saved and confirms it visibly", async () => {
    renderCard()

    fireEvent.click(await screen.findByRole("button", { name: /^save$/i }))

    await waitFor(() =>
      expect(mockedPost).toHaveBeenCalledWith(
        "/recommendations/interactions/",
        { learning_item: "li-1", interaction_type: "saved" }
      )
    )

    expect(await screen.findByRole("status")).toHaveTextContent(
      /saved for later/i
    )
    expect(
      await screen.findByRole("button", { name: /^saved$/i })
    ).toBeDisabled()
  })

  it("does not record a second viewed signal for an item already opened", async () => {
    const payload = recommendationPayload()
    payload.data.data.viewed_item_ids = ["li-1"]
    mockedGet.mockResolvedValue(payload as never)
    renderCard()

    fireEvent.click(await screen.findByRole("button", { name: /^view$/i }))

    expect(await screen.findByRole("dialog")).toBeInTheDocument()
    expect(mockedPost).not.toHaveBeenCalled()
  })

  it("links a recommendation to its openable resource", async () => {
    renderCard()

    const link = await screen.findByRole("link", { name: /open/i })
    expect(link).toHaveAttribute("href", "https://example.test/guided-study")
    expect(link).toHaveAttribute("target", "_blank")
  })

  it("never links a non-http url", async () => {
    const payload = recommendationPayload()
    payload.data.data.recommendations[0]!.url = "javascript:alert(1)"
    mockedGet.mockResolvedValue(payload as never)
    renderCard()

    await screen.findByRole("button", { name: /^view$/i })
    expect(screen.queryByRole("link", { name: /open/i })).toBeNull()
  })
})
