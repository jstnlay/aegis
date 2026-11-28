import { fireEvent, render, screen, waitFor } from "@testing-library/react"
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
            item_type: "study_activity",
            subject_id: null,
            topic: null,
            relevance_score: 3,
            reason: "Matched need: weak_subject_support",
          },
        ],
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
  it("records a viewed interaction against the learning item", async () => {
    renderCard()

    fireEvent.click(await screen.findByRole("button", { name: /viewed/i }))

    await waitFor(() =>
      expect(mockedPost).toHaveBeenCalledWith(
        "/recommendations/interactions/",
        { learning_item: "li-1", interaction_type: "viewed" }
      )
    )

    // The QA log read the buttons as "not functioning" because the list looked
    // unchanged after a click. The acknowledgement states what was recorded.
    expect(await screen.findByRole("status")).toHaveTextContent(
      /recorded: viewed/i
    )
  })

  it("records a saved interaction against the learning item", async () => {
    renderCard()

    fireEvent.click(await screen.findByRole("button", { name: /saved/i }))

    await waitFor(() =>
      expect(mockedPost).toHaveBeenCalledWith(
        "/recommendations/interactions/",
        { learning_item: "li-1", interaction_type: "saved" }
      )
    )
  })
})
