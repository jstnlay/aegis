import { fireEvent, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { AttendanceTrendExplorer } from "./AttendanceTrendExplorer"

const queryState = {
  isLoading: false,
  isError: false,
  error: null,
  data: {
    terms: [
      {
        term_id: "term-1",
        term_name: "Term 1",
        academic_year: "2026-2027",
        is_active: true,
        start_date: "2026-06-08",
        end_date: "2026-09-15",
        present: 80,
        late: 5,
        absent: 15,
        total: 100,
        attendance_rate: 0.85,
        months: [
          {
            month: "2026-06",
            label: "Jun 2026",
            present: 40,
            late: 2,
            absent: 8,
            total: 50,
            attendance_rate: 0.84,
          },
          {
            month: "2026-07",
            label: "Jul 2026",
            present: 40,
            late: 3,
            absent: 7,
            total: 50,
            attendance_rate: 0.84,
          },
        ],
      },
      {
        term_id: "term-2",
        term_name: "Term 2",
        academic_year: "2026-2027",
        is_active: false,
        start_date: "2026-10-05",
        end_date: "2027-01-29",
        present: 20,
        late: 1,
        absent: 4,
        total: 25,
        attendance_rate: 0.84,
        months: [
          {
            month: "2026-10",
            label: "Oct 2026",
            present: 20,
            late: 1,
            absent: 4,
            total: 25,
            attendance_rate: 0.84,
          },
        ],
      },
    ],
  },
}

vi.mock("@/features/admin/api", () => ({
  useSchoolWideAttendanceByTerm: () => queryState,
}))

/** The chart's own accessible description is the rendered data. */
function chartLabel(): string {
  return screen.getByRole("img").getAttribute("aria-label") ?? ""
}

describe("AttendanceTrendExplorer", () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it("opens on all terms and merges Term 1 and Term 2 months", () => {
    render(<AttendanceTrendExplorer />)

    expect(screen.getByRole("button", { name: /All terms/ })).toHaveAttribute(
      "aria-pressed",
      "true"
    )
    const label = chartLabel()
    expect(label).toContain("Jun 2026")
    expect(label).toContain("Jul 2026")
    expect(label).toContain("Oct 2026")
  })

  it("drills into one term when the reader clicks it", () => {
    render(<AttendanceTrendExplorer />)

    fireEvent.click(screen.getByRole("button", { name: /Term 1/ }))

    const label = chartLabel()
    expect(label).toContain("Jun 2026")
    expect(label).toContain("Jul 2026")
    expect(label).not.toContain("Oct 2026")
  })

  it("says a one-month term cannot show a trend", () => {
    render(<AttendanceTrendExplorer />)

    fireEvent.click(screen.getByRole("button", { name: /Term 2/ }))

    expect(
      screen.getByText(/Only one month is recorded for this term/i)
    ).toBeInTheDocument()
  })

  it("keeps only months inside the requested window", () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date("2027-01-15T00:00:00Z"))

    render(<AttendanceTrendExplorer months={6} />)

    const label = chartLabel()
    expect(label).toContain("Jul 2026")
    expect(label).toContain("Oct 2026")
    expect(label).not.toContain("Jun 2026")
  })
})
