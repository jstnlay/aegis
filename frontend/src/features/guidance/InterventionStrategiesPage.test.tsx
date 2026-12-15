import { fireEvent, render, screen } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"

import {
  useInterventionStrategies,
  type InterventionStrategiesResponse,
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
}))

const mockedUseInterventionStrategies = vi.mocked(useInterventionStrategies)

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
      patterns: [{ kind: "behavior", detail: "1 warning(s)" }],
      strategies: [
        {
          title: "Counselor follow-up",
          reason: "the behavioral pattern",
          pattern: "behavior",
          source: "deterministic",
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
  afterEach(() => {
    mockedUseInterventionStrategies.mockReset()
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
    expect(
      screen.getByText("Same-week check-in and family contact")
    ).toBeInTheDocument()
    expect(screen.getByText("High priority")).toBeInTheDocument()
    expect(screen.getByText("Ben Cruz")).toBeInTheDocument()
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
