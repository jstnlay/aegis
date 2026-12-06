import { render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { StudentAssessmentsPage } from "./StudentAssessmentsPage"

vi.mock("@/features/student/assessments-api", () => ({
  ASSESSMENT_QUESTION_TYPE_LABELS: {},
  useStudentAssessments: () => ({
    data: [],
    isLoading: false,
    isError: false,
    error: null,
  }),
  useStudentAssessmentResults: () => ({
    data: [],
    isLoading: false,
    isError: false,
    error: null,
  }),
  useStudentAssessment: () => ({ data: null, isLoading: false }),
  useStudentAssessmentResult: () => ({ data: null, isLoading: false }),
  useSubmitAssessment: () => ({ mutate: vi.fn(), isPending: false }),
}))

describe("StudentAssessmentsPage", () => {
  it("states that the assistant is unavailable during an assessment", () => {
    render(<StudentAssessmentsPage />)

    expect(
      screen.getByText(
        "The AEGIS assistant is unavailable while you are taking an assessment."
      )
    ).toBeInTheDocument()
  })
})
