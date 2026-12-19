import { fireEvent, render, screen } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import {
  useInterventionStrategies,
  useInterventionWordingDraft,
  type InterventionStrategiesResponse,
  type InterventionWordingDraft,
} from "@/features/guidance/api"
import { InterventionStrategiesPage } from "./InterventionStrategiesPage"

vi.mock("@/features/terms/TermFilter", () => ({
  useTermFilter: () => ({
    terms: [],
    termId: "term-1",
    setTermId: vi.fn(),
    isLoading: false,
  }),
}))

vi.mock("@/features/guidance/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/guidance/api")>()),
  useInterventionStrategies: vi.fn(),
  useInterventionWordingDraft: vi.fn(),
}))

const mockedUseInterventionStrategies = vi.mocked(useInterventionStrategies)
const mockedUseInterventionWordingDraft = vi.mocked(
  useInterventionWordingDraft
)

const DATA: InterventionStrategiesResponse = {
  term: "Term 2",
  recommendations: [
    {
      id: "sp-1",
      student_id: "STU-001",
      name: "Ana Reyes",
      section: "Einstein",
      grade_level: "Grade 7",
      priority: "high",
      goal:
        "Support the student to address the high risk alert; raise grades in Mathematics.",
      review_in_days: 7,
      patterns: [
        { kind: "risk", detail: "high alert open 4 day(s)", level: "high" },
        { kind: "academic", detail: "Mathematics 62", failing: ["Mathematics"] },
      ],
      strategies: [
        {
          title: "Same-week check-in and family contact",
          reason: "an open risk alert",
          pattern: "risk",
          source: "deterministic",
          order: 1,
          owner: "Guidance counselor",
          timeframe: "Within 7 days",
        },
      ],
    },
    {
      id: "sp-2",
      student_id: "STU-002",
      name: "Ben Cruz",
      section: "Newton",
      grade_level: "Grade 7",
      priority: "monitor",
      goal: "Support the student to reduce behavioral warnings or incidents.",
      review_in_days: 21,
      patterns: [{ kind: "behavior", detail: "1 warning(s)" }],
      strategies: [
        {
          title: "Counselor follow-up",
          reason: "the behavioral pattern",
          pattern: "behavior",
          source: "deterministic",
          order: 1,
          owner: "Guidance counselor",
          timeframe: "Within 14 days",
        },
      ],
    },
  ],
}

function renderPage() {
  return render(
    <MemoryRouter>
      <InterventionStrategiesPage />
    </MemoryRouter>
  )
}

describe("InterventionStrategiesPage", () => {
  beforeEach(() => {
    mockedUseInterventionWordingDraft.mockReturnValue({
      mutate: vi.fn(),
      isPending: false,
      isError: false,
      error: null,
    } as unknown as ReturnType<typeof useInterventionWordingDraft>)
  })

  afterEach(() => {
    mockedUseInterventionStrategies.mockReset()
    mockedUseInterventionWordingDraft.mockReset()
  })

  it("renders patterns and strategies for each recommended student", () => {
    mockedUseInterventionStrategies.mockReturnValue({
      data: DATA,
      isLoading: false,
      isError: false,
    } as unknown as ReturnType<typeof useInterventionStrategies>)

    renderPage()

    expect(screen.getByText("Ana Reyes")).toBeInTheDocument()
    expect(screen.getByText(/STU-001/)).toBeInTheDocument()
    expect(screen.getByText(/high alert open 4 day/)).toBeInTheDocument()
    expect(screen.getByText("Plan goal for Ana Reyes")).toBeInTheDocument()
    expect(
      screen.getByText(/address the high risk alert; raise grades in Mathematics/)
    ).toBeInTheDocument()
    expect(screen.getByText("Review progress within 7 days.")).toBeInTheDocument()
    expect(
      screen.getByText(/Step 1: Same-week check-in and family contact/)
    ).toBeInTheDocument()
    expect(screen.getByText("High priority")).toBeInTheDocument()
    expect(screen.getByText("Ben Cruz")).toBeInTheDocument()

    const planLinks = screen.getAllByRole("link", {
      name: "Open intervention plan",
    })
    expect(planLinks[0]).toHaveAttribute(
      "href",
      "/app/interventions?student=sp-1"
    )
    expect(
      screen.getByRole("link", {
        name: /Step 1: Same-week check-in and family contact/,
      })
    ).toHaveAttribute("href", "/app/interventions?student=sp-1")
    const profileLinks = screen.getAllByRole("link", {
      name: "View student profile",
    })
    expect(profileLinks[0]).toHaveAttribute("href", "/app/students/sp-1")
    expect(mockedUseInterventionStrategies).toHaveBeenCalledWith("term-1")
  })

  it("filters the list by name or student code", () => {
    mockedUseInterventionStrategies.mockReturnValue({
      data: DATA,
      isLoading: false,
      isError: false,
    } as unknown as ReturnType<typeof useInterventionStrategies>)

    renderPage()

    fireEvent.change(screen.getByLabelText("Search"), {
      target: { value: "STU-002" },
    })

    expect(screen.getByText("Ben Cruz")).toBeInTheDocument()
    expect(screen.queryByText("Ana Reyes")).not.toBeInTheDocument()
  })

  it("shows the empty state when no student qualifies", () => {
    mockedUseInterventionStrategies.mockReturnValue({
      data: { term: "Term 2", recommendations: [] },
      isLoading: false,
      isError: false,
    } as unknown as ReturnType<typeof useInterventionStrategies>)

    renderPage()

    expect(
      screen.getByText(/No student has a recorded risk alert/i)
    ).toBeInTheDocument()
  })

  it("shows the assistant wording for one student on request", () => {
    mockedUseInterventionStrategies.mockReturnValue({
      data: DATA,
      isLoading: false,
      isError: false,
    } as unknown as ReturnType<typeof useInterventionStrategies>)

    const mutate = vi.fn(
      (
        _studentId: string,
        options?: {
          onSuccess?: (draft: InterventionWordingDraft) => void
        }
      ) =>
        options?.onSuccess?.({
          source: "gemini",
          strategies: [
            {
              ...DATA.recommendations[0]!.strategies[0]!,
              source: "gemini",
              reason: "the alert is open and absences are recorded",
            },
          ],
        })
    )
    mockedUseInterventionWordingDraft.mockReturnValue({
      mutate,
      isPending: false,
      isError: false,
      error: null,
    } as unknown as ReturnType<typeof useInterventionWordingDraft>)

    renderPage()

    // One button per student; the first belongs to Ana Reyes.
    const buttons = screen.getAllByRole("button", {
      name: /Draft wording with AI/,
    })
    expect(buttons).toHaveLength(2)
    fireEvent.click(buttons[0]!)

    expect(mutate).toHaveBeenCalledWith(
      "sp-1",
      expect.objectContaining({ onSuccess: expect.any(Function) })
    )
    expect(
      screen.getByText("the alert is open and absences are recorded")
    ).toBeInTheDocument()
    expect(screen.getByText(/Assistant wording/)).toBeInTheDocument()
    // The reviewed wording can be restored.
    fireEvent.click(
      screen.getByRole("button", { name: "Use reviewed wording" })
    )
    expect(screen.getByText("an open risk alert")).toBeInTheDocument()
  })

  it("says when the assistant is unavailable", () => {
    mockedUseInterventionStrategies.mockReturnValue({
      data: DATA,
      isLoading: false,
      isError: false,
    } as unknown as ReturnType<typeof useInterventionStrategies>)

    const mutate = vi.fn(
      (
        _studentId: string,
        options?: {
          onSuccess?: (draft: InterventionWordingDraft) => void
        }
      ) =>
        options?.onSuccess?.({
          source: "deterministic",
          strategies: DATA.recommendations[0]!.strategies,
        })
    )
    mockedUseInterventionWordingDraft.mockReturnValue({
      mutate,
      isPending: false,
      isError: false,
      error: null,
    } as unknown as ReturnType<typeof useInterventionWordingDraft>)

    renderPage()

    fireEvent.click(
      screen.getAllByRole("button", { name: /Draft wording with AI/ })[0]!
    )

    expect(
      screen.getByText(/The assistant is unavailable/)
    ).toBeInTheDocument()
  })

  it("shows an error message when the request fails", () => {
    mockedUseInterventionStrategies.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error("Request failed"),
    } as unknown as ReturnType<typeof useInterventionStrategies>)

    renderPage()

    expect(screen.getByRole("alert")).toBeInTheDocument()
  })
})
